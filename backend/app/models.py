import enum
from datetime import date, datetime, timezone

from geoalchemy2 import Geometry
from sqlalchemy import JSON, BigInteger, Date, DateTime, Enum, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SurveyKind(str, enum.Enum):
    photo = "photo"
    lidar = "lidar"


class SurveyStatus(str, enum.Enum):
    created = "created"  # waiting for files
    awaiting_decode = "awaiting_decode"  # raw L2 data: waiting for the DJI Terra LAS export
    queued = "queued"
    processing = "processing"
    completed = "completed"
    failed = "failed"


class AssetKind(str, enum.Enum):
    orthophoto = "orthophoto"
    dsm = "dsm"
    dtm = "dtm"
    hillshade_dsm = "hillshade_dsm"
    hillshade_dtm = "hillshade_dtm"
    pointcloud = "pointcloud"  # classified LAZ
    pointcloud_copc = "pointcloud_copc"  # cloud-optimized, for the 3D viewer later
    odm_report = "odm_report"


class Site(Base):
    __tablename__ = "sites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    # Horizontal CRS every survey on this site should share, e.g. 6543 (NC State Plane, US ft).
    horizontal_epsg: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vertical_datum: Mapped[str | None] = mapped_column(String(50), nullable=True)  # e.g. NAVD88 (GEOID18)
    units: Mapped[str] = mapped_column(String(10), default="m")  # m | usft
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    surveys: Mapped[list["Survey"]] = relationship(back_populates="site", cascade="all, delete-orphan")


class Survey(Base):
    __tablename__ = "surveys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[SurveyKind] = mapped_column(Enum(SurveyKind, name="survey_kind"))
    captured_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[SurveyStatus] = mapped_column(
        Enum(SurveyStatus, name="survey_status"), default=SurveyStatus.created
    )
    progress: Mapped[float] = mapped_column(Float, default=0.0)  # 0..100
    status_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    options: Mapped[dict] = mapped_column(JSON, default=dict)  # processing options
    stats: Mapped[dict] = mapped_column(JSON, default=dict)  # results summary
    footprint = mapped_column(Geometry("MULTIPOLYGON", srid=4326), nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Where the data came from when it arrived through the ingest folder (relative to ingest_dir).
    source_folder: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    site: Mapped[Site] = relationship(back_populates="surveys")
    assets: Mapped[list["Asset"]] = relationship(back_populates="survey", cascade="all, delete-orphan")


class Asset(Base):
    __tablename__ = "assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    survey_id: Mapped[int] = mapped_column(ForeignKey("surveys.id", ondelete="CASCADE"), index=True)
    kind: Mapped[AssetKind] = mapped_column(Enum(AssetKind, name="asset_kind"))
    path: Mapped[str] = mapped_column(Text)  # relative to data_dir
    epsg: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resolution: Mapped[float | None] = mapped_column(Float, nullable=True)  # CRS units per pixel
    bounds_wgs84: Mapped[list | None] = mapped_column(JSON, nullable=True)  # [minx, miny, maxx, maxy]
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)

    survey: Mapped[Survey] = relationship(back_populates="assets")
