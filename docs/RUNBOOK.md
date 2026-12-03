# Runbook

Day-to-day operation of the local survey platform. Written so someone other
than the original developer can keep it running.

## 1. Install on a new workstation

1. Install Ubuntu 22.04/24.04 LTS (or Windows 11 with WSL2 + Docker Desktop).
2. Install Docker Engine and the Compose plugin. For an NVIDIA GPU, also install the NVIDIA driver and the NVIDIA Container Toolkit.
3. Run `bash scripts/check_workstation.sh /path/to/archive` and fix any FAIL lines.
4. Clone this repository, then `cp .env.example .env` and set:
   - `POSTGRES_PASSWORD`
   - `LSP_DATA_DIR`: the survey archive (mirrored HDD or NAS mount)
   - `LSP_NODEODM_DIR`: NodeODM scratch space (fast NVMe, at least 3× the size of your largest photo set)
   - `LSP_INGEST_DIR`: where SD cards are copied
5. `docker compose up -d` (add `-f docker-compose.gpu.yml` for GPU).
6. `bash scripts/smoke_test.sh` should end with `SMOKE TEST PASSED`.

After the first install, the stack needs no internet.

### Corporate proxy with TLS inspection

If image builds fail with certificate errors, pass the proxy's CA certificate as a build secret:

```bash
docker build --secret id=proxy_ca,src=/path/to/ca.crt -t lsp-backend:dev backend
docker build --secret id=proxy_ca,src=/path/to/ca.crt -t lsp-web:dev frontend
docker compose up -d --no-build
```

## 2. Processing a survey

**From the browser.** Create a survey (Photos or LiDAR), then add files or a whole folder and press **Start processing**.

**From an SD card (faster for thousands of photos).** Copy the flight folder into the ingest directory, for example `ingest/2026-12-01_north_pit/`. In the survey, choose **Import from server ingest folder** and pick the folder.

**Photos (Matrice 4T RTK).** Upload the JPGs. To use ground control, add a `gcp_list.txt` in ODM format, which is sent to ODM with the images. You can override ODM options per survey with the API, for example `{"odm": {"pc-quality": "medium"}}`.

**LiDAR (Zenmuse L2).** Process the mission in DJI Terra and export LAS (point cloud only). Upload the LAS/LAZ. If the file has no CRS, set `{"lidar": {"input_srs": "EPSG:xxxx"}}` on the survey.

## 3. Health and logs

- `http://<server>:8080/api/health` checks the database, Redis and NodeODM, and shows free disk space.
- `docker compose ps` shows what's running.
- `docker compose logs -f worker` follows processing logs. NodeODM's own log: `docker compose logs -f nodeodm`.
- If a survey shows **Failed**, its message comes from the processing step. The full traceback is kept in the database (`surveys.stats->'traceback'`).

## 4. Where the data lives

```
$LSP_DATA_DIR/sites/<site>/surveys/<survey>/
  raw/       uploaded images or LAS/LAZ (the original field data)
  outputs/   orthophoto.tif, dsm.tif, dtm.tif, hillshade_*.tif (COGs),
             pointcloud*.laz, pointcloud.copc.laz, odm_report.pdf
```

The database stores paths relative to `LSP_DATA_DIR`, so the archive can be moved to a new disk or NAS by changing that one setting.

## 5. Backups

You need two things: the archive folder and the database.

```bash
# Database (small): nightly
docker compose exec -T db pg_dump -U qsp -Fc qsp > backups/qsp_$(date +%F).dump
# Archive (large): nightly incremental copy to the NAS / external drive
rsync -a --delete "$LSP_DATA_DIR/" /mnt/backup/survey-archive/
```

To restore: `docker compose exec -T db pg_restore -U qsp -d qsp --clean < backups/qsp_YYYY-MM-DD.dump`, then copy the archive back.

## 6. Updating

```bash
git pull
docker compose build
docker compose up -d
bash scripts/smoke_test.sh
```

Tables are created automatically on startup. Schema changes that need migrations will be documented in the release notes once versioned migrations are added.

## 7. Troubleshooting

| Symptom | Check |
|---|---|
| Survey stuck at **Queued** | `docker compose logs worker`. Is the worker running? Is Redis up? |
| Photo survey fails right away | NodeODM reachable? (`/api/health`). Are there at least 5 images? |
| Photo survey fails late | Usually out of memory: `dmesg | grep -i oom`. Try `{"odm": {"pc-quality": "medium", "feature-quality": "medium"}}` or add RAM. |
| LiDAR: "no coordinate system" | Re-export from Terra with a CRS, or set `input_srs` on the survey. |
| LiDAR: ground looks wrong on highwalls | Tune `{"lidar": {"csf_rigidness": 1}}` (steep terrain) or try `"ground_method": "smrf"`. |
| Map shows nothing | Is the tile server running? `curl localhost:8080/tiles/health` |
| Disk filling up | NodeODM keeps finished tasks for 48 h in `LSP_NODEODM_DIR`. The worker deletes its own scratch space after each job. |
