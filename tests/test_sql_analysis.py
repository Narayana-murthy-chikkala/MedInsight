import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from scripts.run_sql_analysis import CATEGORIES, PLAN_QUERIES, read_catalog


def test_query_catalog_covers_each_category_with_explanations():
    queries = read_catalog()
    assert len(queries) >= 35
    assert set(CATEGORIES) == {query.category for query in queries.values()}
    assert set(PLAN_QUERIES) <= queries.keys()
    for query in queries.values():
        assert set(query.metadata) == {"question", "kpi", "logic", "interpretation"}
        assert all(query.metadata.values())


def test_readmission_horizon_boundaries_and_intervening_elective_visit(local_postgres_engine):
    engine = local_postgres_engine
    if engine is None:
        dsn = os.environ.get("MEDINSIGHT_ANALYSIS_TEST_DATABASE_URL")
        if not dsn:
            pytest.skip("MEDINSIGHT_ANALYSIS_TEST_DATABASE_URL is required for the live analytics boundary test")
        pytest.importorskip("psycopg")
        url = make_url(dsn)
        if url.drivername != "postgresql+psycopg" or not (url.database or "").startswith("medinsight_test"):
            pytest.fail("Configure a separate medinsight_test* PostgreSQL database with the analytics views installed")
        engine = create_engine(url, hide_parameters=True)

    try:
        with engine.connect() as connection, connection.begin() as transaction:
            connection.exec_driver_sql("UPDATE medinsight_analytics.reporting_period SET start_date = '2024-01-01', observation_cutoff = '2026-01-01'")
            patients = connection.exec_driver_sql("""
                SELECT p.patient_id FROM medinsight.patients p
                WHERE NOT EXISTS (SELECT 1 FROM medinsight.admissions a WHERE a.patient_id = p.patient_id)
                ORDER BY p.patient_id LIMIT 3
            """).scalars().all()
            assert len(patients) == 3
            doctor, department = connection.exec_driver_sql("SELECT doctor_id, department_id FROM medinsight.doctors ORDER BY doctor_id LIMIT 1").one()
            cases = [
                ("analysis-test-index", patients[0], "2025-11-20", "2025-11-21", "Elective"),
                ("analysis-test-planned", patients[0], "2025-11-23", "2025-11-24", "Elective"),
                ("analysis-test-return", patients[0], "2025-11-28", "2025-11-29", "Urgent"),
                ("analysis-test-30d", patients[1], "2025-12-01", "2025-12-02", "Elective"),
                ("analysis-test-cutoff", patients[1], "2026-01-01", "2026-01-02", "Emergency"),
                ("analysis-test-7d", patients[2], "2025-12-24", "2025-12-25", "Elective"),
                ("analysis-test-censored-return", patients[2], "2025-12-29", "2025-12-30", "Emergency"),
            ]
            insert = text("""
                INSERT INTO medinsight.admissions (admission_id, patient_id, department_id, doctor_id,
                    admission_type, acuity, arrival_at, admitted_at, discharged_at, admission_wait_minutes,
                    discharge_disposition, length_of_stay_days, age_at_admission_years)
                VALUES (:id, :patient, :dept, :doctor, :kind, 'Low', :admitted, :admitted, :discharged, 0, 'Home', 1, 50)
            """)
            for record, patient, admitted, discharged, kind in cases:
                connection.execute(insert, {"id": record, "patient": patient, "dept": department, "doctor": doctor,
                                            "admitted": admitted, "discharged": discharged, "kind": kind})
            results = connection.exec_driver_sql("""
                SELECT admission_id, eligible_7d, eligible_30d, observed_unplanned_7d, first_unplanned_admission_id
                FROM medinsight_analytics.v_readmission_index WHERE admission_id LIKE 'analysis-test-%%'
            """)
            observed = {row[0]: tuple(row[1:]) for row in results}
            assert observed["analysis-test-index"] == (True, True, True, "analysis-test-return")
            assert observed["analysis-test-30d"] == (True, False, False, None)
            assert observed["analysis-test-7d"] == (False, False, True, "analysis-test-censored-return")
            assert "analysis-test-cutoff" not in observed
            transaction.rollback()
    finally:
        if local_postgres_engine is None:
            engine.dispose()
