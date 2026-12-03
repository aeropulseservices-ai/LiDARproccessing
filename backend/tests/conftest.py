import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolated_dirs(tmp_path, monkeypatch):
    """Every test gets its own data and ingest directories."""
    monkeypatch.setenv("QSP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("QSP_INGEST_DIR", str(tmp_path / "ingest"))
    (tmp_path / "data").mkdir()
    (tmp_path / "ingest").mkdir()
    from app.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def synthetic_laz(tmp_path_factory) -> Path:
    from app.synthetic import write_las

    return write_las(tmp_path_factory.mktemp("syn") / "site.laz")


def db_available() -> bool:
    url = os.environ.get("QSP_DATABASE_URL")
    if not url:
        return False
    try:
        from sqlalchemy import create_engine, text

        with create_engine(url).connect() as c:
            c.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
