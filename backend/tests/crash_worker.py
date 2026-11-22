from __future__ import annotations

import os
import queue
import sys
import time
from pathlib import Path

from clipfinder.db.database import connect
from clipfinder.jobs.queue import JobQueue


database = Path(sys.argv[1])
db = connect(database)
worker = JobQueue(db, queue.Queue(), stage_delay=0.5)
job = worker.create_demo()
job_id = str(job["id"])
deadline = time.monotonic() + 10
while time.monotonic() < deadline:
    current = worker.get(job_id)
    if current and current["state"] == "transcribing":
        # Abrupt process termination bypasses worker shutdown and simulates a sidecar kill.
        os._exit(0)
    time.sleep(0.01)
os._exit(2)
