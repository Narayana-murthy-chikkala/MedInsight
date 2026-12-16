# MedInsight final audit

The audit ran on 15–16 December 2026 against the existing synthetic snapshot in local PostgreSQL `medinsight` on port 5432. The reporting period covers 2024–2025 with an exclusive cutoff of 2026-01-01.

| Area | Verification and result |
| --- | --- |
| Generation and cleaning | The raw validator passed all 13 datasets. A full regeneration and cleaning in a scratch directory reproduced all 13 raw and all 13 processed CSVs byte for byte. Cleaning removed 500 copied appointments and reported zero invalid records. |
| PostgreSQL | The live repeat ETL verified 112,858 core rows and 30,266 supplemental rows with zero committed writes. Six database integrity checks returned zero violations, including overlap, turnover, missing bill or allocation, and foreign-key checks. |
| Automated tests | All 34 pytest tests passed, including the local PostgreSQL ETL and readmission boundary integration tests. |
| SQL analytics | The live catalogue published 43 queries and passed 17 analytical integrity checks. All 43 CSVs matched the previous local snapshot byte for byte, and six representative plan checks passed. [SQL run report](sql_analysis/analysis_run.json) |
| Python EDA | All 11 notebook code cells completed against local PostgreSQL. Python reconciled 82 KPI fields across 24 Phase 4 queries, covering 3,935 grouped values. The notebook refreshed its ten figures and [EDA summary](eda_summary.md). |
| Power BI model | Microsoft’s serializer verified 14 Import tables, 32 active relationships and 72 exact DAX expressions. The refreshed Desktop model passed all 47 KPI checks across 240 comparisons. Controlled mismatch tests caught a changed number and missing and unexpected month keys. [Consolidated DAX validation](../dashboards/validation/kpi_validation.dax) |
| Dashboard pages | The pre-save report passed schema validation for all 161 documents. After a Desktop save updated some metadata versions, 132 documents passed against published schemas. Microsoft’s public endpoints returned 404 for the schema versions used by 28 files, and one descriptor had no schema reference. Structural checks still passed for 148 visuals, 56 field and measure references, 37 actions and four tooltip links. The Executive and Finance captures show the restored table columns. The Resource Utilization capture shows mean and median length of stay side by side. [Desktop previews](dashboard_previews) |
| Dependencies and repository hygiene | Installed the pinned requirements into a clean Python 3.10 environment, confirmed project imports, and passed `pip check`. A scratch Git repository verified 11 ignore cases and 3 shareable paths. Scans found zero occurrences of the configured local password or credential-bearing PostgreSQL URLs in shareable files. The example leaves its password blank. This workspace has no Git metadata, so the audit cannot assess commit history or a remote repository. |

## Scope and interpretation

- The records, hospital, diagnosis labels, service economics and operating rules are synthetic. Correlations and p-values describe the simulated dataset. Staffing and clinical proposals require validation on suitable real data.
- The raw validator categorizes the next stay. The reporting readmission KPI looks for a qualifying unplanned return within the horizon, even if an earlier elective stay occurs.
- The dashboard uses date-level wait heatmaps. Source timestamps support hourly analysis in SQL and Python. Dated receipts and real accounting records are unavailable.
- Department drill-through and report tooltips were checked through their PBIR bindings in this audit. Their end-to-end activation was outside the final Desktop interaction checks.
- The generator’s byte-for-byte project check flags the Desktop-saved PBIP wrapper. The independent TMDL deserialization, read-only PostgreSQL model checks and all 47 reopened Desktop KPI checks passed.

## Evidence and reproducibility

[Configuration](../config/generation.json) · [Data dictionary](../docs/data_dictionary.md) · [Local database verification](local_postgresql/comparison.json) · [Executed notebook](../notebooks/exploratory_analysis.ipynb) · [Dashboard guide](../dashboards/README.md)
