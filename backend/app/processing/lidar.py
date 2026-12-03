"""LiDAR pipeline: LAS/LAZ (DJI Terra export from the Zenmuse L2) in, classified
point cloud plus DSM/DTM out. Uses PDAL so every step is open and repeatable."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

import pdal

log = logging.getLogger(__name__)


@dataclass
class LidarOptions:
    resolution: float = 0.10  # output DEM pixel size, CRS units
    # Re-run ground classification even if the input (e.g. DJI Terra) already classified it.
    reclassify_ground: bool = True
    # Assign this CRS when the file has none (Terra exports usually carry one).
    input_srs: str | None = None
    # Reproject to the site CRS so every survey on the site stacks.
    output_srs: str | None = None
    # Ground filter. CSF (cloth simulation) is the default because SMRF and PMF
    # tend to keep smooth, wide stockpiles as "ground" (see tests/test_lidar.py).
    ground_method: str = "csf"  # csf | smrf
    csf_resolution: float = 1.0
    csf_rigidness: int = 3  # 1 steep terrain, 2 relief, 3 flat floors
    csf_threshold: float = 0.5
    smrf_slope: float = 0.15
    smrf_window: float = 18.0
    smrf_threshold: float = 0.5
    smrf_scalar: float = 1.25
    write_copc: bool = True
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict | None, default_resolution: float) -> "LidarOptions":
        d = dict(d or {})
        known = {k: d.pop(k) for k in list(d) if k in cls.__dataclass_fields__ and k != "extra"}
        opts = cls(**known, extra=d)
        if "resolution" not in known:
            opts.resolution = default_resolution
        return opts


@dataclass
class LidarOutputs:
    classified_laz: Path
    copc: Path | None
    dsm: Path
    dtm: Path
    point_count: int
    ground_count: int
    srs_wkt: str


def _run(stages: list, label: str) -> pdal.Pipeline:
    spec = json.dumps({"pipeline": stages})
    log.info("PDAL %s: %s", label, spec)
    p = pdal.Pipeline(spec)
    p.execute()
    return p


def classify(inputs: list[Path], out_dir: Path, opts: LidarOptions) -> tuple[Path, Path | None, int, int, str]:
    """Merge inputs, drop noise, classify ground, write LAZ (and COPC for the 3D viewer)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stages: list = []
    for i, f in enumerate(inputs):
        reader = {"type": "readers.las", "filename": str(f), "tag": f"in{i}"}
        if opts.input_srs:
            reader["override_srs"] = opts.input_srs
        stages.append(reader)
    if len(inputs) > 1:
        stages.append({"type": "filters.merge", "inputs": [f"in{i}" for i in range(len(inputs))]})
    if opts.output_srs:
        stages.append({"type": "filters.reprojection", "out_srs": opts.output_srs})

    # Mark statistical outliers (birds, dust, multipath) as noise (class 7) and leave them out.
    stages.append({"type": "filters.outlier", "method": "statistical", "mean_k": 12, "multiplier": 2.5})
    if opts.reclassify_ground:
        # Reset every class except noise, then find ground with SMRF.
        stages.append({"type": "filters.assign", "value": ["Classification = 1 WHERE Classification != 7"]})
        stages.append({"type": "filters.elm"})  # low noise below the ground surface
        if opts.ground_method == "smrf":
            stages.append(
                {
                    "type": "filters.smrf",
                    "ignore": "Classification[7:7]",
                    "slope": opts.smrf_slope,
                    "window": opts.smrf_window,
                    "threshold": opts.smrf_threshold,
                    "scalar": opts.smrf_scalar,
                }
            )
        elif opts.ground_method == "csf":
            stages.append(
                {
                    "type": "filters.csf",
                    "ignore": "Classification[7:7]",
                    "resolution": opts.csf_resolution,
                    "rigidness": opts.csf_rigidness,
                    "threshold": opts.csf_threshold,
                }
            )
        else:
            raise ValueError(f"Unknown ground_method {opts.ground_method!r}")
    stages.append({"type": "filters.range", "limits": "Classification![7:7]"})

    laz = out_dir / "pointcloud_classified.laz"
    stages.append(
        {
            "type": "writers.las",
            "filename": str(laz),
            "compression": True,
            "minor_version": 4,
            "dataformat_id": 6,
            "extra_dims": "all",
            "forward": "all",
            "tag": "laz",
        }
    )
    p = _run(stages, "classify")
    arr = p.arrays[0]
    total = int(arr.size)
    ground = int((arr["Classification"] == 2).sum())
    srs = getattr(p, "srswkt2", "") or ""
    if not srs:
        raise RuntimeError("Point cloud has no coordinate system. Set input_srs for this survey.")

    copc = None
    if opts.write_copc:
        copc = out_dir / "pointcloud.copc.laz"
        _run([{"type": "readers.las", "filename": str(laz)}, {"type": "writers.copc", "filename": str(copc)}], "copc")
    return laz, copc, total, ground, srs


def make_dems(classified_laz: Path, out_dir: Path, resolution: float) -> tuple[Path, Path]:
    """DSM = all points, DTM = ground only, both gridded with inverse-distance weighting.
    IDW rather than per-cell max: max biases a sloped pile surface upward and
    overstated the synthetic pile volume by about 7 percent."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dsm = out_dir / "dsm_raw.tif"
    dtm = out_dir / "dtm_raw.tif"
    common = {"resolution": resolution, "gdaldriver": "GTiff", "data_type": "float32", "nodata": -9999}
    _run(
        [
            {"type": "readers.las", "filename": str(classified_laz)},
            {"type": "writers.gdal", "filename": str(dsm), "output_type": "idw", "window_size": 3, **common},
        ],
        "dsm",
    )
    _run(
        [
            {"type": "readers.las", "filename": str(classified_laz)},
            {"type": "filters.range", "limits": "Classification[2:2]"},
            {"type": "writers.gdal", "filename": str(dtm), "output_type": "idw", "window_size": 6, **common},
        ],
        "dtm",
    )
    # Ground under piles and buildings has no returns: interpolate it from the
    # surrounding ground, but only inside the area the DSM covers.
    from .rasters import fill_dem_holes

    fill_dem_holes(dtm, max_distance=100.0, clip_to=dsm)
    return dsm, dtm


def run_lidar(inputs: list[Path], work: Path, opts: LidarOptions) -> LidarOutputs:
    laz, copc, total, ground, srs = classify(inputs, work, opts)
    if ground == 0:
        raise RuntimeError("Ground classification found no ground points. Check the input CRS and ground filter settings.")
    dsm, dtm = make_dems(laz, work, opts.resolution)
    return LidarOutputs(laz, copc, dsm, dtm, total, ground, srs)
