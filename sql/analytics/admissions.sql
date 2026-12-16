-- query A01_monthly_admissions
-- question How has inpatient volume changed month by month?
-- kpi Admission starts, month-over-month change, and mean volume for three complete months.
-- logic Join starts to the month calendar, then use LAG and a trailing window.
-- interpretation A partial month remains visible and is excluded from comparable growth and rolling averages.
WITH monthly AS (
    SELECT m.month_start, m.full_month, count(a.admission_id) AS admissions
    FROM medinsight_analytics.v_months m
    LEFT JOIN medinsight_analytics.v_admission_activity a ON date_trunc('month', a.admitted_at)::date = m.month_start
    GROUP BY m.month_start, m.full_month
), trend AS (
    SELECT *, lag(admissions) OVER (ORDER BY month_start) AS previous_month,
           lag(full_month) OVER (ORDER BY month_start) AS previous_full_month,
           avg(admissions) OVER rolling_window AS rolling_average,
           count(*) FILTER (WHERE full_month) OVER rolling_window AS full_months
    FROM monthly WINDOW rolling_window AS (ORDER BY month_start ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)
)
SELECT month_start, admissions, full_month,
       CASE WHEN full_month AND previous_full_month THEN round(100.0 * (admissions - previous_month) / nullif(previous_month, 0), 2) END AS mom_change_pct,
       CASE WHEN full_months = 3 THEN round(rolling_average, 2) END AS trailing_3mo_admissions
FROM trend ORDER BY month_start;

-- query A02_yearly_admissions
-- question How did inpatient demand change across calendar years?
-- kpi Starts, starts per observed day, and year-over-year growth for complete years.
-- logic Count time covered by the calendar and compare yearly counts with LAG.
-- interpretation Per-day volume permits comparison across leap years and partial observation years.
WITH coverage AS (
    SELECT calendar_year, count(*) AS observed_days,
           count(*) = make_date(calendar_year + 1, 1, 1) - make_date(calendar_year, 1, 1) AS full_year
    FROM medinsight_analytics.v_days GROUP BY calendar_year
), volume AS (
    SELECT extract(year FROM admitted_at)::integer AS calendar_year, count(*) AS admissions
    FROM medinsight_analytics.v_admission_activity GROUP BY 1
), yearly AS (
    SELECT c.*, coalesce(v.admissions, 0) AS admissions FROM coverage c LEFT JOIN volume v USING (calendar_year)
), compared AS (
    SELECT *, lag(admissions) OVER w AS previous_admissions, lag(full_year) OVER w AS previous_full_year
    FROM yearly WINDOW w AS (ORDER BY calendar_year)
)
SELECT calendar_year, observed_days, full_year, admissions, round(admissions::numeric / observed_days, 2) AS starts_per_day,
       CASE WHEN full_year AND previous_full_year THEN round(100.0 * (admissions - previous_admissions) / nullif(previous_admissions, 0), 2) END AS yoy_change_pct
FROM compared ORDER BY calendar_year;

-- query A03_seasonal_demand
-- question Which calendar seasons have the most admissions per day?
-- kpi Starts divided by observed days in each meteorological season.
-- logic Assign seasons by month, aggregate daily counts, and rank per-day rates.
-- interpretation The calendar uses Northern Hemisphere seasons because the synthetic model peaks in winter.
WITH daily AS (
    SELECT admitted_at::date AS day, count(*) AS admissions FROM medinsight_analytics.v_admission_activity GROUP BY 1
), seasonal AS (
    SELECT CASE WHEN extract(month FROM calendar_date) IN (12, 1, 2) THEN 'Winter'
                WHEN extract(month FROM calendar_date) IN (3, 4, 5) THEN 'Spring'
                WHEN extract(month FROM calendar_date) IN (6, 7, 8) THEN 'Summer' ELSE 'Autumn' END AS season,
           count(*) AS observed_days, coalesce(sum(admissions), 0) AS admissions
    FROM medinsight_analytics.v_days LEFT JOIN daily ON day = calendar_date GROUP BY 1
)
SELECT *, round(admissions / observed_days, 2) AS starts_per_day,
       rank() OVER (ORDER BY admissions / observed_days DESC) AS demand_rank
FROM seasonal ORDER BY demand_rank, season;

-- query A04_admission_demographics
-- question Which age and sex groups account for inpatient starts?
-- kpi Starts, distinct admitted patients, and share of all starts.
-- logic Group encounters by age at admission and sex, then use a window total for the denominator.
-- interpretation A patient can qualify for more than one age band across visits, so distinct counts are not additive.
SELECT age_band, sex, count(*) AS admissions, count(DISTINCT patient_id) AS distinct_patients,
       round(100.0 * count(*) / nullif(sum(count(*)) OVER (), 0), 2) AS admission_share_pct
FROM medinsight_analytics.v_admission_activity GROUP BY age_band, sex ORDER BY age_band, sex;

-- query A05_admission_mix_by_month
-- question What share of starts are emergency, urgent, or elective each month?
-- kpi Counts by pathway and unplanned share among all admission starts.
-- logic Separate the three pathways with filtered aggregates and join the month calendar.
-- interpretation Emergency and urgent both contribute to the unplanned share, while elective is the planned category.
SELECT m.month_start, count(a.admission_id) AS admissions,
       count(*) FILTER (WHERE a.admission_type = 'Emergency') AS emergency,
       count(*) FILTER (WHERE a.admission_type = 'Urgent') AS urgent,
       count(*) FILTER (WHERE a.admission_type = 'Elective') AS elective,
       round(100.0 * count(*) FILTER (WHERE a.is_unplanned) / nullif(count(a.admission_id), 0), 2) AS unplanned_pct
FROM medinsight_analytics.v_months m
LEFT JOIN medinsight_analytics.v_admission_activity a ON date_trunc('month', a.admitted_at)::date = m.month_start
GROUP BY m.month_start ORDER BY m.month_start;

-- query A06_same_month_growth
-- question How does each month's volume compare with the same month one year earlier?
-- kpi Year-over-year percentage change for pairs of full months.
-- logic Use LAG at offset 12 over the complete month spine.
-- interpretation A null growth value indicates missing comparable coverage or a zero prior-year denominator.
WITH monthly AS (
    SELECT m.month_start, m.full_month, count(a.admission_id) AS admissions
    FROM medinsight_analytics.v_months m
    LEFT JOIN medinsight_analytics.v_admission_activity a ON date_trunc('month', a.admitted_at)::date = m.month_start
    GROUP BY m.month_start, m.full_month
), compared AS (
    SELECT *, lag(admissions, 12) OVER w AS prior_year_admissions, lag(full_month, 12) OVER w AS full_prior_year_month
    FROM monthly WINDOW w AS (ORDER BY month_start)
)
SELECT month_start, admissions, prior_year_admissions,
       CASE WHEN full_month AND full_prior_year_month THEN round(100.0 * (admissions - prior_year_admissions) / nullif(prior_year_admissions, 0), 2) END AS yoy_change_pct
FROM compared ORDER BY month_start;

-- query A07_admissions_by_weekday
-- question Which weekdays have the highest inpatient demand after accounting for the calendar?
-- kpi Admission starts per observed occurrence of each weekday and its demand rank.
-- logic Aggregate daily starts, join all observed days, and use ROW_NUMBER with an explicit tie breaker.
-- interpretation Weekday differences reflect the simulated booking and admission schedule.
WITH daily AS (
    SELECT admitted_at::date AS day, count(*) AS admissions FROM medinsight_analytics.v_admission_activity GROUP BY 1
), weekday AS (
    SELECT weekday, count(*) AS observed_days, coalesce(sum(admissions), 0) AS admissions
    FROM medinsight_analytics.v_days LEFT JOIN daily ON day = calendar_date GROUP BY weekday
)
SELECT weekday AS iso_weekday, observed_days, admissions, round(admissions / observed_days, 2) AS starts_per_day,
       row_number() OVER (ORDER BY admissions / observed_days DESC, weekday) AS demand_order
FROM weekday ORDER BY iso_weekday;
