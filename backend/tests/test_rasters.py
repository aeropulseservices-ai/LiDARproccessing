import numpy as np
import rasterio
from osgeo import gdal
from rasterio.transform import from_origin

from app.processing import rasters


def make_dem(path, nodata_corner=True):
    z = np.fromfunction(lambda r, c: 100 + 0.05 * c + 0.02 * r, (400, 600), dtype="float32")
    if nodata_corner:
        z[:100, :150] = -9999
    with rasterio.open(path, "w", driver="GTiff", width=600, height=400, count=1, dtype="float32",
                       crs="EPSG:32617", transform=from_origin(500000, 4000400, 1.0, 1.0), nodata=-9999) as ds:
        ds.write(z, 1)
    return path


def make_rgba(path):
    data = np.full((4, 200, 300), 128, dtype="uint8")
    data[3] = 255
    data[3, :50, :] = 0
    with rasterio.open(path, "w", driver="GTiff", width=300, height=200, count=4, dtype="uint8",
                       crs="EPSG:32617", transform=from_origin(500000, 4000200, 0.05, 0.05)) as ds:
        ds.write(data)
    return path


def is_cog(path) -> bool:
    info = gdal.Info(str(path), format="json")
    return info["metadata"].get("IMAGE_STRUCTURE", {}).get("LAYOUT") == "COG"


def test_dem_to_cog_and_hillshade(tmp_path):
    src = make_dem(tmp_path / "dem.tif")
    cog = rasters.to_cog(src, tmp_path / "out" / "dsm.tif", is_dem=True)
    assert is_cog(cog)
    hs = rasters.hillshade(cog, tmp_path / "out" / "hs.tif")
    assert is_cog(hs)
    info = rasters.raster_info(cog)
    assert info.epsg == 32617
    assert info.resolution == 1.0
    lon0, lat0, lon1, lat1 = info.bounds_wgs84
    assert -82 < lon0 < lon1 < -80 and 36 < lat0 < lat1 < 37


def test_rgba_ortho_to_cog(tmp_path):
    cog = rasters.to_cog(make_rgba(tmp_path / "o.tif"), tmp_path / "ortho.tif", is_dem=False)
    assert is_cog(cog)
    fp = rasters.valid_footprint_wgs84(cog)
    assert fp is not None and not fp.is_empty


def test_footprint_excludes_nodata(tmp_path):
    src = make_dem(tmp_path / "dem.tif")
    fp = rasters.valid_footprint_wgs84(src)
    # Area check in a metric CRS: full raster 240,000 m2 minus a 15,000 m2 nodata corner.
    from pyproj import Transformer
    from shapely.ops import transform

    back = Transformer.from_crs("EPSG:4326", "EPSG:32617", always_xy=True)
    area = transform(back.transform, fp).area
    assert abs(area - 225_000) / 225_000 < 0.02


def test_dem_stats(tmp_path):
    st = rasters.dem_stats(make_dem(tmp_path / "dem.tif"))
    assert 100 <= st["elev_min"] < st["elev_max"] <= 100 + 0.05 * 600 + 0.02 * 400
    assert abs(st["area_covered"] - 225_000) < 1000
