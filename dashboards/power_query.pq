// Create each named query separately in Power Query Advanced Editor.

// Query: PgServer
"localhost:5432" meta [IsParameterQuery = true, Type = "Text", IsParameterQueryRequired = true]

// Query: PgDatabase
"medinsight" meta [IsParameterQuery = true, Type = "Text", IsParameterQueryRequired = true]

// Query: fxMedInsightView
(viewName as text, columnTypes as list) as table =>
    let
        Source = PostgreSQL.Database(PgServer, PgDatabase, [CreateNavigationProperties = false]),
        View = Source{[Schema = "medinsight_powerbi", Item = viewName]}[Data],
        Typed = Table.TransformColumnTypes(View, columnTypes, "en-US")
    in
        Typed

// Query: Dim Date
fxMedInsightView("dim_date", {
    {"calendar_date", type date}, {"date_key", Int64.Type}, {"calendar_year", Int64.Type},
    {"calendar_quarter", Int64.Type}, {"quarter_start", type date}, {"month_number", Int64.Type},
    {"month_name", type text}, {"month_start", type date}, {"year_month", type text}, {"year_month_key", Int64.Type},
    {"iso_year", Int64.Type}, {"iso_week", Int64.Type}, {"week_start", type date}, {"weekday_number", Int64.Type},
    {"weekday_name", type text}, {"is_weekend", type logical}, {"is_observed", type logical},
    {"is_complete_month", type logical}, {"is_complete_year", type logical}
})

// Query: Dim Department
fxMedInsightView("dim_department", {{"department_id", type text}, {"department_name", type text}})

// Query: Dim Patient
fxMedInsightView("dim_patient", {{"patient_id", type text}, {"sex", type text}, {"city", type text}, {"payer_type", type text}})

// Query: Dim Doctor
fxMedInsightView("dim_doctor", {{"doctor_id", type text}, {"doctor_label", type text},
    {"roster_department", type text}, {"years_experience", Int64.Type}})

// Query: Dim Diagnosis
fxMedInsightView("dim_diagnosis", {{"diagnosis_code", type text}, {"diagnosis_name", type text}})

// Query: Dim Bed Service
fxMedInsightView("dim_bed_service", {{"service_level", type text}})

// Query: Model Status
fxMedInsightView("model_status", {{"start_date", type date}, {"observation_cutoff", type date},
    {"icu_supported", type logical}, {"diagnosis_supported", type logical}, {"revenue_supported", type logical},
    {"payment_timing_supported", type logical}})

// Query: Fact Admissions
fxMedInsightView("fact_admissions", {
    {"admission_id", type text}, {"event_date", type date}, {"patient_id", type text}, {"department_id", type text},
    {"doctor_id", type text}, {"diagnosis_code", type text}, {"admission_type", type text}, {"acuity", type text},
    {"age_band", type text}, {"is_unplanned", type logical}, {"admission_wait_minutes", Int64.Type}, {"discharged_by_cutoff", type logical}
})

// Query: Fact Appointments
fxMedInsightView("fact_appointments", {
    {"appointment_id", type text}, {"event_date", type date}, {"patient_id", type text}, {"department_id", type text},
    {"doctor_id", type text}, {"appointment_type", type text}, {"booking_channel", type text}, {"status", type text}, {"wait_minutes", Int64.Type}
})

// Query: Fact Bed Days
fxMedInsightView("fact_bed_days", {
    {"event_date", type date}, {"department_id", type text}, {"service_level", type text}, {"staffed_beds", Int64.Type},
    {"occupied_seconds", Int64.Type}, {"capacity_seconds", Int64.Type}
})

// Query: Fact Readmissions
fxMedInsightView("fact_readmissions", {
    {"admission_id", type text}, {"event_date", type date}, {"patient_id", type text}, {"department_id", type text}, {"doctor_id", type text},
    {"diagnosis_code", type text}, {"age_band", type text}, {"acuity", type text}, {"length_of_stay_days", type number},
    {"eligible_7d", type logical}, {"eligible_30d", type logical}, {"readmitted_7d", type logical}, {"readmitted_30d", type logical}
})

// Query: Fact Feedback
fxMedInsightView("fact_feedback", {
    {"feedback_id", type text}, {"event_date", type date}, {"submitted_date", type date}, {"admission_id", type text},
    {"patient_id", type text}, {"department_id", type text}, {"doctor_id", type text}, {"diagnosis_code", type text}, {"rating", Int64.Type}
})

// Query: Fact Billing
fxMedInsightView("fact_billing", {
    {"bill_id", type text}, {"event_date", type date}, {"patient_id", type text}, {"department_id", type text}, {"doctor_id", type text},
    {"diagnosis_code", type text}, {"gross_charge", Currency.Type}, {"treatment_charge", Currency.Type}, {"insurance_covered", Currency.Type},
    {"patient_responsibility", Currency.Type}, {"patient_paid", Currency.Type}, {"patient_outstanding", Currency.Type}, {"payment_status", type text}
})

// Query: Fact Revenue
fxMedInsightView("fact_revenue", {
    {"bill_id", type text}, {"event_date", type date}, {"patient_id", type text}, {"department_id", type text}, {"doctor_id", type text},
    {"diagnosis_code", type text}, {"gross_service_charge", Currency.Type}, {"contractual_adjustment", Currency.Type}, {"recognized_revenue", Currency.Type}
})
