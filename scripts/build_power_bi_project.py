"""Generate the MedInsight Power BI project from its validated, live model contract."""

import argparse
import csv
import json
import re
import sys
from pathlib import Path
from textwrap import dedent
from uuid import NAMESPACE_URL, uuid5

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import text

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from medinsight.config import GenerationConfig
from medinsight.power_bi_validation_dax import build_validation_query
from scripts.load_data import ROOT, engine_from_env
from scripts.validate_power_bi import (
    GRAINS, compare_sql, model_totals, validate_dax_references, validate_m_references, validate_relationships,
)

DASHBOARDS = ROOT / "dashboards"
LOCAL_REPORTS = ROOT / "reports/local_postgresql"
SCHEMA = "medinsight_powerbi"
FABRIC = "https://developer.microsoft.com/json-schemas/fabric/"
REPORT = "MedInsight.Report"
M_TO_TMDL = {"type text": "string", "type date": "dateTime", "type logical": "boolean",
             "Int64.Type": "int64", "Currency.Type": "decimal", "type number": "double"}
PG_TYPES = {
    "string": {"text", "character varying"}, "dateTime": {"date"}, "boolean": {"boolean"},
    "int64": {"smallint", "integer", "bigint"}, "decimal": {"numeric"},
    "double": {"numeric", "real", "double precision"},
}
SORTS = {"month_name": "month_number", "year_month": "year_month_key", "weekday_name": "weekday_number"}
KEY_COLUMNS = {"Fact Admissions": "admission_id", "Fact Appointments": "appointment_id",
               "Fact Readmissions": "admission_id", "Fact Feedback": "feedback_id", "Fact Billing": "bill_id", "Fact Revenue": "bill_id"}
DATE_FORMAT = "yyyy-MM-dd"
CURRENCY_FORMAT = "$#,0.00;($#,0.00);$0.00"
MODEL = "MedInsight.SemanticModel"
STARTER_REPORT_FILES = {
    f"{REPORT}/definition/report.json",
    f"{REPORT}/definition/pages/pages.json",
    f"{REPORT}/definition/pages/page1/page.json",
}


def guid(name):
    return str(uuid5(NAMESPACE_URL, f"https://medinsight.local/powerbi/{name}"))


def tmdl_name(name):
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name) else "'" + name.replace("'", "''") + "'"


def blocks(text_, tag):
    parts = re.split(tag, text_, flags=re.MULTILINE)
    return parts[1:]


def authoring_inputs():
    with (DASHBOARDS / "relationships.csv").open(encoding="utf-8", newline="") as handle:
        relationships = list(csv.DictReader(handle))
    m_queries = {name.strip(): source.strip() for name, source in (
        chunk.partition("\n")[::2] for chunk in blocks((DASHBOARDS / "power_query.pq").read_text(encoding="utf-8"), r"^// Query: ")
    )}
    source = (DASHBOARDS / "measures.dax").read_text(encoding="utf-8").split("\nEVALUATE", 1)[0]
    measures = {name: {} for name in (*GRAINS, "Model Status")}
    for chunk in blocks(source, r"^\s*MEASURE "):
        match = re.fullmatch(r"'([^']+)'\[([^]]+)\]\s*=(.*)", chunk, flags=re.DOTALL)
        if match is None:
            raise ValueError("Unexpected measure declaration")
        table, name, body = match.groups()
        expression = body.strip() if "\n" not in body.strip() else dedent(body).strip()
        measures[table][name] = expression
    return relationships, m_queries, measures


def measure_format(name):
    if "Coverage Status" in name:
        return None
    if name.endswith("USD"):
        return CURRENCY_FORMAT
    if "Rate" in name or "Growth" in name or "Rolling 7D Bed Occupancy" in name or name == "Survey Response Coverage":
        return "0.00%"
    if any(word in name for word in ("Average", "Mean", "Median", "P90", " Bed Hours", "Staffed Bed Days", "Discharges per")):
        return "#,0.00"
    return "#,0"


def measure_folder(table, name):
    if table == "Model Status":
        return "Coverage and availability"
    if "Full Month" in name or "Full Year" in name or "Growth" in name or "Rolling" in name:
        return "Time intelligence"
    if name.endswith("Rank") or name == "Doctor Recorded Encounters":
        return "Department and doctor performance"
    if "Wait Minutes" in name:
        return "Waiting times"
    if "Length of Stay" in name or "Discharges per" in name:
        return "Length of stay and throughput"
    return {
        "Fact Admissions": "Admissions", "Fact Appointments": "Appointments", "Fact Bed Days": "Capacity and utilization",
        "Fact Readmissions": "Readmission outcomes", "Fact Feedback": "Patient satisfaction", "Fact Billing": "Billing and balances",
        "Fact Revenue": "Modeled revenue",
    }[table]


def column_lines(table, field, m_type):
    kind = M_TO_TMDL[m_type]
    lines = [f"\tcolumn {field}", f"\t\tdataType: {kind}", f"\t\tlineageTag: {guid(f'{table}.{field}')}",
             "\t\tsummarizeBy: none", f"\t\tsourceColumn: {field}"]
    if (table == "Dim Date" and field == "calendar_date") or (table.startswith("Dim ") and GRAINS[table] == (field,)):
        lines.append("\t\tisKey")
    if field in {"date_key", "year_month_key"} or (table.startswith("Fact ") and (field.endswith("_id") or field in {"event_date", "diagnosis_code", "submitted_date"})):
        lines.append("\t\tisHidden")
    if kind == "dateTime":
        lines.extend([f"\t\tformatString: {DATE_FORMAT}", "\t\tannotation UnderlyingDateTimeDataType = Date"])
    elif kind == "decimal":
        lines.append(f"\t\tformatString: {CURRENCY_FORMAT}")
    elif kind == "int64":
        lines.append("\t\tformatString: 0")
    elif kind == "double":
        lines.append("\t\tformatString: #,0.00")
    if table == "Dim Date" and field in SORTS:
        lines.append(f"\t\tsortByColumn: {SORTS[field]}")
    return lines


def table_document(table, query, measures, pg_types):
    view = table.lower().replace(" ", "_")
    if not query.startswith(f'fxMedInsightView("{view}",'):
        raise ValueError(f"Unexpected M source for {table}")
    types = dict(re.findall(r'\{"([a-z0-9_]+)",\s*([^}]+)\}', query))
    if set(types) != set(pg_types) or any(pg_types[field] not in PG_TYPES[M_TO_TMDL[kind]] for field, kind in types.items()):
        raise ValueError(f"PostgreSQL and Power Query metadata differ for {table}")
    name = tmdl_name(table)
    lines = [f"table {name}", f"\tlineageTag: {guid(table)}"]
    if table == "Dim Date":
        lines.append("\tdataCategory: Time")
    for field, m_type in types.items():
        lines.extend(["", *column_lines(table, field, m_type)])
    for measure, expression in measures.items():
        prefix = f"\tmeasure {tmdl_name(measure)} ="
        lines.append("")
        if "\n" in expression:
            lines.extend([prefix, *("\t\t\t" + line.rstrip() for line in expression.splitlines())])
        else:
            lines.append(f"{prefix} {expression}")
        if measure_format(measure):
            lines.append(f"\t\tformatString: {measure_format(measure)}")
        lines.extend([f"\t\tdisplayFolder: {measure_folder(table, measure)}", f"\t\tlineageTag: {guid(f'{table}:{measure}')}"])
        if measure.startswith("Full "):
            lines.append("\t\tisHidden")
    lines.extend(["", f"\tpartition {name} = m", "\t\tmode: import", "\t\tsource ="])
    lines.extend("\t\t\t" + line.rstrip() for line in query.splitlines())
    return "\n".join(lines) + "\n"


def relationship_document(relationships):
    sections = []
    for row in relationships:
        dim = f"{tmdl_name(row['dimension'])}.{row['dimension_key']}"
        fact = f"{tmdl_name(row['fact'])}.{row['fact_key']}"
        sections.append(f"relationship {guid(f'{fact}>{dim}')}\n\tfromColumn: {fact}\n\ttoColumn: {dim}")
    return "\n\n".join(sections) + "\n"


def expression_document(queries):
    sections = []
    for name in ("PgServer", "PgDatabase", "fxMedInsightView"):
        expression = queries[name]
        if "\n" in expression:
            lines = [f"expression {name} =", *("\t\t" + line.rstrip() for line in expression.splitlines())]
        else:
            lines = [f"expression {name} = {expression}"]
        result_type = "Function" if name == "fxMedInsightView" else "Text"
        lines.extend([f"\tlineageTag: {guid(name)}", f"\tannotation PBI_ResultType = {result_type}"])
        sections.append("\n".join(lines))
    return "\n\n".join(sections) + "\n"


def project_shell():
    report = REPORT
    return {
        "MedInsight.pbip": {"$schema": FABRIC + "pbip/pbipProperties/1.0.0/schema.json", "version": "1.0",
                            "artifacts": [{"report": {"path": report}}], "settings": {"enableAutoRecovery": True}},
        f"{MODEL}/definition.pbism": {"$schema": FABRIC + "item/semanticModel/definitionProperties/1.0.0/schema.json",
                                     "version": "4.2", "settings": {}},
        f"{report}/definition.pbir": {"$schema": FABRIC + "item/report/definitionProperties/2.0.0/schema.json",
                                      "version": "4.0", "datasetReference": {"byPath": {"path": f"../{MODEL}"}}},
        f"{report}/definition/version.json": {"$schema": FABRIC + "item/report/definition/versionMetadata/1.0.0/schema.json",
                                              "version": "2.0.0"},
        f"{report}/definition/report.json": {"$schema": FABRIC + "item/report/definition/report/3.0.0/schema.json",
                                             "themeCollection": {}},
        f"{report}/definition/pages/pages.json": {"$schema": FABRIC + "item/report/definition/pagesMetadata/1.0.0/schema.json",
                                                   "pageOrder": ["page1"], "activePageName": "page1"},
        f"{report}/definition/pages/page1/page.json": {"$schema": FABRIC + "item/report/definition/page/2.0.0/schema.json",
            "name": "page1", "displayName": "Page 1", "displayOption": "FitToPage", "height": 720, "width": 1280},
    }


def build_project(relationships, queries, measures, types):
    shell = {path: json.dumps(obj, indent=2) + "\n" for path, obj in project_shell().items()}
    definition = f"{MODEL}/definition"
    tables = (*GRAINS, "Model Status")
    query_order = json.dumps(list(queries), separators=(",", ":"))
    model = (
        "model Model\n\tculture: en-US\n\tdefaultPowerBIDataSourceVersion: powerBI_V3\n\tsourceQueryCulture: en-US\n"
        "\tdiscourageImplicitMeasures\n\tdataAccessOptions\n\t\tlegacyRedirects\n\n"
        "annotation __PBI_TimeIntelligenceEnabled = 0\n"
        f"annotation PBI_QueryOrder = {query_order}\n\n"
        + "\n".join(f"ref table {tmdl_name(name)}" for name in tables) + "\n"
    )
    return {
        **shell,
        f"{definition}/database.tmdl": "database\n\tcompatibilityLevel: 1600\n",
        f"{definition}/model.tmdl": model,
        f"{definition}/relationships.tmdl": relationship_document(relationships),
        f"{definition}/expressions.tmdl": expression_document(queries),
        **{f"{definition}/tables/{table}.tmdl": table_document(table, queries[table], measures[table], types[table]) for table in tables},
    }


def appointment_reconciliation(connection):
    quality = json.loads((ROOT / "data/processed/data_quality_report.json").read_text(encoding="utf-8"))
    comparison = quality["tables"]["appointments"]
    before, after = comparison["before"]["records"], comparison["after"]["records"]
    raw = pd.read_csv(ROOT / "data/raw/appointments.csv", usecols=["status"])["status"].value_counts()
    processed = pd.read_csv(ROOT / "data/processed/appointments.csv", usecols=["status"])["status"].value_counts()
    by_status = dict(connection.execute(text("SELECT status, count(*) FROM medinsight_powerbi.fact_appointments GROUP BY status")).tuples().all())
    removed = comparison["decisions"]["appointment_duplicates_removed"]
    if (quality["status"] != "passed" or raw.sum() != before or processed.sum() != after or dict(processed) != by_status
            or before - after != removed or comparison["invalid_records"] != 0):
        raise ValueError("The appointment cleaning and PostgreSQL row counts do not reconcile")
    return {
        "raw_rows": before, "processed_rows": after, "duplicate_payloads_removed": removed,
        "invalid_records": comparison["invalid_records"], "postgresql_fact_rows": sum(by_status.values()),
        "by_status": {status: {"raw": int(raw[status]), "processed": count, "removed": int(raw[status]) - count}
                      for status, count in sorted(by_status.items())},
    }


def validate_live_project():
    load_dotenv(ROOT / ".env", override=False)
    engine = engine_from_env()
    try:
        host, db, port = engine.url.host, engine.url.database, engine.url.port
        if host not in {"localhost", "127.0.0.1", "::1"} or port != 5432 or db != "medinsight":
            raise ValueError("Configure the local PostgreSQL medinsight database on port 5432")
        tables = (*GRAINS, "Model Status")
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection, connection.begin():
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            identity = dict(connection.execute(text("""SELECT current_database() AS database,
                current_setting('server_version') AS version, inet_server_port() AS port""")).mappings().one())
            sql_types = {}
            for view, field, kind in connection.execute(text("""SELECT table_name, column_name, data_type
                FROM information_schema.columns WHERE table_schema = 'medinsight_powerbi'""")):
                sql_types.setdefault(view, {})[field] = kind
            if set(sql_types) != {name.lower().replace(" ", "_") for name in tables}:
                raise ValueError("The PostgreSQL model schema must contain the 14 declared views")
            frames = {table: pd.read_sql_query(text(f"SELECT * FROM {SCHEMA}.{table.lower().replace(' ', '_')}"),
                                              connection, coerce_float=False) for table in tables}
            appointments = appointment_reconciliation(connection)
    finally:
        engine.dispose()

    for table, grain in GRAINS.items():
        if frames[table][list(grain)].isna().any().any() or frames[table].duplicated(list(grain)).any():
            raise ValueError(f"Invalid fact or dimension grain in {table}")
    relationships = validate_relationships(frames)
    dax_measures = validate_dax_references(frames)
    pq_imports = validate_m_references(frames)
    local = json.loads((LOCAL_REPORTS / "power_bi_validation.json").read_text(encoding="utf-8"))
    checks = local["checks"]
    totals = model_totals(frames)
    if any(not entry["matched"] for entry in checks.values()) or any(checks[name]["model"] != value for name, value in totals.items()):
        raise ValueError("The live PostgreSQL totals do not match the recorded local results")
    config = GenerationConfig.from_json(ROOT / "config/generation.json")
    sql_checks = {}
    monthly, department = compare_sql(frames, totals, config, sql_checks)
    if any(checks[name] != result for name, result in sql_checks.items()):
        raise ValueError("The live PostgreSQL KPI comparisons do not match the recorded local validation")
    metadata = {table: sql_types[table.lower().replace(" ", "_")] for table in tables}
    return metadata, checks, monthly, department, {
        "database": identity, "import_tables": {name: len(frame) for name, frame in frames.items()},
        "relationships": relationships, "measure_references_verified": dax_measures, "power_query_imports": pq_imports,
        "appointment_reconciliation": appointments, "dax_kpi_checks_prepared": len(checks),
        "dax_engine_execution": "not_run",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify the checked-in project against the live contract without rewriting it")
    args = parser.parse_args()
    types, checks, monthly, department, audit = validate_live_project()
    relationships, queries, measures = authoring_inputs()
    project = build_project(relationships, queries, measures, types)
    measure_names = {name for table_measures in measures.values() for name in table_measures}
    case_dax, expectations = build_validation_query(checks, monthly, department, LOCAL_REPORTS, measure_names)
    project.update({"validate_local_kpis.dax": case_dax, "expected_local_kpis.csv": expectations})
    # The starter files are only used when bootstrapping a new report definition.
    if (DASHBOARDS / REPORT / "definition/pages/pages.json").exists():
        for path in STARTER_REPORT_FILES:
            project.pop(path)
    for path, source in project.items():
        file = DASHBOARDS / path
        if args.check:
            if file.read_text(encoding="utf-8") != source:
                raise ValueError(f"Generated project does not match {file.relative_to(ROOT)}")
        else:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(source, encoding="utf-8", newline="\n")
    audit["project"] = "dashboards/MedInsight.pbip"
    audit["files_verified"] = len(project)
    if not args.check:
        (LOCAL_REPORTS / "power_bi_project_metadata.json").write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {len(types)} Import tables, {audit['relationships']} relationships, "
          f"{audit['measure_references_verified']} measures, and {len(checks)} KPI comparisons.")
    print("Project path:", DASHBOARDS / "MedInsight.pbip")


if __name__ == "__main__":
    main()
