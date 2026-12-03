"""Synthetic test site: a gently sloping quarry floor with one conical stockpile
of known volume. Used by the test suite and the smoke test so the stack can be
checked without real survey data.

    python -m app.synthetic out.laz
"""

from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SITE_EPSG = 32617  # UTM 17N, metres
ORIGIN = (500000.0, 4000000.0)


@dataclass(frozen=True)
class Pile:
    cx: float = 30.0  # metres from origin
    cy: float = 30.0
    radius: float = 10.0
    height: float = 5.0

    @property
    def volume(self) -> float:
        return math.pi * self.radius**2 * self.height / 3.0


def ground_z(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    return 100.0 + 0.02 * x + 0.01 * y


def make_points(size: float = 60.0, density: float = 25.0, pile: Pile = Pile(), seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(size * size * density)
    x = rng.uniform(0, size, n)
    y = rng.uniform(0, size, n)
    z = ground_z(x, y)
    r = np.hypot(x - pile.cx, y - pile.cy)
    on_pile = r < pile.radius
    z = z + np.where(on_pile, pile.height * (1 - r / pile.radius), 0.0)
    z = z + rng.normal(0, 0.01, n)  # 1 cm sensor noise

    # A few birds/dust returns well above the surface; the pipeline should drop them.
    k = 40
    ox, oy = rng.uniform(0, size, k), rng.uniform(0, size, k)
    oz = ground_z(ox, oy) + rng.uniform(15, 30, k)
    x, y, z = np.concatenate([x, ox]), np.concatenate([y, oy]), np.concatenate([z, oz])

    arr = np.zeros(x.size, dtype=[("X", "f8"), ("Y", "f8"), ("Z", "f8"), ("Intensity", "u2"),
                                  ("ReturnNumber", "u1"), ("NumberOfReturns", "u1"), ("Classification", "u1")])
    arr["X"], arr["Y"], arr["Z"] = x + ORIGIN[0], y + ORIGIN[1], z
    arr["Intensity"] = 1000
    arr["ReturnNumber"] = 1
    arr["NumberOfReturns"] = 1
    arr["Classification"] = 1
    return arr


def write_las(path: Path, **kw) -> Path:
    import pdal

    arr = make_points(**kw)
    spec = {"pipeline": [{"type": "writers.las", "filename": str(path), "a_srs": f"EPSG:{SITE_EPSG}",
                          "compression": str(path).endswith(".laz"), "scale_x": 0.001, "scale_y": 0.001,
                          "scale_z": 0.001, "offset_x": "auto", "offset_y": "auto", "offset_z": "auto"}]}
    p = pdal.Pipeline(json.dumps(spec), arrays=[arr])
    p.execute()
    return path


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "synthetic_site.laz")
    write_las(out)
    print(f"wrote {out} (pile volume {Pile().volume:.1f} m3)")
