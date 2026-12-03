"""Raster helpers shared by the photo and LiDAR pipelines: Cloud Optimized
GeoTIFF conversion, hillshades, coverage footprints and summary stats."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import rasterio
from osgeo import gdal
from pyproj import CRS, Transformer
from rasterio.enums import Resampling
from rasterio.features import shapes
from shapely.geometry import MultiPolygon, Polygon, shape
from shapely.ops import transform as shp_transform
from shapely.ops import unary_union

gdal.UseExceptions()


@dataclass
class RasterInfo:
    epsg: int | None
    resolution: float
    bounds_wgs84: list[float]
    width: int
    height: int


def to_cog(src: Path, dst: Path, *, is_dem: bool) -> Path:
    """Convert any GeoTIFF to a Cloud Optimized GeoTIFF the tile server can stream."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    creation = [
        "COMPRESS=DEFLATE" if is_dem else "COMPRESS=JPEG",
        "BLOCKSIZE=512",
        "BIGTIFF=IF_SAFER",
        "NUM_THREADS=ALL_CPUS",
        "OVERVIEW_RESAMPLING=AVERAGE",
    ]
    tmp = dst.with_name(dst.stem + ".cogtmp.tif")
    src_ds = gdal.Open(str(src))
    dtype = src_ds.GetRasterBand(1).DataType
    if is_dem:
        creation += ["PREDICTOR=FLOATING_POINT" if dtype in (gdal.GDT_Float32, gdal.GDT_Float64) else "PREDICTOR=YES"]
    else:
        creation += ["QUALITY=90"]
    # JPEG works for 8-bit RGB or RGBA (the COG driver turns alpha into an internal mask).
    # Anything else (multispectral, 16-bit) falls back to lossless DEFLATE.
    jpeg_ok = src_ds.RasterCount in (3, 4) and dtype == gdal.GDT_Byte
    if not is_dem and not jpeg_ok:
        creation = [c for c in creation if not c.startswith(("COMPRESS", "QUALITY"))] + ["COMPRESS=DEFLATE"]
    gdal.Translate(str(tmp), src_ds, format="COG", creationOptions=creation)
    src_ds = None
    tmp.replace(dst)
    return dst


def fill_dem_holes(dem: Path, max_distance: float, clip_to: Path | None = None) -> Path:
    """Fill gaps (e.g. ground hidden under a stockpile) by interpolating from the
    edges, then optionally blank cells where `clip_to` has no data so the DTM
    never extends past the surveyed area."""
    ds = gdal.Open(str(dem), gdal.GA_Update)
    band = ds.GetRasterBand(1)
    px = abs(ds.GetGeoTransform()[1])
    gdal.FillNodata(band, None, maxSearchDist=max(1, int(max_distance / px)), smoothingIterations=0)
    if clip_to is not None:
        ref = gdal.Open(str(clip_to))
        rb = ref.GetRasterBand(1)
        if (ref.RasterXSize, ref.RasterYSize) == (ds.RasterXSize, ds.RasterYSize):
            ref_nd = rb.GetNoDataValue()
            a = band.ReadAsArray()
            r = rb.ReadAsArray()
            nd = band.GetNoDataValue()
            a[r == ref_nd] = nd
            band.WriteArray(a)
        ref = None
    band.FlushCache()
    ds = None
    return dem


def hillshade(dem: Path, dst: Path) -> Path:
    """Multidirectional hillshade as a COG, for reading terrain shape on the map."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.stem + ".hstmp.tif")
    gdal.DEMProcessing(
        str(tmp), str(dem), "hillshade", multiDirectional=True, computeEdges=True, format="GTiff"
    )
    to_cog(tmp, dst, is_dem=True)
    tmp.unlink(missing_ok=True)
    return dst


def _epsg(crs) -> int | None:
    if crs is None:
        return None
    try:
        return CRS.from_user_input(crs).to_epsg()
    except Exception:
        return None


def raster_info(path: Path) -> RasterInfo:
    with rasterio.open(path) as ds:
        b = ds.bounds
        to_wgs = Transformer.from_crs(ds.crs, "EPSG:4326", always_xy=True)
        xs, ys = to_wgs.transform([b.left, b.right, b.left, b.right], [b.bottom, b.bottom, b.top, b.top])
        return RasterInfo(
            epsg=_epsg(ds.crs),
            resolution=float(abs(ds.transform.a)),
            bounds_wgs84=[min(xs), min(ys), max(xs), max(ys)],
            width=ds.width,
            height=ds.height,
        )


def valid_footprint_wgs84(path: Path, max_dim: int = 1024, simplify_px: float = 2.0) -> MultiPolygon | None:
    """Outline of pixels that actually hold data (not the bounding box), in WGS84."""
    with rasterio.open(path) as ds:
        scale = max(ds.width, ds.height) / max_dim
        scale = max(scale, 1.0)
        out_w, out_h = int(ds.width / scale), int(ds.height / scale)
        mask = ds.dataset_mask(out_shape=(out_h, out_w), resampling=Resampling.nearest)
        transform = ds.transform @ ds.transform.scale(ds.width / out_w, ds.height / out_h)
        polys = [shape(geom) for geom, val in shapes((mask > 0).astype(np.uint8), transform=transform) if val == 1]
        if not polys:
            return None
        merged = unary_union(polys).buffer(0)
        merged = merged.simplify(abs(transform.a) * simplify_px, preserve_topology=True)
        to_wgs = Transformer.from_crs(ds.crs, "EPSG:4326", always_xy=True)
        merged = shp_transform(to_wgs.transform, merged)
    if isinstance(merged, Polygon):
        merged = MultiPolygon([merged])
    if not isinstance(merged, MultiPolygon):
        merged = MultiPolygon([g for g in getattr(merged, "geoms", []) if isinstance(g, Polygon)])
    return merged if not merged.is_empty else None


def dem_stats(path: Path) -> dict:
    """Elevation range and covered area. Area is in CRS units squared."""
    with rasterio.open(path) as ds:
        scale = max(1.0, max(ds.width, ds.height) / 4096)
        out = (int(ds.height / scale), int(ds.width / scale))
        arr = ds.read(1, out_shape=out, masked=True, resampling=Resampling.nearest)
        px_area = abs(ds.transform.a * ds.transform.e) * scale * scale
        valid = arr.compressed()
        if valid.size == 0:
            return {"valid_pixels": 0}
        return {
            "elev_min": float(np.percentile(valid, 0.5)),
            "elev_max": float(np.percentile(valid, 99.5)),
            "elev_mean": float(valid.mean()),
            "area_covered": float(valid.size * px_area),
            "crs_units": (ds.crs.linear_units if ds.crs else None),
        }
