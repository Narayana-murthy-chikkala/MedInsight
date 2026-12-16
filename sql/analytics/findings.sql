-- The results from this query furnish the narrative summary. Each statement is descriptive.
WITH annual AS (
    SELECT extract(year FROM admitted_at)::integer AS year, count(*) AS admissions
    FROM medinsight_analytics.v_admission_activity GROUP BY 1
), daily AS (
    SELECT d.calendar_date, count(a.admission_id) AS admissions
    FROM medinsight_analytics.v_days d LEFT JOIN medinsight_analytics.v_admission_activity a ON a.admitted_at::date = d.calendar_date
    GROUP BY d.calendar_date
), wait_stats AS (
    SELECT percentile_cont(0.50) WITHIN GROUP (ORDER BY admission_wait_minutes)::numeric AS admission_median,
           (SELECT percentile_cont(0.50) WITHIN GROUP (ORDER BY wait_minutes)::numeric
            FROM medinsight_analytics.v_appointment_activity WHERE status = 'Completed') AS appointment_median
    FROM medinsight_analytics.v_admission_activity
), readmissions AS (
    SELECT count(*) FILTER (WHERE eligible_7d AND observed_unplanned_7d) AS events_7,
           count(*) FILTER (WHERE eligible_7d) AS base_7,
           count(*) FILTER (WHERE eligible_30d AND observed_unplanned_30d) AS events_30,
           count(*) FILTER (WHERE eligible_30d) AS base_30,
           count(*) FILTER (WHERE censored_30d) AS censored_30
    FROM medinsight_analytics.v_readmission_index
)
SELECT 1 AS position, 'Admissions' AS topic,
       format('Inpatient starts by calendar year were %s.', coalesce(string_agg(format('%s in %s', to_char(admissions, 'FM999,999,999'), year), ', ' ORDER BY year), 'unavailable')) AS evidence
FROM annual
UNION ALL
SELECT 2, 'Seasonality', format('Winter averaged %s admissions per observed day and summer averaged %s.',
       round(avg(admissions) FILTER (WHERE extract(month FROM calendar_date) IN (12, 1, 2)), 2),
       round(avg(admissions) FILTER (WHERE extract(month FROM calendar_date) IN (6, 7, 8)), 2))
FROM daily
UNION ALL
SELECT 3, 'Beds', format('Inpatient stays occupied %s%% of observed staffed bed-hours.', round(100.0 * sum(occupied_seconds) / nullif(sum(capacity_seconds), 0), 2))
FROM medinsight_analytics.v_bed_occupancy_daily
UNION ALL
SELECT 4, 'Waits', format('Median admission wait was %s minutes. Median wait among completed outpatient visits was %s minutes.', admission_median, appointment_median)
FROM wait_stats
UNION ALL
SELECT 5, 'Readmissions', format('Unplanned returns occurred after %s of %s eligible discharges by 7 days (%s%%) and %s of %s by 30 days (%s%%). The 30-day cohort excluded %s right-censored discharges.',
       events_7, base_7, round(100.0 * events_7 / nullif(base_7, 0), 2), events_30, base_30, round(100.0 * events_30 / nullif(base_30, 0), 2), censored_30)
FROM readmissions
UNION ALL
SELECT 6, 'Billing', format('Bills issued in the window totaled $%s in gross charges. Those bills carry $%s in recorded unpaid patient balances.',
       to_char(sum(total_charge), 'FM999,999,999,990.00'), to_char(sum(patient_outstanding), 'FM999,999,999,990.00'))
FROM medinsight_analytics.v_financial_activity
UNION ALL
SELECT 7, 'Satisfaction', format('%s surveys had been submitted by cutoff for the in-window admission cohort, with a mean rating of %s out of 5.',
       to_char(count(rating), 'FM999,999,999'), round(avg(rating), 2))
FROM medinsight_analytics.v_admission_activity WHERE discharged_by_cutoff
ORDER BY position;
