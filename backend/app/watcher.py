"""Auto-ingest. Copy a flight straight off the SD card (or from a field laptop
over the network share) into

    <ingest>/<Site name>/<any folder name>/

and the watcher does the rest once the copy has finished:

* JPG/TIFF/DNG photos (Matrice 4T) become a photo survey.
* LAS/LAZ files become a LiDAR survey.
* A raw Zenmuse L2 mission (.LDR/.CLC/.IMU/.RTK...) becomes a LiDAR survey
  waiting for DJI Terra. The watcher makes a Terra export folder for it,
  <ingest>/_terra_export/survey-<id>/, and when Terra's LAS lands there the
  survey processes automatically.

One folder can hold both an M4T photo set and an L2 mission (for example a
whole SD card dump). They become two surveys, processed at the same time.

Run as a service: `python -m app.watcher`.
"""

from __future__ import annotations

import logging
import re
import shutil
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import select

from .config import get_settings
from .db import init_db, session_scope
from .models import Site, Survey, SurveyKind, SurveyStatus
from .storage import raw_dir, safe_filename

log = logging.getLogger("watcher")
DONE_MARKER = ".lsp-imported"
_DATE_IN_NAME = re.compile(r"(20\d\d)[-_]?(\d\d)[-_]?(\d\d)")


@dataclass
class FlightContents:
    photos: list[Path] = field(default_factory=list)
    clouds: list[Path] = field(default_factory=list)  # LAS/LAZ
    raw_lidar_dirs: list[Path] = field(default_factory=list)  # folders holding a raw L2 mission
    aux: list[Path] = field(default_factory=list)  # gcp_list.txt etc.

    @property
    def empty(self) -> bool:
        return not (self.photos or self.clouds or self.raw_lidar_dirs)


def scan_flight(folder: Path) -> FlightContents:
    """Sort a dropped folder (searched recursively, like an SD card's DCIM tree)."""
    s = get_settings()
    by_dir: dict[Path, list[Path]] = defaultdict(list)
    for p in folder.rglob("*"):
        if p.is_file() and not p.name.startswith("."):
            by_dir[p.parent].append(p)

    out = FlightContents()
    for d, files in by_dir.items():
        exts = {f.suffix.lower() for f in files}
        is_raw_l2 = len(exts & set(s.raw_lidar_ext)) >= 2  # e.g. .LDR + .IMU
        if is_raw_l2:
            # The L2's own RGB frames live alongside its raw files; Terra uses them
            # to colour the cloud, so they stay with the mission, not a photo survey.
            out.raw_lidar_dirs.append(d)
            continue
        for f in files:
            ext = f.suffix.lower()
            if ext in s.allowed_lidar_ext:
                out.clouds.append(f)
            elif ext in s.allowed_photo_ext:
                out.photos.append(f)
            elif f.name.lower() in s.allowed_aux_names:
                out.aux.append(f)
    out.photos = mapping_photos(out.photos)
    return out


_DJI_LENS = re.compile(r"_([A-Z])\.(jpe?g|tiff?|dng)$", re.IGNORECASE)


def mapping_photos(photos: list[Path]) -> list[Path]:
    """The Matrice 4T saves wide (_W), zoom (_Z) and thermal (_T) frames.
    Only the wide (or visible, _V) frames belong in photogrammetry."""
    lens = {p: (m.group(1).upper() if (m := _DJI_LENS.search(p.name)) else None) for p in photos}
    mapping = [p for p, l in lens.items() if l in ("W", "V")]
    return mapping if mapping else [p for p, l in lens.items() if l not in ("T", "Z")]


def _signature(folder: Path) -> tuple[int, int, float]:
    n = size = 0
    newest = 0.0
    for p in folder.rglob("*"):
        if p.is_file():
            st = p.stat()
            n += 1
            size += st.st_size
            newest = max(newest, st.st_mtime)
    return n, size, newest


def _is_settled(folder: Path, now: float) -> bool:
    """The copy has finished: nothing changed for ingest_settle_seconds and no partial files."""
    if any(p.suffix.lower() in (".part", ".tmp", ".crdownload") for p in folder.rglob("*")):
        return False
    n, _, newest = _signature(folder)
    return n > 0 and now - newest >= get_settings().ingest_settle_seconds


def _capture_date(folder: Path, files: list[Path]) -> date | None:
    m = _DATE_IN_NAME.search(folder.name)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            pass
    for f in files[:5]:
        if f.suffix.lower() in (".jpg", ".jpeg"):
            try:
                from osgeo import gdal

                ds = gdal.Open(str(f))
                dt = (ds.GetMetadata() or {}).get("EXIF_DateTimeOriginal")
                if dt:
                    return datetime.strptime(dt.strip()[:19], "%Y:%m:%d %H:%M:%S").date()
            except Exception:
                pass
    if files:
        return date.fromtimestamp(min(f.stat().st_mtime for f in files))
    return None


def _get_or_create_site(session, name: str) -> Site:
    site = session.scalar(select(Site).where(Site.name == name))
    if site is None:
        site = Site(name=name)
        session.add(site)
        session.flush()
        log.info("Created site %r from ingest folder", name)
    return site


def _copy_in(files: list[Path], dest: Path) -> int:
    dest.mkdir(parents=True, exist_ok=True)
    used: set[str] = set()
    for f in files:
        name = safe_filename(f.name)
        if name in used:  # same file name in two DCIM subfolders
            name = f"{f.parent.name}_{name}"
        used.add(name)
        shutil.copy2(f, dest / name)
    return len(files)


def terra_export_dir(survey_id: int) -> Path:
    s = get_settings()
    return s.ingest_dir / s.terra_export_dirname / f"survey-{survey_id}"


def ingest_folder(site_name: str, folder: Path) -> list[int]:
    """Create surveys for one settled flight folder. Returns the survey ids created."""
    from .processing.jobs import enqueue_survey

    s = get_settings()
    contents = scan_flight(folder)
    rel = str(folder.relative_to(s.ingest_dir))
    created: list[tuple[int, bool]] = []  # (survey id, ready to process)
    if contents.empty:
        log.info("Nothing to process in %s", rel)
        return []

    with session_scope() as db:
        site = _get_or_create_site(db, site_name)
        base = folder.name

        def new_survey(kind: SurveyKind, label: str, files: list[Path], status=SurveyStatus.created) -> Survey:
            sv = Survey(site_id=site.id, name=f"{base} ({label})", kind=kind, captured_on=_capture_date(folder, files),
                        status=status, source_folder=rel, options={})
            db.add(sv)
            db.flush()
            return sv

        if len(contents.photos) >= 5:
            sv = new_survey(SurveyKind.photo, "photos", contents.photos)
            _copy_in(contents.photos + contents.aux, raw_dir(site.id, sv.id))
            created.append((sv.id, True))
        elif contents.photos:
            log.warning("%s: only %d photos, too few for photogrammetry; skipped", rel, len(contents.photos))

        if contents.clouds:
            sv = new_survey(SurveyKind.lidar, "LiDAR", contents.clouds)
            _copy_in(contents.clouds, raw_dir(site.id, sv.id))
            created.append((sv.id, True))

        for d in contents.raw_lidar_dirs:
            files = [f for f in d.iterdir() if f.is_file()]
            label = "L2 raw" if len(contents.raw_lidar_dirs) == 1 else f"L2 raw {d.name}"
            sv = new_survey(SurveyKind.lidar, label, files, status=SurveyStatus.awaiting_decode)
            exp = terra_export_dir(sv.id)
            exp.mkdir(parents=True, exist_ok=True)
            sv.status_message = (
                f"Raw L2 mission. Open {d.relative_to(s.ingest_dir)} in DJI Terra, process the point cloud, "
                f"and export LAS to {exp.relative_to(s.ingest_dir)}. Processing starts automatically."
            )
            created.append((sv.id, False))

    (folder / DONE_MARKER).write_text(
        "\n".join(f"survey {sid}" for sid, _ in created) + f"\nimported {datetime.now().isoformat()}\n"
    )
    if s.auto_process:
        for sid, ready in created:
            if ready:
                _queue(sid, enqueue_survey)
    log.info("Imported %s as surveys %s", rel, [sid for sid, _ in created])
    return [sid for sid, _ in created]


def _queue(survey_id: int, enqueue) -> None:
    with session_scope() as db:
        sv = db.get(Survey, survey_id)
        sv.status = SurveyStatus.queued
        sv.status_message = "Waiting in queue"
    try:
        jid = enqueue(survey_id)
        with session_scope() as db:
            db.get(Survey, survey_id).job_id = jid
    except Exception as e:
        with session_scope() as db:
            sv = db.get(Survey, survey_id)
            sv.status = SurveyStatus.failed
            sv.status_message = f"Could not queue job: {e}"


def check_terra_exports(now: float) -> list[int]:
    """Pick up LAS files that DJI Terra wrote into a survey's export folder."""
    from .processing.jobs import enqueue_survey

    s = get_settings()
    started = []
    with session_scope() as db:
        waiting = [(sv.id, sv.site_id) for sv in db.scalars(select(Survey).where(Survey.status == SurveyStatus.awaiting_decode))]
    for sid, site_id in waiting:
        exp = terra_export_dir(sid)
        if not exp.is_dir():
            continue
        clouds = [p for p in exp.rglob("*") if p.is_file() and p.suffix.lower() in s.allowed_lidar_ext]
        if not clouds or not _is_settled(exp, now):
            continue
        _copy_in(clouds, raw_dir(site_id, sid))
        (exp / DONE_MARKER).write_text(f"picked up {datetime.now().isoformat()}\n")
        with session_scope() as db:
            db.get(Survey, sid).status = SurveyStatus.created
        if s.auto_process:
            _queue(sid, enqueue_survey)
        log.info("Terra export for survey %s picked up (%d files)", sid, len(clouds))
        started.append(sid)
    return started


def scan_once(now: float | None = None) -> list[int]:
    s = get_settings()
    now = time.time() if now is None else now
    created: list[int] = []
    root = s.ingest_dir
    if not root.is_dir():
        return created
    for site_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        if site_dir.name.startswith((".", "_")):
            continue
        for flight in sorted(p for p in site_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
            if (flight / DONE_MARKER).exists() or not _is_settled(flight, now):
                continue
            try:
                created += ingest_folder(site_dir.name, flight)
            except Exception:
                log.exception("Failed to import %s", flight)
                (flight / DONE_MARKER).write_text("import failed; see watcher log. Delete this file to retry.\n")
    check_terra_exports(now)
    return created


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    init_db()
    s = get_settings()
    (s.ingest_dir / s.terra_export_dirname).mkdir(parents=True, exist_ok=True)
    log.info("Watching %s every %ss (settle %ss)", s.ingest_dir, s.watch_interval_seconds, s.ingest_settle_seconds)
    while True:
        try:
            scan_once()
        except Exception:
            log.exception("Scan failed")
        time.sleep(s.watch_interval_seconds)


if __name__ == "__main__":
    main()
