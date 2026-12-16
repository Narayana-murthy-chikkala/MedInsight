-- query R01_unplanned_readmission_overall
-- question What share of eligible discharges are followed by an unplanned inpatient return within 7 or 30 days?
-- kpi Index discharges with a qualifying return divided by discharges with full follow-up at that horizon.
-- logic Count each index discharge once per horizon and exclude right-censored discharges from both numerator and denominator.
-- interpretation An elective return neither qualifies nor hides a later urgent or emergency return in the window.
SELECT h.horizon_days, count(*) AS index_discharges, count(*) FILTER (WHERE eligible) AS eligible_discharges,
       count(*) FILTER (WHERE NOT eligible) AS right_censored_discharges,
       count(*) FILTER (WHERE eligible AND returned) AS unplanned_readmissions,
       round(100.0 * count(*) FILTER (WHERE eligible AND returned) / nullif(count(*) FILTER (WHERE eligible), 0), 2) AS readmission_pct
FROM medinsight_analytics.v_readmission_index r
CROSS JOIN LATERAL (VALUES (7, eligible_7d, observed_unplanned_7d), (30, eligible_30d, observed_unplanned_30d)) h(horizon_days, eligible, returned)
GROUP BY h.horizon_days ORDER BY h.horizon_days;

-- query R02_readmission_by_discharge_month
-- question How do observed 7-day and 30-day readmission rates vary by discharge month?
-- kpi Horizon-specific follow-up coverage, qualifying discharges, and rate within each calendar month.
-- logic Use the discharge date to establish cohorts and the calendar to show months with zero eligible discharges.
-- interpretation Late-window cohorts have fewer fully observed discharges, so compare coverage alongside rates.
WITH monthly AS (
    SELECT date_trunc('month', discharged_at)::date AS month_start, count(*) AS discharges,
           count(*) FILTER (WHERE eligible_7d) AS eligible_7d, count(*) FILTER (WHERE eligible_30d) AS eligible_30d,
           count(*) FILTER (WHERE eligible_7d AND observed_unplanned_7d) AS events_7d,
           count(*) FILTER (WHERE eligible_30d AND observed_unplanned_30d) AS events_30d
    FROM medinsight_analytics.v_readmission_index GROUP BY 1
)
SELECT calendar.month_start, coalesce(discharges, 0) AS discharges,
       coalesce(eligible_7d, 0) AS eligible_7d, coalesce(events_7d, 0) AS events_7d,
       round(100.0 * events_7d / nullif(eligible_7d, 0), 2) AS rate_7d_pct,
       coalesce(eligible_30d, 0) AS eligible_30d, coalesce(events_30d, 0) AS events_30d,
       round(100.0 * events_30d / nullif(eligible_30d, 0), 2) AS rate_30d_pct
FROM medinsight_analytics.v_months calendar LEFT JOIN monthly USING (month_start) ORDER BY month_start;

-- query R03_readmission_by_department_and_acuity
-- question Which admitting departments and acuity groups show higher observed 30-day returns?
-- kpi Unplanned 30-day returns per eligible index discharge in each department and acuity group.
-- logic Attribute each outcome to the department and acuity of the index stay.
-- interpretation Small denominators and case-mix differences limit comparison of unadjusted department rates.
SELECT department_name, acuity, count(*) AS eligible_discharges,
       count(*) FILTER (WHERE observed_unplanned_30d) AS unplanned_readmissions,
       round(100.0 * count(*) FILTER (WHERE observed_unplanned_30d) / count(*), 2) AS readmission_30d_pct
FROM medinsight_analytics.v_readmission_index WHERE eligible_30d
GROUP BY department_name, acuity ORDER BY department_name, acuity;

-- query R04_readmission_demographics
-- question How do observed short- and longer-horizon returns differ by age and sex?
-- kpi Rates among fully observed discharges at each horizon, stratified by index age band and sex.
-- logic Group the index cohort and use conditional aggregation for separate 7-day and 30-day denominators.
-- interpretation Each cell describes stays rather than distinct patients and may contain multiple stays by one patient.
SELECT age_band, sex, count(*) FILTER (WHERE eligible_7d) AS eligible_7d,
       count(*) FILTER (WHERE eligible_7d AND observed_unplanned_7d) AS events_7d,
       round(100.0 * count(*) FILTER (WHERE eligible_7d AND observed_unplanned_7d) / nullif(count(*) FILTER (WHERE eligible_7d), 0), 2) AS rate_7d_pct,
       count(*) FILTER (WHERE eligible_30d) AS eligible_30d,
       count(*) FILTER (WHERE eligible_30d AND observed_unplanned_30d) AS events_30d,
       round(100.0 * count(*) FILTER (WHERE eligible_30d AND observed_unplanned_30d) / nullif(count(*) FILTER (WHERE eligible_30d), 0), 2) AS rate_30d_pct
FROM medinsight_analytics.v_readmission_index GROUP BY age_band, sex ORDER BY age_band, sex;

-- query R05_readmission_by_length_of_stay
-- question How are 30-day unplanned returns distributed across index stay lengths?
-- kpi Eligible index stays and 30-day readmission rate within length-of-stay bands.
-- logic Bucket the index stay by elapsed days and restrict to complete 30-day follow-up.
-- interpretation Differences are descriptive and may reflect patient mix and the underlying simulation.
WITH cohort AS (
    SELECT observed_unplanned_30d,
           CASE WHEN length_of_stay_days < 2 THEN '01 Under 2 days' WHEN length_of_stay_days < 5 THEN '02 2–<5 days'
                WHEN length_of_stay_days < 10 THEN '03 5–<10 days' WHEN length_of_stay_days < 20 THEN '04 10–<20 days'
                ELSE '05 20+ days' END AS stay_band
    FROM medinsight_analytics.v_readmission_index WHERE eligible_30d
)
SELECT stay_band, count(*) AS eligible_discharges, count(*) FILTER (WHERE observed_unplanned_30d) AS unplanned_readmissions,
       round(100.0 * count(*) FILTER (WHERE observed_unplanned_30d) / count(*), 2) AS rate_30d_pct
FROM cohort GROUP BY stay_band ORDER BY stay_band;

-- query R06_time_to_first_unplanned_return
-- question When do qualifying first unplanned returns occur after discharge?
-- kpi Return counts and percentage of all qualifying 30-day unplanned events by elapsed time band.
-- logic Use the first qualifying return per eligible index and bucket elapsed seconds at 3, 7, and 14 days.
-- interpretation The denominator consists of readmitted discharges, so the percentages describe timing rather than risk.
WITH returns AS (
    SELECT extract(epoch FROM (first_unplanned_at - discharged_at)) / 86400 AS elapsed_days
    FROM medinsight_analytics.v_readmission_index WHERE eligible_30d AND observed_unplanned_30d
), bands AS (
    SELECT CASE WHEN elapsed_days <= 3 THEN '01 Within 3 days' WHEN elapsed_days <= 7 THEN '02 Over 3 through 7 days'
                WHEN elapsed_days <= 14 THEN '03 Over 7 through 14 days' ELSE '04 Over 14 through 30 days' END AS return_band
    FROM returns
)
SELECT return_band, count(*) AS events, round(100.0 * count(*) / sum(count(*)) OVER (), 2) AS event_share_pct
FROM bands GROUP BY return_band ORDER BY return_band;

-- query R07_diagnosis_coverage
-- question How do unplanned returns vary by the principal diagnosis of the index stay?
-- kpi Events divided by fully observed discharges separately for each diagnosis and horizon.
-- logic Link a single synthetic principal diagnosis to each index stay and aggregate eligible discharges.
-- interpretation Rates describe synthetic diagnostic groups and retain a missing-coverage status for earlier snapshots.
SELECT d.diagnosis_code, d.diagnosis_name, count(*) FILTER (WHERE x.eligible_7d) AS eligible_7d,
       count(*) FILTER (WHERE x.eligible_30d) AS eligible_30d,
       CASE WHEN c.diagnosis_supported THEN count(*) FILTER (WHERE x.eligible_7d AND x.observed_unplanned_7d) END AS events_7d,
       CASE WHEN c.diagnosis_supported THEN count(*) FILTER (WHERE x.eligible_30d AND x.observed_unplanned_30d) END AS events_30d,
       CASE WHEN c.diagnosis_supported THEN round(100.0 * count(*) FILTER (WHERE x.eligible_7d AND x.observed_unplanned_7d) / nullif(count(*) FILTER (WHERE x.eligible_7d), 0), 2) END AS diagnosis_readmission_7d_pct,
       CASE WHEN c.diagnosis_supported THEN round(100.0 * count(*) FILTER (WHERE x.eligible_30d AND x.observed_unplanned_30d) / nullif(count(*) FILTER (WHERE x.eligible_30d), 0), 2) END AS diagnosis_readmission_30d_pct,
       CASE WHEN c.diagnosis_supported THEN 'modeled' ELSE 'diagnosis_unavailable' END AS coverage_status
FROM medinsight_analytics.v_model_coverage c LEFT JOIN medinsight_analytics.v_readmission_index x ON true
LEFT JOIN medinsight.admission_diagnoses a ON c.diagnosis_supported AND a.admission_id = x.admission_id
LEFT JOIN medinsight.diagnoses d USING (diagnosis_code)
GROUP BY d.diagnosis_code, d.diagnosis_name, c.diagnosis_supported ORDER BY d.diagnosis_code;
