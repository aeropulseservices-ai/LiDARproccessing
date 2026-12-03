import json
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from geoalchemy2.shape import to_shape
from shapely.geometry import mapping
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..config import get_settings
from ..db import get_session
from ..models import Asset, Site, Survey, SurveyKind, SurveyStatus
from ..processing.jobs import enqueue_survey
from ..schemas import AssetOut, ImportIn, IngestFolder, SurveyIn, SurveyOut
from ..storage import abs_data_path, raw_dir, safe_filename, safe_ingest_path, survey_dir

router = APIRouter(tags=["surveys"])


def _allowed(kind: SurveyKind, name: str) -> bool:
    s = get_settings()
    if name.lower() in s.allowed_aux_names:
        return kind == SurveyKind.photo
    ext = Path(name).suffix.lower()
    return ext in (s.allowed_photo_ext if kind == SurveyKind.photo else s.allowed_lidar_ext)


def _out(sv: Survey) -> SurveyOut:
    raw = raw_dir(sv.site_id, sv.id)
    files = [p for p in raw.iterdir() if p.is_file() and not p.name.startswith(".")] if raw.exists() else []
    fields = {k: getattr(sv, k) for k in SurveyOut.model_fields if k not in ("footprint", "assets", "file_count", "file_bytes", "terra_export_folder")}
    fields["stats"] = {k: v for k, v in (sv.stats or {}).items() if k != "traceback"}
    fields["footprint"] = mapping(to_shape(sv.footprint)) if sv.footprint is not None else None
    if sv.status == SurveyStatus.awaiting_decode:
        from ..watcher import terra_export_dir

        fields["terra_export_folder"] = str(terra_export_dir(sv.id).relative_to(get_settings().ingest_dir))
    fields["file_count"] = len(files)
    fields["file_bytes"] = sum(p.stat().st_size for p in files)
    fields["assets"] = [
        AssetOut.model_validate(a).model_copy(update={"url": f"/api/assets/{a.id}/download"})
        for a in sorted(sv.assets, key=lambda a: a.kind.value)
    ]
    return SurveyOut.model_validate(json.loads(json.dumps(fields, default=str)) | {"assets": fields["assets"]})


def _get(db: Session, survey_id: int) -> Survey:
    sv = db.get(Survey, survey_id, options=[selectinload(Survey.assets)])
    if not sv:
        raise HTTPException(404, "Survey not found")
    return sv


@router.get("/api/sites/{site_id}/surveys", response_model=list[SurveyOut])
def list_surveys(site_id: int, db: Session = Depends(get_session)):
    rows = db.scalars(
        select(Survey)
        .where(Survey.site_id == site_id)
        .options(selectinload(Survey.assets))
        .order_by(Survey.captured_on.desc().nulls_last(), Survey.id.desc())
    )
    return [_out(s) for s in rows]


@router.post("/api/sites/{site_id}/surveys", response_model=SurveyOut, status_code=201)
def create_survey(site_id: int, body: SurveyIn, db: Session = Depends(get_session)):
    if not db.get(Site, site_id):
        raise HTTPException(404, "Site not found")
    sv = Survey(site_id=site_id, **body.model_dump())
    db.add(sv)
    db.commit()
    raw_dir(site_id, sv.id).mkdir(parents=True, exist_ok=True)
    return _out(_get(db, sv.id))


@router.get("/api/surveys/{survey_id}", response_model=SurveyOut)
def get_survey(survey_id: int, db: Session = Depends(get_session)):
    return _out(_get(db, survey_id))


@router.delete("/api/surveys/{survey_id}", status_code=204)
def delete_survey(survey_id: int, db: Session = Depends(get_session)):
    sv = _get(db, survey_id)
    if sv.status in (SurveyStatus.queued, SurveyStatus.processing):
        raise HTTPException(409, "Survey is processing")
    site_id = sv.site_id
    db.delete(sv)
    db.commit()
    shutil.rmtree(survey_dir(site_id, survey_id), ignore_errors=True)


@router.post("/api/surveys/{survey_id}/files")
def upload_files(survey_id: int, files: list[UploadFile] = File(...), db: Session = Depends(get_session)):
    """Upload one or more files. The web app sends images a few at a time so
    thousands of photos never sit in one request."""
    sv = _get(db, survey_id)
    if sv.status in (SurveyStatus.queued, SurveyStatus.processing):
        raise HTTPException(409, "Survey is processing")
    dest = raw_dir(sv.site_id, sv.id)
    dest.mkdir(parents=True, exist_ok=True)
    saved, rejected = [], []
    for f in files:
        try:
            name = safe_filename(f.filename or "")
        except ValueError:
            rejected.append(f.filename)
            continue
        if not _allowed(sv.kind, name):
            rejected.append(name)
            continue
        tmp = dest / f".{name}.part"
        with tmp.open("wb") as out:
            shutil.copyfileobj(f.file, out, length=8 * 1024 * 1024)
        tmp.replace(dest / name)
        saved.append(name)
    return {"saved": saved, "rejected": rejected}


@router.get("/api/ingest", response_model=list[IngestFolder])
def list_ingest():
    """Folders waiting in the ingest directory (SD card copies, field laptop drops)."""
    s = get_settings()
    root = s.ingest_dir
    if not root.exists():
        return []
    out = []
    for d in sorted(p for p in root.rglob("*") if p.is_dir()):
        files = [f for f in d.iterdir() if f.is_file()]
        photos = sum(f.suffix.lower() in s.allowed_photo_ext for f in files)
        lidar = sum(f.suffix.lower() in s.allowed_lidar_ext for f in files)
        if photos or lidar:
            out.append(IngestFolder(path=str(d.relative_to(root)), photos=photos, lidar=lidar,
                                    bytes=sum(f.stat().st_size for f in files)))
    return out


@router.post("/api/surveys/{survey_id}/import")
def import_folder(survey_id: int, body: ImportIn, db: Session = Depends(get_session)):
    """Pull files from a folder on the server's ingest directory instead of uploading through the browser."""
    sv = _get(db, survey_id)
    if sv.status in (SurveyStatus.queued, SurveyStatus.processing):
        raise HTTPException(409, "Survey is processing")
    try:
        src = safe_ingest_path(body.folder)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not src.is_dir():
        raise HTTPException(404, "Folder not found")
    dest = raw_dir(sv.site_id, sv.id)
    dest.mkdir(parents=True, exist_ok=True)
    count = 0
    for f in sorted(src.iterdir()):
        if f.is_file() and _allowed(sv.kind, f.name):
            target = dest / safe_filename(f.name)
            (shutil.move if body.move else shutil.copy2)(f, target)
            count += 1
    if not count:
        raise HTTPException(422, "No usable files in that folder for this survey type")
    return {"imported": count}


@router.post("/api/surveys/{survey_id}/process", response_model=SurveyOut)
def process(survey_id: int, db: Session = Depends(get_session)):
    sv = _get(db, survey_id)
    if sv.status in (SurveyStatus.queued, SurveyStatus.processing):
        raise HTTPException(409, "Already queued or processing")
    if sv.status == SurveyStatus.awaiting_decode and not any(
        p.suffix.lower() in get_settings().allowed_lidar_ext for p in raw_dir(sv.site_id, sv.id).glob("*")
    ):
        raise HTTPException(422, "Waiting for the DJI Terra LAS export")
    raw = raw_dir(sv.site_id, sv.id)
    if not raw.exists() or not any(p.is_file() and not p.name.startswith(".") for p in raw.iterdir()):
        raise HTTPException(422, "Upload files before processing")
    sv.status = SurveyStatus.queued
    sv.progress = 0
    sv.status_message = "Waiting in queue"
    db.commit()
    try:
        sv.job_id = enqueue_survey(sv.id)
    except Exception as e:
        sv.status = SurveyStatus.failed
        sv.status_message = f"Could not queue job: {e}"
    db.commit()
    return _out(_get(db, survey_id))


@router.get("/api/assets/{asset_id}/download")
def download_asset(asset_id: int, db: Session = Depends(get_session)):
    a = db.get(Asset, asset_id)
    if not a:
        raise HTTPException(404, "Asset not found")
    p = abs_data_path(a.path)
    if not p.exists():
        raise HTTPException(410, "File missing from archive")
    return FileResponse(p, filename=f"survey{a.survey_id}_{p.name}")
