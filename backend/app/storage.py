"""Where files live on disk. Everything is relative to settings.data_dir so the
archive can be moved to a NAS without rewriting the database."""

import re
from pathlib import Path

from .config import get_settings

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def survey_dir(site_id: int, survey_id: int) -> Path:
    return get_settings().data_dir / "sites" / str(site_id) / "surveys" / str(survey_id)


def raw_dir(site_id: int, survey_id: int) -> Path:
    return survey_dir(site_id, survey_id) / "raw"


def work_dir(site_id: int, survey_id: int) -> Path:
    return survey_dir(site_id, survey_id) / "work"


def outputs_dir(site_id: int, survey_id: int) -> Path:
    return survey_dir(site_id, survey_id) / "outputs"


def rel(path: Path) -> str:
    return str(Path(path).resolve().relative_to(get_settings().data_dir.resolve()))


def abs_data_path(relative: str) -> Path:
    """Resolve a stored relative path, refusing anything outside data_dir."""
    root = get_settings().data_dir.resolve()
    p = (root / relative).resolve()
    if root != p and root not in p.parents:
        raise ValueError("path escapes data directory")
    return p


def safe_filename(name: str) -> str:
    name = Path(name).name  # strip any directory part sent by the browser
    cleaned = _SAFE_NAME.sub("_", name).strip("._")
    if not cleaned:
        raise ValueError("empty file name")
    return cleaned


def safe_ingest_path(relative: str) -> Path:
    root = get_settings().ingest_dir.resolve()
    p = (root / relative).resolve()
    if root != p and root not in p.parents:
        raise ValueError("path escapes ingest directory")
    return p
