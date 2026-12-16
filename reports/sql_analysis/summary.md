# MedInsight SQL analysis

The analysis ran against PostgreSQL 19.0 on port 5432 using database `medinsight`. The source matched the nine processed CSVs across 112,858 rows.

The observation window runs from 2024-01-01 up to 2026-01-01 on the simulated hospital clock. 43 of 43 analytical queries passed.

## Significant simulated findings

- **Admissions.** Inpatient starts by calendar year were 7,234 in 2024, 7,766 in 2025.
- **Seasonality.** Winter averaged 24.93 admissions per observed day and summer averaged 16.72.
- **Beds.** Inpatient stays occupied 65.79% of observed staffed bed-hours.
- **Waits.** Median admission wait was 67 minutes. Median wait among completed outpatient visits was 13 minutes.
- **Readmissions.** Unplanned returns occurred after 457 of 14578 eligible discharges by 7 days (3.13%) and 1459 of 14001 by 30 days (10.42%). The 30-day cohort excluded 774 right-censored discharges.
- **Billing.** Bills issued in the window totaled $223,712,517.68 in gross charges. Those bills carry $14,461,432.67 in recorded unpaid patient balances.
- **Satisfaction.** 7,735 surveys had been submitted by cutoff for the in-window admission cohort, with a mean rating of 3.53 out of 5.

## Coverage and interpretation

- ICU utilization, diagnosis-specific outcomes, and net recognized revenue use the supplemental synthetic model when available. The coverage outputs flag earlier snapshots.
- Recognition allocates modeled net charges to discharge dates. Recorded payments are separate, and payer collection dates are unavailable.
- Results describe a single synthetic hospital. They provide no estimate of real-world clinical quality, patient risk, or provider performance.

## Occupancy query performance

Both daily occupancy methods returned identical occupied seconds on every observed day. PostgreSQL measured 6748.0 ms for the reference date-to-allocation join and 460.6 ms for the occupied-day expansion. These are single-run timings on this instance.
