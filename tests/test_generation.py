from dataclasses import replace
from datetime import date
from pathlib import Path
from shutil import copytree

import pandas as pd
import pytest

from medinsight.config import GenerationConfig
from medinsight.generate import generate, write_csvs
from medinsight.schema import COLUMNS
from medinsight.validate import ValidationError, check_nonoverlap, summarize, validate_csvs


@pytest.fixture(scope="module")
def config():
    return GenerationConfig(patients=300, doctors=24, beds=48, admissions=650, appointments=1_600, feedback=300)


@pytest.fixture(scope="module")
def raw(tmp_path_factory, config):
    path = tmp_path_factory.mktemp("medinsight") / "raw"
    write_csvs(generate(config), path)
    return path


def test_shipped_config_matches_defaults():
    path = Path(__file__).resolve().parents[1] / "config" / "generation.json"
    assert GenerationConfig.from_json(path) == GenerationConfig()


def test_reproducible_and_valid_csvs(raw, config, tmp_path):
    regenerated = tmp_path / "same_seed"
    changed = tmp_path / "different_seed"
    write_csvs(generate(config), regenerated)
    write_csvs(generate(replace(config, seed=config.seed + 1)), changed)
    for table in COLUMNS:
        name = f"{table}.csv"
        assert (raw / name).read_bytes() == (regenerated / name).read_bytes(), table
    assert (raw / "admissions.csv").read_bytes() != (changed / "admissions.csv").read_bytes()

    summary = validate_csvs(raw, config)
    assert summary["counts"]["appointments"] == config.appointments
    assert summary["counts"]["bed_allocations"] == summary["counts"]["billing"] == config.admissions
    assert summary["complete_followup"] > 0.85 * config.admissions
    assert summary["censored_discharges"] > 0
    assert 0 < summary["unplanned_readmissions"] <= summary["readmissions"]
    assert 0 < summary["bed_utilization"] < 1


def test_noise_can_be_disabled_and_feedback_can_be_empty(config, tmp_path):
    clean = replace(config, missing_rate=0, duplicate_appointment_rate=0, formatting_rate=0, feedback=0)
    tables = generate(clean)
    assert tables["patients"][["email", "phone"]].notna().all().all()
    assert not tables["appointments"].duplicated(list(COLUMNS["appointments"][1:])).any()
    write_csvs(tables, tmp_path)
    assert validate_csvs(tmp_path, clean)["counts"]["feedback"] == 0


@pytest.mark.parametrize(("table", "column", "bad_value", "error"), [
    ("admissions", "patient_id", "P-unknown", "orphan foreign key"),
    ("patients", "patient_id", "P000002", "duplicate primary key"),
    ("admissions", "arrival_at", "2099-01-01 00:00:00", "invalid arrival"),
    ("admissions", "admission_wait_minutes", "0", "wait does not match"),
    ("appointments", "status", "Unknown status", "appointment status|attendance fields"),
    ("billing", "total_charge", "1.00", "components do not reconcile"),
    ("feedback", "rating", "6", "rating outside"),
])
def test_validator_detects_invalid_raw_csv(raw, config, tmp_path, table, column, bad_value, error):
    corrupted = tmp_path / "corrupted"
    copytree(raw, corrupted)
    path = corrupted / f"{table}.csv"
    frame = pd.read_csv(path, dtype="string", keep_default_na=False)
    frame.loc[0, column] = bad_value
    frame.to_csv(path, index=False)
    with pytest.raises(ValidationError, match=error):
        validate_csvs(corrupted, config)


def test_bed_overlap_and_turnover():
    intervals = pd.DataFrame({
        "bed_id": ["B1", "B1", "B2"],
        "allocated_at": pd.to_datetime(["2025-01-01 10:00", "2025-01-01 12:45", "2025-01-01 11:00"]),
        "released_at": pd.to_datetime(["2025-01-01 12:00", "2025-01-01 15:00", "2025-01-01 15:00"]),
    })
    check_nonoverlap(intervals, "bed_id", "allocated_at", "released_at", "bed allocations", 45)
    intervals.loc[1, "allocated_at"] -= pd.Timedelta(minutes=1)
    with pytest.raises(ValidationError, match="insufficient turnover"):
        check_nonoverlap(intervals, "bed_id", "allocated_at", "released_at", "bed allocations", 45)
    intervals.loc[1, "allocated_at"] -= pd.Timedelta(hours=1)
    with pytest.raises(ValidationError, match="overlapping intervals"):
        check_nonoverlap(intervals, "bed_id", "allocated_at", "released_at", "bed allocations")


def test_readmission_horizon_and_censoring():
    config = GenerationConfig(end_date=date(2025, 12, 31))
    admissions = pd.DataFrame({
        "patient_id": ["P1", "P1", "P2", "P2", "P3"],
        "admission_type": ["Elective", "Emergency", "Elective", "Urgent", "Urgent"],
        "admitted_at": pd.to_datetime(["2025-11-20", "2025-12-31", "2025-12-01", "2025-12-30", "2025-11-22"]),
        "discharged_at": pd.to_datetime(["2025-12-01", "2026-01-04", "2025-12-02", "2026-01-05", "2025-11-29"]),
        "admission_wait_minutes": [40, 30, 20, 10, 15],
    })
    allocations = admissions.rename(columns={"admitted_at": "allocated_at", "discharged_at": "released_at"})
    attended = pd.DataFrame({"wait_minutes": [10, 20]})
    summary = summarize({"admissions": admissions, "bed_allocations": allocations}, attended, config)
    assert summary["complete_followup"] == 2
    assert summary["censored_discharges"] == 3
    assert summary["readmissions"] == summary["unplanned_readmissions"] == 1


def test_infeasible_config_is_rejected():
    with pytest.raises(ValueError, match="beds must be an integer of at least 8"):
        GenerationConfig(beds=7)
    with pytest.raises(ValueError, match="feedback cannot exceed admissions"):
        GenerationConfig(admissions=2, feedback=3)
