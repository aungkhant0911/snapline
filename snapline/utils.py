"""Small formatting helpers."""

from __future__ import annotations

import math
import re
from datetime import datetime


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def format_time(seconds: float, tenths: bool = False) -> str:
    """Format seconds as m:ss or m:ss.t (h:mm:ss past an hour)."""
    seconds = max(0.0, float(seconds or 0.0))
    if tenths:
        total = math.floor(seconds * 10.0 + 1e-6)
        hours, rem = divmod(total, 36000)
        minutes, rem = divmod(rem, 600)
        secs, tenth = divmod(rem, 10)
        if hours:
            return f"{hours}:{minutes:02d}:{secs:02d}.{tenth}"
        return f"{minutes:02d}:{secs:02d}.{tenth}"
    total = int(seconds + 1e-6)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_clock(seconds: float) -> str:
    """Elapsed timer for the floating recording pill (mm:ss)."""
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def default_clip_name(now: datetime | None = None) -> str:
    now = now or datetime.now()
    return f"Snapline {now:%Y-%m-%d %H-%M-%S}.mp4"


def sanitize_filename(name: str, fallback: str = "Snapline recording") -> str:
    name = (name or "").strip()
    stem = name[:-4] if name.lower().endswith(".mp4") else name
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", stem).strip(" .")
    if not stem:
        stem = fallback
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])", stem):
        stem = f"_{stem}"
    return stem[:120] + ".mp4"