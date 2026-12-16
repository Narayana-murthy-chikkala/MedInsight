# MedInsight | Exploratory and statistical findings

Executed against PostgreSQL 19.0 using `medinsight` on port 5432. The read-only snapshot contained 143,124 records across 13 relations. The observation window runs from 2024-01-01 through 2025-12-31, with an exclusive cutoff of 2026-01-01.

## Operational observations

- **Demand.** The simulation recorded 7,234 admission starts in 2024, 7,766 admission starts in 2025. Winter averaged 24.93 starts per day and summer averaged 16.72. Use that spread to test winter staffing scenarios.
- **Department reach.** General Medicine saw 6,059 distinct patients across inpatient and completed outpatient encounters. Add clinician hours and case weights before comparing workloads.
- **Beds.** Occupied time was 65.79% of staffed bed-hours. Median observed discharge stay was 6.62 days. Review capacity around the observed peaks and include turnaround time in operational planning.
- **Waits.** Median admission and completed outpatient waits were 67 and 13 minutes. Emergency Medicine had the highest admission P90 at 161 minutes. Use the heatmaps and volumes to choose periods for queue review.
- **Readmissions.** Unplanned returns were 457 of 14,578 by 7 days (3.13%, patient-cluster 95% CI 2.85–3.41%) and 1,459 of 14,001 by 30 days (10.42%, CI 9.91–10.95%). The 30-day calculation excluded 774 observed discharges with incomplete follow-up.
- **Billing and satisfaction.** Gross bills issued in the window totaled $223,712,517.68, with $14,461,432.67 in recorded open patient balances. The 7,735 eligible survey responses averaged 3.53/5. Review coverage when interpreting ratings.

## Statistical results

The three contrasts use an earliest qualifying encounter per patient. The intervals are individual 95% intervals and p-values are Holm-adjusted across the tests. The display marks floating-point underflow as <1e-300.

| Contrast | Patients | Effect estimate (95% CI) | Holm p-value |
| --- | ---: | --- | ---: |
| Emergency vs elective wait | 6,764 | Mean difference (min) 48.187 (46.076 to 50.298) | <1e-300 |
| Wait and survey rating | 5,301 | Spearman ρ -0.395 (-0.417 to -0.371) | 4.75e-197 |
| 30-day return, 10+ vs shorter stay | 7,335 | Conditional odds ratio 1.010 (0.853 to 1.194) | 0.899 |

Stay length and gross billed charges had Spearman ρ = 0.77. The simulation uses length of stay in its pricing model. Wait, rating, and readmission associations are unadjusted and cannot establish causal effects or clinical conclusions.

The outlier screen retains all valid extremes. Counts are per metric and can include multiple measurements from the same stay.

| Metric | Values outside outer fences |
| --- | ---: |
| Admission wait (min) | 141 |
| Completed outpatient wait (min) | 338 |
| Observed discharge length of stay (days) | 105 |
| In-window gross bill (USD) | 47 |
| In-window treatment charge (USD) | 31 |

## Reconciliation and limitations

- Python matched 82 KPI fields across 24 Phase 4 queries, covering 3,935 grouped values. Exact count, occupied-second, and cent-level checks matched. Rounded SQL values agreed within their displayed precision.
- Modeled inputs cover 21 designated ICU beds and 16 principal diagnosis codes. ICU occupancy was 79.17%. Modeled net service revenue was $198,826,523.18. Payment timestamps and real accounting records are outside the simulation.
- The figures and tests use a deterministic, simulated hospital. Source design, survey selection, and unmeasured case mix limit interpretation. Validate operational hypotheses on appropriate real records before applying them.

## Figures

- [01 admission trends](figures/01_admission_trends.png)
- [02 patient demographics](figures/02_patient_demographics.png)
- [03 department workloads](figures/03_department_workloads.png)
- [04 beds and length of stay](figures/04_beds_and_length_of_stay.png)
- [05 wait distributions](figures/05_wait_distributions.png)
- [06 wait heatmaps](figures/06_wait_heatmaps.png)
- [07 readmissions](figures/07_readmissions.png)
- [08 billing distributions](figures/08_billing_distributions.png)
- [09 patient satisfaction](figures/09_patient_satisfaction.png)
- [10 correlations and charges](figures/10_correlations_and_charges.png)
