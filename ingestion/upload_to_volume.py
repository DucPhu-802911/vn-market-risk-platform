"""Databricks Unity Catalog Volume uploader.

Upload backends (``--method auto`` tries them in this order):

1. ``sdk``  — ``databricks.sdk.WorkspaceClient.files.upload`` (when ``databricks-sdk`` is installed).
2. ``rest`` — pure ``requests`` call to the Databricks Files API
   ``PUT {host}/api/2.0/fs/files{volume_path}/{filename}?overwrite=true`` with a Bearer token.
   Needs nothing beyond ``requests`` (already in ``requirements.txt``), so GitHub Actions works
   without installing ``databricks-sdk``.
3. ``cli``  — ``databricks fs cp --overwrite <file> dbfs:/Volumes/...`` (explicit opt-in only).

Required environment: ``DATABRICKS_HOST`` and ``DATABRICKS_TOKEN`` (not needed for ``--dry-run``).
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
from typing import Callable, List, Optional
from urllib.parse import quote

import requests

DEFAULT_VOLUME_PATH = "/Volumes/vnmarket/bronze/raw"
UPLOADABLE_SUFFIXES = {".csv", ".parquet", ".json"}


def normalize_host(host: str) -> str:
    """Return ``https://<host>`` without a trailing slash (accepts bare hostnames)."""
    host = (host or "").strip().rstrip("/")
    if host and not host.startswith(("http://", "https://")):
        host = f"https://{host}"
    return host


def normalize_volume_path(volume_path: str) -> str:
    """Validate and normalize a Unity Catalog Volume path (``/Volumes/<catalog>/<schema>/<volume>[/...]``)."""
    vp = "/" + (volume_path or "").strip().strip("/")
    if vp.startswith("/dbfs:"):
        vp = vp[len("/dbfs:"):]
    parts = [p for p in vp.split("/") if p]
    if len(parts) < 4 or parts[0] != "Volumes":
        raise ValueError(
            f"Invalid Unity Catalog Volume path '{volume_path}'. Expected /Volumes/<catalog>/<schema>/<volume>."
        )
    return "/" + "/".join(parts)


def files_api_url(host: str, target_path: str) -> str:
    """Build the Files API URL for ``target_path`` (each path segment percent-encoded)."""
    return f"{normalize_host(host)}/api/2.0/fs/files{quote(target_path, safe='/')}"


def list_uploadable_files(local_dir: Path | str) -> List[Path]:
    src = Path(local_dir)
    if not src.exists():
        raise FileNotFoundError(f"Local directory not found: {src}")
    return sorted(p for p in src.iterdir() if p.is_file() and p.suffix.lower() in UPLOADABLE_SUFFIXES)


def _upload_sdk(host: str, token: str, files: List[Path], volume_path: str) -> List[str]:
    from databricks.sdk import WorkspaceClient  # type: ignore[import-not-found]

    client = WorkspaceClient(host=host, token=token)
    uploaded: List[str] = []
    for f in files:
        target = f"{volume_path}/{f.name}"
        with f.open("rb") as fh:
            client.files.upload(target, fh, overwrite=True)
        uploaded.append(target)
    return uploaded


def _upload_rest(
    host: str,
    token: str,
    files: List[Path],
    volume_path: str,
    session: Optional[requests.Session] = None,
    timeout_s: float = 120.0,
) -> List[str]:
    http = session or requests.Session()
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream"}
    uploaded: List[str] = []
    for f in files:
        target = f"{volume_path}/{f.name}"
        with f.open("rb") as fh:
            resp = http.put(
                files_api_url(host, target),
                headers=headers,
                params={"overwrite": "true"},
                data=fh,
                timeout=timeout_s,
            )
        if resp.status_code >= 400:
            raise RuntimeError(
                f"Databricks Files API upload failed for {target}: HTTP {resp.status_code} {resp.text[:300]}"
            )
        uploaded.append(target)
    return uploaded


def _upload_cli(files: List[Path], volume_path: str) -> List[str]:
    uploaded: List[str] = []
    for f in files:
        target = f"dbfs:{volume_path}/{f.name}"
        subprocess.run(["databricks", "fs", "cp", "--overwrite", str(f), target], check=True)
        uploaded.append(target)
    return uploaded


def upload_directory_to_volume(
    local_dir: Path | str,
    volume_path: str = DEFAULT_VOLUME_PATH,
    dry_run: bool = False,
    method: str = "auto",
    session: Optional[requests.Session] = None,
) -> List[str]:
    """Upload CSV/Parquet/JSON EOD files from ``local_dir`` into a Unity Catalog Volume."""
    vp = normalize_volume_path(volume_path)
    files = list_uploadable_files(local_dir)

    if dry_run:
        return [f"{vp}/{f.name}" for f in files]
    if not files:
        return []

    if method == "cli":
        return _upload_cli(files, vp)

    host = normalize_host(os.getenv("DATABRICKS_HOST", ""))
    token = os.getenv("DATABRICKS_TOKEN", "").strip()
    if not host or not token:
        raise EnvironmentError("DATABRICKS_HOST and DATABRICKS_TOKEN environment variables are required.")

    if method == "sdk":
        return _upload_sdk(host, token, files, vp)
    if method == "rest":
        return _upload_rest(host, token, files, vp, session=session)

    # auto: SDK if importable, otherwise pure-requests Files API.
    try:
        import databricks.sdk  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return _upload_rest(host, token, files, vp, session=session)
    return _upload_sdk(host, token, files, vp)


def main(argv: Optional[List[str]] = None, printer: Callable[[str], None] = print) -> int:
    parser = argparse.ArgumentParser(description="Upload EOD files to a Databricks Unity Catalog Volume.")
    parser.add_argument("--local-dir", type=str, default="data/bronze_ohlcv")
    parser.add_argument(
        "--volume-path", type=str, default=os.getenv("DATABRICKS_VOLUME_PATH", DEFAULT_VOLUME_PATH)
    )
    parser.add_argument("--method", choices=["auto", "sdk", "rest", "cli"], default="auto")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--allow-missing",
        action="store_true",
        help="Exit 0 with a notice when --local-dir does not exist (e.g. upstream fetch returned nothing).",
    )
    args = parser.parse_args(argv)

    if args.allow_missing and not Path(args.local_dir).exists():
        printer(f"[upload_to_volume] '{args.local_dir}' does not exist — nothing to upload.")
        return 0

    targets = upload_directory_to_volume(args.local_dir, args.volume_path, dry_run=args.dry_run, method=args.method)
    verb = "Would upload" if args.dry_run else "Uploaded"
    for t in targets:
        printer(f"{verb} -> {t}")
    printer(f"[upload_to_volume] {len(targets)} file(s) {'planned' if args.dry_run else 'uploaded'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
