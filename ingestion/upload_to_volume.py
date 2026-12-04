"""Databricks Unity Catalog Volume uploader (Databricks SDK / CLI wrapper)."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
from typing import List


def upload_directory_to_volume(
    local_dir: Path | str,
    volume_path: str = "/Volumes/vn_market_risk/bronze/raw_eod",
    dry_run: bool = False,
) -> List[str]:
    """Upload CSV/Parquet EOD files to a Databricks Unity Catalog Volume.

    Uses `databricks.sdk.WorkspaceClient` when installed and configured via
    `DATABRICKS_HOST` + `DATABRICKS_TOKEN`, or falls back to Databricks CLI `fs cp`.
    """
    src = Path(local_dir)
    if not src.exists():
        raise FileNotFoundError(f"Local directory not found: {src}")

    files = sorted([p for p in src.iterdir() if p.is_file() and p.suffix.lower() in {".csv", ".parquet", ".json"}])
    uploaded: List[str] = []

    if dry_run:
        return [f"{volume_path.rstrip('/')}/{f.name}" for f in files]

    host = os.getenv("DATABRICKS_HOST", "").strip()
    token = os.getenv("DATABRICKS_TOKEN", "").strip()
    if not host or not token:
        raise EnvironmentError("DATABRICKS_HOST and DATABRICKS_TOKEN environment variables are required.")

    try:
        from databricks.sdk import WorkspaceClient  # type: ignore[import-not-found]

        client = WorkspaceClient(host=host, token=token)
        for f in files:
            target = f"{volume_path.rstrip('/')}/{f.name}"
            with f.open("rb") as fh:
                client.files.upload(target, fh, overwrite=True)
            uploaded.append(target)
        return uploaded
    except ImportError:
        for f in files:
            target = f"dbfs:{volume_path.rstrip('/')}/{f.name}"
            subprocess.run(["databricks", "fs", "cp", "--overwrite", str(f), target], check=True)
            uploaded.append(target)
        return uploaded


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload EOD files to Databricks Unity Catalog Volume.")
    parser.add_argument("--local-dir", type=str, default="data/bronze_ohlcv")
    parser.add_argument("--volume-path", type=str, default="/Volumes/vn_market_risk/bronze/raw_eod")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    targets = upload_directory_to_volume(args.local_dir, args.volume_path, dry_run=args.dry_run)
    for t in targets:
        print(f"Uploaded -> {t}")


if __name__ == "__main__":
    main()
