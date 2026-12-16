-- query W01_admission_wait_by_department
-- question Which admitting departments have the longest waits?
-- kpi Mean, median, 90th and 95th percentile minutes from arrival to admission.
-- logic Calculate ordered-set percentiles over the in-window admission cohort.
-- interpretation Tail percentiles quantify delays that a typical or mean wait can conceal.
SELECT department_id, department_name, count(*) AS admissions,
       round(avg(admission_wait_minutes), 2) AS mean_wait_minutes,
       round(percentile_cont(0.50) WITHIN GROUP (ORDER BY admission_wait_minutes)::numeric, 2) AS median_wait_minutes,
       round(percentile_cont(0.90) WITHIN GROUP (ORDER BY admission_wait_minutes)::numeric, 2) AS p90_wait_minutes,
       round(percentile_cont(0.95) WITHIN GROUP (ORDER BY admission_wait_minutes)::numeric, 2) AS p95_wait_minutes
FROM medinsight_analytics.v_admission_activity GROUP BY 1, 2 ORDER BY p90_wait_minutes DESC, department_id;

-- query W02_monthly_outpatient_wait
-- question How do outpatient waits and the frequency of long delays change over time?
-- kpi Mean and median wait and share waiting at least 30 minutes among completed consultations.
-- logic Filter to completed visits and join the monthly calendar to include zero-volume months.
-- interpretation Cancelled and no-show visits have no observed wait and are excluded from the denominator.
SELECT m.month_start, count(a.appointment_id) AS completed_visits, round(avg(a.wait_minutes), 2) AS mean_wait_minutes,
       round(percentile_cont(0.50) WITHIN GROUP (ORDER BY a.wait_minutes)::numeric, 2) AS median_wait_minutes,
       round(100.0 * count(*) FILTER (WHERE a.wait_minutes >= 30) / nullif(count(a.appointment_id), 0), 2) AS wait_30min_or_longer_pct
FROM medinsight_analytics.v_months m
LEFT JOIN medinsight_analytics.v_appointment_activity a ON date_trunc('month', a.scheduled_at)::date = m.month_start AND a.status = 'Completed'
GROUP BY m.month_start ORDER BY m.month_start;

-- query W03_peak_admission_arrival_hours
-- question At what local arrival hours do admitted patients wait the longest?
-- kpi Arrivals, median wait, 90th percentile wait, and wait rank by local clock hour.
-- logic Group arrivals of in-window admissions by hour and rank unrounded median waits.
-- interpretation This measures waits among patients ultimately admitted, so it cannot represent all emergency arrivals.
WITH hourly AS (
    SELECT extract(hour FROM arrival_at)::integer AS arrival_hour, count(*) AS admissions,
           percentile_cont(0.50) WITHIN GROUP (ORDER BY admission_wait_minutes) AS median_wait,
           percentile_cont(0.90) WITHIN GROUP (ORDER BY admission_wait_minutes) AS p90_wait
    FROM medinsight_analytics.v_admission_activity GROUP BY 1
)
SELECT arrival_hour, admissions, round(median_wait::numeric, 2) AS median_wait_minutes,
       round(p90_wait::numeric, 2) AS p90_wait_minutes, rank() OVER (ORDER BY median_wait DESC) AS delay_rank
FROM hourly ORDER BY delay_rank, arrival_hour;

-- query W04_peak_outpatient_hours
-- question Which scheduled clinic hours carry high volume and long waits?
-- kpi Scheduled and completed visits, mean completed wait, and 90th percentile completed wait by scheduled hour.
-- logic Group all booking statuses by scheduled hour and use filtered counts for completed appointments.
-- interpretation Volume is based on booking slots and the wait metrics are based on actual attendance.
SELECT extract(hour FROM scheduled_at)::integer AS scheduled_hour, count(*) AS scheduled_visits,
       count(*) FILTER (WHERE status = 'Completed') AS completed_visits,
       round(avg(wait_minutes) FILTER (WHERE status = 'Completed'), 2) AS mean_wait_minutes,
       round(percentile_cont(0.90) WITHIN GROUP (ORDER BY wait_minutes) FILTER (WHERE status = 'Completed')::numeric, 2) AS p90_wait_minutes
FROM medinsight_analytics.v_appointment_activity GROUP BY 1 ORDER BY scheduled_hour;

-- query W05_cancellation_and_no_show_by_department
-- question Which departments lose the largest shares of booked slots to cancellations or no-shows?
-- kpi Cancelled and no-show bookings each divided by all scheduled bookings in the department.
-- logic Count mutually exclusive status outcomes from the appointment grain with conditional aggregation.
-- interpretation The rates represent booking outcomes and use the same denominator for comparison.
SELECT department_name, count(*) AS scheduled_visits,
       count(*) FILTER (WHERE status = 'Cancelled') AS cancellations,
       count(*) FILTER (WHERE status = 'No-show') AS no_shows,
       round(100.0 * count(*) FILTER (WHERE status = 'Cancelled') / count(*), 2) AS cancellation_pct,
       round(100.0 * count(*) FILTER (WHERE status = 'No-show') / count(*), 2) AS no_show_pct
FROM medinsight_analytics.v_appointment_activity GROUP BY department_name ORDER BY no_show_pct DESC, department_name;

-- query W06_no_shows_by_channel_and_lead_time
-- question How do no-shows vary by booking channel and lead time?
-- kpi No-shows per booking that stayed scheduled, alongside the number of prior cancellations.
-- logic Bucket elapsed booking lead days and divide no-shows by completed plus no-show bookings.
-- interpretation Lead time and channel comparisons are descriptive because the simulation does not assign them as interventions.
WITH cohort AS (
    SELECT booking_channel, status,
           CASE WHEN booking_lead_days < 2 THEN '01 Under 2 days' WHEN booking_lead_days < 7 THEN '02 2–6 days'
                WHEN booking_lead_days < 14 THEN '03 7–13 days' ELSE '04 14+ days' END AS lead_band
    FROM medinsight_analytics.v_appointment_activity
)
SELECT booking_channel, lead_band, count(*) AS bookings, count(*) FILTER (WHERE status = 'Cancelled') AS cancellations,
       count(*) FILTER (WHERE status <> 'Cancelled') AS stayed_scheduled,
       count(*) FILTER (WHERE status = 'No-show') AS no_shows,
       round(100.0 * count(*) FILTER (WHERE status = 'No-show') / nullif(count(*) FILTER (WHERE status <> 'Cancelled'), 0), 2) AS pct_of_stayed_scheduled
FROM cohort GROUP BY booking_channel, lead_band ORDER BY booking_channel, lead_band;

-- query W07_department_weekend_delays
-- question How do department clinic waits differ between weekdays and weekends?
-- kpi Completed visits, median wait and 90th percentile wait, ranked by median within day type.
-- logic Split local scheduled dates by ISO weekday and compare the completed visit distributions.
-- interpretation Weekend rankings may reflect small or different appointment mixes, so compare encounter counts alongside wait estimates.
WITH waits AS (
    SELECT department_name, extract(isodow FROM scheduled_at) > 5 AS weekend, count(*) AS completed_visits,
           percentile_cont(0.50) WITHIN GROUP (ORDER BY wait_minutes) AS median_wait,
           percentile_cont(0.90) WITHIN GROUP (ORDER BY wait_minutes) AS p90_wait
    FROM medinsight_analytics.v_appointment_activity WHERE status = 'Completed' GROUP BY 1, 2
)
SELECT department_name, weekend, completed_visits, round(median_wait::numeric, 2) AS median_wait_minutes,
       round(p90_wait::numeric, 2) AS p90_wait_minutes,
       dense_rank() OVER (PARTITION BY weekend ORDER BY median_wait DESC) AS delay_rank
FROM waits ORDER BY weekend, delay_rank, department_name;
