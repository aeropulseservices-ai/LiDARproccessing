from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All runtime settings come from environment variables (see .env.example)."""

    model_config = SettingsConfigDict(env_prefix="QSP_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://qsp:qsp@db:5432/qsp"
    redis_url: str = "redis://redis:6379/0"
    nodeodm_url: str = "http://nodeodm:3000"
    nodeodm_token: str = ""

    # Where processed surveys live (mirrored disk / NAS in production).
    data_dir: Path = Path("/data")
    # Where SD cards or field laptops drop raw survey folders.
    ingest_dir: Path = Path("/ingest")

    # Processing defaults. Long jobs are fine: they run in the background queue.
    job_timeout_seconds: int = 48 * 3600
    lidar_resolution_m: float = 0.10
    nodeodm_poll_seconds: int = 10

    # Auto-ingest: drop a folder in ingest_dir/<Site name>/<flight folder>/ and
    # the watcher creates and processes the surveys once the copy has settled.
    watch_interval_seconds: int = 20
    ingest_settle_seconds: int = 90  # folder unchanged this long = copy finished
    auto_process: bool = True
    # Raw L2 missions are decoded in DJI Terra; Terra's LAS export goes here.
    terra_export_dirname: str = "_terra_export"
    # Files that mark a folder as a raw Zenmuse L1/L2 mission (needs DJI Terra).
    # Matches a real L2 SD card: .LDR .LDRT .CLC .CLI .IMU .RTK .RTB .RTL .RTS .SIG .RPOS .RPT .DBG (+ .MRK)
    raw_lidar_ext: tuple[str, ...] = (".ldr", ".ldrt", ".clc", ".cli", ".imu", ".rtk", ".rtb", ".rtl", ".rts",
                                      ".sig", ".rpt", ".rpos", ".dbg")

    # Upload guard rails.
    allowed_photo_ext: tuple[str, ...] = (".jpg", ".jpeg", ".tif", ".tiff", ".dng", ".png")
    allowed_lidar_ext: tuple[str, ...] = (".las", ".laz")
    allowed_aux_names: tuple[str, ...] = ("gcp_list.txt", "geo.txt", "image_groups.txt")


@lru_cache
def get_settings() -> Settings:
    return Settings()
