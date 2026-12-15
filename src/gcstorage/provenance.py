"""Run metadata written next to every output: config, git SHA and package versions."""

import json
import platform
import subprocess
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

import pandas as pd
from pydantic import BaseModel

PACKAGES = ("gcstorage", "numpy", "pandas", "pyarrow", "pydantic", "httpx", "matplotlib", "scipy")
OUTPUT_PATHS = (":(exclude)results", ":(exclude)docs/figures")
ALTERNATE_DAY_HOLDOUT = "none; hold-out split by alternate days"
NO_SAMPLING = "none; deterministic rules and linear programmes, no sampling"


def git_sha(repo_dir: Path) -> str:
    """Return the current commit SHA with a ``-dirty`` suffix, or ``unknown`` outside git.

    Changes under ``results/`` and ``docs/figures/`` do not count as dirty: they are the
    outputs being written, so a run that rewrites several of them would otherwise mark its
    own later files dirty.
    """
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo_dir, capture_output=True, text=True, check=True
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no", "--", ".", *OUTPUT_PATHS],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return f"{sha}-dirty" if status else sha


HOURLY_FLOAT_FORMAT = "%.3f"


def write_hourly_csv(frame: pd.DataFrame, path: Path) -> Path:
    """Write ``frame`` as gzip CSV with a fixed header time, so equal data gives equal bytes."""
    frame.to_csv(path, float_format=HOURLY_FLOAT_FORMAT, compression={"method": "gzip", "mtime": 0})
    return path


def write_run_metadata(
    output_dir: Path,
    config: BaseModel,
    name: str = "run.json",
    randomness: str = ALTERNATE_DAY_HOLDOUT,
) -> Path:
    """Write ``name`` (default ``run.json``) with the resolved config and environment.

    No run uses random numbers, so no seed is recorded. ``randomness`` says so for the
    run at hand: the curtailment estimate splits its hold-out by alternate days, the
    dispatch and rescheduling runs pass :data:`NO_SAMPLING`.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    record = {
        "written_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_sha": git_sha(Path.cwd()),
        "python": platform.python_version(),
        "packages": {name: _version(name) for name in PACKAGES},
        "randomness": randomness,
        "config": json.loads(config.model_dump_json()),
    }
    path = output_dir / name
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return path


def _version(package: str) -> str:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return "not installed"
