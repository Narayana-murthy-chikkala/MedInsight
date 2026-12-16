# MedInsight portfolio and interview guide

[Project overview](../README.md) · [Executive summary](../reports/executive_summary.md) · [Audit results](../reports/final_audit.md)

## Three résumé bullets

- Built a seeded Python simulation and PostgreSQL ETL for 13 datasets and 143,124 processed records. Removed 500 duplicate appointments and verified an unchanged reload committed zero row writes.
- Authored 43 PostgreSQL analytics queries and a Jupyter notebook that independently reconciled 82 KPI fields across 24 SQL queries and 3,935 grouped values. Used confidence intervals and multiple-testing adjustment to interpret simulated outcomes.
- Developed five interactive Power BI report pages backed by 14 Import tables, 32 active relationships, and 72 model DAX measures. Verified all 47 KPI checks across 240 comparisons in Power BI Desktop.

## Two-minute interview explanation

MedInsight is a hospital operations analytics project I built around a fictional hospital. I wanted to answer questions that come up in an operations meeting. When does admission demand peak? Where do waits build up? How much staffed capacity is actually occupied? I used a seeded Python generator so each finding could be traced back to a reproducible snapshot without patient records.

I cleaned and validated 13 datasets, including admissions, appointments, bed allocations, and billing. PostgreSQL stages the inputs with COPY, checks relationships and time boundaries, and loads everything transactionally. A repeat run on the same snapshot committed zero row writes. I wrote 43 SQL queries and recomputed a subset independently in Python to check the joins, denominators, and time windows.

Two results show why the design matters. Overall bed occupancy was about 66%, but modeled ICU occupancy was about 79% and several departments hit capacity on individual days. That suggests reviewing daily departmental headroom rather than staffing from a hospital average. For 30-day readmission, 1,459 of 14,001 eligible discharges had an unplanned return. The calculation excluded 774 observed discharges whose follow-up window had not closed.

I surfaced those measures in five Power BI pages, then checked the DAX output against local PostgreSQL. All 47 checks passed across 240 comparisons. I’d use the report to propose tests for winter staffing, emergency handoffs, and appointment reminders. The patterns are partly built into the simulation, so I would validate each hypothesis with appropriate real records before making operational or clinical decisions.

## 20 project-specific questions and answers

1. **Why use synthetic data?** It makes the generator, review and demo reproducible without using patient records. It also makes the designed relationships and coverage limits explicit.
2. **How did you verify reproducibility?** I regenerated and cleaned the seed-42 snapshot in a scratch directory and compared SHA-256 hashes for 13 raw and 13 processed CSVs against the existing batch.
3. **How did you distinguish duplicates from repeated visits?** I kept repeat encounters with distinct payloads. For injected appointment copies I compared the canonical payload apart from the row identifier and kept the smallest unambiguous identifier.
4. **How did you handle missing values and outliers?** Optional contact and feedback text remained missing, and cancelled or no-show attendance fields remained structurally null. I flagged valid outliers using outer IQR fences and kept those records.
5. **Why use COPY into staging tables?** COPY loads bulk CSV data efficiently. Staging lets the transaction validate incoming keys and values before inserting or updating live rows.
6. **What makes the load idempotent?** The loader matches rows by key, updates only changed values, and rejects target keys outside the incoming snapshot. A repeat of the same snapshot verified all 143,124 rows and committed zero writes.
7. **What did PostgreSQL enforce beyond primary keys?** Foreign keys and checks enforce data rules, and a GiST exclusion constraint prevents overlapping bed assignments. The loader also verifies the expected relationship between a stay, its bill, and its allocation.
8. **How did you avoid double counting in the department scorecard?** I summarized admissions, appointments, beds, and bills at matching department-period grains before joining them. An encounter identifier does not make those fact tables interchangeable.
9. **Where did window functions help?** LAG gives a prior comparison period, rolling windows smooth admissions across observed periods, and DENSE_RANK ranks departments without gaps after ties.
10. **How did you calculate occupancy?** I clipped and allocated occupied intervals to the observed time window, summed occupied seconds, and divided by staffed bed-seconds. ICU is a subset of designated staffed beds.
11. **What makes a discharge eligible for readmission analysis?** Its full 7- or 30-day horizon must finish before the observation cutoff. A qualifying return is an urgent or emergency admission after discharge within that horizon. Each index discharge contributes at most one event per horizon.
12. **Why can SQL and the raw validator report different readmission counts?** The raw check classifies the next stay. The reporting query looks for the first qualifying unplanned stay within the horizon, so an earlier elective stay does not hide a later qualifying return.
13. **When would you report a median or P90 instead of a mean?** The median describes a typical wait in skewed data and P90 captures the delays most likely to expose bottlenecks. Emergency Medicine had a median of 80 minutes and a P90 of 161.
14. **Why bootstrap by patient?** Repeated discharges for the same person can be correlated. Sampling patient clusters keeps a patient’s records together when estimating uncertainty for the overall readmission rate.
15. **Why use Holm adjustment and one qualifying observation per patient for the contrasts?** Holm addresses the family of three tests. Selecting one qualifying observation per patient reduces repeated-observation dependence within individual contrasts.
16. **How did you interpret the length-of-stay result?** The estimated odds ratio for 10+ days versus shorter stays was 1.010, with a 95% CI of 0.853–1.194. The result provides no clear evidence of an association in that unadjusted comparison, and it does not establish equivalence.
17. **Why a star schema and single-direction relationships in Power BI?** Dimensions such as date and department can filter several facts consistently. Single direction helps avoid ambiguous paths and accidental filtering between unrelated facts.
18. **How did you validate DAX outside the visuals?** The consolidated DAX Query View script compares expected values from live PostgreSQL with actual measures, using exact checks for counts and cents and explicit tolerances for rounded ratios. It also tests grouped contexts and blank values.
19. **What is the difference between billed charges, modeled revenue, and cash?** Billed charges are amounts on bills. Modeled revenue applies a contractual adjustment and recognizes activity at discharge. Cash measures require dated receipts, which the snapshot does not contain.
20. **What action would you prioritize and how would you evaluate it?** I would test the early-morning admission handoff in the simulation. Compare P90 wait, arrivals, staffed capacity, and acuity by shift before and after a defined pilot, then validate the hypothesis on suitable real data before expanding it.
