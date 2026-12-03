"""Background jobs run by the RQ worker. Each job processes one survey and
records every output as an Asset row, so the viewer and later the volume engine
never have to guess file names."""

from __future__ import annotations

import logging
import shutil
import traceback
from datetime import datetime, timezone
from pathlib import Path

from geoalchemy2.shape import from_shape
from redis import Redis
from rq import Queue

from ..config import get_settings
from ..db import session_scope
from ..models import Asset, AssetKind, Survey, SurveyKind, SurveyStatus
from ..storage import outputs_dir, raw_dir, rel, work_dir
from . import rasters

log = logging.getLogger(__name__)
# Photo and LiDAR jobs use separate queues with their own workers, so a
# photogrammetry job and a LiDAR job run at the same time instead of waiting
# for each other. Each queue still runs one job at a time.
QUEUE_PHOTO = "photo"
QUEUE_LIDAR = "lidar"


def queue(name: str) -> Queue:
    s = get_settings()
    return Queue(name, connection=Redis.from_url(s.redis_url), default_timeout=s.job_timeout_seconds)


def queue_for(kind: SurveyKind) -> str:
    return QUEUE_LIDAR if kind == SurveyKind.lidar else QUEUE_PHOTO


def enqueue_survey(survey_id: int) -> str:
    with session_scope() as s:
        kind = s.get(Survey, survey_id).kind
    job = queue(queue_for(kind)).enqueue(process_survey, survey_id, job_timeout=get_settings().job_timeout_seconds)
    return job.id


def _set(survey_id: int, **fields) -> None:
    with session_scope() as s:
        sv = s.get(Survey, survey_id)
        for k, v in fields.items():
            setattr(sv, k, v)


def _progress(survey_id: int):
    def cb(pct: float, msg: str) -> None:
        _set(survey_id, progress=round(min(max(pct, 0), 100), 1), status_message=msg[:500])

    return cb


def _add_raster_asset(session, survey: Survey, kind: AssetKind, path: Path, **meta) -> Asset:
    info = rasters.raster_info(path)
    a = Asset(
        survey_id=survey.id,
        kind=kind,
        path=rel(path),
        epsg=info.epsg,
        resolution=info.resolution,
        bounds_wgs84=info.bounds_wgs84,
        size_bytes=path.stat().st_size,
        meta={"width": info.width, "height": info.height, **meta},
    )
    session.add(a)
    return a


def _add_file_asset(session, survey: Survey, kind: AssetKind, path: Path, **meta) -> Asset:
    a = Asset(survey_id=survey.id, kind=kind, path=rel(path), size_bytes=path.stat().st_size, meta=meta)
    session.add(a)
    return a


def _finish_rasters(survey_id: int, out: Path, *, ortho: Path | None, dsm: Path | None, dtm: Path | None,
                    extra_files: list[tuple[AssetKind, Path, dict]], stats: dict) -> None:
    """Convert to COGs, build hillshades and footprint, then record everything in one transaction."""
    cb = _progress(survey_id)
    produced: list[tuple[AssetKind, Path, bool]] = []
    if ortho:
        cb(92, "Building orthophoto tiles")
        produced.append((AssetKind.orthophoto, rasters.to_cog(ortho, out / "orthophoto.tif", is_dem=False), False))
    if dsm:
        cb(94, "Building surface model")
        d = rasters.to_cog(dsm, out / "dsm.tif", is_dem=True)
        produced.append((AssetKind.dsm, d, True))
        produced.append((AssetKind.hillshade_dsm, rasters.hillshade(d, out / "hillshade_dsm.tif"), False))
    if dtm:
        cb(96, "Building terrain model")
        t = rasters.to_cog(dtm, out / "dtm.tif", is_dem=True)
        produced.append((AssetKind.dtm, t, True))
        produced.append((AssetKind.hillshade_dtm, rasters.hillshade(t, out / "hillshade_dtm.tif"), False))
    if not produced:
        raise RuntimeError("Processing finished but produced no rasters")

    footprint_src = ortho and (out / "orthophoto.tif") or (out / "dsm.tif")
    footprint = rasters.valid_footprint_wgs84(footprint_src)
    dem_for_stats = (out / "dsm.tif") if dsm else None
    if dem_for_stats:
        stats = {**stats, "dsm": rasters.dem_stats(dem_for_stats)}

    with session_scope() as s:
        sv = s.get(Survey, survey_id)
        for a in list(sv.assets):  # re-processing replaces previous outputs
            s.delete(a)
        s.flush()
        for kind, path, is_dem in produced:
            _add_raster_asset(s, sv, kind, path, dem=is_dem)
        for kind, path, meta in extra_files:
            _add_file_asset(s, sv, kind, path, **meta)
        if footprint is not None:
            sv.footprint = from_shape(footprint, srid=4326)
        sv.stats = stats
        sv.status = SurveyStatus.completed
        sv.progress = 100.0
        sv.status_message = "Completed"
        sv.finished_at = datetime.now(timezone.utc)


def process_survey(survey_id: int) -> None:
    settings = get_settings()
    with session_scope() as s:
        sv = s.get(Survey, survey_id)
        if sv is None:
            raise ValueError(f"survey {survey_id} not found")
        site_id, kind, options, name = sv.site_id, sv.kind, dict(sv.options or {}), sv.name
        site_epsg = sv.site.horizontal_epsg
        sv.status = SurveyStatus.processing
        sv.started_at = datetime.now(timezone.utc)
        sv.finished_at = None
        sv.progress = 0
        sv.status_message = "Starting"

    raw, work, out = raw_dir(site_id, survey_id), work_dir(site_id, survey_id), outputs_dir(site_id, survey_id)
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    cb = _progress(survey_id)
    t0 = datetime.now(timezone.utc)

    try:
        if kind == SurveyKind.lidar:
            from .lidar import LidarOptions, run_lidar

            inputs = sorted(p for p in raw.iterdir() if p.suffix.lower() in settings.allowed_lidar_ext)
            if not inputs:
                raise ValueError("No LAS/LAZ files uploaded")
            opts = LidarOptions.from_dict(options.get("lidar"), settings.lidar_resolution_m)
            if not opts.output_srs and site_epsg:
                opts.output_srs = f"EPSG:{site_epsg}"
            cb(5, f"Classifying {len(inputs)} point cloud file(s)")
            res = run_lidar(inputs, work, opts)
            laz = out / "pointcloud_classified.laz"
            shutil.move(res.classified_laz, laz)
            extra = [(AssetKind.pointcloud, laz, {"points": res.point_count, "ground_points": res.ground_count})]
            if res.copc:
                copc = out / "pointcloud.copc.laz"
                shutil.move(res.copc, copc)
                extra.append((AssetKind.pointcloud_copc, copc, {"points": res.point_count}))
            stats = {
                "points": res.point_count,
                "ground_points": res.ground_count,
                "ground_fraction": round(res.ground_count / max(res.point_count, 1), 4),
                "dem_resolution": opts.resolution,
                "input_files": [p.name for p in inputs],
            }
            _finish_rasters(survey_id, out, ortho=None, dsm=res.dsm, dtm=res.dtm, extra_files=extra, stats=stats)
        else:
            from .photo import run_photo

            images = sorted(p for p in raw.iterdir() if p.suffix.lower() in settings.allowed_photo_ext)
            aux = [p for p in raw.iterdir() if p.name in settings.allowed_aux_names]
            res = run_photo(
                images + aux,
                work,
                node_url=settings.nodeodm_url,
                token=settings.nodeodm_token,
                options=options.get("odm"),
                name=f"survey-{survey_id}-{name}"[:60],
                on_progress=cb,
                poll_seconds=settings.nodeodm_poll_seconds,
            )
            extra = []
            if res.pointcloud:
                laz = out / "pointcloud.laz"
                shutil.copy2(res.pointcloud, laz)
                extra.append((AssetKind.pointcloud, laz, {}))
            if res.report:
                rpt = out / "odm_report.pdf"
                shutil.copy2(res.report, rpt)
                extra.append((AssetKind.odm_report, rpt, {}))
            stats = {
                "images": len(images),
                "gcp_file": any(p.name == "gcp_list.txt" for p in aux),
                "odm_task": res.task_uuid,
                "odm_seconds": round(res.processing_seconds),
            }
            _finish_rasters(survey_id, out, ortho=res.orthophoto, dsm=res.dsm, dtm=res.dtm, extra_files=extra, stats=stats)

        secs = (datetime.now(timezone.utc) - t0).total_seconds()
        with session_scope() as s:
            sv = s.get(Survey, survey_id)
            sv.stats = {**(sv.stats or {}), "total_seconds": round(secs)}
        if not options.get("keep_work"):
            shutil.rmtree(work, ignore_errors=True)
    except Exception as e:
        log.exception("Survey %s failed", survey_id)
        _set(
            survey_id,
            status=SurveyStatus.failed,
            status_message=f"{type(e).__name__}: {e}"[:2000],
            finished_at=datetime.now(timezone.utc),
            stats={"traceback": traceback.format_exc()[-4000:]},
        )
        raise
