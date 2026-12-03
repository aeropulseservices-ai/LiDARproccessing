"""Processing worker: `python -m app.worker`. Runs one survey at a time,
because photogrammetry and LiDAR jobs each want the whole machine."""

import logging

from redis import Redis
from rq import Worker

from .config import get_settings
from .db import init_db
from .processing.jobs import QUEUE_NAME

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

if __name__ == "__main__":
    init_db()
    s = get_settings()
    Worker([QUEUE_NAME], connection=Redis.from_url(s.redis_url)).work(with_scheduler=False)
