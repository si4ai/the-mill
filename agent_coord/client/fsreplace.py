"""Atomic file replace that survives a reader on Windows."""

from __future__ import annotations

import os
import time
from pathlib import Path


_WINDOWS = os.name == "nt"


def replace_file(src: str | Path, dst: str | Path) -> None:
    """os.replace. Windows refuses with PermissionError while another handle holds dst; retry."""
    tries = 60 if _WINDOWS else 1
    for attempt in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(0.005 * (attempt % 10 + 1))
