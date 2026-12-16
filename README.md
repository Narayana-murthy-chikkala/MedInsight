# MedInsight

**Hospital operations analytics from reproducible synthetic data**

MedInsight generates a fictional hospital’s activity, checks and loads it into PostgreSQL, reconciles SQL and Python results, and presents the same KPIs in five interactive Power BI pages. It is a portfolio project built with synthetic records. The findings describe the simulation.

[Executive summary](reports/executive_summary.md) · [13 business insights](reports/business_insights.md) · [Final audit](reports/final_audit.md) · [Power BI project](dashboards/MedInsight.pbip) · [Portfolio and interview guide](docs/portfolio.md)

## Business objectives

- Plan for seasonal admissions and identify departments with limited staffed capacity.
- Locate waiting-time bottlenecks and measure missed outpatient slots.
- Compare patient reach, workload, and reported experience with the correct denominators.
- Track unplanned readmissions and distinguish charges, coverage, outstanding balances, and modeled revenue.

## Architecture

~~~mermaid
flowchart LR
    G["Python simulation and Faker"] --> R["13 raw CSVs"]
    R --> C["Validation and cleaning"]
    C --> P["13 processed CSVs"]
    P --> E["Transactional PostgreSQL ETL"]
    E --> DB["medinsight normalized tables"]
    DB --> A["medinsight_analytics views"]
    A --> Q["43 SQL queries and CSV outputs"]
    DB --> N["Python EDA and statistical tests"]
    Q --> N
    A --> S["14 medinsight_powerbi views"]
    S --> M["Power BI Import semantic model"]
    M --> V["Five interactive PBIR pages"]
    Q --> K["KPI reconciliation"]
    N --> K
    M --> K
~~~

| Layer | Tools |
| --- | --- |
| Simulation and cleaning | Python, NumPy, pandas, Faker |
| Storage and ETL | PostgreSQL, SQLAlchemy, psycopg, SQL constraints and indexes |
| Analysis | PostgreSQL SQL, Jupyter, pandas, SciPy, Matplotlib, seaborn |
| Reporting | Power BI Desktop, Power Query M, TMDL, DAX, PBIP and PBIR |
| Verification | pytest, SHA-256 source lineage, SQL reconciliation, DAX Query View |

### Entity relationships

~~~mermaid
erDiagram
    PATIENTS ||--o{ ADMISSIONS : has
    PATIENTS ||--o{ APPOINTMENTS : books
    DEPARTMENTS ||--o{ DOCTORS : assigns
    DEPARTMENTS ||--o{ BEDS : staffs
    DEPARTMENTS ||--o{ ADMISSIONS : admits
    DEPARTMENTS ||--o{ APPOINTMENTS : hosts
    DOCTORS ||--o{ ADMISSIONS : attends
    DOCTORS ||--o{ APPOINTMENTS : consults
    BEDS ||--o{ BED_ALLOCATIONS : receives
    ADMISSIONS ||--|| BED_ALLOCATIONS : uses
    ADMISSIONS ||--|| BILLING : generates
    ADMISSIONS ||--o| FEEDBACK : prompts
    BEDS ||--o| BED_DESIGNATIONS : classifies
    DEPARTMENTS ||--o{ DIAGNOSES : defines
    DIAGNOSES ||--o{ ADMISSION_DIAGNOSES : classifies
    ADMISSIONS ||--o| ADMISSION_DIAGNOSES : records
    BILLING ||--o| REVENUE_RECOGNITION : models
~~~

The database uses patient, encounter, department, clinician and time keys to validate joins and event order. The Power BI model uses 14 Import tables, 32 active single-direction relationships and 72 model DAX measures. Date and department dimensions filter facts, while optional model coverage is exposed separately. [ER diagram with keys](docs/er_diagram.md) · [Star schema and filter paths](docs/power_bi_model.md) · [Relationship manifest](dashboards/relationships.csv) · [DAX catalog](dashboards/measures.dax)

## Data and reproducibility

The default configuration uses seed **42** and observes activity from **2024-01-01** through **2025-12-31**. The exclusive cutoff is **2026-01-01**. Default CSV volumes are shown below.

| Datasets | Grain and default rows |
| --- | --- |
| Patients, departments, doctors, beds | One row per entity. 10,000 patients, 8 departments, 100 doctors, 250 staffed beds |
| Admissions, bed allocations and bills | 15,000 each. One row per stay, bed assignment or bill |
| Appointments | 50,000 raw rows and 49,500 unique scheduled visits after cleaning |
| Feedback | 8,000 synthetic surveys, at most one per admission |
| Modeled inputs | 250 bed designations, 16 diagnostic codes, 15,000 admission diagnoses and 15,000 recognition records |

The simulation starts with empty beds and no prior admission history. It models winter demand, department capacity, 45-minute default bed turnover, case-linked charges, simulated satisfaction, and deliberately injected nulls, duplicates and formatting variants. Cleaning removed exactly 500 appointment copies and published 112,858 core rows. Optional contact and survey blanks remain, and cancelled or no-show visits have structural attendance nulls. The four supplemental files add 30,266 rows, bringing the PostgreSQL snapshot to 143,124 rows.

Admission counts use in-window starts. Follow-up starts at discharge and is eligible only when the full horizon ends before the cutoff. Urgent and emergency returns qualify as unplanned. Some end-of-window discharges, bills, and feedback events fall past the cutoff. Analyses apply the appropriate time boundary and event date for each KPI. [Simulation configuration](config/generation.json) · [Data dictionary](docs/data_dictionary.md)

## KPIs and findings

| KPI | Snapshot result | Interpretation |
| --- | ---: | --- |
| Admissions | 15,000 | 7,766 starts in 2025 versus 7,234 in 2024, up 7.35% |
| Staffed bed occupancy | 65.79% overall and 79.17% ICU | Occupied seconds divided by staffed capacity seconds |
| Median waits | 67 min admission and 13 min completed outpatient | Emergency Medicine admission P90 reached 161 min |
| Unplanned readmissions | 3.13% at 7 days and 10.42% at 30 days | 457 of 14,578 and 1,459 of 14,001 eligible discharges |
| Satisfaction | 3.53/5 | 7,735 eligible responses in the model |
| Modeled net revenue | $198.83M | Discharge-based modeled recognition, with $14.46M in recorded open patient balances reported separately |

Winter arrivals averaged 24.93 admissions per day versus 16.72 in summer. The analysis prioritizes winter staffing scenarios, early-morning admission handoffs, localized ICU capacity, and outpatient slot recovery. Self-pay accounts represented about 65.4% of open patient balances. These patterns suggest what to test in the simulation. They cannot establish real hospital performance or treatment effects. [13 findings and actions](reports/business_insights.md) · [KPI definitions and DAX conventions](docs/power_bi_kpis.md)

### Analytical methods

- **SQL** uses common table expressions, pre-aggregated joins, filtered aggregates, percentiles, LAG, rolling windows, DENSE_RANK, date series, and interval logic. EXPLAIN ANALYZE captures plans for representative department, occupancy, and readmission workloads in the published analytics run. [SQL methods and query catalog](docs/sql_analytics.md)
- **Python** independently recomputes grouped KPIs and compares them with exported SQL results. Inference uses Welch’s t-test, Spearman correlation, Fisher’s exact test, conditional odds ratios, Holm-adjusted p-values, and patient-cluster bootstrap intervals for overall readmissions. The three hypothesis contrasts use an earliest qualifying observation per patient. Valid extremes remain in the data. [Executed notebook](notebooks/exploratory_analysis.ipynb) · [EDA summary](reports/eda_summary.md)
- **DAX** implements ratios on aggregated numerators and denominators, cohort availability checks, complete-period time intelligence, dense department rankings and modeled financial totals. The consolidated Desktop query checks 47 KPIs across 240 comparisons. [KPI validation query](dashboards/validation/kpi_validation.dax)

## Dashboard preview

The Power BI project includes Executive Overview, Patient & Admission Analytics, Hospital Resource Utilization, Waiting Time & Department Performance, and Readmission & Financial Analytics. The report uses reporting-month and department slicers, navigation, cross-filtering, department drill-through, tooltips, and a reusable theme. [Dashboard guide](dashboards/README.md)

![Executive Overview captured in Power BI Desktop after refreshing the synthetic dataset](reports/dashboard_previews/01-executive-overview.png)

All five previews were captured in Power BI Desktop after refreshing from local PostgreSQL. [Executive Overview](reports/dashboard_previews/01-executive-overview.png) · [Patient and Admission Analytics](reports/dashboard_previews/02-patient-admissions.png) · [Resource Utilization](reports/dashboard_previews/03-resource-utilization.png) · [Waiting Time and Department Performance](reports/dashboard_previews/04-waiting-performance.png) · [Readmission and Finance](reports/dashboard_previews/05-readmission-finance.png)

## Run locally

Use Python 3.10 with the pinned dependencies, PostgreSQL with an empty database named `medinsight`, and Power BI Desktop on Windows. The database role needs permissions to create the project schemas and objects. Install `btree_gist` in the database ahead of time if the role cannot install it.

From the project root, create a local environment and copy the connection template. Set the local PostgreSQL user and password in `.env` or supply a PostgreSQL password file through `PGPASSFILE`. Process environment variables take precedence over the file.

~~~powershell
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.txt
Copy-Item .env.example .env
~~~

After configuring the database connection, run the following in order. On Linux or macOS, use `.venv/bin/python` in place of `$py` when running the Python steps. On an existing database, use the same source snapshot. The loader rejects conflicting or extra keys.

~~~powershell
& $py -m medinsight.generate --config config/generation.json
& $py -m medinsight.validate --config config/generation.json
& $py scripts/clean_data.py --config config/generation.json
& $py scripts/load_data.py --config config/generation.json
& $py scripts/run_sql_analysis.py --config config/generation.json
& $py -m scripts.validate_power_bi --config config/generation.json
& $py -m pytest -q
~~~

Run all cells in the EDA notebook with the project Python kernel after the SQL run. To include both PostgreSQL integration tests against the populated local database, set `$env:MEDINSIGHT_TEST_LOCAL='1'` before running pytest. The test transactions roll back their changes. Use the test database settings documented in [the SQL guide](docs/sql_analytics.md) for a disposable server.

In Power BI Desktop, open [MedInsight.pbip](dashboards/MedInsight.pbip), select **Home > Refresh**, and provide PostgreSQL credentials when prompted. Paste [kpi_validation.dax](dashboards/validation/kpi_validation.dax) into **DAX query view** and run the whole script. Expect 47 passing summary rows. [Opening, filtering and validation](dashboards/README.md)

### Interpretation limits

- The simulator intentionally embeds seasonality and some relationships between service, waiting times, stay length, satisfaction, and charges. The unadjusted tests cannot establish causality or clinical performance.
- Survey response is incomplete. Apply coverage and cohort sizes when comparing ratings and modeled diagnoses.
- The Power BI waiting-time heatmap uses calendar weekday and month. SQL and Python use the source timestamps for hourly analysis.
- Revenue is simulated at discharge. Real accounting records, payment dates, insurance receipts, and time-to-cash are outside the available data.

## Repository map

| Path | Contents |
| --- | --- |
| `config/`, `medinsight/`, `scripts/` | Configuration, generation, validation, cleaning and ETL entry points |
| `sql/` | Normalized schema, analysis queries and Power BI view definitions |
| `notebooks/`, `reports/` | Executed analysis, SQL exports, figures, executive summary and audit |
| `dashboards/` | PBIP/PBIR, semantic model, theme, Power Query and DAX |
| `tests/`, `docs/` | Automated checks, data dictionary, technical and interview guides |

