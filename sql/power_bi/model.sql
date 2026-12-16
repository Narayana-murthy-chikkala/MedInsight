-- Deploy after Phase 4 has validated and registered the observation window.
CREATE SCHEMA IF NOT EXISTS medinsight_powerbi;

CREATE OR REPLACE VIEW medinsight_powerbi.dim_date AS
SELECT d::date AS calendar_date, to_char(d, 'YYYYMMDD')::integer AS date_key,
       extract(year FROM d)::integer AS calendar_year, extract(quarter FROM d)::integer AS calendar_quarter,
       date_trunc('quarter', d)::date AS quarter_start, extract(month FROM d)::integer AS month_number,
       to_char(d, 'FMMonth') AS month_name, date_trunc('month', d)::date AS month_start,
       to_char(d, 'YYYY-MM') AS year_month, to_char(d, 'YYYYMM')::integer AS year_month_key,
       extract(isoyear FROM d)::integer AS iso_year, extract(week FROM d)::integer AS iso_week,
       date_trunc('week', d)::date AS week_start, extract(isodow FROM d)::integer AS weekday_number,
       to_char(d, 'FMDay') AS weekday_name, extract(isodow FROM d) >= 6 AS is_weekend,
       d >= p.start_date AND d < p.observation_cutoff AS is_observed,
       date_trunc('month', d) >= p.start_date AND date_trunc('month', d) + interval '1 month' <= p.observation_cutoff AS is_complete_month,
       date_trunc('year', d) >= p.start_date AND date_trunc('year', d) + interval '1 year' <= p.observation_cutoff AS is_complete_year
FROM medinsight_analytics.reporting_period p
CROSS JOIN LATERAL generate_series(date_trunc('year', p.start_date::timestamp),
    date_trunc('year', (p.observation_cutoff - 1)::timestamp) + interval '1 year' - interval '1 day', interval '1 day') d;

CREATE OR REPLACE VIEW medinsight_powerbi.dim_department AS
SELECT department_id, department_name FROM medinsight.departments;

CREATE OR REPLACE VIEW medinsight_powerbi.dim_patient AS
SELECT patient_id, sex, city, payer_type FROM medinsight.patients;

CREATE OR REPLACE VIEW medinsight_powerbi.dim_doctor AS
SELECT doctor_id, full_name || ' (' || doctor_id || ')' AS doctor_label, d.department_name AS roster_department, years_experience
FROM medinsight.doctors JOIN medinsight.departments d USING (department_id);

CREATE OR REPLACE VIEW medinsight_powerbi.dim_diagnosis AS
SELECT diagnosis_code, diagnosis_name FROM medinsight.diagnoses
UNION ALL SELECT 'UNSPECIFIED', 'Diagnosis unavailable';

CREATE OR REPLACE VIEW medinsight_powerbi.dim_bed_service AS
SELECT service_level FROM (VALUES ('ICU'), ('Ward'), ('Unspecified')) AS s(service_level);

CREATE OR REPLACE VIEW medinsight_powerbi.model_status AS
SELECT p.start_date, p.observation_cutoff, c.icu_supported, c.diagnosis_supported, c.revenue_supported,
       false AS payment_timing_supported
FROM medinsight_analytics.reporting_period p CROSS JOIN medinsight_analytics.v_model_coverage c;

CREATE OR REPLACE VIEW medinsight_powerbi.fact_admissions AS
SELECT a.admission_id, a.admitted_at::date AS event_date, a.patient_id, a.department_id, a.doctor_id,
       coalesce(d.diagnosis_code, 'UNSPECIFIED') AS diagnosis_code,
       a.admission_type, a.acuity, a.age_band, a.is_unplanned, a.admission_wait_minutes, a.discharged_by_cutoff
FROM medinsight_analytics.v_admission_activity a LEFT JOIN medinsight.admission_diagnoses d USING (admission_id);

CREATE OR REPLACE VIEW medinsight_powerbi.fact_appointments AS
SELECT appointment_id, scheduled_at::date AS event_date, patient_id, department_id, doctor_id,
       appointment_type, booking_channel, status, wait_minutes
FROM medinsight_analytics.v_appointment_activity;

CREATE OR REPLACE VIEW medinsight_powerbi.fact_bed_days AS
SELECT occupancy_date AS event_date, department_id, service_level, staffed_beds, occupied_seconds, capacity_seconds
FROM medinsight_analytics.v_bed_service_daily;

CREATE OR REPLACE VIEW medinsight_powerbi.fact_readmissions AS
SELECT x.admission_id, x.discharged_at::date AS event_date, x.patient_id, x.department_id, a.doctor_id,
       coalesce(d.diagnosis_code, 'UNSPECIFIED') AS diagnosis_code,
       x.age_band, x.acuity, x.length_of_stay_days, x.eligible_7d, x.eligible_30d,
       x.eligible_7d AND x.observed_unplanned_7d AS readmitted_7d,
       x.eligible_30d AND x.observed_unplanned_30d AS readmitted_30d
FROM medinsight_analytics.v_readmission_index x JOIN medinsight.admissions a USING (admission_id)
LEFT JOIN medinsight.admission_diagnoses d USING (admission_id);

CREATE OR REPLACE VIEW medinsight_powerbi.fact_feedback AS
SELECT a.feedback_id, a.admitted_at::date AS event_date, f.submitted_at::date AS submitted_date,
       a.admission_id, a.patient_id, a.department_id, a.doctor_id,
       coalesce(d.diagnosis_code, 'UNSPECIFIED') AS diagnosis_code, a.rating
FROM medinsight_analytics.v_admission_activity a JOIN medinsight.feedback f USING (feedback_id)
LEFT JOIN medinsight.admission_diagnoses d ON d.admission_id = a.admission_id
WHERE a.discharged_by_cutoff;

CREATE OR REPLACE VIEW medinsight_powerbi.fact_billing AS
SELECT b.bill_id, b.billed_at::date AS event_date, b.patient_id, b.department_id, a.doctor_id,
       coalesce(d.diagnosis_code, 'UNSPECIFIED') AS diagnosis_code,
       b.total_charge AS gross_charge, b.treatment_charge, b.insurance_covered, b.patient_responsibility,
       b.patient_paid, b.patient_outstanding, b.payment_status
FROM medinsight_analytics.v_financial_activity b JOIN medinsight.admissions a USING (admission_id)
LEFT JOIN medinsight.admission_diagnoses d USING (admission_id);

CREATE OR REPLACE VIEW medinsight_powerbi.fact_revenue AS
SELECT r.bill_id, r.recognized_at::date AS event_date, r.patient_id, r.department_id, r.doctor_id,
       coalesce(d.diagnosis_code, 'UNSPECIFIED') AS diagnosis_code,
       r.total_charge AS gross_service_charge, r.contractual_adjustment, r.recognized_revenue
FROM medinsight_analytics.v_recognized_revenue_activity r
LEFT JOIN medinsight.admission_diagnoses d USING (admission_id);
