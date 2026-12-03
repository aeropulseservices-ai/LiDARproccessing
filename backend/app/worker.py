"""Processing worker: `python -m app.worker photo` or `python -m app.worker lidar`.
Run one worker per queue so photo and LiDAR surveys process at the same time.
With no argument it serves both queues (one job at a time)."""

import logging

from redis import Redis
from rq import Worker

from .config import get_settings
from .db import init_db
import sys

from .processing.jobs import QUEUE_LIDAR, QUEUE_PHOTO

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

if __name__ == "__main__":
    init_db()
    s = get_settings()
    queues = sys.argv[1:] or [QUEUE_LIDAR, QUEUE_PHOTO]
    Worker(queues, connection=Redis.from_url(s.redis_url)).work(with_scheduler=False)
