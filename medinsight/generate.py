"""Generate reproducible raw CSVs for a synthetic hospital."""

import argparse
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
from faker import Faker

from .config import CITIES, DEPARTMENTS, FEEDBACK_CHANNELS, MINUTES_PER_DAY, PAYER_TYPES, GenerationConfig
from .encounters import daily_demand, group_counts, schedule_admissions, schedule_appointments
from .model_inputs import generate_model_inputs
from .schema import COLUMNS, FORMATTING_FIELDS, INTEGERS, MISSING_FIELDS, TIMESTAMPS


def identifiers(prefix, count):
    return [f"{prefix}{number:06d}" for number in range(1, count + 1)]


def rows(table, ids, values):
    return pd.DataFrame.from_records(((record_id, *fields) for record_id, fields in zip(ids, values)), columns=COLUMNS[table])


def generate_patients(config, rng, fake):
    ids = identifiers("P", config.patients)
    pediatric = rng.random(config.patients) < 0.16
    ages = np.where(pediatric, rng.integers(0, 17, config.patients), rng.integers(18, 94, config.patients))
    birthdays = [config.start_date - timedelta(days=days) for days in (
        1 + np.floor(ages * 365.2425).astype(int) + rng.integers(0, 365, config.patients)
    ).tolist()]
    cities = rng.choice(CITIES, config.patients, p=(0.30, 0.23, 0.17, 0.12, 0.11, 0.07))
    sexes = rng.choice(("F", "M", "X"), config.patients, p=(0.505, 0.485, 0.01))
    payers = rng.choice(PAYER_TYPES, config.patients, p=(0.59, 0.30, 0.11))
    first_names = {"F": fake.first_name_female, "M": fake.first_name_male, "X": fake.first_name}
    area_codes = (202, 212, 213, 312, 415, 617, 718, 919)
    records = [
        (
            f"{first_names[sex]()} {fake.last_name()}", birthday, sex, city,
            f"{patient_id.lower()}@example.invalid", f"+1-{area_codes[index % len(area_codes)]}-555-{100 + index % 100:04d}", payer,
        )
        for index, (patient_id, birthday, sex, city, payer) in enumerate(zip(ids, birthdays, sexes, cities, payers))
    ]
    return rows("patients", ids, records), pediatric, payers


def generate_capacity(config, rng, fake, department_ids):
    doctor_ids = identifiers("DR", config.doctors)
    doctor_depts = np.repeat(department_ids, group_counts(config.doctors)).tolist()
    doctors = rows("doctors", doctor_ids, (
        (department, fake.name(), experience)
        for department, experience in zip(doctor_depts, rng.integers(2, 37, config.doctors))
    ))
    bed_ids = identifiers("B", config.beds)
    beds = rows("beds", bed_ids, (
        (department_id, f"Ward {index + 1:02d}", department.bed_type)
        for index, (department_id, department, count) in enumerate(zip(department_ids, DEPARTMENTS, group_counts(config.beds)))
        for _ in range(count)
    ))
    roster_by_department = doctors.groupby("department_id", sort=False)["doctor_id"].agg(list)
    beds_by_department = beds.groupby("department_id", sort=False)["bed_id"].agg(list)
    return doctors, beds, roster_by_department.reindex(department_ids).tolist(), beds_by_department.reindex(department_ids).tolist()


def money(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def generate_billing(rng, admissions, admission_ids, payers):
    records = []
    for admission_id, admission in zip(admission_ids, admissions):
        patient, department, _, admission_type, acuity, _, admitted, discharged, _, _ = admission
        service = DEPARTMENTS[department]
        stay = (discharged - admitted) / MINUTES_PER_DAY
        severity = {"Low": 0.74, "Moderate": 1.0, "High": 1.65}[acuity]
        procedure = 1.25 if admission_type == "Elective" else 1.0
        room = round(100 * max(1, stay) * service.daily_room_charge)
        treatment = round(100 * service.treatment_charge * severity * procedure * rng.lognormal(0, 0.34))
        medication = round(100 * (165 + 112 * stay) * severity * rng.lognormal(0, 0.41))
        diagnostics = round(100 * (420 + 64 * stay) * severity * rng.lognormal(0, 0.42))
        total = room + treatment + medication + diagnostics
        payer = payers[patient]
        coverage = {"Commercial": (0.68, 0.94), "Public": (0.78, 0.98), "Self-pay": (0, 0)}[payer]
        insured = round(total * rng.uniform(*coverage))
        responsibility = total - insured
        probabilities = (0.46, 0.30, 0.24) if payer == "Self-pay" else (0.78, 0.14, 0.08)
        status = rng.choice(("Paid", "Partial", "Outstanding"), p=probabilities)
        fraction = {"Paid": 1, "Partial": rng.uniform(0.15, 0.85), "Outstanding": 0}[status]
        paid = round(responsibility * fraction)
        billed = discharged + int(rng.integers(30, 5 * MINUTES_PER_DAY + 1))
        records.append((
            admission_id, billed, "USD",
            *(money(cents) for cents in (room, treatment, medication, diagnostics, total, insured, responsibility, paid)),
            status,
        ))
    return rows("billing", identifiers("BL", len(records)), records)


COMMENTS = {
    1: ("The wait was frustrating.", "I needed clearer updates during the stay.", "Discharge instructions were difficult to follow."),
    2: ("I waited longer than expected.", "Communication could have been better.", "The discharge process felt rushed."),
    3: ("The care was adequate overall.", "The stay went as expected.", "Some parts of the visit were smoother than others."),
    4: ("Staff were attentive and helpful.", "The team explained the next steps clearly.", "The admission went smoothly."),
    5: ("The team made me feel well cared for.", "Staff answered my questions throughout the stay.", "I was very satisfied with the care."),
}


def generate_feedback(config, rng, admissions, admission_ids, billing):
    selected = np.sort(rng.choice(config.admissions, config.feedback, replace=False))
    records = []
    responsibilities = billing["patient_responsibility"].astype(float).to_numpy()
    for index in selected:
        _, department, _, _, acuity, _, admitted, discharged, wait, _ = admissions[index]
        stay = (discharged - admitted) / MINUTES_PER_DAY
        service_effect = (0.0, 0.05, 0.12, 0.15, 0.23, 0.07, 0.09, 0.12)[department]
        score = 4.55 + service_effect - 0.009 * wait - 0.020 * stay
        score -= min(0.6, responsibilities[index] / 19_000)
        score -= 0.20 if acuity == "High" else 0
        rating = int(np.clip(round(rng.normal(score, 0.82)), 1, 5))
        submitted = discharged + int(rng.integers(2 * 60, 21 * MINUTES_PER_DAY + 1))
        channel = rng.choice(FEEDBACK_CHANNELS, p=(0.38, 0.30, 0.10, 0.22))
        records.append((admission_ids[index], submitted, rating, channel, rng.choice(COMMENTS[rating])))
    return rows("feedback", identifiers("F", len(records)), records)


def add_quality_issues(tables, config, rng):
    for table, fields in MISSING_FIELDS.items():
        frame = tables[table]
        for field in fields:
            selected = rng.choice(len(frame), round(len(frame) * config.missing_rate), replace=False)
            frame.loc[selected, field] = None
    for table, fields in FORMATTING_FIELDS.items():
        frame = tables[table]
        for field in sorted(fields):
            selected = rng.choice(len(frame), round(len(frame) * config.formatting_rate), replace=False)
            frame.loc[selected[::2], field] = frame.loc[selected[::2], field].map(lambda value: f"  {value} ")
            frame.loc[selected[1::2], field] = frame.loc[selected[1::2], field].str.lower()


def generate(config):
    rng = np.random.default_rng(config.seed)
    fake = Faker("en_US")
    fake.seed_instance(config.seed)
    department_ids = identifiers("D", len(DEPARTMENTS))
    departments = rows("departments", department_ids, ((service.name,) for service in DEPARTMENTS))
    patients, pediatric, payers = generate_patients(config, rng, fake)
    patient_ids = patients["patient_id"].tolist()
    doctors, beds, roster, bed_groups = generate_capacity(config, rng, fake, department_ids)
    inpatient_demand, outpatient_demand = daily_demand(config, rng)
    stays, allocations, calendars = schedule_admissions(config, rng, pediatric, bed_groups, roster, inpatient_demand)
    clinic = schedule_appointments(config, rng, pediatric, roster, calendars, outpatient_demand)
    duplicate_sources = rng.choice(len(clinic), config.appointment_duplicates, replace=False)
    clinic.extend(clinic[index] for index in duplicate_sources)
    clinic.sort(key=lambda record: record[7])

    admission_ids = identifiers("A", config.admissions)
    admissions = rows("admissions", admission_ids, (
        (patient_ids[patient], department_ids[department], *details) for patient, department, *details in stays
    ))
    appointments = rows("appointments", identifiers("AP", config.appointments), (
        (patient_ids[patient], department_ids[department], *details) for patient, department, *details in clinic
    ))
    bed_allocations = rows("bed_allocations", identifiers("BA", len(allocations)), (
        (admission_id, *allocation) for admission_id, allocation in zip(admission_ids, allocations)
    ))
    billing = generate_billing(rng, stays, admission_ids, payers)
    feedback = generate_feedback(config, rng, stays, admission_ids, billing)
    tables = {
        "patients": patients, "departments": departments, "doctors": doctors, "beds": beds,
        "admissions": admissions, "appointments": appointments, "bed_allocations": bed_allocations,
        "billing": billing, "feedback": feedback,
    }
    for table, fields in TIMESTAMPS.items():
        for field in fields:
            minutes = pd.to_numeric(tables[table][field]).astype(float)
            tables[table][field] = pd.to_datetime(minutes, unit="m", origin=pd.Timestamp(config.start_date))
    for table, fields in INTEGERS.items():
        for field in fields:
            tables[table][field] = tables[table][field].astype("Int64")
    add_quality_issues(tables, config, rng)
    tables.update(generate_model_inputs(tables, config))
    return tables


def write_csvs(tables, output):
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".medinsight-", dir=output.parent) as stage:
        for table, frame in tables.items():
            path = Path(stage) / f"{table}.csv"
            frame.to_csv(path, index=False, encoding="utf-8", date_format="%Y-%m-%d %H:%M:%S", lineterminator="\n")
        for table in tables:
            name = f"{table}.csv"
            (Path(stage) / name).replace(output / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="JSON configuration file (defaults to the built-in settings)")
    parser.add_argument("--output", type=Path, default=Path("data/raw"), help="output directory (default: data/raw)")
    args = parser.parse_args()
    try:
        config = GenerationConfig.from_json(args.config) if args.config else GenerationConfig()
        tables = generate(config)
        write_csvs(tables, args.output)
    except (OSError, TypeError, ValueError) as error:
        parser.exit(1, f"Generation failed: {error}\n")
    print(f"Synthetic hospital data written to {args.output} (seed {config.seed}).")
    for table, frame in tables.items():
        print(f"  {table}: {len(frame):,} rows")


if __name__ == "__main__":
    main()
