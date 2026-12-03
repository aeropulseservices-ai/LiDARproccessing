"""Tile server for survey rasters (TiTiler). Only files inside the data
directory can be served: the `url` parameter is a path relative to it."""

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from titiler.core.errors import DEFAULT_STATUS_CODES, add_exception_handlers
from titiler.core.factory import TilerFactory

from .storage import abs_data_path


def DataPathParams(url: str = Query(..., description="Path relative to the data directory")) -> str:
    try:
        p = abs_data_path(url)
    except ValueError:
        raise HTTPException(400, "Invalid path")
    if not p.exists():
        raise HTTPException(404, "Raster not found")
    return str(p)


app = FastAPI(title="Survey tiles")
cog = TilerFactory(path_dependency=DataPathParams, router_prefix="/tiles/cog")
app.include_router(cog.router, prefix="/tiles/cog", tags=["tiles"])
add_exception_handlers(app, DEFAULT_STATUS_CODES)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET"], allow_headers=["*"])


@app.get("/tiles/health")
def health():
    return {"tiler": "ok"}
