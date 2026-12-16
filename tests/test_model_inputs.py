import pandas as pd

from medinsight.config import GenerationConfig
from medinsight.generate import generate, write_csvs
from medinsight.model_inputs import COLUMNS, read_model_inputs
from scripts.clean_data import clean_datasets
from scripts.load_data import new_report, read_snapshot


def test_modeled_supplement_is_validated_and_legacy_remains_available(tmp_path):
    config = GenerationConfig(patients=120, doctors=24, beds=80, admissions=200, appointments=350, feedback=80)
    tables = generate(config)
    raw, processed = tmp_path / "raw", tmp_path / "processed"
    write_csvs(tables, raw)
    inputs = read_model_inputs(raw, tables)
    assert tuple(inputs) == tuple(COLUMNS)
    assert inputs["bed_designations"]["service_level"].eq("ICU").any()
    assert len(inputs["admission_diagnoses"]) == config.admissions
    assert clean_datasets(raw, processed, config)["model_inputs"]["status"] == "passed"
    report = new_report()
    assert set(COLUMNS) <= read_snapshot(processed, config, report, include_model_inputs=True).keys()
    assert report["model_inputs"]["revenue_recognition"]["csv_rows"] == config.admissions

    # A valid legacy snapshot has the nine core files and no supplemental files.
    legacy, legacy_processed = tmp_path / "legacy", tmp_path / "legacy_processed"
    write_csvs({name: frame for name, frame in tables.items() if name not in COLUMNS}, legacy)
    assert clean_datasets(legacy, legacy_processed, config)["model_inputs"]["status"] == "unavailable"
    assert not set(COLUMNS) & read_snapshot(legacy_processed, config, new_report(), include_model_inputs=True).keys()

    # A corrupted modeled dollar amount is blocked, not silently discarded.
    revenue_path = raw / "revenue_recognition.csv"
    revenue = pd.read_csv(revenue_path, dtype="string")
    revenue.loc[0, "recognized_revenue"] = "0.00"
    revenue.to_csv(revenue_path, index=False)
    blocked = clean_datasets(raw, tmp_path / "blocked", config)
    assert blocked["status"] == "blocked"
    assert "does not reconcile" in blocked["model_inputs"]["error"]
