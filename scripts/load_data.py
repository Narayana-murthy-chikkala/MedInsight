"""Load and verify the MedInsight processed snapshot in PostgreSQL."""

import argparse
import hashlib
import json
import logging
import os
import sys
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import URL, create_engine, text

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from medinsight.config import GenerationConfig
from medinsight.model_inputs import COLUMNS as MODEL_COLUMNS, read_model_inputs
from medinsight.processed import DERIVED_COLUMNS, RECALCULATED, Issues, derive_fields, validate_processed
from medinsight.schema import COLUMNS, INTEGERS, MONEY, TIMESTAMPS
from scripts.clean_data import normalize_types

LOGGER = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "medinsight"
SCHEMA_FILE = ROOT / "sql" / "schema.sql"
LOAD_ORDER = ("patients", "departments", "doctors", "beds", "admissions", "appointments", "bed_allocations", "billing", "feedback")
VIEW_TABLES = {
    "v_admission_details": "admissions",
    "v_appointment_details": "appointments",
    "v_bed_occupancy_intervals": "bed_allocations",
}
DATABASE_CHECKS = {
    "admissions_missing_allocation_or_bill": """
        SELECT count(*) FROM admissions a
        LEFT JOIN bed_allocations ba USING (admission_id)
        LEFT JOIN billing b USING (admission_id)
        WHERE ba.admission_id IS NULL OR b.admission_id IS NULL
    """,
    "allocation_department_or_timestamp_mismatch": """
        SELECT count(*) FROM bed_allocations ba
        JOIN admissions a USING (admission_id) JOIN beds b USING (bed_id)
        WHERE b.department_id <> a.department_id OR ba.allocated_at <> a.admitted_at
           OR ba.released_at <> a.discharged_at
    """,
    "overlap_or_insufficient_bed_turnover": """
        SELECT count(*) FROM (
            SELECT allocated_at, lag(released_at) OVER (PARTITION BY bed_id ORDER BY allocated_at) AS previous_release
            FROM bed_allocations
        ) intervals WHERE extract(epoch FROM (allocated_at - previous_release)) < :turnover_seconds
    """,
    "billing_or_feedback_at_or_before_discharge": """
        SELECT count(*) FROM admissions a LEFT JOIN billing b USING (admission_id)
        LEFT JOIN feedback f USING (admission_id)
        WHERE b.billed_at <= a.discharged_at OR f.submitted_at <= a.discharged_at
    """,
    "overlapping_inpatient_and_outpatient_encounters": """
        SELECT count(*) FROM appointments v JOIN admissions a USING (patient_id)
        WHERE v.status = 'Completed' AND v.check_in_at < a.discharged_at AND a.arrival_at < v.consultation_end_at
    """,
}


class LoadError(ValueError):
    """A source or database validation prevented a verified commit."""


def new_report():
    return {"status": "failed", "phase": "source_validation", "schema": SCHEMA, "tables": {}, "database_checks": {}, "views": {}}


def engine_from_env():
    url = URL.create(
        "postgresql+psycopg",
        username=os.environ.get("PGUSER") or None,
        password=os.environ.get("PGPASSWORD") or None,
        host=os.environ.get("PGHOST") or "localhost",
        port=int(os.environ.get("PGPORT") or "5432"),
        database=os.environ.get("PGDATABASE") or "medinsight",
    )
    return create_engine(url, connect_args={"connect_timeout": int(os.environ.get("PGCONNECT_TIMEOUT") or "5")}, hide_parameters=True)


def processed_columns(table):
    if table in MODEL_COLUMNS:
        return MODEL_COLUMNS[table]
    return (*COLUMNS[table], *DERIVED_COLUMNS.get(table, ()))


def validate_formats(table, original, issues):
    patterns = {name: r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}" for name in TIMESTAMPS.get(table, ())}
    patterns.update(dict.fromkeys(INTEGERS.get(table, ()), r"-?[0-9]{1,15}"))
    for name in DERIVED_COLUMNS.get(table, ()):
        patterns[name] = r"-?[0-9]{1,9}(?:\.[0-9]{1,6})?"
    if table == "patients":
        patterns["date_of_birth"] = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    if table == "billing":
        patterns.update(dict.fromkeys(MONEY, r"-?[0-9]{1,13}\.[0-9]{2}"))
    for name in original:
        column = original[name]
        invalid = ~column.str.fullmatch(patterns[name]) if name in patterns else column.str.strip().ne(column) | column.str.strip().eq("")
        issues.add(table, f"noncanonical_{name}", column.notna() & invalid)


def validate_derived(tables, issues):
    expected = {table: frame.copy() for table, frame in tables.items()}
    derive_fields(expected)
    for table, fields in DERIVED_COLUMNS.items():
        compare = (*fields, RECALCULATED[table]) if table in RECALCULATED else fields
        for field in compare:
            provided, computed = tables[table][field], expected[table][field]
            equal = provided.eq(computed).fillna(False) | (provided.isna() & computed.isna())
            issues.add(table, f"incorrect_{field}", ~equal)


def read_snapshot(source, config, report, *, include_model_inputs=False):
    tables, payloads = {}, {}
    issues = Issues()
    for table in LOAD_ORDER:
        path = source / f"{table}.csv"
        data = path.read_bytes()
        original = pd.read_csv(BytesIO(data), dtype="string", keep_default_na=False, na_values=[""], encoding="utf-8-sig")
        if tuple(original.columns) != processed_columns(table) or not isinstance(original.index, pd.RangeIndex):
            raise LoadError(f"{path.name} has an unexpected processed CSV structure")
        report["tables"][table] = {"csv_rows": len(original), "csv_sha256": hashlib.sha256(data).hexdigest()}
        validate_formats(table, original, issues)
        parsed = original.copy()
        normalize_types(table, parsed, issues, {"typed_values_standardized": {}})
        if table in RECALCULATED:
            field = RECALCULATED[table]
            values = original[field].where(original[field].str.fullmatch(r"-?[0-9]{1,15}"))
            parsed[field] = values.astype("Int64")
            issues.add(table, f"negative_{field}", parsed[field].lt(0))
        for field in DERIVED_COLUMNS.get(table, ()):
            raw = original[field]
            values = raw.where(raw.str.fullmatch(r"-?[0-9]{1,9}(?:\.[0-9]{1,6})?"))
            if field == "age_at_admission_years":
                values = values.where(values.str.fullmatch(r"-?[0-9]{1,3}"))
                parsed[field] = values.astype("Int64")
            else:
                parsed[field] = values.map(float, na_action="ignore").astype("Float64")
        tables[table] = parsed
        payloads[table] = original.to_csv(index=False, lineterminator="\n").encode("utf-8")

    validate_processed(tables, config, issues)
    validate_derived(tables, issues)
    invalid_total = 0
    for table in LOAD_ORDER:
        invalid = len(issues.rows(table))
        invalid_total += invalid
        report["tables"][table]["invalid_source_rows"] = invalid
        if invalid:
            report["tables"][table]["invalid_source_rules"] = {
                rule: {"affected_rows": len(rows), "sample_source_rows": [int(row) + 1 for row in sorted(rows)[:10]]}
                for rule, rows in sorted(issues.tables[table].items())
            }
    if invalid_total:
        raise LoadError(f"Processed CSV validation found {invalid_total:,} invalid records")
    if include_model_inputs:
        inputs = read_model_inputs(source, tables)
        report["model_inputs"] = {}
        for table, frame in inputs.items():
            data = (source / f"{table}.csv").read_bytes()
            report["model_inputs"][table] = {"csv_rows": len(frame), "csv_sha256": hashlib.sha256(data).hexdigest()}
            payloads[table] = frame.to_csv(index=False, lineterminator="\n").encode("utf-8")
    return payloads


def create_stage(connection, table, data):
    columns = ", ".join(processed_columns(table))
    connection.exec_driver_sql(f"CREATE TEMP TABLE stage_{table} (LIKE {SCHEMA}.{table}) ON COMMIT DROP")
    with connection.connection.driver_connection.cursor() as cursor:
        statement = f"COPY pg_temp.stage_{table} ({columns}) FROM STDIN WITH (FORMAT CSV, HEADER TRUE, ENCODING 'UTF8')"
        with cursor.copy(statement) as copy:
            for offset in range(0, len(data), 1024 * 1024):
                copy.write(data[offset:offset + 1024 * 1024])


def compare_stage(connection, table):
    key, *fields = processed_columns(table)
    source = ", ".join(f"s.{field}" for field in fields)
    target = ", ".join(f"t.{field}" for field in fields)
    result = connection.exec_driver_sql(f"""
        SELECT count(s.{key}) AS staged_rows, count(t.{key}) AS database_rows,
               count(*) FILTER (WHERE t.{key} IS NULL) AS missing_keys,
               count(*) FILTER (WHERE s.{key} IS NULL) AS unexpected_keys,
               count(*) FILTER (WHERE s.{key} IS NOT NULL AND t.{key} IS NOT NULL
                   AND ROW({source}) IS DISTINCT FROM ROW({target})) AS mismatched_rows
        FROM pg_temp.stage_{table} s FULL JOIN {SCHEMA}.{table} t USING ({key})
    """).mappings().one()
    return dict(result)


def merge_table(connection, table):
    key, *fields = processed_columns(table)
    columns = ", ".join((key, *fields))
    assignments = ", ".join(f"{field} = excluded.{field}" for field in fields)
    existing = ", ".join(f"t.{field}" for field in fields)
    incoming = ", ".join(f"excluded.{field}" for field in fields)
    return connection.exec_driver_sql(f"""
        INSERT INTO {SCHEMA}.{table} AS t ({columns})
        SELECT {columns} FROM pg_temp.stage_{table}
        ON CONFLICT ({key}) DO UPDATE SET {assignments}
        WHERE ROW({existing}) IS DISTINCT FROM ROW({incoming})
    """).rowcount


def verify_database(connection, config, report):
    for table in LOAD_ORDER:
        stats = compare_stage(connection, table)
        report["tables"][table]["after"] = stats
        if stats["database_rows"] != report["tables"][table]["csv_rows"] or any(
            stats[field] for field in ("missing_keys", "unexpected_keys", "mismatched_rows")
        ):
            raise LoadError(f"Database rows or values differ from {table}.csv")

    params = {"turnover_seconds": config.bed_turnover_minutes * 60}
    for name, query in DATABASE_CHECKS.items():
        report["database_checks"][name] = connection.execute(text(query), params).scalar_one()
    failed = [name for name, count in report["database_checks"].items() if count]
    if failed:
        raise LoadError(f"Database consistency checks failed: {', '.join(failed)}")
    for view, table in VIEW_TABLES.items():
        result = connection.exec_driver_sql(f"SELECT count(*) FROM {SCHEMA}.{view}").scalar_one()
        report["views"][view] = result
        if result != report["tables"][table]["csv_rows"]:
            raise LoadError(f"View {view} does not preserve the grain of {table}")


def verify_model_inputs(connection, report):
    entries = report.get("model_inputs", {})
    for table in MODEL_COLUMNS:
        if table not in entries:
            count = connection.exec_driver_sql(f"SELECT count(*) FROM {SCHEMA}.{table}").scalar_one()
            if count:
                raise LoadError(f"The target contains {table} rows absent from the legacy snapshot")
            continue
        stats = compare_stage(connection, table)
        entries[table]["after"] = stats
        if stats["database_rows"] != entries[table]["csv_rows"] or any(
            stats[field] for field in ("missing_keys", "unexpected_keys", "mismatched_rows")
        ):
            raise LoadError(f"Database rows or values differ from {table}.csv")


def load_snapshot(engine, source, config, report):
    payloads = read_snapshot(source, config, report, include_model_inputs=True)
    report["phase"] = "connection"
    with engine.begin() as connection:
        report["phase"] = "schema_setup"
        report["database"] = connection.exec_driver_sql("SELECT current_database()").scalar_one()
        connection.exec_driver_sql("SELECT pg_advisory_xact_lock(1296385097, 1)")
        with connection.connection.driver_connection.cursor() as cursor:
            cursor.execute(SCHEMA_FILE.read_text(encoding="utf-8"), prepare=False)
        tables_sql = ", ".join(f"{SCHEMA}.{table}" for table in (*LOAD_ORDER, *MODEL_COLUMNS))
        connection.exec_driver_sql(f"LOCK TABLE {tables_sql} IN SHARE ROW EXCLUSIVE MODE")
        report["phase"] = "bulk_load"
        for table, payload in payloads.items():
            create_stage(connection, table, payload)
            stats = compare_stage(connection, table)
            entry = report["model_inputs" if table in MODEL_COLUMNS else "tables"][table]
            entry["before"] = stats
            if stats["staged_rows"] != entry["csv_rows"]:
                raise LoadError(f"Staging row count does not match {table}.csv")
            if stats["unexpected_keys"]:
                raise LoadError(f"{table} has {stats['unexpected_keys']:,} database keys absent from the snapshot")
            entry["rows_written_in_transaction"] = merge_table(connection, table)
            LOGGER.info("%s staged %s rows, wrote %s", table, f"{stats['staged_rows']:,}", f"{entry['rows_written_in_transaction']:,}")
        report["phase"] = "database_validation"
        connection.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
        report["database_checks"]["foreign_keys_and_deferred_constraints"] = 0
        verify_database(connection, config, report)
        verify_model_inputs(connection, report)
        report["phase"] = "commit"

    report["phase"] = "complete"
    report["status"] = "passed"
    report["committed_rows_written"] = sum(entry["rows_written_in_transaction"] for entry in report["tables"].values())
    report["verified_database_rows"] = sum(entry["after"]["database_rows"] for entry in report["tables"].values())
    report["verified_model_input_rows"] = sum(entry["after"]["database_rows"] for entry in report["model_inputs"].values())
    report["committed_model_input_writes"] = sum(entry["rows_written_in_transaction"] for entry in report["model_inputs"].values())
    return report


def save_report(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", newline="\n", delete=False) as handle:
        temporary = Path(handle.name)
        json.dump(report, handle, indent=2)
        handle.write("\n")
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def error_message(error):
    cause = getattr(error, "orig", error)
    diagnostic = getattr(cause, "diag", None)
    if diagnostic is not None:
        if diagnostic.message_primary:
            return diagnostic.message_primary
        if "no password supplied" in str(cause).lower():
            return "PostgreSQL authentication requires a password, and none was available"
        return "PostgreSQL connection failed; check the local service and connection settings"
    return str(error) if isinstance(error, (OSError, ValueError, ImportError)) else type(error).__name__


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("data/processed"), help="processed CSV directory")
    parser.add_argument("--config", type=Path, help="generation settings for reporting dates and bed turnover")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env", help="local connection settings file")
    parser.add_argument("--report", type=Path, default=Path("data/etl_validation_report.json"), help="validation report path")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.report.resolve().is_relative_to(args.input.resolve()) or args.report.suffix.lower() != ".json":
        parser.error("--report must be a JSON file outside the processed input directory")
    load_dotenv(args.env_file, override=False)
    report = new_report()
    engine = None
    try:
        config = GenerationConfig.from_json(args.config) if args.config else GenerationConfig()
        engine = engine_from_env()
        load_snapshot(engine, args.input, config, report)
    except Exception as error:
        report["error"] = error_message(error)
        LOGGER.error("ETL failed during %s: %s", report["phase"], report["error"])
    finally:
        if engine is not None:
            engine.dispose()
    try:
        save_report(args.report, report)
    except OSError as error:
        LOGGER.error("Could not write the %s ETL report: %s", report["status"], error)
        return 1
    if report["status"] != "passed":
        return 1
    LOGGER.info("Verified %s database rows across %s tables. Report written to %s", f"{report['verified_database_rows']:,}", len(report["tables"]), args.report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
