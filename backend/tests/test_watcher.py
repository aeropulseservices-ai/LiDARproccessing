"""Auto-ingest: an SD card dump goes in, surveys come out."""

import shutil
import time
import uuid
from pathlib import Path

import pytest

from .conftest import db_available

pytestmark = pytest.mark.skipif(not db_available(), reason="needs PostGIS (QSP_DATABASE_URL)")


@pytest.fixture
def env(monkeypatch):
    from app import db
    from app.config import get_settings
    from app.processing import jobs

    db._engine = None
    db.init_db()
    queued: list[int] = []
    monkeypatch.setattr(jobs, "enqueue_survey", lambda sid: (queued.append(sid), f"job{sid}")[1])
    return get_settings(), queued


def _touch_old(folder: Path, age: float = 3600) -> None:
    """Make a copied folder look settled (unchanged for an hour)."""
    import os

    t = time.time() - age
    for p in folder.rglob("*"):
        os.utime(p, (t, t))


def _sd_card(root: Path, synthetic_laz: Path) -> Path:
    """An SD-card-like dump: M4T wide/zoom/thermal frames, an L2 raw mission and a Terra LAS export."""
    card = root / "2026-12-02_north_pit"
    m4t = card / "DCIM" / "DJI_202612021012_001_Mapping"
    m4t.mkdir(parents=True)
    for i in range(8):
        for lens in "WZT":
            (m4t / f"DJI_20261202101500_{i:04d}_{lens}.JPG").write_bytes(b"\xff\xd8fake")
    (m4t / "gcp_list.txt").write_text("EPSG:32617\n")
    l2 = card / "DCIM" / "DJI_202612021100_002_L2"
    l2.mkdir(parents=True)
    # File set copied from a real Zenmuse L2 mission folder.
    for ext in ("LDR", "LDRT", "CLC", "CLI", "DBG", "IMU", "RPOS", "RTB", "RTK", "RTL", "RTS", "SIG"):
        (l2 / f"DJI_20261202141227_0002_L.{ext}").write_bytes(b"raw")
    (l2 / "DJI_20261202141118_0001_D.RPT").write_bytes(b"raw")
    (l2 / "DJI_202612021409_005_LaceySprings.MRK").write_bytes(b"raw")
    (l2 / "DJI_20261202110000_0001.JPG").write_bytes(b"\xff\xd8l2rgb")
    las = card / "terra_export"
    las.mkdir()
    shutil.copy(synthetic_laz, las / "cloud.laz")
    return card


def test_sd_card_dump_becomes_three_surveys(env, synthetic_laz):
    from app.db import session_scope
    from app.models import Site, Survey, SurveyKind, SurveyStatus
    from app.storage import raw_dir
    from app.watcher import DONE_MARKER, scan_once, terra_export_dir

    s, queued = env
    site_name = f"Quarry {uuid.uuid4().hex[:6]}"
    card = _sd_card(s.ingest_dir / site_name, synthetic_laz)

    # A copy still in progress is left alone.
    assert scan_once(now=time.time()) == []
    _touch_old(card)
    ids = scan_once()
    assert len(ids) == 3
    assert (card / DONE_MARKER).exists()
    assert scan_once() == []  # not imported twice

    with session_scope() as db:
        surveys = {sv.name: sv for sv in db.query(Survey).filter(Survey.id.in_(ids))}
        site = db.query(Site).filter_by(name=site_name).one()
        photo = surveys["2026-12-02_north_pit (photos)"]
        lidar = surveys["2026-12-02_north_pit (LiDAR)"]
        raw = surveys["2026-12-02_north_pit (L2 raw)"]
        assert photo.kind == SurveyKind.photo and photo.status == SurveyStatus.queued
        assert lidar.kind == SurveyKind.lidar and lidar.status == SurveyStatus.queued
        assert raw.status == SurveyStatus.awaiting_decode and "DJI Terra" in raw.status_message
        assert str(photo.captured_on) == "2026-12-02"
        photo_files = sorted(p.name for p in raw_dir(site.id, photo.id).iterdir())
        raw_id, site_id = raw.id, site.id
        photo_id, lidar_id = photo.id, lidar.id

    # Only the 8 wide frames (no zoom/thermal, no L2 RGB frames) plus the GCP file.
    assert len(photo_files) == 9 and "gcp_list.txt" in photo_files
    assert all(n.endswith("_W.JPG") for n in photo_files if n.endswith(".JPG"))
    # Photo and LiDAR were both queued straight away (separate workers run them together).
    assert set(queued) == {photo_id, lidar_id}

    # Terra writes its export; once settled the raw survey is queued too.
    exp = terra_export_dir(raw_id)
    assert exp.is_dir()
    shutil.copy(synthetic_laz, exp / "terra_cloud.las")
    assert raw_id not in scan_once(now=time.time()) and raw_id not in queued  # still settling
    _touch_old(exp)
    scan_once()
    assert raw_id in queued
    assert (raw_dir(site_id, raw_id) / "terra_cloud.las").exists()


def test_photos_route_to_photo_queue_lidar_to_lidar_queue():
    from app.models import SurveyKind
    from app.processing.jobs import QUEUE_LIDAR, QUEUE_PHOTO, queue_for

    assert queue_for(SurveyKind.photo) == QUEUE_PHOTO
    assert queue_for(SurveyKind.lidar) == QUEUE_LIDAR


def test_mapping_photo_filter():
    from app.watcher import mapping_photos

    names = ["a_W.JPG", "a_Z.JPG", "a_T.JPG", "b_W.jpg"]
    assert [p.name for p in mapping_photos([Path(n) for n in names])] == ["a_W.JPG", "b_W.jpg"]
    plain = ["IMG_0001.JPG", "IMG_0002.JPG"]
    assert len(mapping_photos([Path(n) for n in plain])) == 2
