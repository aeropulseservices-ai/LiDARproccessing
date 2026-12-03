import shutil

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_session
from ..models import Site, Survey
from ..schemas import SiteIn, SiteOut

router = APIRouter(prefix="/api/sites", tags=["sites"])


def _out(site: Site, count: int) -> SiteOut:
    return SiteOut.model_validate(site).model_copy(update={"survey_count": count})


@router.get("", response_model=list[SiteOut])
def list_sites(db: Session = Depends(get_session)):
    counts = dict(db.execute(select(Survey.site_id, func.count()).group_by(Survey.site_id)).all())
    return [_out(s, counts.get(s.id, 0)) for s in db.scalars(select(Site).order_by(Site.name))]


@router.post("", response_model=SiteOut, status_code=201)
def create_site(body: SiteIn, db: Session = Depends(get_session)):
    if body.horizontal_epsg is not None:
        from pyproj import CRS

        try:
            CRS.from_epsg(body.horizontal_epsg)
        except Exception:
            raise HTTPException(422, f"Unknown EPSG code {body.horizontal_epsg}")
    site = Site(**body.model_dump())
    db.add(site)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A site with that name already exists")
    db.refresh(site)
    return _out(site, 0)


@router.get("/{site_id}", response_model=SiteOut)
def get_site(site_id: int, db: Session = Depends(get_session)):
    site = db.get(Site, site_id)
    if not site:
        raise HTTPException(404, "Site not found")
    return _out(site, len(site.surveys))


@router.delete("/{site_id}", status_code=204)
def delete_site(site_id: int, db: Session = Depends(get_session)):
    site = db.get(Site, site_id)
    if not site:
        raise HTTPException(404, "Site not found")
    if site.surveys:
        raise HTTPException(409, "Delete the site's surveys first")
    db.delete(site)
    db.commit()
    shutil.rmtree(get_settings().data_dir / "sites" / str(site_id), ignore_errors=True)
