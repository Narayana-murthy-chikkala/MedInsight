from contextlib import contextmanager
from hashlib import sha256
import os
from shutil import copytree

import pandas as pd
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from medinsight.config import GenerationConfig
from medinsight.generate import generate, write_csvs
from medinsight.model_inputs import COLUMNS as MODEL_COLUMNS
from scripts.clean_data import clean_datasets
from scripts.load_data import LOAD_ORDER, ROOT, LoadError, load_snapshot, new_report, read_snapshot


@pytest.fixture(scope="module")
def input_snapshot(tmp_path_factory):
    workspace = tmp_path_factory.mktemp("etl")
    config = GenerationConfig(patients=120, doctors=24, beds=40, admissions=220, appointments=480, feedback=100)
    raw, processed = workspace / "raw", workspace / "processed"
    write_csvs(generate(config), raw)
    report = clean_datasets(raw, processed, config)
    assert report["status"] == "passed"
    return processed, config


def test_snapshot_validates_without_a_database(input_snapshot):
    processed, config = input_snapshot
    report = new_report()
    payloads = read_snapshot(processed, config, report)
    assert tuple(payloads) == LOAD_ORDER
    assert report["tables"]["appointments"]["csv_rows"] == config.appointments - config.appointment_duplicates
    for table in LOAD_ORDER:
        assert report["tables"][table]["invalid_source_rows"] == 0
        assert report["tables"][table]["csv_sha256"] == sha256((processed / f"{table}.csv").read_bytes()).hexdigest()


def test_snapshot_rejects_changed_derived_values(input_snapshot, tmp_path):
    original, config = input_snapshot
    processed = tmp_path / "processed"
    copytree(original, processed)
    path = processed / "admissions.csv"
    admissions = pd.read_csv(path, dtype="string")
    admissions.loc[0, "length_of_stay_days"] = "999.000000"
    admissions.to_csv(path, index=False)
    report = new_report()
    with pytest.raises(LoadError, match="1 invalid records"):
        read_snapshot(processed, config, report)
    assert report["tables"]["admissions"]["invalid_source_rules"]["incorrect_length_of_stay_days"]["affected_rows"] == 1


class RollbackTestEngine:
    def __init__(self, connection):
        self.connection = connection

    @contextmanager
    def begin(self):
        try:
            with self.connection.begin_nested():
                yield self.connection
        finally:
            # ON COMMIT DROP waits for the outer transaction, which this fixture rolls back.
            staging = ", ".join(f"pg_temp.stage_{table}" for table in (*LOAD_ORDER, *MODEL_COLUMNS))
            self.connection.exec_driver_sql(f"DROP TABLE IF EXISTS {staging}")

    @contextmanager
    def connect(self):
        yield self.connection


@pytest.fixture
def integration_postgres(local_postgres_engine):
    if local_postgres_engine is not None:
        with local_postgres_engine.connect() as connection:
            transaction = connection.begin()
            try:
                yield RollbackTestEngine(connection)
            finally:
                transaction.rollback()
        return

    dsn = os.environ.get("MEDINSIGHT_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("MEDINSIGHT_TEST_DATABASE_URL is required for the PostgreSQL integration test")
    pytest.importorskip("psycopg")
    url = make_url(dsn)
    if url.drivername != "postgresql+psycopg" or not (url.database or "").startswith("medinsight_test"):
        pytest.fail("Configure a separate medinsight_test* database with postgresql+psycopg")
    engine = create_engine(url, connect_args={"connect_timeout": 5}, hide_parameters=True)
    try:
        with engine.connect() as connection:
            empty = connection.execute(text("SELECT to_regnamespace('medinsight') IS NULL")).scalar_one()
            if not empty:
                pytest.fail("Integration test requires a fresh database without a medinsight schema")
        yield engine
    finally:
        engine.dispose()


def test_postgresql_copy_repeat_validation_and_rollback(input_snapshot, integration_postgres, tmp_path):
    engine = integration_postgres
    local_snapshot = isinstance(engine, RollbackTestEngine)
    if local_snapshot:
        original = ROOT / "data" / "processed"
        config = GenerationConfig.from_json(ROOT / "config" / "generation.json")
    else:
        original, config = input_snapshot
    first = load_snapshot(engine, original, config, new_report())
    repeat = load_snapshot(engine, original, config, new_report())
    assert first["status"] == repeat["status"] == "passed"
    assert first["committed_rows_written"] == (0 if local_snapshot else first["verified_database_rows"])
    assert repeat["committed_rows_written"] == 0
    assert len(repeat["tables"]) == len(LOAD_ORDER)
    assert not any(repeat["database_checks"].values())
    assert repeat["views"]["v_admission_details"] == config.admissions
    for table in LOAD_ORDER:
        assert repeat["tables"][table]["csv_rows"] == repeat["tables"][table]["after"]["database_rows"]
        assert repeat["tables"][table]["after"]["mismatched_rows"] == 0

    with pytest.raises(IntegrityError) as error, engine.begin() as connection:
        connection.exec_driver_sql("""
            UPDATE medinsight.bed_allocations AS t
            SET bed_id = other.bed_id, allocated_at = other.allocated_at, released_at = other.released_at
            FROM (SELECT * FROM medinsight.bed_allocations ORDER BY allocation_id LIMIT 1) AS other
            WHERE t.allocation_id = (SELECT min(allocation_id) FROM medinsight.bed_allocations
                                     WHERE allocation_id <> other.allocation_id)
        """)
        connection.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
    assert error.value.orig.sqlstate == "23P01"

    processed = tmp_path / "processed"
    copytree(original, processed)
    path = processed / "patients.csv"
    patients = pd.read_csv(path, dtype="string")
    patient_id, original_name = patients.loc[0, ["patient_id", "full_name"]]
    patients.loc[0, "full_name"] = "Updated Synthetic Name"
    patients.to_csv(path, index=False)

    with engine.begin() as connection:
        connection.exec_driver_sql("""
            INSERT INTO medinsight.feedback (feedback_id, admission_id, submitted_at, rating, submission_channel)
            SELECT 'test-extra', a.admission_id, a.discharged_at + interval '1 day', 4, 'Email'
            FROM medinsight.admissions a LEFT JOIN medinsight.feedback f USING (admission_id)
            WHERE f.admission_id IS NULL ORDER BY a.admission_id LIMIT 1
        """)
    failed = new_report()
    with pytest.raises(LoadError, match="feedback has 1 database keys absent"):
        load_snapshot(engine, processed, config, failed)
    assert failed["status"] == "failed"
    assert failed["tables"]["patients"]["rows_written_in_transaction"] == 1
    with engine.begin() as connection:
        name = connection.execute(text("SELECT full_name FROM medinsight.patients WHERE patient_id=:id"), {"id": patient_id}).scalar_one()
        assert name == original_name
        assert connection.exec_driver_sql("DELETE FROM medinsight.feedback WHERE feedback_id = 'test-extra'").rowcount == 1

    changed = load_snapshot(engine, processed, config, new_report())
    assert changed["committed_rows_written"] == 1
    with engine.connect() as connection:
        name = connection.execute(text("SELECT full_name FROM medinsight.patients WHERE patient_id=:id"), {"id": patient_id}).scalar_one()
        assert name == "Updated Synthetic Name"
