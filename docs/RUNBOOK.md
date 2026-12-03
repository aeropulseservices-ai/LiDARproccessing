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

### Windows workstation (WSL2)

1. As administrator: `wsl --install -d Ubuntu-24.04`, then open Ubuntu once to finish setup.
2. Create `%USERPROFILE%\.wslconfig` with `[wsl2]`, `memory=12GB` (or about 75 % of RAM), `processors=<threads - 4>` and `swap=16GB`, each on its own line. Run `wsl --shutdown` to apply.
3. In Ubuntu, install Docker Engine from Docker's apt repository (not Docker Desktop, which needs a paid licence at larger companies) and add your user to the `docker` group.
4. Clone the repository **inside Ubuntu** (for example `~/LiDARproccessing`), not under `/mnt/c`, for disk speed. Then follow steps 4–6 above.
5. WSL doesn't start at Windows boot. Open "Ubuntu 24.04" once after a reboot, and Docker starts the stack automatically.
6. **Disk space:** the Ubuntu disk reports about 1 TB free, but it's backed by the Windows drive. Point `LSP_DATA_DIR`, `LSP_NODEODM_DIR` and `LSP_INGEST_DIR` at an external or second SSD (for example `/mnt/e/survey-data/...`) before processing real surveys.

### Corporate proxy with TLS inspection

If image builds fail with certificate errors, pass the proxy's CA certificate as a build secret:

```bash
docker build --secret id=proxy_ca,src=/path/to/ca.crt -t lsp-backend:dev backend
docker build --secret id=proxy_ca,src=/path/to/ca.crt -t lsp-web:dev frontend
docker compose up -d --no-build
```

## 2. Processing a survey

### Straight from the SD card (recommended)

Copy the flight folder (or the whole SD card) into the ingest folder, under a folder named after the site:

```
ingest/
  North Quarry/                  <- site (created automatically if new)
    2026-12-02_weekly/           <- one flight or SD card dump; a date in the name sets the survey date
      DCIM/...                   <- any structure, searched recursively
```

From a field laptop, use the network share: `docker compose --profile share up -d`, then open `\\<server>\ingest` (user and password from `.env`).

About 90 seconds after the copy finishes (`QSP_INGEST_SETTLE_SECONDS`), the watcher does this:

| Found in the folder | What happens |
|---|---|
| Matrice 4T photos | A photo survey is created and processing starts. Only wide (`_W`) frames are used. Zoom (`_Z`) and thermal (`_T`) frames are skipped. A `gcp_list.txt` is passed along. |
| LAS/LAZ files | A LiDAR survey is created and processing starts. |
| A raw Zenmuse L2 mission (`.LDR`, `.IMU`, `.RTK`, `.CLC`...) | A LiDAR survey shows **Needs DJI Terra** with a folder `ingest/_terra_export/survey-<id>/`. Open the mission in DJI Terra, process the point cloud, and export LAS to that folder. Processing then starts on its own. |

Photo and LiDAR surveys run **at the same time** on separate workers (`worker-photo`, `worker-lidar`). Each worker runs one job at a time, so a second LiDAR survey waits for the first.

A processed folder gets a `.lsp-imported` file. Delete that file to import the folder again.

**Why DJI Terra is still needed for raw L2.** DJI hasn't published the L2 raw format, and no open-source decoder exists. DJI Terra is a free download and, per DJI's FAQ, L2 point cloud processing needs no paid license (log in with a DJI account). It runs on a Windows PC. It can run on the same workstation, or on any PC that can reach the ingest share.

### From the browser

Create a survey (Photos or LiDAR), then add files or a whole folder and press **Start processing**.

**Photos (Matrice 4T RTK).** Upload the JPGs. To use ground control, add a `gcp_list.txt` in ODM format, which is sent to ODM with the images. You can override ODM options per survey with the API, for example `{"odm": {"pc-quality": "medium"}}`.

**LiDAR (Zenmuse L2).** Process the mission in DJI Terra and export LAS (point cloud only). Upload the LAS/LAZ. If the file has no CRS, set `{"lidar": {"input_srs": "EPSG:xxxx"}}` on the survey.

## 3. Health and logs

- `http://<server>:8080/api/health` checks the database, Redis and NodeODM, and shows free disk space.
- `docker compose ps` shows what's running.
- `docker compose logs -f worker-photo worker-lidar watcher` follows processing and ingest logs. NodeODM's own log: `docker compose logs -f nodeodm`.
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
| Survey stuck at **Queued** | `docker compose logs worker-photo worker-lidar`. Are the workers running? Is Redis up? |
| Dropped folder not picked up | `docker compose logs watcher`. Is the folder under `ingest/<Site>/<flight>/`? Does it already have a `.lsp-imported` file? |
| Photo survey fails right away | NodeODM reachable? (`/api/health`). Are there at least 5 images? |
| Photo survey fails late | Usually out of memory: `dmesg | grep -i oom`. Try `{"odm": {"pc-quality": "medium", "feature-quality": "medium"}}` or add RAM. |
| LiDAR: "no coordinate system" | Re-export from Terra with a CRS, or set `input_srs` on the survey. |
| LiDAR: ground looks wrong on highwalls | Tune `{"lidar": {"csf_rigidness": 1}}` (steep terrain) or try `"ground_method": "smrf"`. |
| Map shows nothing | Is the tile server running? `curl localhost:8080/tiles/health` |
| Disk filling up | NodeODM keeps finished tasks for 48 h in `LSP_NODEODM_DIR`. The worker deletes its own scratch space after each job. |
