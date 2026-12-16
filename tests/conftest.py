import os

import pytest
from dotenv import load_dotenv
from sqlalchemy import text

from scripts.load_data import ROOT, engine_from_env


@pytest.fixture
def local_postgres_engine():
    if os.environ.get("MEDINSIGHT_TEST_LOCAL") != "1":
        yield None
        return

    env_file = ROOT / ".env"
    if not env_file.is_file():
        pytest.fail("Local PostgreSQL testing requires the root .env file")
    load_dotenv(env_file, override=False)
    engine = engine_from_env()
    try:
        if engine.url.host not in {"localhost", "127.0.0.1", "::1"} or engine.url.port != 5432 or engine.url.database != "medinsight":
            pytest.fail("Local PostgreSQL testing requires the medinsight database on localhost:5432")
        with engine.connect() as connection:
            identity = connection.execute(text("SELECT current_database(), inet_server_port()")).one()
            if identity != ("medinsight", 5432):
                pytest.fail("The server does not match the requested local PostgreSQL test target")
        yield engine
    finally:
        engine.dispose()
