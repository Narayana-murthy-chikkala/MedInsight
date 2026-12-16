# MedInsight executive summary

MedInsight traces synthetic hospital activity from reproducible source files to PostgreSQL, statistical analysis, and five interactive Power BI pages. The 2024–2025 window contains 15,000 admission starts, 49,500 distinct scheduled appointments after cleaning, and 250 staffed beds. These figures describe a fictional hospital.

| Priority | Evidence | Proposed next action |
| --- | --- | --- |
| Plan for winter and localized capacity pressure | Winter averaged 24.93 admissions per day versus 16.72 in summer. ICU occupancy was 79.17% and three departments reached 100% on at least one day. | Simulate a flexible winter roster and ICU overflow coverage. Watch daily occupancy, days at capacity, and P90 waits by department. [Demand](sql_analysis/A03_seasonal_demand.csv) · [Headroom](sql_analysis/B04_department_capacity_headroom.csv) · [ICU](sql_analysis/B07_icu_coverage.csv) |
| Reduce access delays and missed slots | Emergency Medicine had a 161-minute admission P90. General Medicine recorded 715 no-shows and saw 6,059 distinct patients across included encounters. | Review emergency intake and bed-assignment handoffs. Test appointment reminders or backfill in General Medicine and track recovered slots. [Admission waits](sql_analysis/W01_admission_wait_by_department.csv) · [Missed appointments](sql_analysis/W05_cancellation_and_no_show_by_department.csv) · [Reach](sql_analysis/D02_department_patient_reach.csv) |
| Keep readmission cohorts comparable | The 30-day rate was 10.42% (1,459 of 14,001). Another 774 observed discharges lacked full follow-up. The tested stay-length contrast provided no clear evidence of a difference. | Publish denominator and censoring counts by cohort. Include acuity and case mix in further analyses. [Readmissions](sql_analysis/R01_unplanned_readmission_overall.csv) · [Statistical findings](eda_summary.md) |
| Separate revenue recognition from patient follow-up | Modeled net recognition was $198.83M. Self-pay held $9.46M of $14.46M in open patient balances. | Reconcile discharge-based recognition, assigned coverage, and open balances as separate measures. Add payment events before building a cash dashboard. [Modeled revenue](sql_analysis/F08_modeled_recognized_revenue.csv) · [Open balances](sql_analysis/F05_open_patient_balances.csv) |

The simulation intentionally embeds seasonal demand and some relationships among waits, stays, charges, and ratings. Before making real staffing, clinical, or financial decisions, validate the hypotheses on appropriately governed records, review case mix and survey coverage, and define outcome measures with the operating teams.

[All 13 findings and actions](business_insights.md) · [Final audit](final_audit.md) · [Dashboard guide](../dashboards/README.md)
