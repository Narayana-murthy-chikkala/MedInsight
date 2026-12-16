# MedInsight Power BI Desktop project

Open the project in Power BI Desktop. Keep `MedInsight.Report` and `MedInsight.SemanticModel` beside the project file. The five report pages live in the PBIR report folder. [MedInsight.pbip](MedInsight.pbip) · [Microsoft PBIR format](https://learn.microsoft.com/en-us/power-bi/developer/projects/projects-report)

## Explore the dashboard

| Page | What to explore |
| --- | --- |
| Executive Overview | Admissions and distinct admitted patients, occupancy, admission waits, readmissions, modeled net revenue and the department scorecard |
| Patient & Admission Analytics | Seasonal demand by year, admissions by type, age and sex, and distinct admitted patients by department |
| Hospital Resource Utilization | Staffed-bed and ICU occupancy, available bed-hours, stay duration, discharges per 100 staffed bed-days and doctor encounters |
| Waiting Time & Department Performance | Clinic wait distribution, weekday-by-month clinic wait heatmap, department comparisons, satisfaction and missed appointments |
| Readmission & Financial Analytics | Eligible 7- and 30-day readmissions by diagnosis, billed treatment, modeled revenue, and assigned insurance coverage and patient balances by payer |

Use the reporting month and department slicers at the top of each page. Select a department mark to cross-filter the other visuals. Hover over a department bar for its snapshot, or right-click the bar and choose **Drill through > Department Detail**. Use **Back to source** to return. In Desktop edit mode, use **Ctrl+click** on the navigation and reset buttons. **Reset filters** clears the slicers on the current page. The monthly admissions title reflects the selected department and period.

The report uses synthetic data. The validated model exposes dates and wait durations, so the wait heatmap groups by weekday and month. Clock-hour analysis requires an hour field. The report uses discharged patients per 100 staffed bed-days as its existing throughput measure. Treatment amounts represent billed charges, and modeled net revenue reflects the project’s discharge recognition rules.

The custom theme is embedded in the project. To reuse it in another report, use **View > Themes > Browse for themes**. [MedInsight.json](MedInsight.Report/StaticResources/RegisteredResources/MedInsight.json)

Phase 7 validation checked 161 PBIR and theme documents against published schemas and resolved field, filter, navigation and tooltip references. All five visible tabs rendered in Power BI Desktop after a PostgreSQL refresh. The consolidated query passed all 47 KPI checks and 240 comparisons in that session.

## Open, refresh, and validate

1. From **File > Open > Browse**, open `dashboards/MedInsight.pbip`. If your Desktop build exposes project-format preview switches, enable Power BI projects and PBIR support under **Options > Preview features**, then restart Desktop.
2. Select **Home > Refresh**. The 14 Import queries use PostgreSQL views in `medinsight_powerbi`, with `PgServer` set to `localhost:5432` and `PgDatabase` set to `medinsight`. When Desktop prompts, choose **Database** authentication and enter your PostgreSQL credentials. If the first refresh stays on **Evaluating** without a sign-in prompt, cancel it and use **Home > Transform data ▾ > Data source settings**. Select `localhost:5432;medinsight`, then **Edit Permissions > Edit > Database**. Save the credentials, close the settings, and retry **Home > Refresh**. Desktop manages those credentials separately from the Python `.env` configuration. [PostgreSQL connector](https://learn.microsoft.com/en-us/power-query/connectors/postgresql)
3. Open **Model view**. The project supplies the explicit date table, the [32 active one-to-many relationships](relationships.csv), and the measure formatting and display folders. Keep auto date/time and automatic relationship detection disabled for this model.
4. Open the [consolidated validation script](validation/kpi_validation.dax) in a text editor and copy the entire file. In Desktop, select **DAX query view** in the left navigation and use **+** to open a query tab. Paste the script, clear any text selection, and select **Run**. [Microsoft DAX query view guide](https://learn.microsoft.com/en-us/power-bi/transform-model/dax-query-view)
5. In the **Result** dropdown, select the first grid for the 47 check summaries. Each should show `PASS` and zero failed comparisons. The second grid shows all 240 individual comparisons for this PostgreSQL snapshot. Filter **Status** to `FAIL` there to identify the metric and context. **Difference** is actual minus expected, in the displayed unit. A blank on just one side or a missing or unexpected context also fails.

### Appointment reconciliation

The [data cleaning report](../data/processed/data_quality_report.json) records 50,000 raw appointments, 500 duplicate appointment payloads removed, and zero invalid appointment records. The retained 49,500 rows match the live appointment view. This breakdown was verified against the raw and processed CSVs and PostgreSQL.

| Status | Original | Duplicate payloads removed | Processed and live view |
| --- | ---: | ---: | ---: |
| Completed | 41,060 | 403 | 40,657 |
| Cancelled | 5,470 | 56 | 5,414 |
| No-show | 3,470 | 41 | 3,429 |
| **Total** | **50,000** | **500** | **49,500** |

### Verification evidence

- [Project metadata and live PostgreSQL checks](../reports/local_postgresql/power_bi_project_metadata.json)
- [Microsoft TMDL deserialization and model-contract checks](../reports/local_postgresql/power_bi_tmdl_validation.json)
- [Local PostgreSQL KPI reference](../reports/local_postgresql/power_bi_validation.json)
- [Power BI Desktop runtime validation after Import](../reports/local_postgresql/power_bi_desktop_runtime.json)

Power BI Desktop 2.161.732.0 imported the local PostgreSQL views. All 14 table counts matched the source and all 47 DAX checks passed. The model definition is portable, and Desktop stores imported rows in a local cache. Refresh when opening the project in a session with an empty cache.

## Reference workflow for rebuilding the model manually

### Prepare the source

1. Set `PGHOST`, `PGPORT`, `PGDATABASE`, and `PGUSER` in the local `.env` or process environment. Supply `PGPASSWORD` or `PGPASSFILE` through the same local mechanism. The expected local server is `localhost:5432` and the database is `medinsight`. Source settings follow [.env.example](../.env.example).
2. Load the processed data, run Phase 4, and install the model views. The model uses the validated Phase 4 reporting-period record. Use a deployment role with schema-creation rights and an import role with `USAGE` on `medinsight_powerbi` and `SELECT` on its views.

```sh
python -m scripts.load_data --config config/generation.json
python -m scripts.run_sql_analysis --config config/generation.json
python -m scripts.validate_power_bi --config config/generation.json
```

3. Check `reports/power_bi_validation.json` and the monthly and department reference CSVs in `reports/`. The JSON records the validated database, and the reference tables show the expected period and department results.

### Import the model

1. In Power BI Desktop, create a blank report and select **Transform data**. Use **New Source > Blank Query**, rename it, open **Advanced Editor**, and paste the matching expression from [power_query.pq](power_query.pq). Each `// Query` block has its own query. Begin with `PgServer`, `PgDatabase`, and `fxMedInsightView`, then create the 14 model tables using their exact names.
2. Use **Database** authentication when prompted and enter the PostgreSQL reader credentials in Power BI's credential dialog. Power BI uses the server and database parameters in M. The Python scripts read `.env` separately. The M transformations preserve source nulls, Date columns, Whole Number keys or counts, and Fixed Decimal currency. Apply the changes in **Import** mode. [PostgreSQL connector](https://learn.microsoft.com/en-us/power-query/connectors/postgresql)
3. In **Options > Current File > Data Load**, turn off relationship autodetection and **Auto date/time**. Remove any auto-created relationships among these queries. In Model view, create the 32 relationships in [relationships.csv](relationships.csv) as active one-to-many relationships with **Single** cross-filter direction from dimension to fact. Keep **Model Status** disconnected. [Star schema guidance](https://learn.microsoft.com/en-us/power-bi/guidance/star-schema)
4. Mark **Dim Date** as the date table using `calendar_date`. Set `year_month` to sort by `year_month_key`, `month_name` by `month_number`, and `weekday_name` by `weekday_number`. Use `month_start` for monthly measure validation and `calendar_year` for annual measures. Hide technical keys and raw fact quantities from report consumers where practical. Keep fact measures visible. [Mark a date table](https://learn.microsoft.com/en-us/power-bi/transform-model/desktop-date-tables)

### Add the measures and verify

1. Open **DAX query view** and paste [measures.dax](measures.dax) into an empty query tab. Select **Run** to check the `DEFINE` block, then **Update model with changes** to add the measures. The CodeLens actions support adding individual nested measures if you prefer a stepwise import. [DAX query view](https://learn.microsoft.com/en-us/power-bi/transform-model/dax-query-view)
2. Use the formats in the [KPI guide](../docs/power_bi_kpis.md). Keep rates and growth as decimal ratios formatted as percentages. Format amounts as USD and retain decimal precision on hour, wait, and length-of-stay summaries.
3. In a second tab run [validation.dax](validation.dax). Compare overall results with `reports/power_bi_validation.json`, the monthly results with `reports/power_bi_monthly_reference.csv`, and the department ranks with `reports/power_bi_department_reference.csv`. The validation report expresses financial checks in cents. Divide by 100 when comparing them with USD measures. Eligible 7-day and 30-day counts use different follow-up windows. Compare diagnosis groups with `reports/sql_analysis/R07_diagnosis_coverage.csv`.
4. Confirm that an unobserved previous period returns blank growth, the first two months return a blank rolling three-month average, and dated cash remains blank. When using a legacy snapshot, check that the model-status labels report unavailable feature coverage. Refresh the 14 imported tables together after each data load.

The Power Query and standalone measure definitions remain available as the sources for the generated semantic model. From the project root, run `python -m scripts.build_power_bi_project --check` to validate it against the live source, or omit `--check` to regenerate the generated model files. Close the project in Desktop before regenerating them.
