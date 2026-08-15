from __future__ import annotations

import logging
from typing import Callable

logger = logging.getLogger("agentrail.exec.cleanup")

_pending: dict[str, Callable[[], None]] = {}


def register_cleanup(run_id: str, fn: Callable[[], None]) -> None:
    _pending[run_id] = fn


def run_cleanup(run_id: str) -> None:
    fn = _pending.pop(run_id, None)
    if fn is None:
        return
    try:
        fn()
    except Exception:
        logger.exception("cleanup failed for run %s", run_id)
