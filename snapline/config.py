"""Local storage paths for Snapline (settings-free by design)."""

from __future__ import annotations

import os
import time
from pathlib import Path


def _data_root() -> Path:
    override = os.environ.get("SNAPLINE_DATA_DIR")
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "Snapline"
    return Path.home() / ".snapline"


DATA_DIR = _data_root()
DRAFTS_DIR = DATA_DIR / "drafts"


def ensure_data_dirs() -> None:
    DRAFTS_DIR.mkdir(parents=True, exist_ok=True)


def default_video_dir() -> Path:
    return Path.home() / "Videos" / "Snapline"


def new_draft_path() -> Path:
    ensure_data_dirs()
    now = time.time()
    return DRAFTS_DIR / f"draft-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}-{int(now * 1000) % 1000:03d}.mp4"


def remove_draft(path: str | Path | None) -> None:
    if not path:
        return
    p = Path(path)
    try:
        if p.exists() and p.resolve().parent == DRAFTS_DIR.resolve():
            p.unlink(missing_ok=True)
            p.with_suffix(".log").unlink(missing_ok=True)
    except Exception:
        pass


def cleanup_old_drafts(max_age_hours: float = 24.0) -> None:
    ensure_data_dirs()
    cutoff = time.time() - max_age_hours * 3600
    for p in DRAFTS_DIR.glob("*"):
        try:
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
        except Exception:
            pass