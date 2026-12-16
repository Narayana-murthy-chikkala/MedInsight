# MedInsight data dictionary

All records are synthetic. CSVs are UTF-8 with header rows. Identifiers and codes are text. Dates use `YYYY-MM-DD` and timestamps use `YYYY-MM-DD HH:MM:SS` on a single simulated hospital clock. Intervals use an inclusive start and exclusive end. Money is in USD with two decimal places. Empty fields represent nulls. The types below are logical types suitable for a later PostgreSQL schema.

**PK** means primary key. **FK** means foreign key. Fields are required unless marked nullable. The dirty columns retain their existing types in the raw files.

The table definitions below describe the shared raw and processed columns. The [processed data section](#processed-data-phase-2) lists changes in cleaning behavior and additional columns.

## `patients.csv`

One row per synthetic patient.

| Column | Type | Definition |
| --- | --- | --- |
| `patient_id` | text | PK. Synthetic patient identifier. |
| `full_name` | text | Faker-generated display name. Names can repeat. |
| `date_of_birth` | date | Simulated date of birth. |
| `sex` | text | Synthetic category `F`, `M`, or `X`. |
| `city` | text | Simulated residence city. Some values are lowercase or padded with spaces. |
| `email` | text, nullable | Placeholder address in the `example.invalid` domain. Intentional blanks. |
| `phone` | text, nullable | Placeholder phone string. Intentional blanks. |
| `payer_type` | text | `Commercial`, `Public`, or `Self-pay`. |

## `departments.csv`

One row per department. The eight departments are Emergency Medicine, General Medicine, Cardiology, Orthopedics, Pediatrics, Neurology, General Surgery, and Oncology.

| Column | Type | Definition |
| --- | --- | --- |
| `department_id` | text | PK. Department identifier. |
| `department_name` | text | Unique department name. |

## `doctors.csv`

One row per doctor. Each doctor belongs to one department.

| Column | Type | Definition |
| --- | --- | --- |
| `doctor_id` | text | PK. Doctor identifier. |
| `department_id` | text | FK to `departments.department_id`. |
| `full_name` | text | Faker-generated doctor name. |
| `years_experience` | integer | Simulated completed years of experience, 2–36. |

## `beds.csv`

One row per staffed bed. Each bed belongs to one department.

| Column | Type | Definition |
| --- | --- | --- |
| `bed_id` | text | PK. Bed identifier. |
| `department_id` | text | FK to `departments.department_id`. |
| `ward_name` | text | Synthetic ward label for the department. |
| `bed_type` | text | `Observation`, `Medical`, `Telemetry`, `Surgical`, or `Pediatric`. |

## `admissions.csv`

One row per inpatient stay. Patients may have multiple admissions. The attending doctor's department matches the admitting department.

| Column | Type | Definition |
| --- | --- | --- |
| `admission_id` | text | PK. Inpatient stay identifier. |
| `patient_id` | text | FK to `patients.patient_id`. |
| `department_id` | text | FK to `departments.department_id`. Admitting department. |
| `doctor_id` | text | FK to `doctors.doctor_id`. Attending doctor. |
| `admission_type` | text | `Emergency`, `Urgent`, or `Elective`. The first two represent unplanned stays. |
| `acuity` | text | Simulated severity of `Low`, `Moderate`, or `High`. |
| `arrival_at` | timestamp | Arrival before inpatient admission. |
| `admitted_at` | timestamp | Start of the inpatient stay. This timestamp determines the reporting period. |
| `discharged_at` | timestamp | End of the inpatient stay. |
| `admission_wait_minutes` | integer | Whole minutes between `arrival_at` and `admitted_at`. |
| `discharge_disposition` | text | `Home`, `Home with support`, or `Rehabilitation`. |

For a complete 30-day observation period, require `discharged_at` plus 30 days to precede the exclusive observation cutoff. Use the patient's next inpatient admission to measure the gap from discharge. Admissions outside the simulated hospital are outside coverage. See the [reporting and readmission rules](../README.md#reporting-and-readmission-coverage).

## `appointments.csv`

One raw row per recorded outpatient booking. The doctor belongs to the appointment department. Intentional copies share every column except `appointment_id`.

| Column | Type | Definition |
| --- | --- | --- |
| `appointment_id` | text | PK. Unique raw booking row identifier. |
| `patient_id` | text | FK to `patients.patient_id`. |
| `department_id` | text | FK to `departments.department_id`. Visiting department. |
| `doctor_id` | text | FK to `doctors.doctor_id`. Scheduled clinician. |
| `appointment_type` | text | `New visit`, `Follow-up`, or `Procedure`. |
| `booking_channel` | text | `Online`, `Phone`, or `Referral`. |
| `status` | text | `Completed`, `Cancelled`, or `No-show`. |
| `booked_at` | timestamp | When the appointment was booked. |
| `scheduled_at` | timestamp | Planned appointment start. This timestamp determines the reporting period. |
| `check_in_at` | timestamp, nullable | Patient arrival, populated for completed visits. |
| `consultation_start_at` | timestamp, nullable | Start of a completed consultation. |
| `consultation_end_at` | timestamp, nullable | End of a completed consultation. |
| `wait_minutes` | integer, nullable | Whole minutes from check-in through consultation start, populated for completed visits. |

## `bed_allocations.csv`

One bed interval per admission. The bed belongs to the admitting department. Each bed's intervals are disjoint with a configurable turnover buffer between them.

| Column | Type | Definition |
| --- | --- | --- |
| `allocation_id` | text | PK. Bed allocation identifier. |
| `admission_id` | text | Unique FK to `admissions.admission_id`. |
| `bed_id` | text | FK to `beds.bed_id`. |
| `allocated_at` | timestamp | Bed occupancy starts at admission. |
| `released_at` | timestamp | Bed occupancy ends at discharge. |

## `billing.csv`

One bill per admission. Charges and payer coverage reconcile to the cent. `patient_responsibility` includes any outstanding patient balance.

| Column | Type | Definition |
| --- | --- | --- |
| `bill_id` | text | PK. Bill identifier. |
| `admission_id` | text | Unique FK to `admissions.admission_id`. |
| `billed_at` | timestamp | Time of bill issuance after discharge. |
| `currency` | text | `USD`. |
| `room_charge` | decimal | Charge based on occupied time and department rate, with a one-day minimum. |
| `treatment_charge` | decimal | Charge for treatment and procedures within the stay. |
| `medication_charge` | decimal | Charge for medications. |
| `diagnostics_charge` | decimal | Charge for tests and diagnostics. |
| `total_charge` | decimal | Sum of room, treatment, medication, and diagnostics charges. |
| `insurance_covered` | decimal | Insurer's share. Zero for self-pay stays. |
| `patient_responsibility` | decimal | Total charge less insurance coverage. |
| `patient_paid` | decimal | Simulated amount paid by the patient. |
| `payment_status` | text | `Paid` for the full patient share, `Partial` for a positive amount below that share, or `Outstanding` for no patient payment. |

## `feedback.csv`

One survey per sampled inpatient stay, submitted after discharge.

| Column | Type | Definition |
| --- | --- | --- |
| `feedback_id` | text | PK. Survey response identifier. |
| `admission_id` | text | Unique FK to `admissions.admission_id`. |
| `submitted_at` | timestamp | Simulated survey submission time after discharge. |
| `rating` | integer | Overall satisfaction from 1 (very dissatisfied) to 5 (very satisfied). |
| `submission_channel` | text | `Email`, `SMS`, `Phone`, or `Patient portal`. Some values are lowercase or padded with spaces. |
| `comments` | text, nullable | Short synthetic comment drawn from rating-specific templates. Intentional blanks. |

## Processed data (Phase 2)

`data/processed/` contains the same nine tables. Column names use `snake_case`, canonical categorical labels retain their case as shown above, and primary and foreign key columns are text. Timestamp values are expressed on the same simulated hospital clock, with second precision. The cleaner accepts year-first dates separated by hyphens or slashes and times with a space or `T` separator. Monetary fields use exact cents during validation and export as USD decimal strings with two places. Empty CSV cells represent nulls.

| Table | Column | Type | Processed definition |
| --- | --- | --- | --- |
| `patients` | `city` | text | Canonical city spellings with surrounding spaces removed. |
| `patients` | `email`, `phone` | text, nullable | Source contact values when available. |
| `admissions` | `admission_wait_minutes` | integer | Recalculated from arrival to admission, rounded to the nearest minute. |
| `admissions` | `length_of_stay_days` | decimal | Elapsed time from admission through discharge divided by 86,400 seconds, rounded to six decimal places. |
| `admissions` | `age_at_admission_years` | integer | Completed calendar years on the admission date, using the patient's date of birth. Encounter ages should fall within 0–125 years. |
| `appointments` | `wait_minutes` | integer, nullable | Recalculated from check-in through consultation start, rounded to the nearest minute for completed visits. |
| `appointments` | `consultation_duration_minutes` | decimal, nullable | Elapsed consultation time in minutes, rounded to six decimal places. Present for completed visits. |
| `bed_allocations` | `allocation_duration_hours` | decimal | Elapsed hours between allocation and release, rounded to six decimal places. |
| `feedback` | `submission_channel` | text | Canonical `Email`, `SMS`, `Phone`, or `Patient portal`. |
| `feedback` | `comments` | text, nullable | Source comment when available. |

Wait values exactly halfway between whole minutes round to the nearest even minute. A duplicated appointment payload keeps the smallest appointment ID after standardization. Bed allocations, bills, and feedback preserve their admission join keys. Readmission analysis continues to use `patient_id`, `admitted_at`, and `discharged_at` with the observation cutoff from the generation configuration.

## PostgreSQL (Phase 3)

The nine processed tables map directly to relations in the `medinsight` schema. Each identifier keeps the same text value as its CSV counterpart. The [entity relationship diagram](er_diagram.md) shows the join keys and expected cardinality.

| Fields | PostgreSQL type |
| --- | --- |
| IDs, names, categorical labels, contact values, and survey comments | `text` |
| `date_of_birth` | `date` |
| Event timestamps | `timestamp(0) without time zone`, on the hospital clock |
| `years_experience`, `age_at_admission_years`, and `rating` | `smallint` |
| `admission_wait_minutes` and `wait_minutes` | `integer` |
| `length_of_stay_days`, `allocation_duration_hours`, and `consultation_duration_minutes` | `numeric(15,6)` |
| USD charge, coverage, responsibility, and payment fields | `numeric(15,2)` |

Primary, foreign, and unique keys enforce row identity and relationships. The composite doctor/department foreign keys enforce department agreement. Check constraints enforce categories, attendance nullability, chronology, payment balances, and rating ranges. GiST exclusions use half-open time ranges to enforce bed and encounter non-overlap. The database uses the `btree_gist` extension for these constraints. [PostgreSQL range types and exclusion constraints](https://www.postgresql.org/docs/current/rangetypes.html#RANGETYPES-CONSTRAINT)

The loader validates every processed field, including recalculated durations, waits, and ages. It checks mandatory allocation and billing coverage, admission-to-bed department and timestamp alignment, configured turnover, the order of billing and feedback events, and overlaps between inpatient and outpatient encounters. The `admission_id` keys on the three child tables support admission joins. Secondary indexes support patient chronology, department schedules, doctor assignments, and bed history.

| View | Grain | Fields provided |
| --- | --- | --- |
| `medinsight.v_admission_details` | One row per admission | Department, encounter timeline, waiting time, stay, allocated bed, payer type, total charge, and optional survey rating |
| `medinsight.v_appointment_details` | One row per appointment | Department, status, booking and visit timestamps, wait, and consultation duration |
| `medinsight.v_bed_occupancy_intervals` | One row per allocation | Bed, ward, department, occupancy interval, and duration |

## Analytics (Phase 4)

The `medinsight_analytics` schema provides reporting-window views for admissions, appointments, bills, staffing capacity, department activity, and readmission index discharges. The [analytics guide](sql_analytics.md#reusable-postgresql-views) defines each view's grain, KPI denominators, and coverage rules. The supplemental Phase 6 inputs extend the reporting views. Payment timestamps remain unavailable.

## Supplemental synthetic inputs (Phase 6)

| Table | Grain and fields |
| --- | --- |
| `bed_designations` | One row per `bed_id` (text PK and FK to `beds`). `service_level` is `ICU` or `Ward`. Staffing designation is fixed for the scenario. |
| `diagnoses` | One row per synthetic `diagnosis_code` (text PK with `SIM-` prefix), with `diagnosis_name` and the eligible service `department_id` (FK to `departments`). |
| `admission_diagnoses` | One principal diagnosis per `admission_id` (text PK and FK to `admissions`), with a `diagnosis_code` (FK to `diagnoses`) whose service matches the index admission. |
| `revenue_recognition` | One row per `bill_id` (text PK and FK to `billing`). `recognized_at` uses `timestamp(0)` on the hospital clock at discharge. `contractual_adjustment` and `recognized_revenue` are nonnegative `numeric(15,2)` USD amounts. |

The [Power BI model guide](power_bi_model.md#modeled-supplemental-inputs) documents ICU bed assignment, principal diagnosis, and net recognition assumptions. The four supplemental tables publish together. Earlier snapshots support the nine original relations and report supplemental measures as unavailable.
