"""API integration test against a real PostGIS (run inside the compose stack:
`docker compose run --rm api pytest`). Processing runs inline instead of
through Redis so the whole path is checked in one process."""

import shutil

import pytest

from .conftest import db_available

pytestmark = pytest.mark.skipif(not db_available(), reason="needs PostGIS (QSP_DATABASE_URL)")


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient

    from app import db
    from app.processing import jobs
    from app.routers import surveys

    db._engine = None  # pick up this test's settings
    monkeypatch.setattr(surveys, "enqueue_survey", lambda sid: (jobs.process_survey(sid), "inline")[1])
    from app.main import app

    with TestClient(app) as c:
        yield c


def test_site_survey_lidar_end_to_end(client, synthetic_laz, tmp_path):
    import uuid

    name = f"Test quarry {uuid.uuid4().hex[:6]}"
    r = client.post("/api/sites", json={"name": name, "horizontal_epsg": 32617, "vertical_datum": "NAVD88"})
    assert r.status_code == 201, r.text
    site = r.json()
    assert client.post("/api/sites", json={"name": name}).status_code == 409
    assert client.post("/api/sites", json={"name": name + "x", "horizontal_epsg": 999999}).status_code == 422

    r = client.post(f"/api/sites/{site['id']}/surveys", json={"name": "Pile test", "kind": "lidar", "captured_on": "2026-12-01"})
    assert r.status_code == 201, r.text
    sv = r.json()

    # Processing with no files is refused.
    assert client.post(f"/api/surveys/{sv['id']}/process").status_code == 422

    # Wrong file types are rejected, LAZ accepted, path tricks stripped.
    with open(synthetic_laz, "rb") as f:
        r = client.post(
            f"/api/surveys/{sv['id']}/files",
            files=[("files", ("../../evil.laz", f, "application/octet-stream")),
                   ("files", ("notes.docx", b"x", "application/octet-stream"))],
        )
    assert r.json() == {"saved": ["evil.laz"], "rejected": ["notes.docx"]}

    r = client.post(f"/api/surveys/{sv['id']}/process")
    assert r.status_code == 200, r.text
    out = client.get(f"/api/surveys/{sv['id']}").json()
    assert out["status"] == "completed", out["status_message"]
    kinds = {a["kind"] for a in out["assets"]}
    assert {"dsm", "dtm", "hillshade_dsm", "hillshade_dtm", "pointcloud", "pointcloud_copc"} <= kinds
    assert out["footprint"]["type"] == "MultiPolygon"
    assert out["stats"]["ground_points"] > 0
    assert "traceback" not in out["stats"]

    dsm = next(a for a in out["assets"] if a["kind"] == "dsm")
    assert dsm["epsg"] == 32617
    r = client.get(dsm["url"])
    assert r.status_code == 200 and r.content[:2] in (b"II", b"MM")

    # Site list counts the survey; deleting the site is blocked while it has surveys.
    assert next(s for s in client.get("/api/sites").json() if s["id"] == site["id"])["survey_count"] == 1
    assert client.delete(f"/api/sites/{site['id']}").status_code == 409
    assert client.delete(f"/api/surveys/{sv['id']}").status_code == 204
    assert client.delete(f"/api/sites/{site['id']}").status_code == 204


def test_ingest_import(client, synthetic_laz, tmp_path):
    from app.config import get_settings

    folder = get_settings().ingest_dir / "2026-12-01_north_pit"
    folder.mkdir(parents=True)
    shutil.copy(synthetic_laz, folder / "L2_export.laz")

    listing = client.get("/api/ingest").json()
    assert listing == [{"path": "2026-12-01_north_pit", "photos": 0, "lidar": 1, "bytes": synthetic_laz.stat().st_size}]

    import uuid

    site = client.post("/api/sites", json={"name": f"Ingest {uuid.uuid4().hex[:6]}"}).json()
    sv = client.post(f"/api/sites/{site['id']}/surveys", json={"name": "x", "kind": "lidar"}).json()
    assert client.post(f"/api/surveys/{sv['id']}/import", json={"folder": "../../etc"}).status_code == 400
    r = client.post(f"/api/surveys/{sv['id']}/import", json={"folder": "2026-12-01_north_pit"})
    assert r.json() == {"imported": 1}
    client.delete(f"/api/surveys/{sv['id']}")
    client.delete(f"/api/sites/{site['id']}")


def test_health(client):
    h = client.get("/api/health").json()
    assert h["api"] == "ok"
    assert str(h["db"]).startswith("3.")


class _FakeTask:
    """Stands in for a NodeODM task: 'processes' instantly and writes ODM-shaped outputs."""

    uuid = "fake-task"

    def __init__(self, n_images):
        self.n_images = n_images

    def info(self, with_output=0):
        from types import SimpleNamespace

        from pyodm.types import TaskStatus

        return SimpleNamespace(status=TaskStatus.COMPLETED, progress=100, output=["done"], last_error="")

    def download_assets(self, dest):
        from pathlib import Path

        from .test_rasters import make_dem, make_rgba

        d = Path(dest)
        (d / "odm_orthophoto").mkdir(parents=True)
        (d / "odm_dem").mkdir(parents=True)
        make_rgba(d / "odm_orthophoto" / "odm_orthophoto.tif")
        make_dem(d / "odm_dem" / "dsm.tif")
        make_dem(d / "odm_dem" / "dtm.tif", nodata_corner=False)

    def remove(self):
        pass


class _FakeNode:
    seen: dict = {}

    def __init__(self, host, port, token=""):
        pass

    def info(self):
        from types import SimpleNamespace

        return SimpleNamespace(version="fake", engine_version="fake", task_queue_count=0)

    def create_task(self, files, options, name, progress_callback=None):
        _FakeNode.seen = {"files": files, "options": options}
        return _FakeTask(len(files))


def test_photo_survey_with_fake_node(client, monkeypatch, tmp_path):
    """Photo pipeline wiring (upload, NodeODM hand-off, COGs, assets) without running ODM."""
    import uuid

    from app.processing import photo

    monkeypatch.setattr(photo, "Node", _FakeNode)
    site = client.post("/api/sites", json={"name": f"Photo {uuid.uuid4().hex[:6]}"}).json()
    sv = client.post(f"/api/sites/{site['id']}/surveys",
                     json={"name": "M4T flight", "kind": "photo", "options": {"odm": {"pc-quality": "medium"}}}).json()
    files = [("files", (f"DJI_{i:04d}.JPG", b"\xff\xd8fake", "image/jpeg")) for i in range(6)]
    files.append(("files", ("gcp_list.txt", b"EPSG:32617\n", "text/plain")))
    r = client.post(f"/api/surveys/{sv['id']}/files", files=files)
    assert len(r.json()["saved"]) == 7

    client.post(f"/api/surveys/{sv['id']}/process")
    out = client.get(f"/api/surveys/{sv['id']}").json()
    assert out["status"] == "completed", out["status_message"]
    assert {"orthophoto", "dsm", "dtm", "hillshade_dsm", "hillshade_dtm"} <= {a["kind"] for a in out["assets"]}
    assert out["stats"]["images"] == 6 and out["stats"]["gcp_file"] is True
    # Survey options override defaults; GCP file is sent along with the images.
    assert _FakeNode.seen["options"]["pc-quality"] == "medium"
    assert _FakeNode.seen["options"]["dtm"] is True
    assert any(f.endswith("gcp_list.txt") for f in _FakeNode.seen["files"])
    client.delete(f"/api/surveys/{sv['id']}")
    client.delete(f"/api/sites/{site['id']}")


def test_photo_needs_five_images(client, monkeypatch):
    import uuid

    from app.processing import photo

    monkeypatch.setattr(photo, "Node", _FakeNode)
    site = client.post("/api/sites", json={"name": f"Few {uuid.uuid4().hex[:6]}"}).json()
    sv = client.post(f"/api/sites/{site['id']}/surveys", json={"name": "x", "kind": "photo"}).json()
    client.post(f"/api/surveys/{sv['id']}/files", files=[("files", ("a.jpg", b"x", "image/jpeg"))])
    client.post(f"/api/surveys/{sv['id']}/process")
    out = client.get(f"/api/surveys/{sv['id']}").json()
    assert out["status"] == "failed" and "at least 5 images" in out["status_message"]
