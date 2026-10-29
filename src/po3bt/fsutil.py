"""The one atomic file writer every module uses, and the repository folder the defaults live in."""

import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parents[2]  # src/po3bt/fsutil.py is in the repository
REPLACE_ATTEMPTS = 20
REPLACE_PAUSE_S = 0.05


def temp_path(path: Path) -> Path:
    """A temp name next to path, per process and thread, so two writers never share one."""
    return path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")


def atomic_write_via(path: Path, write: Callable[[Path], None]) -> None:
    """Call write(temp) on a temp file next to path, then os.replace it over path, so a reader
    never sees a partial file.

    On Windows os.replace raises PermissionError while a reader has path open; it is retried
    REPLACE_ATTEMPTS times, REPLACE_PAUSE_S apart, before the error is raised. The temp file is
    removed whenever the write or the replace fails.
    """
    path = Path(path)
    temp = temp_path(path)
    try:
        write(temp)
        _replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def atomic_write_bytes(path: Path, data: bytes) -> None:
    atomic_write_via(path, lambda temp: temp.write_bytes(data))


def atomic_write_text(path: Path, text: str) -> None:
    """UTF-8 with "\\n" line ends on every platform."""
    atomic_write_via(path, lambda temp: temp.write_text(text, encoding="utf-8", newline="\n"))


def _replace(temp: Path, path: Path) -> None:
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(temp, path)
            return
        except PermissionError:  # Windows: a reader has the destination open for a moment
            if attempt == REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(REPLACE_PAUSE_S)
