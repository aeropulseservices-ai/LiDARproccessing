# Local Survey Platform

A self-hosted drone survey platform for quarries and earthwork sites. It turns
photogrammetry flights (Matrice 4T RTK) and LiDAR missions (Matrice 350 RTK +
Zenmuse L2) into orthophotos, surface and ground models and point clouds, on a
server you own. Nothing is uploaded to the cloud, and every output is a
standard open format.

This is **phase 1 (processing core)** of the roadmap in the project description:
ingest → process → archive → view in a browser on the site network.

## What works today

| Area | Status |
|---|---|
| Docker Compose stack: PostGIS, Redis, NodeODM, API, tile server, worker, web | ✅ |
| Sites with a fixed CRS and vertical datum, surveys with a capture date | ✅ |
| Browser upload of photo folders or LAS/LAZ files (chunked, retries) | ✅ |
| **Copy an SD card straight in:** auto-ingest sorts photos, LAS and raw L2 and starts processing | ✅ |
| **Photo and LiDAR process at the same time** (separate workers) | ✅ |
| Raw L2 missions: flagged for DJI Terra, and Terra's LAS export is picked up automatically | ✅ |
| Optional network share for field laptops (`--profile share`) | ✅ |
| Photo processing through local NodeODM (ortho, DSM, DTM, point cloud, ODM report) | ✅ wiring tested; real flight pending |
| LiDAR processing through PDAL (noise removal, CSF ground classification, DSM/DTM, COPC) | ✅ |
| Cloud Optimized GeoTIFFs, hillshades, coverage footprints in PostGIS | ✅ |
| 2D map viewer (MapLibre): layers, footprints, click for surface/ground elevation, downloads | ✅ |
| Works with the internet unplugged (no basemap unless you switch one on) | ✅ |
| Stockpile volumes, reports, comparisons, design overlays | Phases 2–3 |

## Quick start

```bash
cp .env.example .env          # set POSTGRES_PASSWORD and the data paths
docker compose up -d          # first run pulls/builds images (needs internet once)
bash scripts/smoke_test.sh    # optional: end-to-end check with a synthetic pile
```

Open `http://<server-ip>:8080`. Then either copy a flight into `ingest/<Site name>/<flight>/` (it processes by itself) or create a survey in the browser and add files. See [docs/RUNBOOK.md](docs/RUNBOOK.md).

NVIDIA GPU: `docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d`.

Check a workstation against the hardware targets: `bash scripts/check_workstation.sh /path/to/archive`.

## Layout

```
backend/          FastAPI API, tile server (TiTiler), RQ worker, processing pipelines
  app/processing/   photo.py (NodeODM), lidar.py (PDAL), rasters.py (COG/hillshade/footprint), jobs.py
  tests/            raster, LiDAR and API tests (synthetic quarry with a known pile volume)
frontend/         React + MapLibre viewer, served by nginx which also proxies /api and /tiles
scripts/          smoke_test.sh, check_workstation.sh
docs/RUNBOOK.md   install, operate, back up, troubleshoot
```

## Tests

```bash
docker compose up -d db redis
docker compose run --rm api python -m pytest -q
```

The LiDAR tests build a synthetic quarry floor with a 5 m conical stockpile of
known volume (523.6 m³) and check ground classification, outlier removal and a
best-fit-plane volume, which currently lands within 0.01 % of the true value.

## Assumptions made in phase 1 (to confirm with real data)

- **L2 input is the DJI Terra LAS/LAZ export**, not raw L2 files. Terra is still needed to decode L2.
- **Outputs stay in the survey's native CRS** (Terra's export CRS, or UTM from ODM) unless the site has an EPSG code, in which case LiDAR is reprojected to it. Photo outputs are reprojected in phase 2 so all surveys on a site stack.
- **Ground filter is CSF.** SMRF and PMF kept a smooth synthetic stockpile as "ground". CSF settings will be tuned on a real L2 survey.
- **The DTM is for viewing, not for volumes.** Under piles it's interpolated from the surrounding ground. Volumes will use a base surface from the pile polygon edge (lowest point, best-fit plane or prior survey), as planned.
- **LiDAR DEMs are 10 cm** by default (`QSP_LIDAR_RESOLUTION_M`). Photo DEMs use ODM's 2 cm target, which ODM clamps to the real GSD.
- **One photo job and one LiDAR job at a time**, running in parallel. A second job of the same kind waits in its queue.
- **Raw L2 still goes through DJI Terra** (L2 point cloud processing is free in Terra per DJI's FAQ; it needs a DJI account login). DJI's raw format is closed and no open decoder exists.
- **No logins yet.** That's phase 4. Run it on the site LAN only.
