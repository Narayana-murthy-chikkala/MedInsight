CREATE SCHEMA IF NOT EXISTS medinsight_analytics;
SET LOCAL search_path TO medinsight_analytics, pg_catalog;

CREATE TABLE IF NOT EXISTS reporting_period (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    start_date date NOT NULL,
    observation_cutoff date NOT NULL CHECK (observation_cutoff > start_date)
);

CREATE OR REPLACE VIEW v_days AS
SELECT d::date AS calendar_date, date_trunc('month', d)::date AS month_start,
       extract(isodow FROM d)::integer AS weekday, extract(year FROM d)::integer AS calendar_year
FROM reporting_period p
CROSS JOIN LATERAL generate_series(p.start_date::timestamp, (p.observation_cutoff - 1)::timestamp, interval '1 day') d;

CREATE OR REPLACE VIEW v_months AS
SELECT month_start, count(*) AS observed_days,
       count(*) = (month_start + interval '1 month')::date - month_start AS full_month
FROM v_days GROUP BY month_start;

CREATE OR REPLACE VIEW v_admission_facts AS
SELECT a.*, d.department_name, p.sex, p.payer_type,
       CASE WHEN age_at_admission_years < 18 THEN '00–17'
            WHEN age_at_admission_years < 35 THEN '18–34'
            WHEN age_at_admission_years < 50 THEN '35–49'
            WHEN age_at_admission_years < 65 THEN '50–64'
            WHEN age_at_admission_years < 80 THEN '65–79' ELSE '80+' END AS age_band,
       a.admission_type IN ('Emergency', 'Urgent') AS is_unplanned
FROM medinsight.admissions a
JOIN medinsight.patients p USING (patient_id)
JOIN medinsight.departments d USING (department_id);

CREATE OR REPLACE VIEW v_admission_activity AS
SELECT a.*, a.discharged_at < p.observation_cutoff AS discharged_by_cutoff,
       b.bill_id, b.treatment_charge, b.total_charge, f.feedback_id, f.rating
FROM v_admission_facts a CROSS JOIN reporting_period p
LEFT JOIN medinsight.billing b ON b.admission_id = a.admission_id AND b.billed_at < p.observation_cutoff
LEFT JOIN medinsight.feedback f ON f.admission_id = a.admission_id AND f.submitted_at < p.observation_cutoff
WHERE a.admitted_at >= p.start_date AND a.admitted_at < p.observation_cutoff;

CREATE OR REPLACE VIEW v_appointment_activity AS
SELECT a.*, d.department_name,
       extract(epoch FROM (a.scheduled_at - a.booked_at)) / 86400 AS booking_lead_days
FROM medinsight.appointments a
JOIN medinsight.departments d USING (department_id) CROSS JOIN reporting_period p
WHERE a.scheduled_at >= p.start_date AND a.scheduled_at < p.observation_cutoff;

CREATE OR REPLACE VIEW v_bed_occupancy_daily AS
WITH clipped AS (
    SELECT b.department_id, greatest(a.allocated_at, p.start_date::timestamp) AS occupied_from,
           least(a.released_at, p.observation_cutoff::timestamp) AS occupied_to
    FROM medinsight.bed_allocations a
    JOIN medinsight.beds b USING (bed_id) CROSS JOIN reporting_period p
    WHERE a.allocated_at < p.observation_cutoff AND a.released_at > p.start_date
), used AS (
    SELECT department_id, day::date AS occupancy_date,
           sum(extract(epoch FROM (least(occupied_to, day + interval '1 day') - greatest(occupied_from, day))))::bigint AS occupied_seconds
    FROM clipped
    CROSS JOIN LATERAL generate_series(date_trunc('day', occupied_from), date_trunc('day', occupied_to), interval '1 day') day
    WHERE day < occupied_to
    GROUP BY department_id, day::date
), inventory AS (
    SELECT d.department_id, d.department_name, count(b.bed_id) AS staffed_beds
    FROM medinsight.departments d LEFT JOIN medinsight.beds b USING (department_id)
    GROUP BY d.department_id, d.department_name
)
SELECT calendar_date AS occupancy_date, month_start, i.department_id, i.department_name, i.staffed_beds,
       i.staffed_beds * 86400 AS capacity_seconds, coalesce(u.occupied_seconds, 0) AS occupied_seconds,
       i.staffed_beds * 86400 - coalesce(u.occupied_seconds, 0) AS available_seconds
FROM v_days CROSS JOIN inventory i
LEFT JOIN used u ON u.occupancy_date = calendar_date AND u.department_id = i.department_id;

CREATE OR REPLACE VIEW v_readmission_index AS
SELECT a.admission_id, a.patient_id, a.department_id, a.department_name, a.admission_type,
       a.acuity, a.sex, a.age_band, a.discharged_at, a.length_of_stay_days,
       (a.discharged_at + interval '7 days' < p.observation_cutoff) AS eligible_7d,
       (a.discharged_at + interval '30 days' < p.observation_cutoff) AS eligible_30d,
       (a.discharged_at + interval '7 days' >= p.observation_cutoff) AS censored_7d,
       (a.discharged_at + interval '30 days' >= p.observation_cutoff) AS censored_30d,
       (r.admitted_at <= a.discharged_at + interval '7 days') IS TRUE AS observed_unplanned_7d,
       r.admission_id IS NOT NULL AS observed_unplanned_30d,
       r.admission_id AS first_unplanned_admission_id, r.admitted_at AS first_unplanned_at
FROM v_admission_facts a CROSS JOIN reporting_period p
LEFT JOIN LATERAL (
    SELECT followup.admission_id, followup.admitted_at
    FROM medinsight.admissions followup
    WHERE followup.patient_id = a.patient_id AND followup.admitted_at > a.discharged_at
      AND followup.admitted_at <= a.discharged_at + interval '30 days'
      AND followup.admitted_at < p.observation_cutoff
      AND followup.admission_type IN ('Urgent', 'Emergency')
    ORDER BY followup.admitted_at, followup.admission_id LIMIT 1
) r ON true
WHERE a.discharged_at >= p.start_date AND a.discharged_at < p.observation_cutoff;

CREATE OR REPLACE VIEW v_financial_activity AS
SELECT b.*, a.department_id, d.department_name, a.patient_id, a.acuity, a.admission_type, p.payer_type,
       b.patient_responsibility - b.patient_paid AS patient_outstanding,
       w.observation_cutoff - b.billed_at::date AS bill_age_days_at_cutoff
FROM medinsight.billing b
JOIN medinsight.admissions a USING (admission_id)
JOIN medinsight.departments d USING (department_id)
JOIN medinsight.patients p USING (patient_id) CROSS JOIN reporting_period w
WHERE b.billed_at >= w.start_date AND b.billed_at < w.observation_cutoff;

CREATE OR REPLACE VIEW v_department_monthly AS
WITH admissions AS (
    SELECT date_trunc('month', admitted_at)::date AS month_start, department_id,
           count(*) AS admissions, count(*) FILTER (WHERE discharged_by_cutoff) AS completed_admissions,
           sum(admission_wait_minutes)::numeric AS admission_wait_minutes_total,
           count(rating) AS surveys, coalesce(sum(rating), 0)::numeric AS rating_total
    FROM v_admission_activity GROUP BY 1, 2
), appointments AS (
    SELECT date_trunc('month', scheduled_at)::date AS month_start, department_id,
           count(*) AS appointments, count(*) FILTER (WHERE status = 'Completed') AS completed_appointments,
           coalesce(sum(wait_minutes), 0)::numeric AS appointment_wait_minutes_total
    FROM v_appointment_activity GROUP BY 1, 2
)
SELECT m.month_start, d.department_id, d.department_name,
       coalesce(a.admissions, 0) AS admissions, coalesce(a.completed_admissions, 0) AS completed_admissions,
       coalesce(a.admission_wait_minutes_total, 0) AS admission_wait_minutes_total,
       coalesce(a.surveys, 0) AS surveys, coalesce(a.rating_total, 0) AS rating_total,
       coalesce(v.appointments, 0) AS appointments, coalesce(v.completed_appointments, 0) AS completed_appointments,
       coalesce(v.appointment_wait_minutes_total, 0) AS appointment_wait_minutes_total
FROM v_months m CROSS JOIN medinsight.departments d
LEFT JOIN admissions a ON a.month_start = m.month_start AND a.department_id = d.department_id
LEFT JOIN appointments v ON v.month_start = m.month_start AND v.department_id = d.department_id;

CREATE OR REPLACE VIEW v_model_coverage AS
SELECT EXISTS (SELECT 1 FROM medinsight.bed_designations WHERE service_level = 'ICU')
           AND (SELECT count(*) FROM medinsight.bed_designations) = (SELECT count(*) FROM medinsight.beds) AS icu_supported,
       EXISTS (SELECT 1 FROM medinsight.admission_diagnoses)
           AND (SELECT count(*) FROM medinsight.admission_diagnoses) = (SELECT count(*) FROM medinsight.admissions) AS diagnosis_supported,
       EXISTS (SELECT 1 FROM medinsight.revenue_recognition)
           AND (SELECT count(*) FROM medinsight.revenue_recognition) = (SELECT count(*) FROM medinsight.billing) AS revenue_supported;

CREATE OR REPLACE VIEW v_bed_service_daily AS
WITH inventory_beds AS (
    SELECT b.bed_id, b.department_id, coalesce(s.service_level, 'Unspecified') AS service_level
    FROM medinsight.beds b LEFT JOIN medinsight.bed_designations s USING (bed_id)
), inventory AS (
    SELECT department_id, service_level, count(*) AS staffed_beds FROM inventory_beds GROUP BY 1, 2
), clipped AS (
    SELECT b.department_id, b.service_level, greatest(a.allocated_at, p.start_date::timestamp) AS occupied_from,
           least(a.released_at, p.observation_cutoff::timestamp) AS occupied_to
    FROM medinsight.bed_allocations a JOIN inventory_beds b USING (bed_id) CROSS JOIN reporting_period p
    WHERE a.allocated_at < p.observation_cutoff AND a.released_at > p.start_date
), used AS (
    SELECT department_id, service_level, day::date AS occupancy_date,
           sum(extract(epoch FROM (least(occupied_to, day + interval '1 day') - greatest(occupied_from, day))))::bigint AS occupied_seconds
    FROM clipped
    CROSS JOIN LATERAL generate_series(date_trunc('day', occupied_from), date_trunc('day', occupied_to), interval '1 day') day
    WHERE day < occupied_to GROUP BY 1, 2, 3
)
SELECT d.calendar_date AS occupancy_date, i.department_id, i.service_level, i.staffed_beds,
       i.staffed_beds * 86400 AS capacity_seconds, coalesce(u.occupied_seconds, 0) AS occupied_seconds
FROM v_days d CROSS JOIN inventory i
LEFT JOIN used u ON u.occupancy_date = d.calendar_date AND u.department_id = i.department_id AND u.service_level = i.service_level;

CREATE OR REPLACE VIEW v_recognized_revenue_activity AS
SELECT r.*, a.admission_id, a.department_id, a.patient_id, a.doctor_id, b.total_charge
FROM medinsight.revenue_recognition r JOIN medinsight.billing b USING (bill_id)
JOIN medinsight.admissions a USING (admission_id) CROSS JOIN reporting_period p
WHERE r.recognized_at >= p.start_date AND r.recognized_at < p.observation_cutoff;
