# SQL analytics and KPI conventions

The catalogue contains 43 PostgreSQL queries. Each query has its business question, KPI definition, calculation, and interpretation in its SQL header. The runner exports a CSV for each query, a run report with row counts and coverage checks, and a summary of the findings.

| Category | Query file | Principal grain |
| --- | --- | --- |
| Admissions | [admissions.sql](../sql/analytics/admissions.sql) | An inpatient admission starting within the reporting window |
| Beds | [beds.sql](../sql/analytics/beds.sql) | Occupied time by local day, or a bed release or completed stay for the relevant KPI |
| Waiting times | [waiting_times.sql](../sql/analytics/waiting_times.sql) | Inpatient admissions or recorded outpatient bookings |
| Department performance | [departments.sql](../sql/analytics/departments.sql) | Department, month, doctor, or survey as defined by each query |
| Readmissions | [readmissions.sql](../sql/analytics/readmissions.sql) | Completed index discharges with full follow-up for the specified horizon |
| Finance | [finance.sql](../sql/analytics/finance.sql) | Bills issued in the reporting window |

## Reporting rules

- The common reporting period includes `start_date` and ends immediately before `observation_cutoff`. The default covers January 1, 2024 through December 31, 2025. Days use the simulated hospital clock. Each analysis uses the timestamp relevant to its process, including admission start, appointment schedule, bed occupancy, discharge, or bill issuance.
- Monthly views include observed days with no events. Growth comparisons that require complete months or years return null for incomplete comparisons. Percentages with zero denominators return null. Shares and multi-day occupancy use summed numerators and denominators.
- Occupancy uses the actual overlap of each allocation with each reporting day, divided by the staffed inventory times the seconds in that day. The bed inventory is assumed staffed throughout because historical bed staffing is unavailable. Intervals are half-open, and allocations crossing midnight or the cutoff contribute only their overlapping time. Unused bed-hours include turnover time and describe time-weighted headroom. Release rates are normalized per 100 staffed bed-days. Turnover gaps use only releases with a subsequent allocation before the cutoff.
- Waiting time for admissions uses admission starts. Outpatient wait metrics use completed appointments. Cancellation and no-show rates normally use all bookings, and the lead-time analysis explicitly uses bookings that remained scheduled for its no-show rate.
- Each index discharge contributes at most once per readmission horizon. A return qualifies when the same patient has an emergency or urgent admission more than zero and at most 7 or 30 days after discharge. An elective return is skipped when finding that first qualifying stay. The entire horizon must end strictly before the exclusive observation cutoff, including for discharges with an already observed event. The 7-day and 30-day denominators therefore differ. Phase 1 instead reported the unplanned classification of the immediate next stay. Rates from these two definitions can differ.
- Satisfaction response coverage uses in-window admission starts discharged before cutoff, with surveys submitted before cutoff. Mean scores and favorable response shares use respondents. Outpatient and inpatient facts are pre-aggregated separately before joining the department scorecard.
- Financial measures use invoice issuance dates. Gross billed charges describe billing activity. Insurance coverage is the assigned insurer share, and outstanding patient amounts equal responsibility less recorded patient payments. Payment dates and recognized revenue are unavailable. The open-balance aging analysis groups recorded balances by the age of the bill at the cutoff.
- ICU utilization, principal-diagnosis readmissions, and net recognition at discharge use the Phase 6 supplemental inputs. These are modeled fields. A legacy snapshot exposes null rates or amounts for features that its supplemental data cannot support. See the [simulation assumptions](power_bi_model.md#modeled-supplemental-inputs).

## Reusable PostgreSQL views

The runner installs the views and a single reporting-period record in the `medinsight_analytics` schema. `medinsight` continues to hold the ETL snapshot. Consumers with read access can connect Power BI to the following views.

| View | Grain and use |
| --- | --- |
| `v_days`, `v_months` | Calendar date and reporting month, including observed month days and full-month flags |
| `v_admission_activity` | One reporting-window inpatient start with demographic and service fields, cutoff-aware billing, and survey data |
| `v_appointment_activity` | One reporting-window outpatient booking with status, lead time, and wait |
| `v_bed_occupancy_daily` | One calendar date and department with occupied, staffed, and unused seconds |
| `v_readmission_index` | One discharge with eligibility and observed return flags for each horizon |
| `v_financial_activity` | One in-window issued bill with payer, department, and patient balance |
| `v_department_monthly` | One reporting month and department with additive encounter, wait, and survey totals |
| `v_admission_facts` | One admission from the loaded snapshot, independent of the reporting period |

For readmission measures, count both the result flag and eligibility at the chosen horizon. For departmental rates across multiple months, sum the additive numerator and denominator before dividing. The reporting-period table should have one row, managed by the runner. Limit write access to the analytics owner when providing Power BI access.

## Verification and plans

The runner first compares the database against the full processed snapshot inside a repeatable-read transaction. It checks calendar coverage, fact grain, billing reconciliation, bed capacity bounds, and matching readmission counts from an independent existence test. A day-to-allocation reference join supplies a second occupancy result for exact daily comparison.

Representative `EXPLAIN (ANALYZE, BUFFERS)` plans are exported with actual row counts, buffer activity, and times. The optimized occupancy view expands each clipped interval across the days it actually occupies, then groups the slices. The reference computes the same seconds by joining every observed day to overlapping allocations. See `summary.md` for measured timings and the JSON plans for operator-level details. The readmission lookup uses the Phase 3 patient and admission-time index; the exported plan shows its use. [PostgreSQL EXPLAIN documentation](https://www.postgresql.org/docs/current/using-explain.html)

PostgreSQL ordered-set percentiles are used for waiting times, length of stay, turnover gaps, and billed treatment charges. Percentiles describe distributions within each reported cohort. [PostgreSQL aggregate functions](https://www.postgresql.org/docs/current/functions-aggregate.html)

All findings describe the generated MedInsight snapshot and are suitable for SQL practice. The dataset supports no inference about real hospitals, clinical quality, or care outcomes.
