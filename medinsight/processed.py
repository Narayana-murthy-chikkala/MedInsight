"""Field definitions and integrity checks for processed MedInsight tables."""

from collections import defaultdict

import pandas as pd

from .config import CITIES, DEPARTMENTS, FEEDBACK_CHANNELS, PAYER_TYPES
from .schema import APPOINTMENT_ATTENDANCE, CHARGES, COLUMNS, FOREIGN_KEYS, MISSING_FIELDS, MONEY

DERIVED_COLUMNS = {
    "admissions": ("length_of_stay_days", "age_at_admission_years"),
    "appointments": ("consultation_duration_minutes",),
    "bed_allocations": ("allocation_duration_hours",),
}
RECALCULATED = {"admissions": "admission_wait_minutes", "appointments": "wait_minutes"}
APPOINTMENT_KEY = COLUMNS["appointments"][1:]
CATEGORIES = {
    "patients": {"sex": ("F", "M", "X"), "city": CITIES, "payer_type": PAYER_TYPES},
    "departments": {"department_name": tuple(department.name for department in DEPARTMENTS)},
    "beds": {"bed_type": tuple(sorted({department.bed_type for department in DEPARTMENTS}))},
    "admissions": {
        "admission_type": ("Emergency", "Urgent", "Elective"),
        "acuity": ("Low", "Moderate", "High"),
        "discharge_disposition": ("Home", "Home with support", "Rehabilitation"),
    },
    "appointments": {
        "appointment_type": ("New visit", "Follow-up", "Procedure"),
        "booking_channel": ("Online", "Phone", "Referral"),
        "status": ("Completed", "Cancelled", "No-show"),
    },
    "billing": {"currency": ("USD",), "payment_status": ("Paid", "Partial", "Outstanding")},
    "feedback": {"submission_channel": FEEDBACK_CHANNELS},
}
MAX_AGE_YEARS = 125


def elapsed(start, end, seconds_per_unit):
    duration = end.astype("datetime64[s]") - start.astype("datetime64[s]")
    return duration.dt.total_seconds() / seconds_per_unit


def age_years(birth, at):
    before_birthday = at.dt.month.mul(100).add(at.dt.day).lt(birth.dt.month.mul(100).add(birth.dt.day))
    return (at.dt.year - birth.dt.year - before_birthday).astype("Int64")


def derive_fields(tables):
    admissions, appointments, allocations = (tables[name] for name in ("admissions", "appointments", "bed_allocations"))
    births = unique_lookup(tables["patients"], "patient_id", "date_of_birth")
    admissions["admission_wait_minutes"] = elapsed(admissions["arrival_at"], admissions["admitted_at"], 60).round().astype("Int64")
    admissions["length_of_stay_days"] = elapsed(admissions["admitted_at"], admissions["discharged_at"], 86400).round(6)
    admissions["age_at_admission_years"] = age_years(admissions["patient_id"].map(births), admissions["admitted_at"])

    completed = appointments["status"].eq("Completed")
    wait = elapsed(appointments["check_in_at"], appointments["consultation_start_at"], 60)
    duration = elapsed(appointments["consultation_start_at"], appointments["consultation_end_at"], 60)
    appointments["wait_minutes"] = wait.where(completed).round().astype("Int64")
    appointments["consultation_duration_minutes"] = duration.where(completed).round(6)
    allocations["allocation_duration_hours"] = elapsed(allocations["allocated_at"], allocations["released_at"], 3600).round(6)


def unique_lookup(frame, key, field):
    unique = frame[key].notna() & ~frame[key].duplicated(keep=False)
    return frame.loc[unique].set_index(key)[field]


class Issues:
    """Collect all affected source indices for each table and validation rule."""

    def __init__(self):
        self.tables = defaultdict(dict)

    def add(self, table, rule, mask):
        self.add_rows(table, rule, mask.loc[mask.fillna(False)].index)

    def add_rows(self, table, rule, rows):
        if len(rows):
            self.tables[table].setdefault(rule, set()).update(rows)

    def rows(self, table):
        return set().union(*self.tables.get(table, {}).values())


def validate_fields(tables, config, issues):
    for table, columns in COLUMNS.items():
        frame = tables[table]
        key = columns[0]
        issues.add(table, "conflicting_primary_key", frame[key].notna() & frame[key].duplicated(keep=False))
        nullable = set(MISSING_FIELDS.get(table, ()))
        if table == "appointments":
            nullable.update(APPOINTMENT_ATTENDANCE)
        for field in (*columns, *DERIVED_COLUMNS.get(table, ())):
            if field not in nullable and field != "consultation_duration_minutes":
                issues.add(table, f"missing_required_{field}", frame[field].isna())
        for field, categories in CATEGORIES.get(table, {}).items():
            issues.add(table, f"unknown_{field}", frame[field].notna() & ~frame[field].isin(categories))

    patients = tables["patients"]
    birth = patients["date_of_birth"]
    age_at_start = age_years(birth, pd.Series(pd.Timestamp(config.start_date), index=patients.index))
    outside_lifespan = age_at_start.gt(MAX_AGE_YEARS) | birth.gt(pd.Timestamp(config.end_date))
    issues.add("patients", "invalid_date_of_birth_or_age", outside_lifespan)
    issues.add("departments", "duplicate_department_name", tables["departments"]["department_name"].duplicated(keep=False))
    issues.add("doctors", "invalid_years_experience", ~tables["doctors"]["years_experience"].between(0, MAX_AGE_YEARS))
    issues.add("feedback", "rating_out_of_range", ~tables["feedback"]["rating"].between(1, 5))


def validate_relationships(tables, issues):
    for table, parents in FOREIGN_KEYS.items():
        for field, parent in parents.items():
            foreign_keys = tables[table][field]
            parent_keys = tables[parent][COLUMNS[parent][0]].dropna()
            issues.add(table, f"orphan_{field}", foreign_keys.notna() & ~foreign_keys.isin(parent_keys))

    doctor_departments = unique_lookup(tables["doctors"], "doctor_id", "department_id")
    for table in ("admissions", "appointments"):
        frame = tables[table]
        issues.add(table, "doctor_department_mismatch", frame["doctor_id"].map(doctor_departments).ne(frame["department_id"]))

    admissions = tables["admissions"]
    for table in ("bed_allocations", "billing", "feedback"):
        ids = tables[table]["admission_id"]
        issues.add(table, "multiple_records_per_admission", ids.notna() & ids.duplicated(keep=False))
        if table != "feedback":
            issues.add("admissions", f"missing_{table}", admissions["admission_id"].notna() & ~admissions["admission_id"].isin(ids))

    allocations = tables["bed_allocations"]
    bed_departments = unique_lookup(tables["beds"], "bed_id", "department_id")
    admission_departments = unique_lookup(admissions, "admission_id", "department_id")
    issues.add("bed_allocations", "bed_department_mismatch", allocations["bed_id"].map(bed_departments).ne(allocations["admission_id"].map(admission_departments)))

    starts = unique_lookup(admissions, "admission_id", "admitted_at")
    ends = unique_lookup(admissions, "admission_id", "discharged_at")
    expected_start = allocations["admission_id"].map(starts)
    expected_end = allocations["admission_id"].map(ends)
    start_mismatch = expected_start.notna() & allocations["allocated_at"].ne(expected_start)
    end_mismatch = expected_end.notna() & allocations["released_at"].ne(expected_end)
    issues.add("bed_allocations", "interval_does_not_match_admission", start_mismatch | end_mismatch)
    for table, field in (("billing", "billed_at"), ("feedback", "submitted_at")):
        child = tables[table]
        issues.add(table, "event_at_or_before_discharge", child[field].le(child["admission_id"].map(ends)))


def overlapping_rows(frame, group, start, end, buffer_minutes=0):
    ordered = frame.loc[frame[end].gt(frame[start]), [group, start, end]].dropna().sort_values([group, start])
    grouped = ordered.groupby(group, sort=False)
    prior_end = grouped[end].cummax().groupby(ordered[group], sort=False).shift()
    next_start = grouped[start].shift(-1)
    before = elapsed(prior_end, ordered[start], 60).lt(buffer_minutes)
    after = elapsed(ordered[end], next_start, 60).lt(buffer_minutes)
    return ordered.index[before | after]


def validate_timeline(tables, config, issues):
    admissions = tables["admissions"]
    appointments = tables["appointments"]
    allocations = tables["bed_allocations"]
    start, cutoff = pd.Timestamp(config.start_date), pd.Timestamp(config.observation_end)
    for table, field in (("admissions", "admitted_at"), ("appointments", "scheduled_at")):
        when = tables[table][field]
        issues.add(table, "outside_reporting_window", when.lt(start) | when.ge(cutoff))

    bad_stay = admissions["arrival_at"].gt(admissions["admitted_at"]) | admissions["discharged_at"].le(admissions["admitted_at"])
    issues.add("admissions", "inconsistent_admission_discharge_timeline", bad_stay)
    issues.add("appointments", "booking_at_or_after_scheduled_visit", appointments["booked_at"].ge(appointments["scheduled_at"]))
    issues.add("appointments", "repeated_appointment_payload", appointments.duplicated(list(APPOINTMENT_KEY), keep=False))
    issues.add("appointments", "doctor_double_booked", appointments.duplicated(["doctor_id", "scheduled_at"], keep=False))

    completed = appointments["status"].eq("Completed")
    attendance = [*APPOINTMENT_ATTENDANCE, "consultation_duration_minutes"]
    missing_attendance = completed & appointments[attendance].isna().any(axis=1)
    unexpected_attendance = ~completed & appointments[attendance].notna().any(axis=1)
    issues.add("appointments", "attendance_fields_inconsistent_with_status", missing_attendance | unexpected_attendance)
    visits = appointments.loc[completed]
    bad_visit = (
        visits["booked_at"].ge(visits["check_in_at"])
        | visits["check_in_at"].gt(visits["consultation_start_at"])
        | visits["scheduled_at"].gt(visits["consultation_start_at"])
        | visits["consultation_end_at"].le(visits["consultation_start_at"])
    )
    issues.add("appointments", "inconsistent_consultation_timeline", bad_visit)

    births = unique_lookup(tables["patients"], "patient_id", "date_of_birth")
    for table, when in (
        ("admissions", admissions["arrival_at"]),
        ("appointments", appointments["check_in_at"].fillna(appointments["scheduled_at"])),
    ):
        age = age_years(tables[table]["patient_id"].map(births), when)
        issues.add(table, "invalid_patient_age_at_encounter", ~age.between(0, MAX_AGE_YEARS))
    issues.add("admissions", "invalid_patient_age_at_encounter", ~admissions["age_at_admission_years"].between(0, MAX_AGE_YEARS))

    issues.add_rows("appointments", "overlapping_doctor_consultations", overlapping_rows(visits, "doctor_id", "consultation_start_at", "consultation_end_at"))
    issues.add("bed_allocations", "invalid_bed_interval", allocations["allocated_at"].ge(allocations["released_at"]))
    issues.add_rows("bed_allocations", "overlapping_bed_allocations", overlapping_rows(allocations, "bed_id", "allocated_at", "released_at"))
    issues.add_rows("bed_allocations", "bed_turnover_or_overlap", overlapping_rows(allocations, "bed_id", "allocated_at", "released_at", config.bed_turnover_minutes))

    stays = admissions[["patient_id", "arrival_at", "discharged_at"]].set_axis(["patient_id", "start", "end"], axis=1)
    visits = visits[["patient_id", "check_in_at", "consultation_end_at"]].set_axis(["patient_id", "start", "end"], axis=1)
    calendar = pd.concat([stays.assign(table="admissions", row=stays.index), visits.assign(table="appointments", row=visits.index)], ignore_index=True)
    overlaps = calendar.loc[overlapping_rows(calendar, "patient_id", "start", "end")]
    for table, rows in overlaps.groupby("table")["row"]:
        issues.add_rows(table, "overlapping_patient_encounters", rows)


def validate_billing(tables, issues):
    billing = tables["billing"]
    for field in MONEY:
        issues.add("billing", f"negative_{field}", billing[field].lt(0))
    issues.add("billing", "charge_components_do_not_reconcile", billing[list(CHARGES)].sum(axis=1, min_count=len(CHARGES)).ne(billing["total_charge"]))
    responsibility = billing["patient_responsibility"]
    coverage = billing["insurance_covered"]
    issues.add("billing", "coverage_does_not_reconcile", (coverage + responsibility).ne(billing["total_charge"]))
    paid, status = billing["patient_paid"], billing["payment_status"]
    expected_status = (
        (status.eq("Paid") & paid.eq(responsibility))
        | (status.eq("Partial") & paid.gt(0) & paid.lt(responsibility))
        | (status.eq("Outstanding") & paid.eq(0) & responsibility.gt(0))
    )
    issues.add("billing", "payment_status_amount_mismatch", ~expected_status)
    payers = unique_lookup(tables["patients"], "patient_id", "payer_type")
    admission_patients = unique_lookup(tables["admissions"], "admission_id", "patient_id")
    payer = billing["admission_id"].map(admission_patients).map(payers)
    issues.add("billing", "payer_coverage_mismatch", payer.eq("Self-pay").ne(coverage.eq(0)))


def validate_processed(tables, config, issues):
    validate_fields(tables, config, issues)
    validate_relationships(tables, issues)
    validate_timeline(tables, config, issues)
    validate_billing(tables, issues)
