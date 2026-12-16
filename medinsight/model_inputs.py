"""Synthetic ICU designation, index diagnoses, and discharge-based net revenue."""

from heapq import heapify, heappop, heappush

import numpy as np
import pandas as pd


COLUMNS = {
    "bed_designations": ("bed_id", "service_level"),
    "diagnoses": ("diagnosis_code", "diagnosis_name", "department_id"),
    "admission_diagnoses": ("admission_id", "diagnosis_code"),
    "revenue_recognition": ("bill_id", "recognized_at", "contractual_adjustment", "recognized_revenue"),
}
ICU_SERVICES = frozenset({"General Medicine", "Cardiology", "Neurology", "General Surgery"})
DIAGNOSIS_PROFILES = {
    "Emergency Medicine": ("EMR", "Observation after injury", "Acute undifferentiated illness"),
    "General Medicine": ("MED", "Respiratory illness", "Systemic infection"),
    "Cardiology": ("CAR", "Rhythm and conduction disorder", "Heart failure or ischemic event"),
    "Orthopedics": ("ORT", "Degenerative joint condition", "Fracture or acute orthopedic injury"),
    "Pediatrics": ("PED", "Pediatric respiratory illness", "Acute pediatric infection"),
    "Neurology": ("NEU", "Seizure or neurologic observation", "Acute cerebrovascular event"),
    "General Surgery": ("SUR", "Elective abdominal condition", "Acute surgical abdominal condition"),
    "Oncology": ("ONC", "Scheduled cancer care", "Acute complication of cancer care"),
}
ALLOWANCE_PCT = {"Commercial": 12, "Public": 22, "Self-pay": 0}


def money_cents(values):
    if pd.api.types.is_integer_dtype(values):
        return values.astype("int64")
    text = values.astype("string")
    if not text.str.fullmatch(r"[0-9]{1,13}\.[0-9]{2}").fillna(False).all():
        raise ValueError("Model input money must be a nonnegative USD decimal with two places")
    return text.str.replace(".", "", regex=False).astype("int64")


def money_text(cents):
    return f"{cents // 100}.{cents % 100:02}"


def assign_designated_beds(tables, turnover):
    allocations = tables["bed_allocations"]
    admissions = tables["admissions"].set_index("admission_id")
    departments = tables["departments"].set_index("department_id")["department_name"]
    department = allocations["admission_id"].map(admissions["department_id"])
    high_acuity = allocations["admission_id"].map(admissions["acuity"]).eq("High")
    designation = []
    buffer = pd.Timedelta(minutes=turnover)
    initially_free = allocations["allocated_at"].min()

    for dept_id, beds in tables["beds"].groupby("department_id", sort=False):
        bed_ids = sorted(beds["bed_id"])
        icu_count = max(1, round(len(bed_ids) * 0.16)) if departments[dept_id] in ICU_SERVICES and len(bed_ids) >= 4 else 0
        icu, ward = bed_ids[:icu_count], bed_ids[icu_count:]
        designation.extend((bed, "ICU") for bed in icu)
        designation.extend((bed, "Ward") for bed in ward)
        if not icu:
            continue
        icu_queue = [(initially_free, bed) for bed in icu]
        ward_queue = [(initially_free, bed) for bed in ward]
        heapify(icu_queue)
        heapify(ward_queue)
        ordered = allocations.loc[department.eq(dept_id)].sort_values(["allocated_at", "allocation_id"])
        for record in ordered.itertuples():
            preferred, alternative = (icu_queue, ward_queue) if high_acuity.at[record.Index] else (ward_queue, icu_queue)
            queue = preferred if preferred and preferred[0][0] <= record.allocated_at else alternative
            if not queue or queue[0][0] > record.allocated_at:
                raise ValueError(f"Total capacity failed during ICU reallocation in {dept_id}")
            _, bed = heappop(queue)
            allocations.at[record.Index, "bed_id"] = bed
            heappush(queue, (record.released_at + buffer, bed))
    return pd.DataFrame(designation, columns=COLUMNS["bed_designations"])


def generate_diagnoses(tables, rng):
    catalogue, codes = [], {}
    for row in tables["departments"].itertuples(index=False):
        prefix, *labels = DIAGNOSIS_PROFILES[row.department_name]
        codes[row.department_id] = [f"SIM-{prefix}-{number}" for number in (1, 2)]
        catalogue.extend((code, label, row.department_id) for code, label in zip(codes[row.department_id], labels))
    mappings, previous = [], {}
    admissions = tables["admissions"].sort_values(["admitted_at", "admission_id"])
    for row in admissions.itertuples(index=False):
        probability = 0.72 if row.acuity == "High" else (0.23 if row.admission_type == "Elective" else 0.42)
        code = codes[row.department_id][int(rng.random() < probability)]
        prior = previous.get(row.patient_id)
        if prior and prior[0] == row.department_id and row.admission_type != "Elective":
            if pd.Timedelta(0) < row.admitted_at - prior[1] <= pd.Timedelta(days=30) and rng.random() < 0.55:
                code = prior[2]
        previous[row.patient_id] = (row.department_id, row.discharged_at, code)
        mappings.append((row.admission_id, code))
    return pd.DataFrame(catalogue, columns=COLUMNS["diagnoses"]), pd.DataFrame(mappings, columns=COLUMNS["admission_diagnoses"])


def generate_revenue(tables):
    admissions = tables["admissions"].set_index("admission_id")
    patients = tables["patients"].set_index("patient_id")
    billing = tables["billing"]
    payer = billing["admission_id"].map(admissions["patient_id"]).map(patients["payer_type"])
    allowance = (money_cents(billing["insurance_covered"]) * payer.map(ALLOWANCE_PCT) + 50) // 100
    return pd.DataFrame({
        "bill_id": billing["bill_id"],
        "recognized_at": billing["admission_id"].map(admissions["discharged_at"]),
        "contractual_adjustment": allowance.map(money_text),
        "recognized_revenue": (money_cents(billing["total_charge"]) - allowance).map(money_text),
    })


def generate_model_inputs(tables, config):
    diagnosis, assignments = generate_diagnoses(tables, np.random.default_rng([config.seed, 6]))
    return {
        "bed_designations": assign_designated_beds(tables, config.bed_turnover_minutes),
        "diagnoses": diagnosis, "admission_diagnoses": assignments,
        "revenue_recognition": generate_revenue(tables),
    }


def read_model_inputs(directory, core):
    files = {table: directory / f"{table}.csv" for table in COLUMNS}
    if not any(path.exists() for path in files.values()):
        return {}
    if not all(path.is_file() for path in files.values()):
        raise ValueError("The model-input CSV set is incomplete")

    result = {}
    for table, path in files.items():
        frame = pd.read_csv(path, dtype="string", keep_default_na=False, skip_blank_lines=False)
        key = COLUMNS[table][0]
        if tuple(frame.columns) != COLUMNS[table] or not isinstance(frame.index, pd.RangeIndex):
            raise ValueError(f"Invalid model-input columns in {table}")
        if not frame[key].is_unique or not frame.apply(lambda column: column.str.fullmatch(r"\S(?:.*\S)?").fillna(False)).all().all():
            raise ValueError(f"Duplicate key or blank field in {table}")
        result[table] = frame

    def require(check, message):
        if not check:
            raise ValueError(message)

    beds = result["bed_designations"]
    require(set(beds["bed_id"]) == set(core["beds"]["bed_id"]), "Bed designations must cover exactly the bed inventory")
    require(beds["service_level"].isin(("ICU", "Ward")).all(), "Unknown modeled bed service level")
    services = core["beds"].set_index("bed_id")["department_id"].map(core["departments"].set_index("department_id")["department_name"])
    require(beds.loc[beds["service_level"].eq("ICU"), "bed_id"].map(services).isin(ICU_SERVICES).all(), "ICU designation is outside a modeled ICU service")

    catalogue, mapping = result["diagnoses"], result["admission_diagnoses"]
    admissions = core["admissions"].set_index("admission_id")
    require(catalogue["department_id"].isin(core["departments"]["department_id"]).all(), "Orphan diagnosis department")
    require(set(mapping["admission_id"]) == set(admissions.index), "Principal diagnoses must cover exactly the admission cohort")
    require(mapping["diagnosis_code"].isin(catalogue["diagnosis_code"]).all(), "Unknown principal diagnosis")
    actual_dept = mapping["diagnosis_code"].map(catalogue.set_index("diagnosis_code")["department_id"])
    require(actual_dept.eq(mapping["admission_id"].map(admissions["department_id"])).all(), "Principal diagnosis service does not match admission department")

    revenue = result["revenue_recognition"]
    billing = core["billing"].set_index("bill_id")
    require(set(revenue["bill_id"]) == set(billing.index), "Recognition must cover exactly the issued bills")
    bill_admissions = revenue["bill_id"].map(billing["admission_id"])
    recognized = pd.to_datetime(revenue["recognized_at"], format="%Y-%m-%d %H:%M:%S", errors="coerce")
    require(recognized.notna().all() and recognized.eq(bill_admissions.map(admissions["discharged_at"])).all(), "Recognition must occur at discharge")
    adjustment = money_cents(revenue["contractual_adjustment"])
    coverage = revenue["bill_id"].map(money_cents(billing["insurance_covered"]))
    payers = bill_admissions.map(admissions["patient_id"]).map(core["patients"].set_index("patient_id")["payer_type"])
    require(adjustment.eq((coverage * payers.map(ALLOWANCE_PCT) + 50) // 100).all(), "Recognition allowance differs from simulated payer policy")
    require(money_cents(revenue["recognized_revenue"]).eq(revenue["bill_id"].map(money_cents(billing["total_charge"])) - adjustment).all(), "Modeled net recognition does not reconcile")
    return result
