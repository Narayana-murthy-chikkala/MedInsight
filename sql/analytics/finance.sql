-- query F01_monthly_billed_charges
-- question How do gross billed charges and their monthly trend change across the window?
-- kpi Gross charges by bill month, month-over-month growth, and three-month rolling mean of full months.
-- logic Aggregate by bill issuance, join the month spine, and apply LAG and a trailing window.
-- interpretation Gross billed charges are a billing activity measure. Recognized revenue and dated cash collections are unavailable.
WITH by_month AS (
    SELECT date_trunc('month', billed_at)::date AS month_start, count(*) AS bills, sum(total_charge) AS charges
    FROM medinsight_analytics.v_financial_activity GROUP BY 1
), volume AS (
    SELECT calendar.month_start, calendar.full_month, coalesce(b.bills, 0) AS bills, coalesce(b.charges, 0) AS charges
    FROM medinsight_analytics.v_months calendar LEFT JOIN by_month b USING (month_start)
), trending AS (
    SELECT *, lag(charges) OVER (ORDER BY month_start) AS prior_charges,
           lag(full_month) OVER (ORDER BY month_start) AS prior_full_month,
           avg(charges) OVER rolling_window AS trailing_mean, count(*) FILTER (WHERE full_month) OVER rolling_window AS full_months
    FROM volume WINDOW rolling_window AS (ORDER BY month_start ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)
)
SELECT month_start, bills, charges AS gross_billed_usd, full_month,
       CASE WHEN full_month AND prior_full_month THEN round(100.0 * (charges - prior_charges) / nullif(prior_charges, 0), 2) END AS mom_growth_pct,
       CASE WHEN full_months = 3 THEN round(trailing_mean, 2) END AS trailing_3mo_billed_usd
FROM trending ORDER BY month_start;

-- query F02_yearly_billing_mix
-- question How do yearly billed charges break down into room, treatment, medications, and diagnostics?
-- kpi Component totals, annual gross charges, and gross charges per issued bill.
-- logic Sum the reconciled billing components once per issued bill year.
-- interpretation The annual totals use bill time and can include charges from earlier admission cohorts.
SELECT extract(year FROM billed_at)::integer AS bill_year, count(*) AS bills,
       sum(room_charge) AS room_usd, sum(treatment_charge) AS treatment_usd,
       sum(medication_charge) AS medication_usd, sum(diagnostics_charge) AS diagnostics_usd,
       sum(total_charge) AS gross_billed_usd, round(avg(total_charge), 2) AS gross_per_bill_usd
FROM medinsight_analytics.v_financial_activity GROUP BY 1 ORDER BY bill_year;

-- query F03_treatment_charges_by_department
-- question Which departments have the greatest treatment charges per bill and highest treatment shares?
-- kpi Median and 90th percentile treatment charge and treatment dollars as a percentage of total billed charges.
-- logic Group by billing department and apply percentiles to the individual bill amounts.
-- interpretation A high treatment share can reflect a different mix of room charges, procedures, or acuity.
SELECT department_name, count(*) AS bills, sum(treatment_charge) AS treatment_billed_usd,
       round(percentile_cont(0.50) WITHIN GROUP (ORDER BY treatment_charge)::numeric, 2) AS median_treatment_usd,
       round(percentile_cont(0.90) WITHIN GROUP (ORDER BY treatment_charge)::numeric, 2) AS p90_treatment_usd,
       round(100.0 * sum(treatment_charge) / nullif(sum(total_charge), 0), 2) AS treatment_share_of_gross_pct
FROM medinsight_analytics.v_financial_activity GROUP BY department_name ORDER BY median_treatment_usd DESC, department_name;

-- query F04_insurance_coverage_by_payer
-- question How much of billed charges is covered by insurance for each payer category?
-- kpi Covered dollars, patient responsibility, and covered dollars divided by gross billed dollars.
-- logic Join bills to the patient's payer type and aggregate dollar totals before taking the ratio.
-- interpretation A coverage amount is an assigned payer share and does not document insurer cash received.
SELECT payer_type, count(*) AS bills, sum(total_charge) AS gross_billed_usd,
       sum(insurance_covered) AS covered_usd, sum(patient_responsibility) AS patient_responsibility_usd,
       round(100.0 * sum(insurance_covered) / nullif(sum(total_charge), 0), 2) AS covered_share_pct
FROM medinsight_analytics.v_financial_activity GROUP BY payer_type ORDER BY payer_type;

-- query F05_open_patient_balances
-- question What patient amounts remain outstanding across payer and payment-status groups?
-- kpi Outstanding patient dollars and percentage of issued bills with a positive patient balance.
-- logic Subtract patient-paid amounts from patient responsibility and group by payer and payment status.
-- interpretation Outstanding balances exclude the assigned insurance portion and use the recorded payment status.
SELECT payer_type, payment_status, count(*) AS bills,
       count(*) FILTER (WHERE patient_outstanding > 0) AS bills_with_patient_balance,
       sum(patient_responsibility) AS patient_responsibility_usd, sum(patient_paid) AS recorded_patient_paid_usd,
       sum(patient_outstanding) AS patient_outstanding_usd,
       round(100.0 * count(*) FILTER (WHERE patient_outstanding > 0) / count(*), 2) AS bills_with_balance_pct
FROM medinsight_analytics.v_financial_activity GROUP BY payer_type, payment_status
ORDER BY patient_outstanding_usd DESC, payer_type, payment_status;

-- query F06_department_billing_concentration
-- question How concentrated are billing activity and patient balances across departments?
-- kpi Department share of gross charges, recorded patient collection percentage, and charge rank.
-- logic Aggregate bills by department before computing the window total and dense rank.
-- interpretation The collection percentage is recorded patient payments divided by patient responsibility for the included bills.
WITH department AS (
    SELECT department_id, department_name, count(*) AS bills, sum(total_charge) AS gross_billed_usd,
           sum(patient_paid) AS paid_usd, sum(patient_responsibility) AS responsibility_usd,
           sum(patient_outstanding) AS patient_outstanding_usd
    FROM medinsight_analytics.v_financial_activity GROUP BY department_id, department_name
)
SELECT department_id, department_name, bills, gross_billed_usd, patient_outstanding_usd,
       round(100.0 * gross_billed_usd / nullif(sum(gross_billed_usd) OVER (), 0), 2) AS gross_billed_share_pct,
       round(100.0 * paid_usd / nullif(responsibility_usd, 0), 2) AS recorded_patient_collection_pct,
       dense_rank() OVER (ORDER BY gross_billed_usd DESC) AS charge_rank
FROM department ORDER BY charge_rank, department_id;

-- query F07_open_balances_by_bill_age
-- question How old are the bills associated with recorded open patient balances?
-- kpi Count of open bills and recorded outstanding dollars by age of the bill at the reporting cutoff.
-- logic Bucket bill age relative to the cutoff and aggregate only positive recorded balances.
-- interpretation Bill age is observable, but payment event timestamps are unavailable for historical receivables reconstruction.
WITH aged AS (
    SELECT patient_outstanding, CASE WHEN bill_age_days_at_cutoff <= 30 THEN '01 1–30 days'
                                    WHEN bill_age_days_at_cutoff <= 60 THEN '02 31–60 days'
                                    WHEN bill_age_days_at_cutoff <= 90 THEN '03 61–90 days' ELSE '04 91+ days' END AS age_band
    FROM medinsight_analytics.v_financial_activity WHERE patient_outstanding > 0
)
SELECT age_band, count(*) AS bills_with_balance, sum(patient_outstanding) AS patient_outstanding_usd,
       round(100.0 * sum(patient_outstanding) / sum(sum(patient_outstanding)) OVER (), 2) AS open_balance_share_pct
FROM aged GROUP BY age_band ORDER BY age_band;

-- query F08_modeled_recognized_revenue
-- question What is the simulated net service revenue recognized at discharge by month?
-- kpi Gross service charges less contractual insurer allowances, grouped by recognition month.
-- logic Join discharge-based recognition events to the reporting calendar, keeping unavailable values null.
-- interpretation Recognition is a simulated convention. Recorded payments and insurance receipts have separate meanings.
SELECT m.month_start, CASE WHEN c.revenue_supported THEN count(r.bill_id) END AS recognized_events,
       CASE WHEN c.revenue_supported THEN coalesce(sum(r.total_charge), 0) END AS gross_service_usd,
       CASE WHEN c.revenue_supported THEN coalesce(sum(r.contractual_adjustment), 0) END AS contractual_adjustment_usd,
       CASE WHEN c.revenue_supported THEN coalesce(sum(r.recognized_revenue), 0) END AS modeled_recognized_revenue_usd,
       CASE WHEN c.revenue_supported THEN 'modeled' ELSE 'recognition_unavailable' END AS coverage_status
FROM medinsight_analytics.v_months m CROSS JOIN medinsight_analytics.v_model_coverage c
LEFT JOIN medinsight_analytics.v_recognized_revenue_activity r ON date_trunc('month', r.recognized_at)::date = m.month_start
GROUP BY m.month_start, c.revenue_supported ORDER BY m.month_start;
