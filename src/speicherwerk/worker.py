"""Separate process entrypoint for synthetic and private jobs."""

import os
import time

from .local import seed, work_once
from .private_worker import private_work_once


def drain_pending() -> int:
    """Process queued synthetic and private jobs until empty."""
    processed = 0
    while work_once() or private_work_once():
        processed += 1
    return processed


def main() -> None:
    seed()
    poll_seconds = max(0.5, float(os.environ.get("SW_WORKER_POLL_SECONDS", "1.0")))
    while True:
        if not work_once() and not private_work_once():
            time.sleep(poll_seconds)


if __name__ == "__main__":
    main()
