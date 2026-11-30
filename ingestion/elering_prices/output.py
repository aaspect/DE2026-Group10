"""The run output file: its folder, its name, and the atomic write."""

import json
import os
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def prepare_output_dir(path: Path) -> None:
    """Create `path` with any missing parents and verify it is writable."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OSError(f"output directory {path} cannot be created: {exc}") from exc
    if not os.access(path, os.W_OK):
        raise OSError(f"output directory {path} is not writable")


def output_file_name(mode: str, loaded_at: datetime, run_id: str) -> str:
    utc_time = loaded_at.astimezone(UTC)
    return f"elering_prices_{mode}_{utc_time:%Y%m%dT%H%M%SZ}_{run_id}.jsonl"


def write_records(records: Sequence[Mapping[str, Any]], directory: Path, file_name: str) -> Path:
    """Write `records` as compact UTF-8 JSONL so the final file appears complete or not at all."""
    final_path = directory / file_name
    temp_path = directory / f".{file_name}.tmp"
    try:
        with temp_path.open("w", encoding="utf-8", newline="\n") as file:
            for record in records:
                file.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            file.flush()
            os.fsync(file.fileno())
        # Unlike rename, a hard link fails if the target already exists, preventing overwrites.
        os.link(temp_path, final_path)
    finally:
        temp_path.unlink(missing_ok=True)
    return final_path
