-- Execute in a single transaction, in the target database.
CREATE SCHEMA IF NOT EXISTS medinsight;
CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public;
SET LOCAL search_path TO medinsight, public;

CREATE TABLE IF NOT EXISTS patients (
    patient_id text PRIMARY KEY CHECK (btrim(patient_id) <> ''),
    full_name text NOT NULL CHECK (btrim(full_name) <> ''),
    date_of_birth date NOT NULL,
    sex text NOT NULL CHECK (sex IN ('F', 'M', 'X')),
    city text NOT NULL CHECK (btrim(city) <> ''),
    email text,
    phone text,
    payer_type text NOT NULL CHECK (payer_type IN ('Commercial', 'Public', 'Self-pay'))
);

CREATE TABLE IF NOT EXISTS departments (
    department_id text PRIMARY KEY CHECK (btrim(department_id) <> ''),
    department_name text NOT NULL UNIQUE CHECK (btrim(department_name) <> '')
);

CREATE TABLE IF NOT EXISTS doctors (
    doctor_id text PRIMARY KEY CHECK (btrim(doctor_id) <> ''),
    department_id text NOT NULL REFERENCES departments (department_id),
    full_name text NOT NULL CHECK (btrim(full_name) <> ''),
    years_experience smallint NOT NULL CHECK (years_experience BETWEEN 0 AND 125),
    UNIQUE (doctor_id, department_id)
);

CREATE TABLE IF NOT EXISTS beds (
    bed_id text PRIMARY KEY CHECK (btrim(bed_id) <> ''),
    department_id text NOT NULL REFERENCES departments (department_id),
    ward_name text NOT NULL CHECK (btrim(ward_name) <> ''),
    bed_type text NOT NULL CHECK (bed_type IN ('Observation', 'Medical', 'Telemetry', 'Surgical', 'Pediatric'))
);

CREATE TABLE IF NOT EXISTS admissions (
    admission_id text PRIMARY KEY CHECK (btrim(admission_id) <> ''),
    patient_id text NOT NULL REFERENCES patients (patient_id),
    department_id text NOT NULL REFERENCES departments (department_id),
    doctor_id text NOT NULL,
    admission_type text NOT NULL CHECK (admission_type IN ('Emergency', 'Urgent', 'Elective')),
    acuity text NOT NULL CHECK (acuity IN ('Low', 'Moderate', 'High')),
    arrival_at timestamp(0) without time zone NOT NULL,
    admitted_at timestamp(0) without time zone NOT NULL,
    discharged_at timestamp(0) without time zone NOT NULL,
    admission_wait_minutes integer NOT NULL CHECK (admission_wait_minutes >= 0),
    discharge_disposition text NOT NULL CHECK (discharge_disposition IN ('Home', 'Home with support', 'Rehabilitation')),
    length_of_stay_days numeric(15, 6) NOT NULL CHECK (length_of_stay_days > 0),
    age_at_admission_years smallint NOT NULL CHECK (age_at_admission_years BETWEEN 0 AND 125),
    FOREIGN KEY (doctor_id, department_id) REFERENCES doctors (doctor_id, department_id) DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT admission_chronology CHECK (arrival_at <= admitted_at AND admitted_at < discharged_at),
    CONSTRAINT admission_patient_no_overlap EXCLUDE USING gist (
        patient_id WITH =, tsrange(arrival_at, discharged_at, '[)') WITH &&
    ) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE IF NOT EXISTS appointments (
    appointment_id text PRIMARY KEY CHECK (btrim(appointment_id) <> ''),
    patient_id text NOT NULL REFERENCES patients (patient_id),
    department_id text NOT NULL REFERENCES departments (department_id),
    doctor_id text NOT NULL,
    appointment_type text NOT NULL CHECK (appointment_type IN ('New visit', 'Follow-up', 'Procedure')),
    booking_channel text NOT NULL CHECK (booking_channel IN ('Online', 'Phone', 'Referral')),
    status text NOT NULL CHECK (status IN ('Completed', 'Cancelled', 'No-show')),
    booked_at timestamp(0) without time zone NOT NULL,
    scheduled_at timestamp(0) without time zone NOT NULL,
    check_in_at timestamp(0) without time zone,
    consultation_start_at timestamp(0) without time zone,
    consultation_end_at timestamp(0) without time zone,
    wait_minutes integer CHECK (wait_minutes >= 0),
    consultation_duration_minutes numeric(15, 6) CHECK (consultation_duration_minutes > 0),
    FOREIGN KEY (doctor_id, department_id) REFERENCES doctors (doctor_id, department_id) DEFERRABLE INITIALLY DEFERRED,
    UNIQUE (doctor_id, scheduled_at) DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT appointment_booking_order CHECK (booked_at < scheduled_at),
    CONSTRAINT appointment_attendance CHECK (
        (status = 'Completed'
            AND check_in_at IS NOT NULL AND consultation_start_at IS NOT NULL AND consultation_end_at IS NOT NULL
            AND wait_minutes IS NOT NULL AND consultation_duration_minutes IS NOT NULL
            AND booked_at < check_in_at AND check_in_at <= consultation_start_at
            AND scheduled_at <= consultation_start_at AND consultation_start_at < consultation_end_at)
        OR (status IN ('Cancelled', 'No-show')
            AND check_in_at IS NULL AND consultation_start_at IS NULL AND consultation_end_at IS NULL
            AND wait_minutes IS NULL AND consultation_duration_minutes IS NULL)
    ),
    CONSTRAINT appointment_doctor_no_overlap EXCLUDE USING gist (
        doctor_id WITH =, tsrange(consultation_start_at, consultation_end_at, '[)') WITH &&
    ) WHERE (status = 'Completed') DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT appointment_patient_no_overlap EXCLUDE USING gist (
        patient_id WITH =, tsrange(check_in_at, consultation_end_at, '[)') WITH &&
    ) WHERE (status = 'Completed') DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE IF NOT EXISTS bed_allocations (
    allocation_id text PRIMARY KEY CHECK (btrim(allocation_id) <> ''),
    admission_id text NOT NULL REFERENCES admissions (admission_id) UNIQUE DEFERRABLE INITIALLY DEFERRED,
    bed_id text NOT NULL REFERENCES beds (bed_id),
    allocated_at timestamp(0) without time zone NOT NULL,
    released_at timestamp(0) without time zone NOT NULL,
    allocation_duration_hours numeric(15, 6) NOT NULL CHECK (allocation_duration_hours > 0),
    CONSTRAINT bed_allocation_chronology CHECK (allocated_at < released_at),
    CONSTRAINT bed_allocations_no_overlap EXCLUDE USING gist (
        bed_id WITH =, tsrange(allocated_at, released_at, '[)') WITH &&
    ) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE IF NOT EXISTS billing (
    bill_id text PRIMARY KEY CHECK (btrim(bill_id) <> ''),
    admission_id text NOT NULL REFERENCES admissions (admission_id) UNIQUE DEFERRABLE INITIALLY DEFERRED,
    billed_at timestamp(0) without time zone NOT NULL,
    currency text NOT NULL CHECK (currency = 'USD'),
    room_charge numeric(15, 2) NOT NULL CHECK (room_charge >= 0),
    treatment_charge numeric(15, 2) NOT NULL CHECK (treatment_charge >= 0),
    medication_charge numeric(15, 2) NOT NULL CHECK (medication_charge >= 0),
    diagnostics_charge numeric(15, 2) NOT NULL CHECK (diagnostics_charge >= 0),
    total_charge numeric(15, 2) NOT NULL,
    insurance_covered numeric(15, 2) NOT NULL CHECK (insurance_covered >= 0),
    patient_responsibility numeric(15, 2) NOT NULL CHECK (patient_responsibility >= 0),
    patient_paid numeric(15, 2) NOT NULL CHECK (patient_paid >= 0),
    payment_status text NOT NULL,
    CONSTRAINT bill_amounts_reconcile CHECK (
        total_charge = room_charge + treatment_charge + medication_charge + diagnostics_charge
        AND total_charge = insurance_covered + patient_responsibility
    ),
    CONSTRAINT bill_payment_status CHECK (
        (payment_status = 'Paid' AND patient_paid = patient_responsibility)
        OR (payment_status = 'Partial' AND patient_paid > 0 AND patient_paid < patient_responsibility)
        OR (payment_status = 'Outstanding' AND patient_paid = 0 AND patient_responsibility > 0)
    )
);

CREATE TABLE IF NOT EXISTS feedback (
    feedback_id text PRIMARY KEY CHECK (btrim(feedback_id) <> ''),
    admission_id text NOT NULL REFERENCES admissions (admission_id) UNIQUE DEFERRABLE INITIALLY DEFERRED,
    submitted_at timestamp(0) without time zone NOT NULL,
    rating smallint NOT NULL CHECK (rating BETWEEN 1 AND 5),
    submission_channel text NOT NULL CHECK (submission_channel IN ('Email', 'SMS', 'Phone', 'Patient portal')),
    comments text
);

CREATE INDEX IF NOT EXISTS doctors_department_idx ON doctors (department_id);
CREATE TABLE IF NOT EXISTS bed_designations (
    bed_id text PRIMARY KEY REFERENCES beds (bed_id),
    service_level text NOT NULL CHECK (service_level IN ('ICU', 'Ward'))
);

CREATE TABLE IF NOT EXISTS diagnoses (
    diagnosis_code text PRIMARY KEY CHECK (diagnosis_code LIKE 'SIM-%'),
    diagnosis_name text NOT NULL,
    department_id text NOT NULL REFERENCES departments (department_id)
);

CREATE TABLE IF NOT EXISTS admission_diagnoses (
    admission_id text PRIMARY KEY REFERENCES admissions (admission_id),
    diagnosis_code text NOT NULL REFERENCES diagnoses (diagnosis_code)
);

CREATE TABLE IF NOT EXISTS revenue_recognition (
    bill_id text PRIMARY KEY REFERENCES billing (bill_id),
    recognized_at timestamp(0) without time zone NOT NULL,
    contractual_adjustment numeric(15, 2) NOT NULL CHECK (contractual_adjustment >= 0),
    recognized_revenue numeric(15, 2) NOT NULL CHECK (recognized_revenue >= 0)
);

CREATE INDEX IF NOT EXISTS diagnosis_department_idx ON diagnoses (department_id);
CREATE INDEX IF NOT EXISTS admission_diagnosis_code_idx ON admission_diagnoses (diagnosis_code);
CREATE INDEX IF NOT EXISTS revenue_recognition_time_idx ON revenue_recognition (recognized_at);
CREATE INDEX IF NOT EXISTS beds_department_idx ON beds (department_id);
CREATE INDEX IF NOT EXISTS admissions_patient_time_idx ON admissions (patient_id, admitted_at);
CREATE INDEX IF NOT EXISTS admissions_department_time_idx ON admissions (department_id, admitted_at);
CREATE INDEX IF NOT EXISTS admissions_doctor_idx ON admissions (doctor_id, department_id);
CREATE INDEX IF NOT EXISTS appointments_patient_time_idx ON appointments (patient_id, scheduled_at);
CREATE INDEX IF NOT EXISTS appointments_department_time_idx ON appointments (department_id, scheduled_at);
CREATE INDEX IF NOT EXISTS bed_allocations_bed_time_idx ON bed_allocations (bed_id, allocated_at);

CREATE OR REPLACE VIEW v_admission_details AS
SELECT a.admission_id, a.patient_id, a.department_id, d.department_name, a.doctor_id,
       a.admission_type, a.acuity, a.arrival_at, a.admitted_at, a.discharged_at,
       a.admission_wait_minutes, a.length_of_stay_days, a.age_at_admission_years,
       a.discharge_disposition, ba.bed_id, p.payer_type, b.total_charge, b.currency, f.rating
FROM admissions AS a
JOIN departments AS d USING (department_id)
JOIN patients AS p USING (patient_id)
LEFT JOIN bed_allocations AS ba USING (admission_id)
LEFT JOIN billing AS b USING (admission_id)
LEFT JOIN feedback AS f USING (admission_id);

CREATE OR REPLACE VIEW v_appointment_details AS
SELECT a.appointment_id, a.patient_id, a.doctor_id, a.department_id, d.department_name,
       a.appointment_type, a.booking_channel, a.status, a.booked_at, a.scheduled_at,
       a.check_in_at, a.consultation_start_at, a.consultation_end_at, a.wait_minutes, a.consultation_duration_minutes
FROM appointments AS a
JOIN departments AS d USING (department_id);

CREATE OR REPLACE VIEW v_bed_occupancy_intervals AS
SELECT ba.allocation_id, ba.admission_id, ba.bed_id, b.department_id, d.department_name,
       b.ward_name, b.bed_type, ba.allocated_at, ba.released_at, ba.allocation_duration_hours
FROM bed_allocations AS ba
JOIN beds AS b USING (bed_id)
JOIN departments AS d USING (department_id);
