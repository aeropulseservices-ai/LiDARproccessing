import logging

from fastapi import FastAPI
from sqlalchemy import text

from .config import get_settings
from .db import engine, init_db
from .routers import sites, surveys

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="Local Survey Platform", version="0.1.0")
app.include_router(sites.router)
app.include_router(surveys.router)


@app.on_event("startup")
def _startup() -> None:
    init_db()
    s = get_settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)


@app.get("/api/health")
def health():
    """Checks every dependency so the runbook has one place to look."""
    s = get_settings()
    out = {"api": "ok"}
    try:
        with engine().connect() as c:
            out["db"] = c.execute(text("SELECT postgis_version()")).scalar()
    except Exception as e:
        out["db"] = f"error: {e}"
    try:
        from redis import Redis

        Redis.from_url(s.redis_url).ping()
        out["redis"] = "ok"
    except Exception as e:
        out["redis"] = f"error: {e}"
    try:
        from .processing.photo import node_from_url

        info = node_from_url(s.nodeodm_url, s.nodeodm_token).info()
        out["nodeodm"] = {"version": info.version, "engine": info.engine_version, "queue": info.task_queue_count}
    except Exception as e:
        out["nodeodm"] = f"unreachable: {e}"
    try:
        import shutil

        du = shutil.disk_usage(s.data_dir)
        out["disk_free_gb"] = round(du.free / 1e9, 1)
    except Exception:
        pass
    return out
