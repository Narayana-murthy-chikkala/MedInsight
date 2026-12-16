WITH period AS (
    SELECT start_date, observation_cutoff FROM medinsight_analytics.reporting_period
), direct_discharges AS (
    SELECT a.admission_id, a.patient_id, a.discharged_at, w.observation_cutoff
    FROM medinsight.admissions a CROSS JOIN period w
    WHERE a.discharged_at >= w.start_date AND a.discharged_at < w.observation_cutoff
), independent_readmission AS (
    SELECT horizon, count(*) FILTER (WHERE horizon_end < observation_cutoff) AS eligible,
           count(*) FILTER (WHERE horizon_end < observation_cutoff AND EXISTS (
               SELECT 1 FROM medinsight.admissions r
               WHERE r.patient_id = d.patient_id AND r.admitted_at > d.discharged_at AND r.admitted_at <= horizon_end
                 AND r.admission_type IN ('Emergency', 'Urgent')
           )) AS outcomes
    FROM direct_discharges d CROSS JOIN (VALUES (7), (30)) h(horizon)
    CROSS JOIN LATERAL (SELECT discharged_at + make_interval(days => horizon) AS horizon_end) e
    GROUP BY horizon
), view_readmission AS (
    SELECT 7 AS horizon, count(*) FILTER (WHERE eligible_7d) AS eligible,
           count(*) FILTER (WHERE eligible_7d AND observed_unplanned_7d) AS outcomes
    FROM medinsight_analytics.v_readmission_index
    UNION ALL
    SELECT 30, count(*) FILTER (WHERE eligible_30d), count(*) FILTER (WHERE eligible_30d AND observed_unplanned_30d)
    FROM medinsight_analytics.v_readmission_index
)
SELECT 'calendar_days' AS check_name, (SELECT count(*) FROM medinsight_analytics.v_days)::numeric AS actual,
       (SELECT observation_cutoff - start_date FROM period)::numeric AS expected
UNION ALL
SELECT 'admission_view_grain', (SELECT count(*) FROM medinsight_analytics.v_admission_activity),
       (SELECT count(*) FROM medinsight.admissions a CROSS JOIN period w WHERE a.admitted_at >= w.start_date AND a.admitted_at < w.observation_cutoff)
UNION ALL
SELECT 'appointment_view_grain', (SELECT count(*) FROM medinsight_analytics.v_appointment_activity),
       (SELECT count(*) FROM medinsight.appointments a CROSS JOIN period w WHERE a.scheduled_at >= w.start_date AND a.scheduled_at < w.observation_cutoff)
UNION ALL
SELECT 'discharge_view_grain', (SELECT count(*) FROM medinsight_analytics.v_readmission_index), (SELECT count(*) FROM direct_discharges)
UNION ALL
SELECT 'billing_view_grain', (SELECT count(*) FROM medinsight_analytics.v_financial_activity),
       (SELECT count(*) FROM medinsight.billing b CROSS JOIN period w WHERE b.billed_at >= w.start_date AND b.billed_at < w.observation_cutoff)
UNION ALL
SELECT 'monthly_scorecard_admissions', (SELECT coalesce(sum(admissions), 0) FROM medinsight_analytics.v_department_monthly),
       (SELECT count(*) FROM medinsight_analytics.v_admission_activity)
UNION ALL
SELECT 'monthly_scorecard_appointments', (SELECT coalesce(sum(appointments), 0) FROM medinsight_analytics.v_department_monthly),
       (SELECT count(*) FROM medinsight_analytics.v_appointment_activity)
UNION ALL
SELECT 'bed_capacity_date_department_grain', (SELECT count(*) FROM medinsight_analytics.v_bed_occupancy_daily),
       (SELECT count(*) FROM medinsight_analytics.v_days) * (SELECT count(*) FROM medinsight.departments)
UNION ALL
SELECT 'invalid_bed_usage_or_capacity', (SELECT count(*) FROM medinsight_analytics.v_bed_occupancy_daily WHERE occupied_seconds < 0 OR occupied_seconds > capacity_seconds OR occupied_seconds + available_seconds <> capacity_seconds), 0
UNION ALL
SELECT 'occupied_seconds_reconcile', (SELECT coalesce(sum(occupied_seconds), 0) FROM medinsight_analytics.v_bed_occupancy_daily),
       (SELECT coalesce(sum(extract(epoch FROM (least(b.released_at, w.observation_cutoff::timestamp) - greatest(b.allocated_at, w.start_date::timestamp)))), 0)
        FROM medinsight.bed_allocations b CROSS JOIN period w WHERE b.allocated_at < w.observation_cutoff AND b.released_at > w.start_date)
UNION ALL
SELECT 'readmission_' || v.horizon || 'd_eligible', v.eligible, coalesce(i.eligible, 0)
FROM view_readmission v LEFT JOIN independent_readmission i USING (horizon)
UNION ALL
SELECT 'readmission_' || v.horizon || 'd_events', v.outcomes, coalesce(i.outcomes, 0)
FROM view_readmission v LEFT JOIN independent_readmission i USING (horizon)
UNION ALL
SELECT 'gross_billing_reconciliation', coalesce(sum(total_charge), 0), coalesce(sum(room_charge + treatment_charge + medication_charge + diagnostics_charge), 0)
FROM medinsight_analytics.v_financial_activity
UNION ALL
SELECT 'patient_responsibility_reconciliation', coalesce(sum(patient_responsibility), 0), coalesce(sum(patient_paid + patient_outstanding), 0)
FROM medinsight_analytics.v_financial_activity;
