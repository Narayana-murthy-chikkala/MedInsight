"""Schedule inpatient stays and outpatient visits on a shared patient calendar."""

from bisect import bisect_left
from collections import deque
from heapq import heapify, heappop, heappush

import numpy as np

from .config import (
    DEPARTMENTS,
    EMERGENCY_DEPARTMENT,
    MINUTES_PER_DAY,
    PEDIATRIC_DEPARTMENT,
    READMISSION_DAYS,
)

CLINIC_SLOTS = tuple(range(8 * 60, 17 * 60, 30))


def daily_demand(config, rng):
    days = np.arange(config.days)
    weekdays = (config.start_date.weekday() + days) % 7
    winter = np.cos(2 * np.pi * (days + config.start_date.timetuple().tm_yday - 1 - 18) / 365.25)
    growth = (1 + config.annual_growth_rate) ** (days / 365.25)
    season = 1 + config.seasonal_strength * winter
    noise = rng.lognormal(0, 0.13, config.days)
    inpatient = growth * season * noise * np.where(weekdays < 5, 1.0, 0.84)
    outpatient = growth * (0.55 + 0.45 * season) * noise * np.where(weekdays < 5, 1.0, 0.24)
    return inpatient, outpatient


def group_counts(total):
    weights = np.array([department.weight for department in DEPARTMENTS])
    shares = (total - len(weights)) * weights / weights.sum()
    counts = shares.astype(int) + 1
    remainder = total - counts.sum()
    counts[np.argsort(-(shares % 1), kind="stable")[:remainder]] += 1
    return counts


def admission_times(config, demand, rng):
    days = rng.choice(config.days, config.admissions, p=demand / demand.sum())
    hours = np.array([3, 2, 2, 2, 2, 2, 3, 4, 6, 7, 7, 7, 6, 6, 6, 6, 6, 6, 5, 5, 5, 4, 4, 3])
    minutes = rng.choice(24, config.admissions, p=hours / hours.sum()) * 60
    minutes += rng.integers(0, 60, config.admissions)
    return np.sort(days * MINUTES_PER_DAY + minutes)


def schedule_admissions(config, rng, pediatric, beds, doctors, demand):
    bed_queues = [[(0, bed) for bed in group] for group in beds]
    for queue in bed_queues:
        heapify(queue)
    latest_discharge = np.full(config.patients, -MINUTES_PER_DAY, dtype=np.int64)
    calendars = [[] for _ in range(config.patients)]
    pending_discharges = []
    recent_discharges = deque()
    department_weights = np.array([department.weight for department in DEPARTMENTS], dtype=float)
    elective_weights = np.array([department.elective_weight for department in DEPARTMENTS])
    normalized_load = demand / demand.mean()
    admits = []
    allocations = []

    for admitted in admission_times(config, demand, rng).tolist():
        day_load = normalized_load[admitted // MINUTES_PER_DAY]
        open_departments = np.array([queue[0][0] <= admitted for queue in bed_queues])
        occupancy = sum(ready > admitted for queue in bed_queues for ready, _ in queue) / config.beds
        admission_type = rng.choice(("Emergency", "Urgent", "Elective"), p=(0.48, 0.22, 0.30))
        wait_center = {"Emergency": 70, "Urgent": 55, "Elective": 35}[admission_type]
        wait = int(np.clip(rng.lognormal(np.log(wait_center * (0.55 + occupancy) * day_load**0.35), 0.52), 5, 420))
        arrival = admitted - wait

        free_patients = latest_discharge <= arrival
        eligible_departments = open_departments.copy()
        if admission_type == "Elective":
            eligible_departments[EMERGENCY_DEPARTMENT] = False
            pediatric_open = eligible_departments[PEDIATRIC_DEPARTMENT] and np.any(free_patients & pediatric)
            eligible_departments[PEDIATRIC_DEPARTMENT] = False
            adult_open = eligible_departments.any() and np.any(free_patients & ~pediatric)
            eligible_departments[PEDIATRIC_DEPARTMENT] = pediatric_open
            if not (pediatric_open or adult_open):
                admission_type = "Urgent"
                eligible_departments = open_departments.copy()

        child_can_admit = eligible_departments[PEDIATRIC_DEPARTMENT] or eligible_departments[EMERGENCY_DEPARTMENT]
        adult_can_admit = np.count_nonzero(eligible_departments) > int(eligible_departments[PEDIATRIC_DEPARTMENT])
        available = free_patients & np.where(pediatric, child_can_admit, adult_can_admit)
        if not available.any():
            raise ValueError(f"No eligible patient and bed at admission {len(admits) + 1}. Increase capacity or lower admission volume.")

        while pending_discharges and pending_discharges[0][0] <= admitted - 2 * MINUTES_PER_DAY:
            recent_discharges.append(heappop(pending_discharges))
        while recent_discharges and recent_discharges[0][0] < admitted - READMISSION_DAYS * MINUTES_PER_DAY:
            recent_discharges.popleft()

        repeat = None
        if admission_type != "Elective" and rng.random() < config.readmission_selection_probability:
            candidates = [entry for entry in recent_discharges if available[entry[1]] and latest_discharge[entry[1]] == entry[0]]
            if candidates:
                gaps = np.array([admitted - discharge for discharge, _, _ in candidates]) / MINUTES_PER_DAY
                recency = np.exp(-gaps / 15)
                repeat = candidates[rng.choice(len(candidates), p=recency / recency.sum())]

        patient = repeat[1] if repeat else int(rng.choice(np.flatnonzero(available)))
        if pediatric[patient]:
            eligible_departments &= np.isin(np.arange(len(DEPARTMENTS)), (PEDIATRIC_DEPARTMENT, EMERGENCY_DEPARTMENT))
        else:
            eligible_departments[PEDIATRIC_DEPARTMENT] = False
        weights = department_weights * eligible_departments
        if admission_type == "Elective":
            weights *= elective_weights
        elif admission_type == "Emergency":
            weights[EMERGENCY_DEPARTMENT] *= 1.45
        if repeat:
            weights[repeat[2]] *= 4
        department = int(rng.choice(len(DEPARTMENTS), p=weights / weights.sum()))
        doctor = rng.choice(doctors[department])
        _, bed = heappop(bed_queues[department])

        acuity = rng.choice(("Low", "Moderate", "High"), p={
            "Emergency": (0.18, 0.54, 0.28),
            "Urgent": (0.27, 0.59, 0.14),
            "Elective": (0.42, 0.52, 0.06),
        }[admission_type])
        acuity_factor = {"Low": 0.73, "Moderate": 1.0, "High": 1.44}[acuity]
        mean_stay = DEPARTMENTS[department].stay_days * acuity_factor
        stay_days = np.clip(rng.gamma(2.7, mean_stay / 2.7), 0.20, 38)
        discharged = admitted + round(stay_days * MINUTES_PER_DAY)
        disposition = rng.choice(("Home", "Home with support", "Rehabilitation"), p=(0.69, 0.19, 0.12))
        heappush(bed_queues[department], (discharged + config.bed_turnover_minutes, bed))
        heappush(pending_discharges, (discharged, patient, department))
        latest_discharge[patient] = discharged
        calendars[patient].append((arrival, discharged))

        admits.append((patient, department, doctor, admission_type, acuity, arrival, admitted, discharged, wait, disposition))
        allocations.append((bed, admitted, discharged))

    return admits, allocations, calendars


def overlaps_stay(stays, start, end):
    index = bisect_left(stays, (end,))
    return bool(index and stays[index - 1][1] > start)


def clinic_assignments(count, doctors, eligible_departments, weekend, rng):
    roster = []
    reserves = []
    for department in eligible_departments:
        shuffled = rng.permutation(doctors[department]).tolist()
        on_duty = max(1, round(len(shuffled) * (0.15 if weekend else 0.30)))
        roster.extend((department, doctor) for doctor in shuffled[:on_duty])
        reserves.extend((department, doctor) for doctor in shuffled[on_duty:])
    rng.shuffle(reserves)
    needed = max(0, (count + len(CLINIC_SLOTS) - 1) // len(CLINIC_SLOTS) - len(roster))
    roster.extend(reserves[:needed])
    if count > len(roster) * len(CLINIC_SLOTS):
        raise ValueError("Clinic capacity exceeded. Increase the doctor count or lower the appointment volume.")
    slots = rng.choice(len(roster) * len(CLINIC_SLOTS), count, replace=False)
    return sorted((CLINIC_SLOTS[slot % len(CLINIC_SLOTS)], *roster[slot // len(CLINIC_SLOTS)]) for slot in slots)


def clinic_patient(pool, rng, calendars, last_visit_end, check_in, end):
    for _ in range(min(12, len(pool))):
        patient = int(rng.choice(pool))
        if last_visit_end[patient] <= check_in and not overlaps_stay(calendars[patient], check_in, end):
            return patient
    for patient in pool:
        if last_visit_end[patient] <= check_in and not overlaps_stay(calendars[patient], check_in, end):
            return int(patient)
    return None


def schedule_appointments(config, rng, pediatric, doctors, calendars, demand):
    distinct_count = config.appointments - config.appointment_duplicates
    sampled_days = rng.choice(config.days, distinct_count, p=demand / demand.sum())
    counts = np.bincount(sampled_days, minlength=config.days)
    weekday_volume = max(1, np.percentile(counts, 75))
    patient_pools = {
        department: np.flatnonzero(pediatric if department == PEDIATRIC_DEPARTMENT else ~pediatric)
        for department in range(len(DEPARTMENTS))
    }
    patient_pools[EMERGENCY_DEPARTMENT] = np.arange(config.patients)
    departments = [department for department, pool in patient_pools.items() if len(pool)]
    doctor_end = {}
    last_visit_end = np.full(config.patients, -MINUTES_PER_DAY, dtype=np.int64)
    appointments = []

    for day, count in enumerate(counts):
        if not count:
            continue
        weekend = (config.start_date.weekday() + day) % 7 >= 5
        assignments = clinic_assignments(count, doctors, departments, weekend, rng)
        load = count / weekday_volume
        for minute, department, doctor in assignments:
            scheduled = day * MINUTES_PER_DAY + minute
            pool = patient_pools[department]
            visit_type = rng.choice(("New visit", "Follow-up", "Procedure"), p=(0.37, 0.51, 0.12))
            channel = rng.choice(("Online", "Phone", "Referral"), p=(0.47, 0.36, 0.17))
            lead_hours = int(np.clip(rng.lognormal(5.17 if visit_type == "Follow-up" else 4.83, 0.95), 1, 60 * 24))
            booked = scheduled - lead_hours * 60
            status = rng.choice(("Completed", "Cancelled", "No-show"), p=(0.82, 0.11, 0.07))
            check_in = start = end = wait = None
            patient = int(rng.choice(pool))
            if status == "Completed":
                proposed_check_in = scheduled + int(np.clip(rng.normal(-7, 9), -25, 30))
                queue_center = (6.5 + 4.5 * load) * (1.2 if department == EMERGENCY_DEPARTMENT else 1.0)
                delay = int(np.clip(rng.lognormal(np.log(queue_center), 0.65), 1, 100))
                proposed_start = max(scheduled, proposed_check_in + delay, doctor_end.get(doctor, 0))
                proposed_end = proposed_start + int(np.clip(rng.normal(21, 6), 10, 45))
                attendee = clinic_patient(pool, rng, calendars, last_visit_end, proposed_check_in, proposed_end)
                if attendee is None:
                    status = "Cancelled"
                else:
                    patient = attendee
                    check_in, start, end = proposed_check_in, proposed_start, proposed_end
                    wait = start - check_in
                    doctor_end[doctor] = end
                    last_visit_end[patient] = end

            appointments.append((patient, department, doctor, visit_type, channel, status, booked, scheduled, check_in, start, end, wait))

    return appointments
