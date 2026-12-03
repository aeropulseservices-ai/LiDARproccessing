from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from .models import AssetKind, SurveyKind, SurveyStatus


class SiteIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    horizontal_epsg: int | None = Field(None, description="Site CRS, e.g. 6543 for NC State Plane (US ft)")
    vertical_datum: str | None = None
    units: str = Field("m", pattern="^(m|usft|ft)$")
    notes: str | None = None


class SiteOut(SiteIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime
    survey_count: int = 0


class SurveyIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: SurveyKind
    captured_on: date | None = None
    options: dict = Field(default_factory=dict, description='{"odm": {...}} or {"lidar": {...}}')


class AssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    kind: AssetKind
    path: str
    epsg: int | None
    resolution: float | None
    bounds_wgs84: list[float] | None
    size_bytes: int
    meta: dict
    url: str = ""  # download URL


class SurveyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    site_id: int
    name: str
    kind: SurveyKind
    captured_on: date | None
    status: SurveyStatus
    progress: float
    status_message: str | None
    source_folder: str | None = None
    terra_export_folder: str | None = None
    options: dict
    stats: dict
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    file_count: int = 0
    file_bytes: int = 0
    footprint: dict | None = None  # GeoJSON
    assets: list[AssetOut] = []


class ImportIn(BaseModel):
    folder: str = Field(description="Folder path relative to the ingest directory")
    move: bool = False


class IngestFolder(BaseModel):
    path: str
    photos: int
    lidar: int
    bytes: int
