-- query D01_department_monthly_scorecard
-- question How do inpatient activity and clinic workload change together by department?
-- kpi Admissions, scheduled and completed appointments, and mean waits for each modality.
-- logic Join pre-aggregated facts on month and department so one admission cannot multiply appointment rows.
-- interpretation Inpatient waits use admissions and outpatient waits use completed visits, with null means for empty groups.
SELECT month_start, department_id, department_name, admissions, appointments, completed_appointments,
       round(admission_wait_minutes_total / nullif(admissions, 0), 2) AS mean_admission_wait_minutes,
       round(appointment_wait_minutes_total / nullif(completed_appointments, 0), 2) AS mean_appointment_wait_minutes,
       round(100.0 * completed_appointments / nullif(appointments, 0), 2) AS appointment_completion_pct
FROM medinsight_analytics.v_department_monthly ORDER BY month_start, department_id;

-- query D02_department_patient_reach
-- question How many different patients are seen by each department across inpatient and completed outpatient care?
-- kpi Distinct patients for each modality and distinct patients across both.
-- logic Union modality records and group by department with filtered distinct counts.
-- interpretation A patient can appear in both modalities and in several departments, so these counts are not additive.
WITH encounters AS (
    SELECT department_id, patient_id, 'inpatient' AS modality FROM medinsight_analytics.v_admission_activity
    UNION ALL
    SELECT department_id, patient_id, 'outpatient' FROM medinsight_analytics.v_appointment_activity WHERE status = 'Completed'
)
SELECT d.department_id, d.department_name, count(DISTINCT patient_id) AS patients_seen,
       count(DISTINCT patient_id) FILTER (WHERE modality = 'inpatient') AS inpatient_patients,
       count(DISTINCT patient_id) FILTER (WHERE modality = 'outpatient') AS outpatient_patients,
       count(patient_id) AS included_encounters
FROM medinsight.departments d LEFT JOIN encounters USING (department_id)
GROUP BY d.department_id, d.department_name ORDER BY patients_seen DESC, department_id;

-- query D03_doctor_workloads
-- question How are recorded encounters distributed among doctors within each department?
-- kpi Attending admissions, completed consultations, and within-department rank by combined count.
-- logic Aggregate the two encounter tables by doctor before joining to the roster.
-- interpretation The combined count is an activity measure and does not account for staffing hours or case complexity.
WITH admissions AS (
    SELECT doctor_id, count(*) AS admissions FROM medinsight_analytics.v_admission_activity GROUP BY doctor_id
), visits AS (
    SELECT doctor_id, count(*) AS consultations FROM medinsight_analytics.v_appointment_activity WHERE status = 'Completed' GROUP BY doctor_id
), workload AS (
    SELECT d.department_name, r.doctor_id, r.full_name AS doctor_name,
           coalesce(admissions, 0) AS attending_admissions, coalesce(consultations, 0) AS consultations
    FROM medinsight.doctors r JOIN medinsight.departments d USING (department_id)
    LEFT JOIN admissions USING (doctor_id) LEFT JOIN visits USING (doctor_id)
)
SELECT *, attending_admissions + consultations AS recorded_encounters,
       rank() OVER (PARTITION BY department_name ORDER BY attending_admissions + consultations DESC) AS workload_rank
FROM workload ORDER BY department_name, workload_rank, doctor_id;

-- query D04_department_throughput_and_los
-- question How many patients are discharged per staffed bed-day alongside typical length of stay?
-- kpi Discharges per 100 staffed bed-days, occupancy, and median length of stay for discharges.
-- logic Summarize discharges and daily capacity separately before joining department metrics.
-- interpretation Throughput should be read with stay duration and case mix rather than as a clinical performance rating.
WITH stays AS (
    SELECT department_id, count(*) AS discharges,
           percentile_cont(0.50) WITHIN GROUP (ORDER BY length_of_stay_days) AS median_days
    FROM medinsight_analytics.v_readmission_index GROUP BY department_id
), capacity AS (
    SELECT department_id, department_name, sum(staffed_beds) AS staffed_bed_days,
           sum(occupied_seconds) AS occupied_seconds, sum(capacity_seconds) AS capacity_seconds
    FROM medinsight_analytics.v_bed_occupancy_daily GROUP BY department_id, department_name
)
SELECT c.department_id, c.department_name, c.staffed_bed_days, coalesce(s.discharges, 0) AS discharges,
       round(100.0 * coalesce(s.discharges, 0) / nullif(c.staffed_bed_days, 0), 2) AS discharges_per_100_bed_days,
       round(100.0 * occupied_seconds / nullif(capacity_seconds, 0), 2) AS occupancy_pct,
       round(s.median_days::numeric, 2) AS median_stay_days
FROM capacity c LEFT JOIN stays s USING (department_id) ORDER BY department_id;

-- query D05_department_treatment_cost_by_acuity
-- question How do the treatment charges of billed admissions vary by department and acuity?
-- kpi Mean and median treatment charge in USD among admissions with a bill issued by cutoff.
-- logic Use the admission-grain view with its optional one-to-one bill relationship and count billing coverage.
-- interpretation Charges are simulated billed amounts and do not measure provider costs or clinical quality.
SELECT department_name, acuity, count(*) AS admissions, count(bill_id) AS billed_admissions,
       round(avg(treatment_charge), 2) AS mean_treatment_charge_usd,
       round(percentile_cont(0.50) WITHIN GROUP (ORDER BY treatment_charge)::numeric, 2) AS median_treatment_charge_usd
FROM medinsight_analytics.v_admission_activity GROUP BY department_name, acuity ORDER BY department_name, acuity;

-- query D06_department_satisfaction
-- question How do satisfaction scores and survey coverage differ by admitting department?
-- kpi Surveys per completed eligible stay, mean rating, and ratings of 4 or 5 as a percentage of responses.
-- logic Use surveys submitted by cutoff and only in-window admissions discharged by cutoff.
-- interpretation Scores describe respondents and survey coverage indicates how selectively those scores represent the cohort.
SELECT department_name, count(*) AS discharged_stays, count(rating) AS survey_responses,
       round(100.0 * count(rating) / count(*), 2) AS survey_coverage_pct,
       round(avg(rating), 2) AS mean_rating,
       round(100.0 * count(*) FILTER (WHERE rating >= 4) / nullif(count(rating), 0), 2) AS favorable_response_pct
FROM medinsight_analytics.v_admission_activity WHERE discharged_by_cutoff
GROUP BY department_name ORDER BY mean_rating DESC NULLS LAST, department_name;

-- query D07_satisfaction_by_admission_wait
-- question How do respondent ratings vary with recorded admission waits?
-- kpi Survey responses, mean rating, and favorable response share in each wait band.
-- logic Bucket wait minutes for eligible survey responses and aggregate ratings within bands.
-- interpretation The pattern is a simulated association and may also reflect acuity, department, or respondent selection.
WITH responses AS (
    SELECT rating, CASE WHEN admission_wait_minutes < 30 THEN '01 Under 30 min'
                        WHEN admission_wait_minutes < 60 THEN '02 30–59 min'
                        WHEN admission_wait_minutes < 120 THEN '03 60–119 min' ELSE '04 120+ min' END AS wait_band
    FROM medinsight_analytics.v_admission_activity WHERE rating IS NOT NULL AND discharged_by_cutoff
)
SELECT wait_band, count(*) AS responses, round(avg(rating), 2) AS mean_rating,
       round(100.0 * count(*) FILTER (WHERE rating >= 4) / count(*), 2) AS favorable_response_pct
FROM responses GROUP BY wait_band ORDER BY wait_band;
