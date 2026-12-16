# Power BI semantic model

The seven fact views use independent grains with conformed dimensions. PostgreSQL exposes them in `medinsight_powerbi`. The [relationship manifest](../dashboards/relationships.csv) is the exact list of active relationships. Dimension keys flow downstream to facts in a single direction. Related fact columns remain independent, even when two facts share an admission or bill identifier.

```mermaid
flowchart LR
    date[Dim Date] --> all[All seven facts]
    dept[Dim Department] --> all
    patient[Dim Patient] --> encounter[Admissions · Appointments · Readmissions · Feedback · Billing · Revenue]
    doctor[Dim Doctor] --> encounter
    diagnosis[Dim Diagnosis] --> clinical[Admissions · Readmissions · Feedback · Billing · Revenue]
    service[Dim Bed Service] --> bed[Bed Days]
    status[Model Status] -. measure checks .-> coverage[Coverage and availability measures]
```

The grouped diagram nodes list facts for readability. The model contains the individual fact tables named below, with no fact-to-fact or dimension-to-dimension relationships.

| Fact | Primary grain | Active date role | Related dimensions beyond Date and Department |
| --- | --- | --- | --- |
| Admissions | One inpatient admission start | Admission day | Patient, Doctor, Diagnosis |
| Appointments | One deduplicated scheduled appointment | Scheduled day | Patient, Doctor |
| Bed Days | One day, department, and designated bed service | Occupancy day | Bed Service |
| Readmissions | One observed index discharge | Index discharge day | Patient, Doctor, index Diagnosis |
| Feedback | One survey observed by cutoff linked to an eligible admission | Admission cohort day | Patient, Doctor, Diagnosis |
| Billing | One bill issued in the window | Bill issuance day | Patient, Doctor, Diagnosis |
| Revenue | One modeled recognition event per bill | Discharge recognition day | Patient, Doctor, Diagnosis |

## Date and context rules

- The date dimension contains one row per calendar date across full calendar years. It includes calendar month and quarter, sortable month identifiers, ISO week and year, local weekday and weekend, and explicit observation, complete-month, and complete-year flags. All active joins use `date` typed values. The integer date key is available for external sorting.
- Admission and appointment dates describe starts and scheduled slots. Readmission and stay metrics use discharge date. The `submitted_date` on feedback is descriptive. Satisfaction coverage uses admission cohort date on both its numerator and denominator. Gross billed and modeled recognized amounts follow distinct dates.
- Patient and doctor filters describe encounters. Bed days carry capacity by service and department. Occupancy measures return blank under patient, doctor, or diagnosis filters. Appointment measures return blank under diagnosis filters. A Bed Service slicer applies only to Bed Days. The cross-fact discharge-per-bed-day measure returns blank with a Bed Service slicer because discharge attribution uses the admitting department.
- `UNSPECIFIED` is an explicit diagnosis dimension member in earlier snapshots. Use the diagnosis-specific measures to gate rates when a diagnostic catalog is unavailable. A department filter uses the fact's service, and roster department is a descriptive doctor field. Use the department dimension for shared department comparisons.
- Avoid averaging percentages from aggregated rows. Use the additive seconds, dollars, events, and eligible discharges in the measures. Count billing and recognition from their respective facts without adding them together. No direct join runs between Admissions and Readmissions, or between Billing and Revenue.

## Modeled supplemental inputs

- **ICU.** The generator designates 16% of beds, rounded with a minimum of one when there are at least four beds, within General Medicine, Cardiology, Neurology, and General Surgery. It reassigns existing allocation intervals inside the same department. High-acuity stays prefer an available ICU-designated bed. Other stays prefer ward beds and can use excess ICU capacity when the ward is full. High-acuity stays use a ward when the simulated ICU is full. The model preserves original admission and discharge times, total staffed capacity, and the turnover buffer. Bed designation is static. Occupancy counts any allocated time in the designated inventory, including overflow.
- **Diagnoses.** One simulation code from the admitting service's catalog is recorded for each admission. Broad service categories are weighted by acuity and admission type. Some short-gap unplanned returns retain the previous code when the service matches. Codes are synthetic labels with the `SIM-` prefix. Keep the code names distinct from official diagnosis classifications and risk adjustment.
- **Recognition.** A single net service revenue event occurs at discharge. The contractual allowance is 12% of the assigned insurer amount for commercial coverage, 22% for public coverage, and zero for self-pay. Allowances round to cents. Net modeled recognition is gross service charges less this allowance, with patient responsibility unchanged. Revenue recognition can occur before the bill date. Cash posting dates, remittances, reversals, and an audited ledger are outside the model.

The enrichment adds four separate normalized CSVs. The nine original CSV layouts remain supported. Legacy snapshots without the supplemental set expose unavailable coverage flags and blank ICU, diagnosis-specific, and recognized revenue measures. Partial supplemental sets and orphaned or inconsistent supplemental rows block loading.
