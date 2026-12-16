"""DAX Query View checks paired to the local PostgreSQL validation results."""

import csv
import re
from io import StringIO

import pandas as pd


SCALARS = {
    "Admissions": "[Admissions]",
    "Distinct admitted patients": "[Distinct Admitted Patients]",
    "Unplanned admissions": "[Unplanned Admissions]",
    "Scheduled appointments": "[Scheduled Appointments]",
    "Completed appointments": "[Completed Appointments]",
    "Cancelled appointments": "[Cancelled Appointments]",
    "No-show appointments": "[No-show Appointments]",
    "Median admission wait": "[Median Admission Wait Minutes]",
    "Median clinic wait": "[Median Clinic Wait Minutes]",
    "Occupied seconds": "[Occupied Bed Seconds]",
    "Capacity seconds": "[Staffed Bed Seconds]",
    "Bed occupancy": "[Bed Occupancy Rate]",
    "Index discharges": "[Index Discharges]",
    "Median stay days": "[Median Length of Stay Days]",
    "Survey responses": "[Survey Responses]",
    "Mean rating": "[Mean Satisfaction Rating]",
    "Favorable responses": "CALCULATE([Survey Responses], KEEPFILTERS('Fact Feedback'[rating] >= 4))",
    "Gross billed cents": "ROUND(100 * [Gross Billed USD], 0)",
    "Treatment billed cents": "ROUND(100 * [Billed Treatment USD], 0)",
    "Assigned coverage cents": "ROUND(100 * [Assigned Insurance Coverage USD], 0)",
    "Patient paid cents": "ROUND(100 * [Recorded Patient Paid USD], 0)",
    "Outstanding cents": "ROUND(100 * [Outstanding Patient USD], 0)",
    "Eligible 7D": "[Eligible 7D Discharges]",
    "Readmitted 7D": "[Unplanned 7D Readmissions]",
    "Readmission rate 7D": "[Unplanned 7D Readmission Rate]",
    "Eligible 30D": "[Eligible 30D Discharges]",
    "Readmitted 30D": "[Unplanned 30D Readmissions]",
    "Readmission rate 30D": "[Unplanned 30D Readmission Rate]",
    "ICU occupancy": "[ICU Occupancy Rate]",
    "Recognized events": "COUNTROWS('Fact Revenue')",
    "Recognition cents": "ROUND(100 * [Modeled Recognized Revenue USD], 0)",
    "Adjustment cents": "ROUND(100 * [Contractual Adjustments USD], 0)",
    "SQL total admissions": "[Admissions]",
    "SQL occupied seconds": "[Occupied Bed Seconds]",
    "SQL 7D eligible": "[Eligible 7D Discharges]",
    "SQL 7D returns": "[Unplanned 7D Readmissions]",
    "SQL 30D eligible": "[Eligible 30D Discharges]",
    "SQL 30D returns": "[Unplanned 30D Readmissions]",
    "SQL modeled recognition cents": "ROUND(100 * [Modeled Recognized Revenue USD], 0)",
    "SQL model ICU occupancy": "[ICU Occupancy Rate]",
}
MONTHLY = {
    "mom_growth": ("MoMGrowth", "[Admissions MoM Growth]", "DOUBLE", "1E-10"),
    "yoy_growth": ("YoYGrowth", "[Admissions YoY Growth]", "DOUBLE", "1E-10"),
    "rolling_3m_average": ("RollingAdmissions", "[Admissions Rolling 3M Average]", "DOUBLE", "1E-8"),
    "bed_occupancy": ("Occupancy", "[Bed Occupancy Rate]", "DOUBLE", "1E-10"),
    "modeled_recognized_revenue_usd": ("RecognitionUSD", "[Modeled Recognized Revenue USD]", "DOUBLE", "0.000001"),
}
DEPARTMENT = {
    "admission_rank": ("AdmissionRank", "[Department Admission Rank]", "INTEGER", "0"),
    "occupancy_rank": ("OccupancyRank", "[Department Occupancy Rank]", "INTEGER", "0"),
}
DIAGNOSIS = {
    "eligible_7d": ("Eligibility7D", "[Eligible 7D Discharges]", "INTEGER", "0"),
    "events_7d": ("Events7D", "[Unplanned 7D Readmissions]", "INTEGER", "0"),
    "eligible_30d": ("Eligibility30D", "[Eligible 30D Discharges]", "INTEGER", "0"),
    "events_30d": ("Events30D", "[Unplanned 30D Readmissions]", "INTEGER", "0"),
}


def quote(text):
    return '"' + text.replace('"', '""') + '"'


def literal(value, kind=None):
    if pd.isna(value):
        return "BLANK()"
    if kind == "STRING":
        return quote(str(value))
    if kind == "INTEGER" or isinstance(value, int):
        return str(int(value))
    return str(float(value))


def scalar_tolerance(name, expected):
    if name == "SQL model ICU occupancy":
        return "0.00005001"
    return "0" if float(expected).is_integer() else "1E-10"


def differs(actual, expected, tolerance):
    return f"IF(ISBLANK({expected}), NOT ISBLANK({actual}), ISBLANK({actual}) || ABS({actual} - {expected}) > {tolerance})"


def group_definitions(name, key, kind, dimension_key, frame, fields, filters=""):
    declared = [f'{quote(key)}, {kind}', *(f'{quote(alias + "Expected")}, {typ}' for alias, _, typ, _ in fields.values())]
    rows = []
    for index, row in frame.iterrows():
        values = [literal(index, kind), *(literal(row[field], fields[field][2]) for field in fields)]
        rows.append("            { " + ", ".join(values) + " }")
    actuals = [f'{quote(alias + "Live")}, {measure}' for alias, measure, _, _ in fields.values()]
    columns = [
        f'{quote(alias + "Actual")}, VAR K = [{key}] RETURN MAXX(FILTER({name}Live, {dimension_key} = K), [{alias}Live])'
        for alias, _, _, _ in fields.values()
    ]
    expected_rows = ",\n".join(rows)
    source = f"SUMMARIZECOLUMNS({dimension_key}, {filters}{', '.join(actuals)})"
    if name == "Diagnosis":
        source = f'FILTER({source}, {dimension_key} <> "UNSPECIFIED")'
    return [
        f"    VAR {name}Expected =\n        DATATABLE({', '.join(declared)}, {{\n{expected_rows}\n        }})",
        f"    VAR {name}Live = {source}",
        f'    VAR {name}ExpectedKeys = SELECTCOLUMNS({name}Expected, "KPIKey", [{key}])',
        f'    VAR {name}LiveKeys = SELECTCOLUMNS({name}Live, "KPIKey", {dimension_key})',
        f"    VAR {name}KeyDifferences = COUNTROWS(EXCEPT({name}ExpectedKeys, {name}LiveKeys)) + COUNTROWS(EXCEPT({name}LiveKeys, {name}ExpectedKeys))",
        f"    VAR {name}Compared =\n        ADDCOLUMNS({name}Expected,\n            " + ",\n            ".join(columns) + "\n        )",
    ]


def build_validation_query(checks, monthly, department, reports, measure_names):
    month = monthly.copy()
    month.index = pd.to_datetime(month.index).strftime("%Y%m").astype(int)
    diagnosis = pd.read_csv(reports / "sql_analysis/R07_diagnosis_coverage.csv").set_index("diagnosis_code")
    groups = {
        "SQL diagnosis-specific eligibility and returns": ("Diagnosis", tuple(DIAGNOSIS), DIAGNOSIS, len(diagnosis)),
        "SQL department admission and occupancy ranks": ("Department", tuple(DEPARTMENT), DEPARTMENT, len(department)),
    }
    for check, field in (
        ("SQL mom_growth monthly contexts", "mom_growth"), ("SQL yoy_growth monthly contexts", "yoy_growth"),
        ("SQL rolling_3m_average monthly contexts", "rolling_3m_average"), ("SQL monthly bed occupancy", "bed_occupancy"),
        ("SQL monthly recognition", "modeled_recognized_revenue_usd"),
    ):
        groups[check] = ("Monthly", (field,), MONTHLY, len(month))
    if set(checks) != (set(SCALARS) | set(groups)) or len(checks) != 47:
        raise ValueError("DAX check definitions do not match the 47 verified PostgreSQL checks")
    expressions = [*SCALARS.values(), *(spec[1] for context in (MONTHLY, DEPARTMENT, DIAGNOSIS) for spec in context.values())]
    for expression in expressions:
        # Strip qualified column references, leaving only model measure references.
        without_columns = re.sub(r"'[^']+'\[[^]]+\]", "", expression)
        unknown_measures = set(re.findall(r"\[([^]]+)\]", without_columns)) - measure_names
        if unknown_measures:
            raise ValueError(f"KPI validation references undefined measures: {sorted(unknown_measures)}")

    definitions = [
        *group_definitions("Monthly", "MonthKey", "INTEGER", "'Dim Date'[year_month_key]", month, MONTHLY,
                           "TREATAS({TRUE()}, 'Dim Date'[is_observed]), "),
        *group_definitions("Department", "DepartmentKey", "STRING", "'Dim Department'[department_id]", department, DEPARTMENT),
        *group_definitions("Diagnosis", "DiagnosisKey", "STRING", "'Dim Diagnosis'[diagnosis_code]", diagnosis, DIAGNOSIS,
                           "FILTER(VALUES('Dim Diagnosis'[diagnosis_code]), 'Dim Diagnosis'[diagnosis_code] <> \"UNSPECIFIED\"), "),
    ]
    rows = []
    expected_csv = StringIO(newline="")
    writer = csv.writer(expected_csv, lineterminator="\n")
    writer.writerow(("check_number", "check", "context", "expected_value", "expected_rows", "absolute_tolerance"))
    for number, (check, result) in enumerate(checks.items(), 1):
        if check in SCALARS:
            value = result["reference"]
            tolerance = scalar_tolerance(check, value)
            definitions.extend([
                f"    VAR Actual{number} = {SCALARS[check]}", f"    VAR Expected{number} = {literal(value)}",
                f"    VAR Differences{number} = IF({differs(f'Actual{number}', f'Expected{number}', tolerance)}, 1, 0)",
            ])
            actual, expected, count = f"Actual{number}", f"Expected{number}", "1"
            writer.writerow((number, check, "Overall", value, 1, tolerance))
        else:
            context, fields, specs, group_rows = groups[check]
            if result["compared_rows"] != group_rows:
                raise ValueError(f"Unexpected reference group count for {check}")
            predicates = [differs(f"[{specs[field][0]}Actual]", f"[{specs[field][0]}Expected]", specs[field][3]) for field in fields]
            definitions.append(f"    VAR Differences{number} = {context}KeyDifferences + "
                               f"COUNTROWS(FILTER({context}Compared, {' || '.join(predicates)}))")
            actual, expected, count = f"COUNTROWS({context}Live)", f"COUNTROWS({context}Expected)", str(group_rows)
            writer.writerow((number, check, context, "See detailed result set", group_rows,
                             "; ".join(specs[field][3] for field in fields)))
        rows.append(f'    ROW("Check number", {number}, "Check", {quote(check)}, "Expected", {expected}, "Actual", {actual}, '
                    f'"Expected rows", {count}, "Differences", Differences{number} + 0, "Status", IF(Differences{number} = 0, "PASS", "FAIL"))')

    query = (
        "// Run after the 14 Import tables have been refreshed. The first result set has 47 checks.\n"
        "// For grouped checks, Expected and Actual are key counts. The next three result sets show the values by key.\n"
        "// Currency checks labeled cents use integer cents. Growth and occupancy decimals are ratios.\n"
        "DEFINE\n" + "\n".join(definitions) + "\n\nEVALUATE\nUNION(\n" + ",\n".join(rows) + "\n)\nORDER BY [Check number]\n"
        "\nEVALUATE MonthlyCompared\nORDER BY [MonthKey]\n"
        "\nEVALUATE DepartmentCompared\nORDER BY [DepartmentKey]\n"
        "\nEVALUATE DiagnosisCompared\nORDER BY [DiagnosisKey]\n"
    )
    return query, expected_csv.getvalue()
