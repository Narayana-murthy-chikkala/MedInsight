"""Run the MedInsight SQL catalogue against a verified PostgreSQL snapshot."""

import argparse
import csv
import json
import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from dotenv import load_dotenv
from sqlalchemy import text

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from medinsight.config import GenerationConfig
from scripts.clean_data import output_lock, publish
from scripts.load_data import ROOT, LoadError, create_stage, engine_from_env, error_message, new_report, read_snapshot, save_report, verify_database, verify_model_inputs

SQL_DIR = ROOT / "sql" / "analytics"
CATEGORIES = ("admissions", "beds", "waiting_times", "departments", "readmissions", "finance")
PLAN_QUERIES = ("B01_daily_hospital_occupancy", "D01_department_monthly_scorecard", "R01_unplanned_readmission_overall", "R02_readmission_by_discharge_month")
OPTIMIZED_OCCUPANCY = """
SELECT occupancy_date, sum(occupied_seconds)::bigint AS occupied_seconds
FROM medinsight_analytics.v_bed_occupancy_daily GROUP BY occupancy_date ORDER BY occupancy_date
"""
LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Query:
    name: str
    category: str
    metadata: dict
    sql: str


def sql_file(name):
    return (SQL_DIR / name).read_text(encoding="utf-8").strip().removesuffix(";")


def read_catalog():
    queries = {}
    for category in CATEGORIES:
        source = sql_file(f"{category}.sql")
        for chunk in re.split(r"(?m)^-- query ", source)[1:]:
            name, *lines = chunk.strip().splitlines()
            if not re.fullmatch(r"[A-Z]\d\d_[a-z0-9_]+", name) or name in queries:
                raise ValueError(f"Invalid or repeated query identifier {name}")
            metadata = {}
            for key, line in zip(("question", "kpi", "logic", "interpretation"), lines[:4]):
                if not line.startswith(f"-- {key} "):
                    raise ValueError(f"{name} is missing {key} metadata")
                metadata[key] = line.removeprefix(f"-- {key} ")
            statement = "\n".join(lines[4:]).strip().removesuffix(";")
            if len(metadata) != 4 or not re.match(r"^(SELECT|WITH)\b", statement, re.IGNORECASE):
                raise ValueError(f"{name} must contain a read-only analytical statement and metadata")
            queries[name] = Query(name, category, metadata, statement)
    if len(queries) < 35:
        raise ValueError("The analytical catalogue must contain at least 35 queries")
    return queries


def execute(connection, statement):
    with connection.connection.driver_connection.cursor() as cursor:
        cursor.execute(statement, prepare=False)
        return [field.name for field in cursor.description], cursor.fetchall()


def verify_snapshot(connection, payloads, config, verification):
    connection.exec_driver_sql("SELECT pg_advisory_xact_lock_shared(1296385097, 1)")
    connection.exec_driver_sql("SET LOCAL search_path TO medinsight, public")
    if not connection.exec_driver_sql("SELECT to_regnamespace('medinsight') IS NOT NULL").scalar_one():
        raise LoadError("The PostgreSQL medinsight schema is missing. Run the Phase 3 loader first.")
    for table, payload in payloads.items():
        create_stage(connection, table, payload)
    verify_database(connection, config, verification)
    verify_model_inputs(connection, verification)


def verify_analytics(connection):
    _, rows = execute(connection, sql_file("validation.sql"))
    checks = {name: {"actual": str(actual), "expected": str(expected), "passed": actual == expected} for name, actual, expected in rows}
    reference = sql_file("occupancy_reference.sql")
    statement = f"""
        WITH original AS ({reference}), optimized AS ({OPTIMIZED_OCCUPANCY})
        SELECT count(*) FROM (
            (SELECT * FROM original EXCEPT ALL SELECT * FROM optimized)
            UNION ALL (SELECT * FROM optimized EXCEPT ALL SELECT * FROM original)
        ) differences
    """
    _, differences = execute(connection, statement)
    count = differences[0][0]
    checks["daily_occupancy_reference_equivalence"] = {"actual": str(count), "expected": "0", "passed": count == 0}
    return checks


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)


def run_queries(connection, queries, stage, report):
    for query in queries.values():
        started = perf_counter()
        entry = {"category": query.category, **query.metadata}
        try:
            with connection.begin_nested():
                columns, rows = execute(connection, query.sql)
            filename = f"{query.name}.csv"
            write_csv(stage / filename, columns, rows)
            entry.update(status="passed", row_count=len(rows), file=filename)
            LOGGER.info("%s exported %s rows", query.name, len(rows))
        except Exception as error:
            entry.update(status="failed", error=error_message(error))
            LOGGER.error("%s failed: %s", query.name, entry["error"])
        entry["elapsed_ms"] = round((perf_counter() - started) * 1000, 2)
        report["queries"][query.name] = entry


def run_plans(connection, queries, stage, report):
    samples = {
        "reference_daily_occupancy": sql_file("occupancy_reference.sql"),
        "slice_based_daily_occupancy": OPTIMIZED_OCCUPANCY,
        **{name: queries[name].sql for name in PLAN_QUERIES},
    }
    for name, query in samples.items():
        try:
            with connection.begin_nested():
                _, rows = execute(connection, f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {query}")
            payload = rows[0][0]
            plan = payload[0]
            filename = f"plan_{name}.json"
            (stage / filename).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            report["plans"][name] = {
                "status": "passed", "planning_ms": plan["Planning Time"], "execution_ms": plan["Execution Time"],
                "output_rows": plan["Plan"]["Actual Rows"], "file": filename,
            }
        except Exception as error:
            report["plans"][name] = {"status": "failed", "error": error_message(error)}
            LOGGER.error("EXPLAIN ANALYZE failed for %s: %s", name, report["plans"][name]["error"])


def write_summary(stage, report, findings):
    server = report["connection"]
    period = report["reporting_period"]
    passed = sum(query["status"] == "passed" for query in report["queries"].values())
    lines = [
        "# MedInsight SQL analysis", "",
        f"The analysis ran against PostgreSQL {server['server_version']} on port {server['server_port']} using database `{server['database']}`. The source matched the nine processed CSVs across {report['verified_source_rows']:,} rows.", "",
        f"The observation window runs from {period['start_date']} up to {period['observation_cutoff_exclusive']} on the simulated hospital clock. {passed} of {len(report['queries'])} analytical queries passed.", "",
        "## Significant simulated findings", "",
        *[f"- **{topic}.** {evidence}" for _, topic, evidence in findings], "",
        "## Coverage and interpretation", "",
        "- ICU utilization, diagnosis-specific outcomes, and net recognized revenue use the supplemental synthetic model when available. The coverage outputs flag earlier snapshots.",
        "- Recognition allocates modeled net charges to discharge dates. Recorded payments are separate, and payer collection dates are unavailable.",
        "- Results describe a single synthetic hospital. They provide no estimate of real-world clinical quality, patient risk, or provider performance.", "",
    ]
    plans = report["plans"]
    baseline = plans.get("reference_daily_occupancy", {})
    optimized = plans.get("slice_based_daily_occupancy", {})
    if baseline.get("status") == optimized.get("status") == "passed":
        lines.extend([
            "## Occupancy query performance", "",
            f"Both daily occupancy methods returned identical occupied seconds on every observed day. PostgreSQL measured {baseline['execution_ms']:.1f} ms for the reference date-to-allocation join and {optimized['execution_ms']:.1f} ms for the occupied-day expansion. These are single-run timings on this instance.", "",
        ])
    (stage / "summary.md").write_text("\n".join(lines), encoding="utf-8")


def run_analysis(engine, source, output, config):
    queries = read_catalog()
    output.mkdir(parents=True, exist_ok=True)
    report = {
        "status": "failed", "phase": "source_validation", "expected_queries": len(queries),
        "reporting_period": {"start_date": config.start_date.isoformat(), "observation_cutoff_exclusive": config.observation_end.isoformat()},
        "queries": {}, "plans": {},
    }
    with output_lock(output), TemporaryDirectory(dir=output.parent, prefix=".medinsight-sql-") as directory:
        stage = Path(directory)
        verification = new_report()
        report["source_verification"] = {"tables": verification["tables"], "database_checks": verification["database_checks"], "views": verification["views"]}
        try:
            payloads = read_snapshot(source, config, verification, include_model_inputs=True)
            report["source_verification"]["model_inputs"] = verification["model_inputs"]
            report["phase"] = "connection"
            with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection, connection.begin():
                report["connection"] = dict(connection.exec_driver_sql("""
                    SELECT current_database() AS database, current_setting('server_version') AS server_version,
                           inet_server_port() AS server_port
                """).mappings().one())
                report["phase"] = "database_verification"
                verify_snapshot(connection, payloads, config, verification)
                report["verified_source_rows"] = sum(row["after"]["database_rows"] for row in verification["tables"].values())
                report["phase"] = "analytics_setup"
                connection.exec_driver_sql("SELECT pg_advisory_xact_lock(1296385097, 2)")
                with connection.connection.driver_connection.cursor() as cursor:
                    cursor.execute(sql_file("views.sql"), prepare=False)
                connection.execute(text("""
                    INSERT INTO medinsight_analytics.reporting_period (start_date, observation_cutoff)
                    VALUES (:start, :cutoff) ON CONFLICT (singleton) DO UPDATE
                    SET start_date = excluded.start_date, observation_cutoff = excluded.observation_cutoff
                """), {"start": config.start_date, "cutoff": config.observation_end})
                report["phase"] = "analytics_validation"
                report["checks"] = verify_analytics(connection)
                failed_checks = [name for name, check in report["checks"].items() if not check["passed"]]
                if failed_checks:
                    raise LoadError(f"Analytical reconciliation failed: {', '.join(failed_checks)}")
                report["phase"] = "query_execution"
                run_queries(connection, queries, stage, report)
                run_plans(connection, queries, stage, report)
                report["failed_queries"] = [name for name, entry in report["queries"].items() if entry["status"] != "passed"]
                report["failed_plans"] = [name for name, entry in report["plans"].items() if entry["status"] != "passed"]
                if report["failed_queries"] or report["failed_plans"]:
                    raise LoadError("One or more analytical queries or plans failed; see the run report")
                _, findings = execute(connection, sql_file("findings.sql"))
                write_summary(stage, report, findings)
            report.update(status="passed", phase="complete")
        except Exception as error:
            report["error"] = error_message(error)
            save_report(output / "analysis_failed.json", report)
            LOGGER.error("Analysis failed during %s: %s", report["phase"], report["error"])
            return report
        save_report(stage / "analysis_run.json", report)
        publish(stage, output, sorted(path.name for path in stage.iterdir()))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("data/processed"), help="verified processed CSVs")
    parser.add_argument("--output", type=Path, default=Path("reports/sql_analysis"), help="analytical export directory")
    parser.add_argument("--config", type=Path, help="generation settings for the observation window and turnover")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env", help="local PostgreSQL settings")
    args = parser.parse_args()
    source, output = args.input.resolve(), args.output.resolve()
    if output.is_relative_to(source) or source.is_relative_to(output):
        parser.error("--output must be separate from the input directory")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load_dotenv(args.env_file, override=False)
    engine = None
    try:
        config = GenerationConfig.from_json(args.config) if args.config else GenerationConfig()
        engine = engine_from_env()
        report = run_analysis(engine, source, output, config)
    except Exception as error:
        LOGGER.error("Could not run or publish analysis: %s", error_message(error))
        return 1
    finally:
        if engine is not None:
            engine.dispose()
    if report["status"] != "passed":
        return 1
    LOGGER.info("Published %s queries and validated %s checks in %s", len(report["queries"]), len(report["checks"]), args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
