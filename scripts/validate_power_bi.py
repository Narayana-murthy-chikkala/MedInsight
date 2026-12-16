"""Install the PostgreSQL star and reconcile its measures with Python and Phase 4."""

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import text

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from medinsight.config import GenerationConfig
from medinsight.model_inputs import money_cents
from scripts.load_data import ROOT, engine_from_env, error_message, save_report

GRAINS = {
    "Dim Date": ("calendar_date",), "Dim Department": ("department_id",), "Dim Patient": ("patient_id",),
    "Dim Doctor": ("doctor_id",), "Dim Diagnosis": ("diagnosis_code",), "Dim Bed Service": ("service_level",),
    "Fact Admissions": ("admission_id",), "Fact Appointments": ("appointment_id",),
    "Fact Bed Days": ("event_date", "department_id", "service_level"), "Fact Readmissions": ("admission_id",),
    "Fact Feedback": ("feedback_id",), "Fact Billing": ("bill_id",), "Fact Revenue": ("bill_id",),
}


def assert_equal(name, actual, expected, checks, tolerance=0):
    equal = actual is None and expected is None if actual is None or expected is None else bool(np.isclose(actual, expected, rtol=0, atol=tolerance))
    checks[name] = {"model": actual, "reference": expected, "matched": equal}
    if not equal:
        raise ValueError(f"{name} differs: model={actual}, reference={expected}")


def read_references(config):
    tables = {}
    for path in (ROOT / "data" / "processed").glob("*.csv"):
        tables[path.stem] = pd.read_csv(path, dtype="string", keep_default_na=False)
    start, cutoff = pd.Timestamp(config.start_date), pd.Timestamp(config.observation_end)
    admissions = tables["admissions"].copy()
    for field in ("admitted_at", "discharged_at"):
        admissions[field] = pd.to_datetime(admissions[field])
    starts = admissions.loc[admissions["admitted_at"].ge(start) & admissions["admitted_at"].lt(cutoff)]
    discharges = admissions.loc[admissions["discharged_at"].ge(start) & admissions["discharged_at"].lt(cutoff)]
    return_dates = starts.loc[starts["admission_type"].ne("Elective"), ["patient_id", "admitted_at"]].rename(columns={"admitted_at": "unplanned_at"})
    returns = pd.merge_asof(discharges.sort_values("discharged_at"), return_dates.sort_values("unplanned_at"),
                            left_on="discharged_at", right_on="unplanned_at", by="patient_id", direction="forward", allow_exact_matches=False)
    visits = tables["appointments"]
    visits = visits.loc[pd.to_datetime(visits["scheduled_at"]).between(start, cutoff, inclusive="left")]
    completed = visits.loc[visits["status"].eq("Completed")]
    observed_survey = tables["feedback"].loc[pd.to_datetime(tables["feedback"]["submitted_at"]).lt(cutoff)]
    survey = observed_survey.loc[observed_survey["admission_id"].isin(starts["admission_id"])]
    bills = tables["billing"].loc[pd.to_datetime(tables["billing"]["billed_at"]).between(start, cutoff, inclusive="left")]
    allocations = tables["bed_allocations"]
    lengths = (pd.to_datetime(allocations["released_at"]).clip(upper=cutoff)
               - pd.to_datetime(allocations["allocated_at"]).clip(lower=start)).dt.total_seconds().clip(lower=0).astype("int64")
    inventory = len(tables["beds"])
    capacity = inventory * len(pd.date_range(start, cutoff, inclusive="left")) * 86400
    summary = {
        "Admissions": len(starts), "Distinct admitted patients": int(starts["patient_id"].nunique()),
        "Unplanned admissions": int(starts["admission_type"].ne("Elective").sum()),
        "Scheduled appointments": len(visits), "Completed appointments": len(completed),
        "Cancelled appointments": int(visits["status"].eq("Cancelled").sum()), "No-show appointments": int(visits["status"].eq("No-show").sum()),
        "Median admission wait": float(starts["admission_wait_minutes"].astype(int).median()),
        "Median clinic wait": float(completed["wait_minutes"].astype(int).median()),
        "Occupied seconds": int(lengths.sum()), "Capacity seconds": capacity,
        "Bed occupancy": int(lengths.sum()) / capacity,
        "Index discharges": len(discharges), "Median stay days": float(discharges["length_of_stay_days"].astype(float).median()),
        "Survey responses": len(survey), "Mean rating": float(survey["rating"].astype(int).mean()),
        "Favorable responses": int(survey["rating"].astype(int).ge(4).sum()),
        "Gross billed cents": int(money_cents(bills["total_charge"]).sum()),
        "Treatment billed cents": int(money_cents(bills["treatment_charge"]).sum()),
        "Assigned coverage cents": int(money_cents(bills["insurance_covered"]).sum()),
        "Patient paid cents": int(money_cents(bills["patient_paid"]).sum()),
        "Outstanding cents": int((money_cents(bills["patient_responsibility"]) - money_cents(bills["patient_paid"])).sum()),
    }
    for horizon in (7, 30):
        horizon_end = returns["discharged_at"] + pd.Timedelta(days=horizon)
        eligible = horizon_end.lt(cutoff)
        events = eligible & returns["unplanned_at"].le(horizon_end)
        summary[f"Eligible {horizon}D"] = int(eligible.sum())
        summary[f"Readmitted {horizon}D"] = int(events.sum())
        summary[f"Readmission rate {horizon}D"] = float(events.sum() / eligible.sum()) if eligible.any() else None
    summary.update({"ICU occupancy": None, "Recognized events": None, "Recognition cents": None, "Adjustment cents": None})
    if "bed_designations" in tables:
        icu = tables["bed_designations"].query("service_level == 'ICU'")["bed_id"]
        if len(icu):
            summary["ICU occupancy"] = int(lengths.loc[allocations["bed_id"].isin(icu)].sum()) / (len(icu) * config.days * 86400)
    if "revenue_recognition" in tables:
        r = tables["revenue_recognition"]
        r = r.loc[pd.to_datetime(r["recognized_at"]).between(start, cutoff, inclusive="left")]
        summary["Recognized events"] = len(r)
        summary["Recognition cents"] = int(money_cents(r["recognized_revenue"]).sum())
        summary["Adjustment cents"] = int(money_cents(r["contractual_adjustment"]).sum())
    return summary


def validate_relationships(frames):
    with (ROOT / "dashboards/relationships.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    seen = set()
    for row in rows:
        dimension, fact = row["dimension"], row["fact"]
        if not (dimension.startswith("Dim ") and fact.startswith("Fact ") and (dimension, fact) not in seen
                and row["cardinality"] == "1:*" and row["filter"] == "Single" and row["active"] == "TRUE"):
            raise ValueError(f"Invalid or ambiguous model relationship: {row}")
        seen.add((dimension, fact))
        parent = frames[dimension][row["dimension_key"]]
        child = frames[fact][row["fact_key"]]
        if not parent.is_unique or parent.isna().any() or child.isna().any() or not child.isin(parent).all():
            raise ValueError(f"Invalid model relationship keys: {row}")
    for fact in (name for name in GRAINS if name.startswith("Fact ")):
        if ("Dim Date", fact) not in seen or ("Dim Department", fact) not in seen:
            raise ValueError(f"The fact is missing its active date or department relationship: {fact}")
    return len(rows)


def validate_dax_references(frames):
    source = (ROOT / "dashboards/measures.dax").read_text(encoding="utf-8")
    declarations = re.findall(r"(?m)^\s*MEASURE '([^']+)'\[([^]]+)\]\s*=", source)
    if not declarations or len({name for _, name in declarations}) != len(declarations):
        raise ValueError("The DAX catalog is empty or has duplicate measure names")
    expression = re.sub(r"(?m)^(\s*)MEASURE '[^']+'\[[^]]+\]\s*=", r"\1", source)
    for table, field in re.findall(r"'([^']+)'\[([^]]+)\]", expression):
        if field not in frames[table]:
            raise ValueError(f"Unknown DAX model column: {table}[{field}]")
    for table, name in declarations:
        if table not in frames or name in frames[table]:
            raise ValueError(f"Invalid DAX measure destination: {table}[{name}]")
    available = {name for _, name in declarations}
    col_ref = re.sub(r"'[^']+'\[[^]]+\]", "", expression)
    for dependency in re.findall(r"\[([^]]+)\]", col_ref):
        if dependency not in available:
            raise ValueError(f"Unknown DAX measure dependency: [{dependency}]")
    return len(declarations)


def validate_m_references(frames):
    source = (ROOT / "dashboards/power_query.pq").read_text(encoding="utf-8")
    queries = re.split(r"(?m)^// Query: ", source)[1:]
    seen = set()
    for query in queries:
        name, _, expression = query.partition("\n")
        if name not in frames:
            continue
        view = re.search(r'fxMedInsightView\("([a-z_]+)"', expression)
        fields = re.findall(r'\{"([a-z0-9_]+)",', expression)
        if name in seen or not view or view[1] != name.lower().replace(" ", "_") or set(fields) != set(frames[name].columns):
            raise ValueError(f"Power Query definition differs from PostgreSQL metadata for {name}")
        seen.add(name)
    if seen != frames.keys():
        raise ValueError("Power Query definitions do not cover the full model")
    return len(seen)


def model_totals(frames):
    a, p, bed, r = (frames[name] for name in ("Fact Admissions", "Fact Appointments", "Fact Bed Days", "Fact Readmissions"))
    f, bill, net, status = (frames[name] for name in ("Fact Feedback", "Fact Billing", "Fact Revenue", "Model Status"))
    completed = p["status"].eq("Completed")
    result = {
        "Admissions": len(a), "Distinct admitted patients": int(a["patient_id"].nunique()),
        "Unplanned admissions": int(a["is_unplanned"].sum()), "Scheduled appointments": len(p), "Completed appointments": int(completed.sum()),
        "Cancelled appointments": int(p["status"].eq("Cancelled").sum()), "No-show appointments": int(p["status"].eq("No-show").sum()),
        "Median admission wait": float(a["admission_wait_minutes"].median()), "Median clinic wait": float(p.loc[completed, "wait_minutes"].median()),
        "Occupied seconds": int(bed["occupied_seconds"].sum()), "Capacity seconds": int(bed["capacity_seconds"].sum()),
        "Bed occupancy": float(bed["occupied_seconds"].sum() / bed["capacity_seconds"].sum()),
        "Index discharges": len(r), "Median stay days": float(r["length_of_stay_days"].median()),
        "Survey responses": len(f), "Mean rating": float(f["rating"].mean()), "Favorable responses": int(f["rating"].ge(4).sum()),
        "Gross billed cents": int(bill["gross_charge"].sum() * 100), "Treatment billed cents": int(bill["treatment_charge"].sum() * 100),
        "Assigned coverage cents": int(bill["insurance_covered"].sum() * 100), "Patient paid cents": int(bill["patient_paid"].sum() * 100),
        "Outstanding cents": int(bill["patient_outstanding"].sum() * 100),
    }
    for horizon in (7, 30):
        eligible, events = r[f"eligible_{horizon}d"], r[f"readmitted_{horizon}d"]
        if (events & ~eligible).any():
            raise ValueError("A right-censored discharge was flagged as an eligible return")
        result[f"Eligible {horizon}D"] = int(eligible.sum())
        result[f"Readmitted {horizon}D"] = int(events.sum())
        result[f"Readmission rate {horizon}D"] = float(events.sum() / eligible.sum()) if eligible.any() else None
    supports = status.iloc[0]
    icu = bed.loc[bed["service_level"].eq("ICU")]
    result["ICU occupancy"] = float(icu["occupied_seconds"].sum() / icu["capacity_seconds"].sum()) if supports["icu_supported"] else None
    result["Recognized events"] = len(net) if supports["revenue_supported"] else None
    result["Recognition cents"] = int(net["recognized_revenue"].sum() * 100) if supports["revenue_supported"] else None
    result["Adjustment cents"] = int(net["contractual_adjustment"].sum() * 100) if supports["revenue_supported"] else None
    return result


def compare_sql(frames, totals, config, checks):
    path = ROOT / "reports/sql_analysis"
    report = json.loads((path / "analysis_run.json").read_text(encoding="utf-8"))
    actual_period = {"start_date": config.start_date.isoformat(), "observation_cutoff_exclusive": config.observation_end.isoformat()}
    if report["status"] != "passed" or report["reporting_period"] != actual_period:
        raise ValueError("The Phase 4 exports must match the model reporting window")
    verification = report["source_verification"]
    for table, entry in {**verification["tables"], **verification.get("model_inputs", {})}.items():
        csv_path = ROOT / "data/processed" / f"{table}.csv"
        if hashlib.sha256(csv_path.read_bytes()).hexdigest() != entry["csv_sha256"]:
            raise ValueError(f"Phase 4 input fingerprint differs for {table}")
    admissions = pd.read_csv(path / "A01_monthly_admissions.csv", parse_dates=["month_start"]).set_index("month_start")
    occupancy = pd.read_csv(path / "B01_daily_hospital_occupancy.csv")
    readmission = pd.read_csv(path / "R01_unplanned_readmission_overall.csv").set_index("horizon_days")
    revenue = pd.read_csv(path / "F08_modeled_recognized_revenue.csv", dtype={"modeled_recognized_revenue_usd": "string"})
    assert_equal("SQL total admissions", totals["Admissions"], int(admissions["admissions"].sum()), checks)
    assert_equal("SQL occupied seconds", totals["Occupied seconds"], int(occupancy["occupied_seconds"].sum()), checks)
    for horizon in (7, 30):
        assert_equal(f"SQL {horizon}D eligible", totals[f"Eligible {horizon}D"], int(readmission.at[horizon, "eligible_discharges"]), checks)
        assert_equal(f"SQL {horizon}D returns", totals[f"Readmitted {horizon}D"], int(readmission.at[horizon, "unplanned_readmissions"]), checks)
    recognized = revenue["modeled_recognized_revenue_usd"].dropna()
    assert_equal("SQL modeled recognition cents", totals["Recognition cents"], int(money_cents(recognized).sum()) if len(recognized) else None, checks)
    icu = pd.read_csv(path / "B07_icu_coverage.csv").iloc[0]["icu_occupancy_pct"]
    assert_equal("SQL model ICU occupancy", totals["ICU occupancy"], None if pd.isna(icu) else float(icu) / 100, checks, 0.00005001)

    diagnosis = pd.read_csv(path / "R07_diagnosis_coverage.csv")
    if frames["Model Status"]["diagnosis_supported"].iloc[0]:
        diagnostic = frames["Fact Readmissions"].groupby("diagnosis_code").agg(
            eligible_7d=("eligible_7d", "sum"), events_7d=("readmitted_7d", "sum"),
            eligible_30d=("eligible_30d", "sum"), events_30d=("readmitted_30d", "sum"),
        )
        reference = diagnosis.set_index("diagnosis_code").loc[:, diagnostic.columns].sort_index()
        if not diagnostic.index.equals(reference.index) or not np.array_equal(diagnostic.to_numpy(), reference.to_numpy()):
            raise ValueError("Model and SQL diagnosis-specific readmission counts differ")
        checks["SQL diagnosis-specific eligibility and returns"] = {"matched": True, "compared_rows": len(diagnostic)}

    a = frames["Fact Admissions"]
    monthly = a.groupby(pd.to_datetime(a["event_date"]).dt.to_period("M").dt.to_timestamp()).size().reindex(admissions.index, fill_value=0)
    if not np.array_equal(monthly.to_numpy(), admissions["admissions"].to_numpy()):
        raise ValueError("Model and SQL monthly admission counts differ")
    observed = admissions["full_month"].astype(bool)
    output = pd.DataFrame({"admissions": monthly, "full_month": observed})
    for offset, name in ((1, "mom_growth"), (12, "yoy_growth")):
        prior = monthly.shift(offset).replace(0, np.nan)
        output[name] = ((monthly - prior) / prior).where(observed & observed.shift(offset, fill_value=False))
    output["rolling_3m_average"] = monthly.rolling(3).mean().where(observed.rolling(3).sum().eq(3))
    yoy = pd.read_csv(path / "A06_same_month_growth.csv", parse_dates=["month_start"]).set_index("month_start")
    for field, sql_values in (
        ("mom_growth", admissions["mom_change_pct"] / 100), ("yoy_growth", yoy["yoy_change_pct"] / 100),
        ("rolling_3m_average", admissions["trailing_3mo_admissions"]),
    ):
        tolerance = 0.005001 if field == "rolling_3m_average" else 0.00005001
        if not np.allclose(output[field], sql_values, rtol=0, atol=tolerance, equal_nan=True):
            raise ValueError(f"Model and SQL monthly results differ for {field}")
        checks[f"SQL {field} monthly contexts"] = {"matched": True, "compared_rows": len(output)}
    bed = frames["Fact Bed Days"]
    bed_month = bed.groupby(pd.to_datetime(bed["event_date"]).dt.to_period("M").dt.to_timestamp())[["occupied_seconds", "capacity_seconds"]].sum()
    output["bed_occupancy"] = bed_month["occupied_seconds"].div(bed_month["capacity_seconds"])
    phase4_bed = pd.read_csv(path / "B05_monthly_hospital_occupancy.csv", parse_dates=["month_start"]).set_index("month_start")
    if not np.allclose(output["bed_occupancy"], phase4_bed["occupancy_pct"] / 100, rtol=0, atol=0.00005001, equal_nan=True):
        raise ValueError("Model and SQL monthly bed occupancy differ")
    checks["SQL monthly bed occupancy"] = {"matched": True, "compared_rows": len(output)}
    facts_revenue = frames["Fact Revenue"]
    recognized_month = pd.read_csv(path / "F08_modeled_recognized_revenue.csv", parse_dates=["month_start"]).set_index("month_start")
    if frames["Model Status"]["revenue_supported"].iloc[0]:
        monthly_revenue = facts_revenue.groupby(pd.to_datetime(facts_revenue["event_date"]).dt.to_period("M").dt.to_timestamp())["recognized_revenue"].sum()
        output["modeled_recognized_revenue_usd"] = monthly_revenue.reindex(output.index, fill_value=0).astype(float)
        if not np.allclose(output["modeled_recognized_revenue_usd"], recognized_month["modeled_recognized_revenue_usd"], rtol=0, atol=0.000001):
            raise ValueError("Model and SQL monthly recognition differ")
        checks["SQL monthly recognition"] = {"matched": True, "compared_rows": len(output)}
    else:
        output["modeled_recognized_revenue_usd"] = np.nan

    department = frames["Dim Department"].set_index("department_id")
    department["admissions"] = a.groupby("department_id").size().reindex(department.index, fill_value=0)
    department["admission_rank"] = department["admissions"].where(department["admissions"].gt(0)).rank(method="dense", ascending=False)
    dept_bed = bed.groupby("department_id")[["occupied_seconds", "capacity_seconds"]].sum()
    department["occupancy"] = dept_bed["occupied_seconds"].div(dept_bed["capacity_seconds"])
    department["occupancy_rank"] = department["occupancy"].round(12).rank(method="dense", ascending=False)
    scorecard = pd.read_csv(path / "D01_department_monthly_scorecard.csv").groupby("department_id")["admissions"].sum()
    sql_bed = pd.read_csv(path / "B02_monthly_department_occupancy.csv").groupby("department_id")[["occupied_bed_hours", "staffed_bed_hours"]].sum()
    ref_occupancy = sql_bed["occupied_bed_hours"].div(sql_bed["staffed_bed_hours"])
    ref_admission_rank = scorecard.where(scorecard.gt(0)).rank(method="dense", ascending=False)
    ref_occupancy_rank = ref_occupancy.rank(method="dense", ascending=False)
    if not department["admission_rank"].sort_index().equals(ref_admission_rank.sort_index()) or not department["occupancy_rank"].sort_index().equals(ref_occupancy_rank.sort_index()):
        raise ValueError("Model and SQL department rank contexts differ")
    checks["SQL department admission and occupancy ranks"] = {"matched": True, "compared_rows": len(department)}
    return output, department


def run(config, path):
    result = {"status": "failed", "dax_engine_executed": False, "checks": {}}
    engine = engine_from_env()
    try:
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection, connection.begin():
            result["database"] = connection.exec_driver_sql("SELECT current_database()").scalar_one()
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock_shared(1296385097, 1)")
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock_shared(1296385097, 2)")
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock(1296385097, 3)")
            with connection.connection.driver_connection.cursor() as cursor:
                cursor.execute((ROOT / "sql/power_bi/model.sql").read_text(encoding="utf-8"), prepare=False)
            frames = {}
            for name in (*GRAINS, "Model Status"):
                view = name.lower().replace(" ", "_")
                frames[name] = pd.read_sql_query(text(f"SELECT * FROM medinsight_powerbi.{view}"), connection, coerce_float=False)
            for name, grain in GRAINS.items():
                if frames[name][list(grain)].isna().any().any() or frames[name].duplicated(list(grain)).any():
                    raise ValueError(f"Null or duplicate grain in {name}")
            status = frames["Model Status"]
            if len(status) != 1 or status.iloc[0]["start_date"] != config.start_date or status.iloc[0]["observation_cutoff"] != config.observation_end:
                raise ValueError("The model reporting period must match the project configuration")
            dates = pd.to_datetime(frames["Dim Date"]["calendar_date"]).sort_values().reset_index(drop=True)
            if not dates.diff().iloc[1:].eq(pd.Timedelta(days=1)).all() or not dates.iloc[0].is_year_start or not dates.iloc[-1].is_year_end:
                raise ValueError("The date dimension must span contiguous full calendar years")
            result["view_rows"] = {name: len(frame) for name, frame in frames.items()}
            result["relationships_verified"] = validate_relationships(frames)
            result["dax_measures_statically_checked"] = validate_dax_references(frames)
            result["power_query_imports_statically_checked"] = validate_m_references(frames)
            totals = model_totals(frames)
            for name, reference in read_references(config).items():
                assert_equal(name, totals[name], reference, result["checks"], 1e-10)
            monthly, department = compare_sql(frames, totals, config, result["checks"])
        path.parent.mkdir(parents=True, exist_ok=True)
        monthly.to_csv(path.with_name("power_bi_monthly_reference.csv"), index_label="month_start", date_format="%Y-%m-%d")
        department.to_csv(path.with_name("power_bi_department_reference.csv"), index_label="department_id")
        result["status"] = "passed"
    except Exception as error:
        result["error"] = error_message(error)
    finally:
        engine.dispose()
    save_report(path, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--config", type=Path, default=ROOT / "config/generation.json")
    parser.add_argument("--report", type=Path, default=ROOT / "reports/power_bi_validation.json")
    args = parser.parse_args()
    load_dotenv(args.env_file, override=False)
    result = run(GenerationConfig.from_json(args.config), args.report)
    if result["status"] != "passed":
        print(f"Model validation failed: {result['error']}", file=sys.stderr)
        return 1
    print(f"Validated {len(result['view_rows'])} views, {result['relationships_verified']} relationships, "
          f"{len(result['checks'])} KPI checks, and {result['dax_measures_statically_checked']} measure definitions against PostgreSQL metadata.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
