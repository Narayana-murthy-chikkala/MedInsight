"""Clean, validate, and publish a set of MedInsight raw CSVs."""

import argparse
import json
import logging
import os
import re
import shutil
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from medinsight.config import GenerationConfig
from medinsight.model_inputs import COLUMNS as MODEL_COLUMNS, read_model_inputs
from medinsight.processed import (
    APPOINTMENT_KEY,
    CATEGORIES,
    DERIVED_COLUMNS,
    RECALCULATED,
    Issues,
    derive_fields,
    validate_processed,
)
from medinsight.schema import COLUMNS, INTEGERS, MISSING_FIELDS, MONEY, TIMESTAMPS

LOGGER = logging.getLogger(__name__)
REPORT = "data_quality_report.json"
FAILED_REPORT = "data_quality_report.failed.json"
NULL_MARKERS = {"", "n/a", "na", "null", "none", "nan", "<na>"}
OUTLIER_COLUMNS = {
    "admissions": ("length_of_stay_days", "admission_wait_minutes"),
    "appointments": ("wait_minutes",),
    "billing": ("treatment_charge", "total_charge"),
}


def read_raw(path, columns):
    frame = pd.read_csv(path, dtype="string", keep_default_na=False, encoding="utf-8-sig")
    if not isinstance(frame.index, pd.RangeIndex):
        raise ValueError(f"{path.name}: unexpected CSV row width")
    headers = {column: re.sub(r"[^a-z0-9]+", "_", column.lower()).strip("_") for column in frame}
    frame = frame.rename(columns=headers)
    if not frame.columns.is_unique or set(frame.columns) != set(columns):
        raise ValueError(f"{path.name}: columns do not match the schema after header normalization")
    return frame.loc[:, list(columns)], {old: new for old, new in headers.items() if old != new}


def missing(values):
    return values.isna() | values.str.strip().str.casefold().isin(NULL_MARKERS)


def profile(table, frame, raw=False):
    null_counts = {field: int((missing(frame[field]) if raw else frame[field].isna()).sum()) for field in frame}
    keys = frame[COLUMNS[table][0]]
    keys = keys.loc[~missing(keys)] if raw else keys.dropna()
    return {
        "records": len(frame),
        "missing_cells": sum(null_counts.values()),
        "missing_by_column": null_counts,
        "exact_duplicate_rows": int(frame.duplicated().sum()),
        "duplicate_primary_key_rows": int(keys.duplicated(keep=False).sum()),
        "appointment_duplicate_payload_rows": (
            int(frame.duplicated(list(APPOINTMENT_KEY)).sum()) if table == "appointments" else 0
        ),
    }


def category_key(value):
    return re.sub(r"[\s_-]+", " ", value.casefold()).strip()


def normalize_text(table, frame, decisions):
    result = frame.copy()
    for field in frame:
        original = frame[field]
        normalized = original.str.strip().mask(missing(original))
        categories = CATEGORIES.get(table, {}).get(field)
        if categories:
            mapping = {category_key(value): value for value in categories}
            known = normalized.dropna().map(category_key).map(mapping).astype("string")
            normalized.loc[known.index] = known.fillna(normalized.loc[known.index])
        absent = normalized.isna() & original.notna() & original.ne("")
        text_changes = original.notna() & normalized.notna() & original.ne(normalized)
        if absent.any():
            decisions["null_markers_normalized"][field] = int(absent.sum())
        if text_changes.any():
            decisions["text_values_standardized"][field] = int(text_changes.sum())
        result[field] = normalized
    return result


def parse_date(values, timestamp):
    normalized = values.str.replace("/", "-", regex=False)
    pattern = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    if timestamp:
        pattern += r"[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2})?"
    return pd.to_datetime(normalized.where(normalized.str.fullmatch(pattern)), format="ISO8601", errors="coerce")


def parse_money(values):
    parts = values.str.extract(r"^(?P<sign>[+-]?)(?P<whole>[0-9]{1,13})(?:\.(?P<fraction>[0-9]{1,2}))?$")
    cents = parts["whole"].astype("Int64").mul(100) + parts["fraction"].fillna("0").str.ljust(2, "0").astype("Int64")
    return cents.where(parts["sign"].ne("-").fillna(True), -cents)


def normalize_types(table, frame, issues, decisions):
    def convert(field, parsed, presentation):
        original = frame[field]
        issues.add(table, f"unparseable_{field}", original.notna() & parsed.isna())
        changed = original.notna() & parsed.notna() & original.ne(presentation)
        if changed.any():
            decisions["typed_values_standardized"][field] = int(changed.sum())
        frame[field] = parsed

    if table == "patients":
        birth = parse_date(frame["date_of_birth"], timestamp=False)
        convert("date_of_birth", birth, birth.dt.strftime("%Y-%m-%d"))
    for field in TIMESTAMPS.get(table, ()):
        dates = parse_date(frame[field], timestamp=True)
        convert(field, dates, dates.dt.strftime("%Y-%m-%d %H:%M:%S"))
    for field in INTEGERS.get(table, ()):
        if field != RECALCULATED.get(table):
            values = frame[field]
            numbers = values.where(values.str.fullmatch(r"[+-]?[0-9]{1,15}(?:\.0+)?"))
            parsed = numbers.str.replace(r"\.0+$", "", regex=True).astype("Int64")
            convert(field, parsed, parsed.astype("string"))
    if table == "billing":
        for field in MONEY:
            cents = parse_money(frame[field])
            convert(field, cents, money_text(cents))


def money_text(cents):
    absolute = cents.abs()
    sign = pd.Series("", index=cents.index, dtype="string").mask(cents.lt(0).fillna(False), "-")
    return sign + absolute.floordiv(100).astype("string") + "." + absolute.mod(100).astype("string").str.zfill(2)


def deduplicate_exact(table, frame, issues):
    fields = [field for field in COLUMNS[table] if field != RECALCULATED.get(table)]
    eligible = frame.loc[~frame.index.isin(issues.rows(table))]
    duplicate_rows = eligible.index[eligible.duplicated(fields)]
    return frame.drop(duplicate_rows), len(duplicate_rows)


def deduplicate_appointments(frame, issues):
    ids = frame["appointment_id"]
    eligible = ids.notna() & ~ids.duplicated(keep=False) & ~frame.index.isin(issues.rows("appointments"))
    ordered = frame.loc[eligible].sort_values("appointment_id", kind="stable")
    duplicate_rows = ordered.index[ordered.duplicated(list(APPOINTMENT_KEY))]
    return frame.drop(duplicate_rows), len(duplicate_rows)


def review_outliers(table, frame):
    result = {}
    for field in OUTLIER_COLUMNS.get(table, ()):
        values = frame[field].dropna().to_numpy(dtype=float)
        if table == "billing":
            values /= 100
        if len(values) < 8:
            continue
        q1, q3 = np.percentile(values, [25, 75])
        spread = q3 - q1
        if spread <= 0:
            continue
        lower, upper = q1 - 3 * spread, q3 + 3 * spread
        result[field] = {
            "inspected_records": len(values),
            "lower_fence": round(float(lower), 6),
            "upper_fence": round(float(upper), 6),
            "flagged_values_retained": int(np.count_nonzero((values < lower) | (values > upper))),
        }
    return result


def quality_report(tables, before, decisions, issues, config):
    overview = {}
    for table, frame in tables.items():
        invalid = issues.rows(table)
        valid = frame.loc[~frame.index.isin(invalid)]
        after = profile(table, frame)
        after["missing_cells_in_original_columns"] = sum(after["missing_by_column"][field] for field in COLUMNS[table])
        overview[table] = {
            "before": before[table],
            "after": after,
            "decisions": decisions[table],
            "optional_nulls_retained": {field: int(frame[field].isna().sum()) for field in MISSING_FIELDS.get(table, ())},
            "invalid_records": len(invalid),
            "invalid_rules": {
                rule: {"affected_records": len(rows), "sample_source_rows": sorted(row + 1 for row in rows)[:10]}
                for rule, rows in sorted(issues.tables.get(table, {}).items())
            },
            "outliers": review_outliers(table, valid),
        }
    appointments = tables["appointments"]
    structural = appointments["status"].isin(("Cancelled", "No-show"))
    totals = {
        "records_before": sum(entry["before"]["records"] for entry in overview.values()),
        "records_after": sum(entry["after"]["records"] for entry in overview.values()),
        "missing_cells_before": sum(entry["before"]["missing_cells"] for entry in overview.values()),
        "missing_cells_after": sum(entry["after"]["missing_cells"] for entry in overview.values()),
        "missing_cells_after_in_original_columns": sum(entry["after"]["missing_cells_in_original_columns"] for entry in overview.values()),
        "invalid_records": sum(entry["invalid_records"] for entry in overview.values()),
        "exact_duplicates_removed": sum(entry["decisions"]["exact_duplicates_removed"] for entry in overview.values()),
        "appointment_duplicates_removed": decisions["appointments"]["appointment_duplicates_removed"],
    }
    return {
        "status": "blocked" if totals["invalid_records"] else "passed",
        "reporting_window": {"start_date": config.start_date.isoformat(), "observation_cutoff_exclusive": config.observation_end.isoformat()},
        "policy": {
            "missing_values": "Retain optional and structural nulls. Derive waits from recorded timestamps. Flag missing required values.",
            "duplicates": "Keep the first equivalent source row. For repeated appointment payloads, keep the smallest unambiguous appointment ID.",
            "outliers": "Retain valid values outside the outer fences (three interquartile ranges).",
            "invalid_records": "Block CSV publication for unresolved validation errors. Counts describe the cleaned candidate and source rows are one-based after the header.",
        },
        "totals": totals,
        "appointment_structural_nulls": {
            field: int(appointments.loc[structural, field].isna().sum())
            for field in (*TIMESTAMPS["appointments"][2:], "wait_minutes", "consultation_duration_minutes")
        },
        "tables": overview,
    }


def prepare_tables(source, config):
    tables, before, decisions = {}, {}, {}
    issues = Issues()
    for table, columns in COLUMNS.items():
        raw, renamed = read_raw(source / f"{table}.csv", columns)
        before[table] = profile(table, raw, raw=True)
        changes = {
            "columns_renamed": renamed,
            "null_markers_normalized": {},
            "text_values_standardized": {},
            "typed_values_standardized": {},
        }
        frame = normalize_text(table, raw, changes)
        normalize_types(table, frame, issues, changes)
        tables[table], changes["exact_duplicates_removed"] = deduplicate_exact(table, frame, issues)
        decisions[table] = changes

    input_waits = {table: tables[table][field].copy() for table, field in RECALCULATED.items()}
    derive_fields(tables)
    tables["appointments"], removed = deduplicate_appointments(tables["appointments"], issues)
    decisions["appointments"]["appointment_duplicates_removed"] = removed
    for table, field in RECALCULATED.items():
        result = tables[table][field]
        prior = input_waits[table].loc[result.index]
        equal = pd.to_numeric(prior, errors="coerce").eq(result).fillna(False) | (prior.isna() & result.isna())
        decisions[table]["waiting_times_recalculated"] = {"field": field, "changed_values": int((~equal).sum())}
    for table, columns in DERIVED_COLUMNS.items():
        decisions[table]["derived_columns"] = list(columns)

    validate_processed(tables, config, issues)
    return tables, quality_report(tables, before, decisions, issues, config)


def csv_values(table, frame):
    result = frame.astype("string")
    for field in TIMESTAMPS.get(table, ()):
        result[field] = frame[field].dt.strftime("%Y-%m-%d %H:%M:%S").astype("string")
    if table == "patients":
        result["date_of_birth"] = frame["date_of_birth"].dt.strftime("%Y-%m-%d").astype("string")
    if table == "billing":
        for field in MONEY:
            result[field] = money_text(frame[field])
    return result


@contextmanager
def output_lock(output):
    path = output / ".medinsight-clean.lock"
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.close(descriptor)
        yield
    finally:
        path.unlink()


def publish(stage, output, names):
    previous = stage / "previous"
    previous.mkdir()
    for name in names:
        target = output / name
        if target.exists():
            shutil.copy2(target, previous / name)
    installed = []
    try:
        for name in names:
            (stage / name).replace(output / name)
            installed.append(name)
    except OSError:
        for name in reversed(installed):
            backup = previous / name
            if backup.exists():
                backup.replace(output / name)
            else:
                (output / name).unlink()
        raise


def write_output(output, tables, report):
    output.mkdir(parents=True, exist_ok=True)
    with output_lock(output), TemporaryDirectory(prefix=".medinsight-clean-", dir=output.parent) as staging_path:
        stage = Path(staging_path)
        names = []
        if report["status"] == "passed":
            for table, frame in tables.items():
                name = f"{table}.csv"
                expected = csv_values(table, frame).reset_index(drop=True)
                expected.to_csv(stage / name, index=False, encoding="utf-8", lineterminator="\n")
                reread = pd.read_csv(stage / name, dtype="string", keep_default_na=False, na_values=[""])
                pd.testing.assert_frame_equal(expected, reread)
                names.append(name)
        report_name = REPORT if report["status"] == "passed" else FAILED_REPORT
        with (stage / report_name).open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(report, handle, indent=2, ensure_ascii=False, allow_nan=False)
            handle.write("\n")
        publish(stage, output, [*names, report_name])


def clean_datasets(source, output, config):
    source, output = Path(source).resolve(), Path(output).resolve()
    if source.is_relative_to(output) or output.is_relative_to(source):
        raise ValueError("Input and output must be separate directories with no common containment")
    tables, report = prepare_tables(source, config)
    if report["status"] == "passed":
        try:
            inputs = read_model_inputs(source, tables)
            if not inputs and any((output / f"{table}.csv").exists() for table in MODEL_COLUMNS):
                raise ValueError("Processed directory already contains modeled inputs; use a separate directory for the legacy snapshot")
        except (OSError, ValueError) as error:
            report["status"] = "blocked"
            report["model_inputs"] = {"status": "blocked", "error": str(error)}
        else:
            report["model_inputs"] = {
                "status": "passed" if inputs else "unavailable",
                "tables": {table: {"before": len(frame), "after": len(frame)} for table, frame in inputs.items()},
            }
            tables.update(inputs)
    write_output(output, tables, report)
    for table, entry in report["tables"].items():
        LOGGER.info("%s: %s raw rows, %s cleaned rows, %s invalid", table, entry["before"]["records"], entry["after"]["records"], entry["invalid_records"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("data/raw"), help="raw CSV directory (default: data/raw)")
    parser.add_argument("--output", type=Path, default=Path("data/processed"), help="output directory (default: data/processed)")
    parser.add_argument("--config", type=Path, help="generation settings for the reporting dates and bed turnover")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = GenerationConfig.from_json(args.config) if args.config else GenerationConfig()
        report = clean_datasets(args.input, args.output, config)
    except (OSError, TypeError, ValueError, AssertionError) as error:
        LOGGER.error("Cleaning failed: %s", error)
        return 1
    if report["status"] == "blocked":
        model_error = report.get("model_inputs", {}).get("error")
        if model_error:
            LOGGER.error("Modeled inputs blocked publication: %s. See %s", model_error, args.output / FAILED_REPORT)
        else:
            LOGGER.error("Publication blocked by %s invalid records. See %s", report["totals"]["invalid_records"], args.output / FAILED_REPORT)
        return 2
    LOGGER.info("Published %s cleaned datasets and %s", len(report["tables"]), args.output / REPORT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
