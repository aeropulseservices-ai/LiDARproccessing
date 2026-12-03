"""Photogrammetry pipeline: hands images to a local NodeODM node, waits, and
pulls back the orthophoto, DSM, DTM and point cloud. Nothing leaves the LAN."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from pyodm import Node
from pyodm.types import TaskStatus

log = logging.getLogger(__name__)

# Survey-grade defaults for nadir stockpile/pit flights with an RTK drone.
DEFAULT_ODM_OPTIONS: dict = {
    "dsm": True,
    "dtm": True,
    "dem-resolution": 2.0,  # cm/px; ODM clamps to the GSD it can support
    "orthophoto-resolution": 2.0,
    "pc-quality": "high",
    "feature-quality": "high",
    "auto-boundary": True,
    "use-3dmesh": False,
    "pc-classify": True,  # SMRF ground classification for the DTM
    "gps-accuracy": 0.05,  # RTK tagged images: trust the camera positions
    "cog": True,
}


@dataclass
class PhotoOutputs:
    orthophoto: Path | None
    dsm: Path | None
    dtm: Path | None
    pointcloud: Path | None
    report: Path | None
    task_uuid: str
    processing_seconds: float


def node_from_url(url: str, token: str = "") -> Node:
    u = urlparse(url)
    return Node(u.hostname or "nodeodm", u.port or 3000, token=token)


def run_photo(
    images: list[Path],
    work: Path,
    *,
    node_url: str,
    token: str = "",
    options: dict | None = None,
    name: str = "survey",
    on_progress: Callable[[float, str], None] | None = None,
    poll_seconds: int = 10,
) -> PhotoOutputs:
    if len(images) < 5:
        raise ValueError(f"Need at least 5 images for photogrammetry, got {len(images)}")
    opts = {**DEFAULT_ODM_OPTIONS, **(options or {})}
    node = node_from_url(node_url, token)
    info = node.info()
    log.info("NodeODM %s engine %s, queue %s", info.version, info.engine_version, info.task_queue_count)

    def upload_progress(pct: float) -> None:
        if on_progress:
            on_progress(pct * 0.10, f"Uploading images to processing node ({pct:.0f}%)")

    task = node.create_task([str(p) for p in images], opts, name=name, progress_callback=upload_progress)
    started = time.time()
    last_err = None
    while True:
        try:
            ti = task.info(with_output=-5)
            last_err = None
        except Exception as e:  # node restarts or brief network loss: keep waiting
            if last_err is None:
                last_err = time.time()
            if time.time() - last_err > 600:
                raise RuntimeError(f"Lost contact with NodeODM for 10 minutes: {e}") from e
            time.sleep(poll_seconds)
            continue
        if ti.status == TaskStatus.COMPLETED:
            break
        if ti.status in (TaskStatus.FAILED, TaskStatus.CANCELED):
            tail = "\n".join(ti.output or [])
            raise RuntimeError(f"ODM task {ti.status.name.lower()}: {ti.last_error or ''}\n{tail}")
        if on_progress:
            last_line = (ti.output or [""])[-1][:200] if ti.output else ""
            on_progress(10 + ti.progress * 0.80, f"Processing photos ({ti.progress:.0f}%) {last_line}".strip())
        time.sleep(poll_seconds)

    if on_progress:
        on_progress(90, "Downloading results from processing node")
    out = work / "odm"
    out.mkdir(parents=True, exist_ok=True)
    task.download_assets(str(out))
    elapsed = time.time() - started

    def first(*cands: str) -> Path | None:
        for c in cands:
            p = out / c
            if p.exists():
                return p
        return None

    result = PhotoOutputs(
        orthophoto=first("odm_orthophoto/odm_orthophoto.tif"),
        dsm=first("odm_dem/dsm.tif"),
        dtm=first("odm_dem/dtm.tif"),
        pointcloud=first("odm_georeferencing/odm_georeferenced_model.laz"),
        report=first("odm_report/report.pdf"),
        task_uuid=task.uuid,
        processing_seconds=elapsed,
    )
    try:
        task.remove()  # free space on the node; results are now in our archive
    except Exception:
        log.warning("Could not remove task %s from node", task.uuid)
    return result
