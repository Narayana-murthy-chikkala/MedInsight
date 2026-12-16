"""CSV column order and types shared by generation and validation."""

COLUMNS = {
    "patients": (
        "patient_id", "full_name", "date_of_birth", "sex", "city", "email", "phone", "payer_type",
    ),
    "departments": ("department_id", "department_name"),
    "doctors": ("doctor_id", "department_id", "full_name", "years_experience"),
    "beds": ("bed_id", "department_id", "ward_name", "bed_type"),
    "admissions": (
        "admission_id", "patient_id", "department_id", "doctor_id", "admission_type", "acuity",
        "arrival_at", "admitted_at", "discharged_at", "admission_wait_minutes", "discharge_disposition",
    ),
    "appointments": (
        "appointment_id", "patient_id", "department_id", "doctor_id", "appointment_type", "booking_channel",
        "status", "booked_at", "scheduled_at", "check_in_at", "consultation_start_at", "consultation_end_at",
        "wait_minutes",
    ),
    "bed_allocations": ("allocation_id", "admission_id", "bed_id", "allocated_at", "released_at"),
    "billing": (
        "bill_id", "admission_id", "billed_at", "currency", "room_charge", "treatment_charge",
        "medication_charge", "diagnostics_charge", "total_charge", "insurance_covered", "patient_responsibility",
        "patient_paid", "payment_status",
    ),
    "feedback": (
        "feedback_id", "admission_id", "submitted_at", "rating", "submission_channel", "comments",
    ),
}

TIMESTAMPS = {
    "admissions": ("arrival_at", "admitted_at", "discharged_at"),
    "appointments": ("booked_at", "scheduled_at", "check_in_at", "consultation_start_at", "consultation_end_at"),
    "bed_allocations": ("allocated_at", "released_at"),
    "billing": ("billed_at",),
    "feedback": ("submitted_at",),
}
INTEGERS = {
    "doctors": ("years_experience",),
    "admissions": ("admission_wait_minutes",),
    "appointments": ("wait_minutes",),
    "feedback": ("rating",),
}
CHARGES = ("room_charge", "treatment_charge", "medication_charge", "diagnostics_charge")
MONEY = (*CHARGES, "total_charge", "insurance_covered", "patient_responsibility", "patient_paid")

FOREIGN_KEYS = {
    "doctors": {"department_id": "departments"},
    "beds": {"department_id": "departments"},
    "admissions": {"patient_id": "patients", "department_id": "departments", "doctor_id": "doctors"},
    "appointments": {"patient_id": "patients", "department_id": "departments", "doctor_id": "doctors"},
    "bed_allocations": {"admission_id": "admissions", "bed_id": "beds"},
    "billing": {"admission_id": "admissions"},
    "feedback": {"admission_id": "admissions"},
}

MISSING_FIELDS = {
    "patients": ("email", "phone"),
    "feedback": ("comments",),
}
FORMATTING_FIELDS = {"patients": {"city"}, "feedback": {"submission_channel"}}
APPOINTMENT_ATTENDANCE = (*TIMESTAMPS["appointments"][2:], "wait_minutes")
