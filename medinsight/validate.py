"""Validate MedInsight CSVs and report coverage of the readmission window."""

import argparse
from pathlib import Path

import pandas as pd

from .config import CITIES, DEPARTMENTS, FEEDBACK_CHANNELS, PAYER_TYPES, READMISSION_DAYS, GenerationConfig
from .model_inputs import read_model_inputs
from .schema import APPOINTMENT_ATTENDANCE, CHARGES, COLUMNS, FOREIGN_KEYS, INTEGERS, MISSING_FIELDS, MONEY, TIMESTAMPS


class ValidationError(ValueError):
    """A raw dataset violates its expected contract."""


def require(condition, message):
    if isinstance(condition, pd.Series):
        condition = condition.fillna(False).all()
    if not condition:
        raise ValidationError(message)


def expected_counts(config):
    return {
        "patients": config.patients,
        "departments": len(DEPARTMENTS),
        "doctors": config.doctors,
        "beds": config.beds,
        "admissions": config.admissions,
        "appointments": config.appointments,
        "bed_allocations": config.admissions,
        "billing": config.admissions,
        "feedback": config.feedback,
    }


def validate_shape(table, frame, expected_count, config):
    fields = COLUMNS[table]
    require(tuple(frame.columns) == fields, f"{table}: unexpected CSV columns")
    require(len(frame) == expected_count, f"{table}: found {len(frame):,} rows, expected {expected_count:,}")
    primary_key = fields[0]
    require(frame[primary_key].is_unique, f"{table}.{primary_key}: duplicate primary key")
    for field in fields:
        if table == "appointments" and field in APPOINTMENT_ATTENDANCE:
            attended = frame["status"].eq("Completed")
            require(frame[field].notna().eq(attended), f"appointments.{field}: attendance fields must match status")
        elif field in MISSING_FIELDS.get(table, ()):
            expected = round(len(frame) * config.missing_rate)
            require(frame[field].isna().sum() == expected, f"{table}.{field}: expected {expected:,} intentional blanks")
        else:
            require(frame[field].notna(), f"{table}.{field}: unexpected blank")


def check_formatting(frame, field, canonical_values, config):
    canonical = frame[field].isin(canonical_values)
    padded = frame[field].isin([f"  {value} " for value in canonical_values])
    lowercase = frame[field].isin([value.lower() for value in canonical_values])
    require(canonical | padded | lowercase, f"{field}: unexpected category or formatting")
    expected = round(len(frame) * config.formatting_rate)
    require(padded.sum() == (expected + 1) // 2, f"{field}: unexpected number of padded values")
    require(lowercase.sum() == expected // 2, f"{field}: unexpected number of lowercase values")


def read_tables(directory, config):
    tables = {}
    for table, count in expected_counts(config).items():
        frame = pd.read_csv(directory / f"{table}.csv", dtype="string", keep_default_na=False, na_values=[""])
        validate_shape(table, frame, count, config)
        for field in TIMESTAMPS.get(table, ()):
            require(frame[field].dropna().str.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}"), f"{table}.{field}: expected an ISO timestamp")
            frame[field] = pd.to_datetime(frame[field], format="%Y-%m-%d %H:%M:%S")
        for field in INTEGERS.get(table, ()):
            require(frame[field].dropna().str.fullmatch(r"[0-9]+"), f"{table}.{field}: expected a nonnegative integer")
            frame[field] = frame[field].astype("Int64")
        tables[table] = frame

    patients = tables["patients"]
    require(patients["date_of_birth"].str.fullmatch(r"\d{4}-\d{2}-\d{2}"), "patients.date_of_birth: expected an ISO date")
    patients["date_of_birth"] = pd.to_datetime(patients["date_of_birth"], format="%Y-%m-%d")
    check_formatting(patients, "city", CITIES, config)
    check_formatting(tables["feedback"], "submission_channel", FEEDBACK_CHANNELS, config)
    for field in MONEY:
        billing = tables["billing"]
        require(billing[field].str.fullmatch(r"[0-9]+\.[0-9]{2}"), f"billing.{field}: expected nonnegative USD with two decimal places")
        billing[field] = billing[field].str.replace(".", "", regex=False).astype("int64")
    return tables


def validate_relationships(tables):
    for table, references in FOREIGN_KEYS.items():
        for field, parent in references.items():
            require(tables[table][field].isin(tables[parent][COLUMNS[parent][0]]), f"{table}.{field}: orphan foreign key")

    doctors = tables["doctors"].set_index("doctor_id")["department_id"]
    for table in ("admissions", "appointments"):
        frame = tables[table]
        require(frame["doctor_id"].map(doctors).eq(frame["department_id"]), f"{table}: doctor department mismatch")

    admissions = tables["admissions"].set_index("admission_id")
    for table in ("bed_allocations", "billing", "feedback"):
        child = tables[table]
        require(child["admission_id"].is_unique, f"{table}: multiple records for one admission")
    allocations = tables["bed_allocations"]
    beds = tables["beds"].set_index("bed_id")["department_id"]
    require(allocations["bed_id"].map(beds).eq(allocations["admission_id"].map(admissions["department_id"])), "bed_allocations: bed department mismatch")
    require(allocations["allocated_at"].eq(allocations["admission_id"].map(admissions["admitted_at"])), "bed_allocations: allocation start must match admission")
    require(allocations["released_at"].eq(allocations["admission_id"].map(admissions["discharged_at"])), "bed_allocations: allocation end must match discharge")
    for table, timestamp in (("billing", "billed_at"), ("feedback", "submitted_at")):
        child = tables[table]
        require(child[timestamp].gt(child["admission_id"].map(admissions["discharged_at"])), f"{table}: record must follow discharge")


def check_nonoverlap(frame, group, start, end, label, buffer_minutes=0):
    ordered = frame.sort_values([group, start])
    max_end = ordered.groupby(group, sort=False)[end].cummax()
    previous_end = max_end.groupby(ordered[group], sort=False).shift()
    gap_seconds = (ordered[start] - previous_end).dt.total_seconds()
    require(previous_end.isna() | gap_seconds.ge(buffer_minutes * 60), f"{label}: overlapping intervals or insufficient turnover")


def validate_encounters(tables, config):
    admissions = tables["admissions"]
    appointments = tables["appointments"]
    start, cutoff = pd.Timestamp(config.start_date), pd.Timestamp(config.observation_end)
    require(admissions["admitted_at"].ge(start) & admissions["admitted_at"].lt(cutoff), "admissions: admission start outside the reporting period")
    require(appointments["scheduled_at"].ge(start) & appointments["scheduled_at"].lt(cutoff), "appointments: scheduled visit outside the reporting period")
    require(admissions["admission_type"].isin(("Emergency", "Urgent", "Elective")), "admissions: unexpected admission type")
    require(admissions["acuity"].isin(("Low", "Moderate", "High")), "admissions: unexpected acuity")
    require(admissions["discharge_disposition"].isin(("Home", "Home with support", "Rehabilitation")), "admissions: unexpected discharge disposition")
    require(admissions["arrival_at"].le(admissions["admitted_at"]) & admissions["admitted_at"].lt(admissions["discharged_at"]), "admissions: invalid arrival, admission, or discharge order")
    admission_wait = (admissions["admitted_at"] - admissions["arrival_at"]).dt.total_seconds() / 60
    require(admission_wait.eq(admissions["admission_wait_minutes"]), "admissions: wait does not match timestamps")

    require(appointments["status"].isin(("Completed", "Cancelled", "No-show")), "appointments: unexpected appointment status")
    require(appointments["appointment_type"].isin(("New visit", "Follow-up", "Procedure")), "appointments: unexpected appointment type")
    require(appointments["booking_channel"].isin(("Online", "Phone", "Referral")), "appointments: unexpected booking channel")
    require(appointments["booked_at"].lt(appointments["scheduled_at"]), "appointments: booking must precede schedule")
    business_fields = list(COLUMNS["appointments"][1:])
    repeat_rows = appointments.duplicated(business_fields)
    require(repeat_rows.sum() == config.appointment_duplicates, "appointments: unexpected business duplicate count")
    require(appointments.duplicated(business_fields, keep=False).sum() == 2 * config.appointment_duplicates, "appointments: expected at most one copy of any appointment")
    distinct_visits = appointments.loc[~repeat_rows]
    require(~distinct_visits.duplicated(["doctor_id", "scheduled_at"]), "appointments: doctor has multiple scheduled bookings in a slot")
    attended = distinct_visits.loc[distinct_visits["status"].eq("Completed")]
    require(attended["booked_at"].lt(attended["check_in_at"]) & attended["check_in_at"].le(attended["consultation_start_at"]) & attended["scheduled_at"].le(attended["consultation_start_at"]) & attended["consultation_start_at"].lt(attended["consultation_end_at"]), "appointments: invalid attendance chronology")
    outpatient_wait = (attended["consultation_start_at"] - attended["check_in_at"]).dt.total_seconds() / 60
    require(outpatient_wait.eq(attended["wait_minutes"]), "appointments: wait does not match timestamps")

    inpatient_calendar = admissions[["patient_id", "arrival_at", "discharged_at"]].set_axis(["patient_id", "start", "end"], axis=1)
    outpatient_calendar = attended[["patient_id", "check_in_at", "consultation_end_at"]].set_axis(["patient_id", "start", "end"], axis=1)
    calendar = pd.concat([inpatient_calendar, outpatient_calendar], ignore_index=True)
    births = tables["patients"].set_index("patient_id")["date_of_birth"]
    require(calendar["start"].ge(calendar["patient_id"].map(births)), "encounters: patient date of birth follows encounter")
    check_nonoverlap(calendar, "patient_id", "start", "end", "patient encounters")
    check_nonoverlap(attended, "doctor_id", "consultation_start_at", "consultation_end_at", "doctor consultations")
    check_nonoverlap(tables["bed_allocations"], "bed_id", "allocated_at", "released_at", "bed allocations", config.bed_turnover_minutes)
    return attended


def validate_billing(tables):
    billing = tables["billing"]
    require(billing["currency"].eq("USD"), "billing: unexpected currency")
    require(billing["total_charge"].eq(billing[list(CHARGES)].sum(axis=1)), "billing: charge components do not reconcile")
    require(billing["total_charge"].eq(billing["insurance_covered"] + billing["patient_responsibility"]), "billing: coverage and patient responsibility do not reconcile")
    require(billing["patient_paid"].le(billing["patient_responsibility"]), "billing: patient payments exceed responsibility")
    status = billing["payment_status"]
    paid = billing["patient_paid"]
    responsibility = billing["patient_responsibility"]
    require((status.eq("Paid") & paid.eq(responsibility)) | (status.eq("Partial") & paid.gt(0) & paid.lt(responsibility)) | (status.eq("Outstanding") & paid.eq(0) & responsibility.gt(0)), "billing: payment status does not match amounts")
    payers = tables["patients"].set_index("patient_id")["payer_type"]
    admissions = tables["admissions"].set_index("admission_id")["patient_id"]
    self_pay = billing["admission_id"].map(admissions).map(payers).eq("Self-pay")
    require(self_pay.eq(billing["insurance_covered"].eq(0)), "billing: insurance coverage does not match payer type")


def summarize(tables, attended, config):
    start, cutoff = pd.Timestamp(config.start_date), pd.Timestamp(config.observation_end)
    admissions = tables["admissions"].sort_values(["patient_id", "admitted_at"])
    by_patient = admissions.groupby("patient_id", sort=False)
    next_start = by_patient["admitted_at"].shift(-1)
    next_type = by_patient["admission_type"].shift(-1)
    followup = pd.Timedelta(days=READMISSION_DAYS)
    complete = admissions["discharged_at"].add(followup).lt(cutoff)
    gap = next_start - admissions["discharged_at"]
    readmitted = complete & gap.gt(pd.Timedelta(0)) & gap.le(followup)
    allocations = tables["bed_allocations"]
    used = allocations["released_at"].clip(upper=cutoff) - allocations["allocated_at"].clip(lower=start)
    available_seconds = (cutoff - start).total_seconds() * config.beds
    return {
        "counts": {table: len(frame) for table, frame in tables.items()},
        "complete_followup": int(complete.sum()),
        "censored_discharges": int((~complete).sum()),
        "readmissions": int(readmitted.sum()),
        "unplanned_readmissions": int((readmitted & next_type.isin(("Emergency", "Urgent"))).sum()),
        "bed_utilization": used.dt.total_seconds().sum() / available_seconds,
        "median_admission_wait": admissions["admission_wait_minutes"].median(),
        "median_appointment_wait": attended["wait_minutes"].median(),
    }


def validate_csvs(directory, config):
    tables = read_tables(directory, config)
    patients = tables["patients"]
    require(patients["sex"].isin(("F", "M", "X")), "patients: unexpected sex category")
    require(patients["payer_type"].isin(PAYER_TYPES), "patients: unexpected payer type")
    require(tables["departments"]["department_name"].is_unique, "departments: duplicate department name")
    require(tables["departments"]["department_name"].isin([department.name for department in DEPARTMENTS]), "departments: unexpected department name")
    require(tables["feedback"]["rating"].between(1, 5), "feedback: rating outside the valid range of 1–5")
    validate_relationships(tables)
    attended = validate_encounters(tables, config)
    validate_billing(tables)
    summary = summarize(tables, attended, config)
    summary["model_inputs"] = {name: len(frame) for name, frame in read_model_inputs(directory, tables).items()}
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="JSON configuration used for generation")
    parser.add_argument("--input", type=Path, default=Path("data/raw"), help="CSV directory (default: data/raw)")
    args = parser.parse_args()
    try:
        config = GenerationConfig.from_json(args.config) if args.config else GenerationConfig()
        summary = validate_csvs(args.input, config)
    except (OSError, TypeError, ValueError) as error:
        parser.exit(1, f"Validation failed: {error}\n")

    total_tables = len(summary["counts"]) + len(summary["model_inputs"])
    print(f"Validated {total_tables} synthetic datasets in {args.input}.")
    for table, count in summary["counts"].items():
        print(f"  {table}: {count:,} rows")
    for table, count in summary["model_inputs"].items():
        print(f"  {table}: {count:,} modeled rows")
    eligible = summary["complete_followup"]
    print(f"  Full {READMISSION_DAYS}-day follow-up: {eligible:,} discharges; right-censored: {summary['censored_discharges']:,}")
    print(f"  Readmissions among eligible discharges: {summary['readmissions']:,} ({summary['unplanned_readmissions']:,} unplanned next stays)")
    print(f"  Bed-minute utilization within the reporting window: {summary['bed_utilization']:.1%}")
    for label in ("admission", "appointment"):
        value = summary[f"median_{label}_wait"]
        display = "unavailable" if pd.isna(value) else f"{value:g} min"
        print(f"  Median {label} wait: {display}")


if __name__ == "__main__":
    main()
