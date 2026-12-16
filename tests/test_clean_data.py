import json
from hashlib import sha256
from shutil import copytree

import pandas as pd
import pytest

from medinsight.config import GenerationConfig
from medinsight.generate import generate, write_csvs
from medinsight.processed import APPOINTMENT_KEY, DERIVED_COLUMNS
from medinsight.schema import COLUMNS
from scripts.clean_data import FAILED_REPORT, REPORT, clean_datasets


@pytest.fixture(scope="module")
def config():
    return GenerationConfig(patients=150, doctors=24, admissions=240, appointments=480, beds=32, feedback=120)


@pytest.fixture(scope="module")
def raw(tmp_path_factory, config):
    path = tmp_path_factory.mktemp("phase2") / "raw"
    write_csvs(generate(config), path)
    return path


def read(path, table):
    return pd.read_csv(path / f"{table}.csv", dtype="string", keep_default_na=False)


def save(path, table, frame):
    frame.to_csv(path / f"{table}.csv", index=False)


def hashes(path):
    return {file.name: sha256(file.read_bytes()).hexdigest() for file in path.glob("*.csv")}


def test_cleaning_round_trip_preserves_source_and_readmissions(raw, config, tmp_path, caplog):
    before = hashes(raw)
    output = tmp_path / "processed"
    with caplog.at_level("INFO"):
        report = clean_datasets(raw, output, config)
    assert hashes(raw) == before
    assert report == json.loads((output / REPORT).read_text(encoding="utf-8"))
    assert report["status"] == "passed"
    assert report["totals"]["appointment_duplicates_removed"] == config.appointment_duplicates
    assert report["totals"]["invalid_records"] == 0
    assert len(caplog.records) == len(COLUMNS)
    for table, columns in COLUMNS.items():
        frame = read(output, table)
        assert tuple(frame.columns) == (*columns, *DERIVED_COLUMNS.get(table, ()))
        assert frame[columns[0]].is_unique
    pd.testing.assert_frame_equal(read(raw, "admissions"), read(output, "admissions").loc[:, list(COLUMNS["admissions"])])
    assert read(raw, "patients")["patient_id"].equals(read(output, "patients")["patient_id"])
    assert read(raw, "beds").equals(read(output, "beds"))

    visits = read(output, "appointments")
    assert len(visits) == config.appointments - config.appointment_duplicates
    assert not visits.duplicated(list(APPOINTMENT_KEY)).any()
    assert visits.loc[visits["status"].ne("Completed"), "consultation_duration_minutes"].eq("").all()
    patients = read(output, "patients")
    assert patients["email"].eq("").sum() == round(config.patients * config.missing_rate)
    expected = read(raw, "patients")["city"].str.strip().str.title()
    assert patients["city"].equals(expected)


def test_normalizes_headers_values_and_wait_times(raw, config, tmp_path):
    source = tmp_path / "raw"
    copytree(raw, source)
    admissions = read(source, "admissions")
    first = admissions.iloc[0]
    admissions.loc[0, "discharged_at"] = first["discharged_at"].replace("-", "/").replace(" ", "T")
    admissions.loc[0, "admission_wait_minutes"] = "N/A"
    admissions = admissions.rename(columns={"admission_wait_minutes": " Admission Wait Minutes "})
    save(source, "admissions", pd.concat([admissions, admissions.iloc[[0]]], ignore_index=True))
    feedback = read(source, "feedback")
    feedback.loc[0, "submission_channel"] = "  patient_PORTAL  "
    save(source, "feedback", feedback)

    output = tmp_path / "out"
    report = clean_datasets(source, output, config)
    assert report["status"] == "passed"
    changes = report["tables"]["admissions"]["decisions"]
    assert changes["columns_renamed"] == {" Admission Wait Minutes ": "admission_wait_minutes"}
    assert changes["typed_values_standardized"]["discharged_at"] == 2
    assert changes["waiting_times_recalculated"]["changed_values"] == 1
    assert changes["exact_duplicates_removed"] == 1
    cleaned = read(output, "admissions").iloc[0]
    assert cleaned["admission_wait_minutes"] == first["admission_wait_minutes"]
    assert cleaned["discharged_at"] == first["discharged_at"]
    stay = pd.Timestamp(cleaned["discharged_at"]) - pd.Timestamp(cleaned["admitted_at"])
    assert float(cleaned["length_of_stay_days"]) == pytest.approx(stay.total_seconds() / 86400, abs=0.000001)
    assert read(output, "feedback").loc[0, "submission_channel"] == "Patient portal"


@pytest.mark.parametrize(("table", "column", "value", "rule"), [
    ("patients", "date_of_birth", "1880-01-01", "invalid_date_of_birth_or_age"),
    ("patients", "full_name", "N/A", "missing_required_full_name"),
    ("billing", "treatment_charge", "-123.45", "negative_treatment_charge"),
    ("billing", "treatment_charge", "12.345", "unparseable_treatment_charge"),
    ("admissions", "discharged_at", "2023-01-01 00:00:00", "inconsistent_admission_discharge_timeline"),
    ("admissions", "discharged_at", "1700-01-01 00:00:00", "inconsistent_admission_discharge_timeline"),
    ("admissions", "admitted_at", "2024-02-30T09:00:00", "unparseable_admitted_at"),
    ("admissions", "patient_id", "P999999", "orphan_patient_id"),
    ("admissions", "admission_id", "A000002", "conflicting_primary_key"),
    ("feedback", "submission_channel", "Unknown survey channel", "unknown_submission_channel"),
])
def test_invalid_rows_block_publication(raw, config, tmp_path, table, column, value, rule):
    source, output = tmp_path / "raw", tmp_path / "processed"
    copytree(raw, source)
    frame = read(source, table)
    frame.loc[0, column] = value
    save(source, table, frame)

    report = clean_datasets(source, output, config)
    assert report["status"] == "blocked"
    affected = report["tables"][table]["invalid_rules"][rule]
    assert affected["affected_records"] >= 1
    assert 1 in affected["sample_source_rows"]
    assert (output / FAILED_REPORT).is_file()
    assert not list(output.glob("*.csv"))


def test_bed_overlap_blocks_replacement_of_previous_exports(raw, config, tmp_path):
    source, output = tmp_path / "raw", tmp_path / "processed"
    copytree(raw, source)
    clean_datasets(source, output, config)
    previous = hashes(output)
    allocations = read(source, "bed_allocations")
    bed = allocations["bed_id"].value_counts().index[0]
    first, second = allocations.index[allocations["bed_id"].eq(bed)][:2]
    for field in ("allocated_at", "released_at"):
        allocations.loc[second, field] = allocations.loc[first, field]
    save(source, "bed_allocations", allocations)

    report = clean_datasets(source, output, config)
    rules = report["tables"]["bed_allocations"]["invalid_rules"]
    assert report["status"] == "blocked"
    assert rules["overlapping_bed_allocations"]["affected_records"] >= 2
    assert rules["interval_does_not_match_admission"]["affected_records"] == 1
    assert hashes(output) == previous
    assert json.loads((output / REPORT).read_text(encoding="utf-8"))["status"] == "passed"


def test_valid_extreme_charge_is_flagged_and_retained(raw, config, tmp_path):
    source, output = tmp_path / "raw", tmp_path / "processed"
    copytree(raw, source)
    billing = read(source, "billing")
    row = billing.index[billing["payment_status"].eq("Paid")][0]
    for field in ("treatment_charge", "total_charge", "patient_responsibility", "patient_paid"):
        billing.loc[row, field] = f"{float(billing.loc[row, field]) + 1_000_000:.2f}"
    save(source, "billing", billing)
    revenue = read(source, "revenue_recognition")
    modeled = revenue["bill_id"].eq(billing.loc[row, "bill_id"])
    revenue.loc[modeled, "recognized_revenue"] = revenue.loc[modeled, "recognized_revenue"].map(
        lambda value: f"{float(value) + 1_000_000:.2f}"
    )
    save(source, "revenue_recognition", revenue)

    report = clean_datasets(source, output, config)
    assert report["status"] == "passed"
    assert read(output, "billing").loc[row, "treatment_charge"] == billing.loc[row, "treatment_charge"]
    assert report["tables"]["billing"]["outliers"]["treatment_charge"]["flagged_values_retained"] >= 1


def test_cannot_publish_inside_raw_directory(raw, config):
    with pytest.raises(ValueError, match="Input and output must be separate"):
        clean_datasets(raw, raw / "processed", config)
