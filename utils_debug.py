from __future__ import annotations
import re
import time
from typing import Any
from config import DEBUG_FLAG, DEBUG_MAX_CHARS


DEBUG = DEBUG_FLAG
MAX_PRINT = DEBUG_MAX_CHARS


def dprint(*args, **kwargs):
    """Print debug output only when debugging is enabled."""
    # COMMENTO: Gestisce dprint.
    if DEBUG:
        print(*args, **kwargs)


def clip(s: Any, n: int = MAX_PRINT) -> str:
    """Clip the text to the configured maximum length."""
    # COMMENTO: Riduce.
    try:
        t = str(s)
    except Exception:
        t = repr(s)
    return t if len(t) <= n else t[:n] + " …[troncato]"


def clean_bracket_references(text: str) -> str:
    """Handle the clean bracket references logic for this module."""
    # COMMENTO: Pulisce bracket references.
    return re.sub(r"\[doc\d+\]", "", text)


def now_ms() -> float:
    """Return a high-resolution monotonic timestamp in milliseconds."""
    return time.perf_counter() * 1000.0


def log_timing(scope: str, start_ms: float, **metrics: Any) -> None:
    """Emit one compact timing line for backend profiling."""
    elapsed_ms = max(now_ms() - float(start_ms or 0.0), 0.0)
    payload = " ".join(f"{key}={value}" for key, value in metrics.items() if value is not None)
    if payload:
        dprint(f"[TIMING] {scope} elapsed_ms={elapsed_ms:.1f} {payload}")
        return
    dprint(f"[TIMING] {scope} elapsed_ms={elapsed_ms:.1f}")
