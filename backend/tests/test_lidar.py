"""LiDAR pipeline against the synthetic site, where the right answer is known."""

import numpy as np
import rasterio

from app.processing.lidar import LidarOptions, run_lidar
from app.synthetic import ORIGIN, Pile, ground_z


def sample(path, x, y):
    with rasterio.open(path) as ds:
        return float(next(ds.sample([(x + ORIGIN[0], y + ORIGIN[1])]))[0])


def test_lidar_ground_and_surface(synthetic_laz, tmp_path):
    out = run_lidar([synthetic_laz], tmp_path, LidarOptions(resolution=0.25))
    pile = Pile()

    assert out.point_count > 80_000
    assert 0.5 < out.ground_count / out.point_count < 0.95
    assert out.copc and out.copc.exists()

    # Ground under the middle of the pile is interpolated from the surrounding floor.
    # The CSF filter keeps the low skirt of the pile as ground, which lifts the
    # interpolated DTM about 1 m at the centre. That's why stockpile volumes will
    # use a base surface from the polygon edge (step 3), not this DTM.
    floor = float(ground_z(np.array(pile.cx), np.array(pile.cy)))
    assert abs(sample(out.dtm, pile.cx, pile.cy) - floor) < 1.5
    # Surface at the pile top is the real top.
    assert abs(sample(out.dsm, pile.cx, pile.cy) - (floor + pile.height)) < 0.30
    # Open floor: surface and ground agree.
    assert abs(sample(out.dsm, 5, 5) - sample(out.dtm, 5, 5)) < 0.05


def test_outliers_removed(synthetic_laz, tmp_path):
    out = run_lidar([synthetic_laz], tmp_path, LidarOptions(resolution=0.5, write_copc=False))
    with rasterio.open(out.dsm) as ds:
        z = ds.read(1, masked=True)
    # Birds were 15-30 m up; the highest surface should be the pile top (~106.2 m).
    assert float(z.max()) < 107.5


def test_pile_volume_best_fit_plane(synthetic_laz, tmp_path):
    """Early check of the volume method planned for step 3: fit a plane to the DSM
    along the edge of a polygon drawn around the pile, then sum DSM minus plane inside it."""
    out = run_lidar([synthetic_laz], tmp_path, LidarOptions(resolution=0.25, write_copc=False))
    pile = Pile()
    with rasterio.open(out.dsm) as a:
        dsm = a.read(1, masked=True)
        t = a.transform
    rows, cols = np.indices(dsm.shape)
    xs = t.c + (cols + 0.5) * t.a - ORIGIN[0]
    ys = t.f + (rows + 0.5) * t.e - ORIGIN[1]
    r = np.hypot(xs - pile.cx, ys - pile.cy)
    poly_r = pile.radius + 1.5  # operator draws a little outside the toe
    edge = (np.abs(r - poly_r) < 0.5) & ~dsm.mask
    A = np.c_[xs[edge], ys[edge], np.ones(edge.sum())]
    coef, *_ = np.linalg.lstsq(A, dsm.data[edge], rcond=None)
    base = coef[0] * xs + coef[1] * ys + coef[2]
    inside = (r < poly_r) & ~dsm.mask
    vol = float(np.clip(dsm.data[inside] - base[inside], 0, None).sum() * abs(t.a * t.e))
    print(f"synthetic pile: measured {vol:.1f} m3, true {pile.volume:.1f} m3, error {100 * (vol / pile.volume - 1):+.2f}%")
    assert abs(vol - pile.volume) / pile.volume < 0.03, f"volume {vol:.1f} vs {pile.volume:.1f}"
