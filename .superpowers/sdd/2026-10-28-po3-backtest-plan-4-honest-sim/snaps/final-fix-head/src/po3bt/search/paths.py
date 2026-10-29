import os
from pathlib import Path

from po3bt.fsutil import REPO_DIR

RUNS_ENV = "PO3BT_RUNS"


def default_runs_root() -> Path:
    """The folder of the finder's runs: $PO3BT_RUNS if set, else <repo>/runs."""
    return Path(os.environ.get(RUNS_ENV) or REPO_DIR / "runs")
