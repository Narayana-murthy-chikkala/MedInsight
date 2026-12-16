-- query B01_daily_hospital_occupancy
-- question How much staffed bed capacity is occupied day by day?
-- kpi Occupied seconds as a percentage of staffed bed-seconds, plus a weighted seven-day trend.
-- logic Sum the daily department view and divide rolling occupied seconds by rolling capacity seconds.
-- interpretation The seventh observed day is the first with a full trailing seven-day value.
WITH daily AS (
    SELECT occupancy_date, sum(staffed_beds) AS staffed_beds, sum(capacity_seconds) AS capacity, sum(occupied_seconds) AS occupied
    FROM medinsight_analytics.v_bed_occupancy_daily GROUP BY occupancy_date
)
SELECT occupancy_date, staffed_beds, occupied AS occupied_seconds,
       round(occupied / 3600, 2) AS occupied_bed_hours, round((capacity - occupied) / 3600, 2) AS available_bed_hours,
       round(100.0 * occupied / nullif(capacity, 0), 2) AS occupancy_pct,
       CASE WHEN count(*) OVER rolling_window = 7
            THEN round(100.0 * sum(occupied) OVER rolling_window / nullif(sum(capacity) OVER rolling_window, 0), 2) END AS trailing_7d_occupancy_pct
FROM daily WINDOW rolling_window AS (ORDER BY occupancy_date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)
ORDER BY occupancy_date;

-- query B02_monthly_department_occupancy
-- question Which departments use the largest share of their staffed bed capacity each month?
-- kpi Occupied bed-hours divided by available staffed bed-hours before occupancy is deducted.
-- logic Sum occupied and capacity seconds separately and DENSE_RANK department rates within each month.
-- interpretation Identical rates share a rank, and the denominator accounts for different department sizes.
WITH monthly AS (
    SELECT month_start, department_id, department_name, count(*) AS observed_days,
           sum(occupied_seconds) AS occupied, sum(capacity_seconds) AS capacity
    FROM medinsight_analytics.v_bed_occupancy_daily GROUP BY 1, 2, 3
)
SELECT month_start, department_id, department_name, observed_days,
       round(occupied / 3600, 2) AS occupied_bed_hours, round(capacity / 3600, 2) AS staffed_bed_hours,
       round(100.0 * occupied / nullif(capacity, 0), 2) AS occupancy_pct,
       dense_rank() OVER (PARTITION BY month_start ORDER BY occupied / nullif(capacity, 0) DESC NULLS LAST) AS occupancy_rank
FROM monthly ORDER BY month_start, occupancy_rank, department_id;

-- query B03_length_of_stay_by_service
-- question How long do discharged inpatients stay across departments and levels of acuity?
-- kpi Mean, median, and 90th percentile stay in days among discharges in the window.
-- logic Group the discharge cohort and use ordered-set percentile aggregates.
-- interpretation Long stays affect the mean more than the median, and case mix varies across groups.
SELECT department_name, acuity, count(*) AS discharges, round(avg(length_of_stay_days), 2) AS mean_days,
       round(percentile_cont(0.50) WITHIN GROUP (ORDER BY length_of_stay_days)::numeric, 2) AS median_days,
       round(percentile_cont(0.90) WITHIN GROUP (ORDER BY length_of_stay_days)::numeric, 2) AS p90_days
FROM medinsight_analytics.v_readmission_index GROUP BY department_name, acuity ORDER BY department_name, acuity;

-- query B04_department_capacity_headroom
-- question How much unused capacity does each department have across the reporting window?
-- kpi Available bed-hours, mean unused bed-equivalents, and peak daily occupancy.
-- logic Aggregate daily capacity minus occupancy and divide by observed hours for mean headroom.
-- interpretation Bed-equivalents describe time-averaged headroom and do not describe beds free at a particular instant.
SELECT department_id, department_name, max(staffed_beds) AS staffed_beds, count(*) AS observed_days,
       round(sum(available_seconds) / 3600.0, 2) AS available_bed_hours,
       round(sum(available_seconds) / (count(*) * 86400.0), 2) AS mean_unused_bed_equivalents,
       round(100.0 * max(occupied_seconds::numeric / nullif(capacity_seconds, 0)), 2) AS peak_daily_occupancy_pct
FROM medinsight_analytics.v_bed_occupancy_daily GROUP BY department_id, department_name ORDER BY department_id;

-- query B05_monthly_hospital_occupancy
-- question How does monthly hospital occupancy change over time?
-- kpi Capacity-weighted hospital occupancy and percentage-point change since the prior month.
-- logic Aggregate department-day seconds to month and use LAG on the unrounded rate.
-- interpretation Observed days identify partial months, which are shown without a month-to-month comparison.
WITH monthly AS (
    SELECT d.month_start, m.observed_days, m.full_month,
           100.0 * sum(occupied_seconds) / nullif(sum(capacity_seconds), 0) AS occupancy
    FROM medinsight_analytics.v_bed_occupancy_daily d JOIN medinsight_analytics.v_months m USING (month_start)
    GROUP BY d.month_start, m.observed_days, m.full_month
)
SELECT month_start, observed_days, full_month, round(occupancy, 2) AS occupancy_pct,
       CASE WHEN full_month AND lag(full_month) OVER w THEN round(occupancy - lag(occupancy) OVER w, 2) END AS mom_change_pp
FROM monthly WINDOW w AS (ORDER BY month_start) ORDER BY month_start;

-- query B06_bed_turnover
-- question How often are beds released, and how long until they are occupied again?
-- kpi Releases per 100 staffed bed-days and median gap to the next observed allocation.
-- logic Use LEAD by bed, count releases within the window, and compute gaps only when the next allocation also starts before cutoff.
-- interpretation The gap cohort excludes beds without a subsequent observed allocation and may favor shorter gaps.
WITH episodes AS (
    SELECT bed_id, released_at, lead(allocated_at) OVER (PARTITION BY bed_id ORDER BY allocated_at, allocation_id) AS next_allocation
    FROM medinsight.bed_allocations
), releases AS (
    SELECT b.department_id, count(*) AS releases, count(*) FILTER (WHERE e.next_allocation < p.observation_cutoff) AS observed_gaps,
           percentile_cont(0.50) WITHIN GROUP (ORDER BY extract(epoch FROM (e.next_allocation - e.released_at)) / 3600)
               FILTER (WHERE e.next_allocation < p.observation_cutoff) AS median_gap
    FROM episodes e JOIN medinsight.beds b USING (bed_id) CROSS JOIN medinsight_analytics.reporting_period p
    WHERE e.released_at >= p.start_date AND e.released_at < p.observation_cutoff GROUP BY b.department_id
), capacity AS (
    SELECT department_id, department_name, sum(staffed_beds) AS staffed_bed_days
    FROM medinsight_analytics.v_bed_occupancy_daily GROUP BY department_id, department_name
)
SELECT c.*, coalesce(r.releases, 0) AS releases, coalesce(r.observed_gaps, 0) AS observed_gaps,
       round(100.0 * coalesce(r.releases, 0) / nullif(c.staffed_bed_days, 0), 2) AS releases_per_100_bed_days,
       round(r.median_gap::numeric, 2) AS median_hours_to_next_occupancy
FROM capacity c LEFT JOIN releases r USING (department_id) ORDER BY department_id;

-- query B07_icu_coverage
-- question What percentage of staffed ICU bed time was occupied?
-- kpi ICU-occupied seconds divided by modeled staffed ICU bed seconds where supported.
-- logic Sum daily slices for ICU-designated beds, including occupancy by overflow patients.
-- interpretation ICU use is defined by the bed designation. Legacy snapshots show unavailable coverage.
SELECT (SELECT count(*) FROM medinsight.beds) AS inventory_beds,
       (SELECT count(*) FROM medinsight.bed_designations WHERE service_level = 'ICU') AS staffed_icu_beds,
       CASE WHEN c.icu_supported THEN coalesce(sum(b.occupied_seconds), 0) END AS icu_occupied_seconds,
       CASE WHEN c.icu_supported THEN coalesce(sum(b.capacity_seconds), 0) END AS icu_capacity_seconds,
       CASE WHEN c.icu_supported THEN round(100.0 * sum(b.occupied_seconds) / nullif(sum(b.capacity_seconds), 0), 2) END AS icu_occupancy_pct,
       CASE WHEN c.icu_supported THEN 'modeled' ELSE 'icu_designation_unavailable' END AS coverage_status
FROM medinsight_analytics.v_model_coverage c
LEFT JOIN medinsight_analytics.v_bed_service_daily b ON b.service_level = 'ICU' GROUP BY c.icu_supported;
