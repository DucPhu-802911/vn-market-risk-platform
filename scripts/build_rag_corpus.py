"""Extract the regulation corpus from downloaded PDFs/HTML into data/rag/text/*.txt (+ sources.json).

Usage:
    python scripts/build_rag_corpus.py --raw-dir <folder with the downloaded files>
    python scripts/build_rag_corpus.py --repair-committed   # no raw files: re-apply text-level fixes

The raw files themselves are not committed (they are re-downloadable from the URLs in sources.json);
the extracted text is, so the index can be rebuilt and audited without network access.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from rag.corpus import (  # noqa: E402
    INTERNAL_DOCS,
    REGULATIONS,
    TEXT_DIR,
    extract_source,
    repair_snapshot,
    write_sources_json,
)


def snapshot_internal_docs() -> None:
    """Snapshots, so the index does not drift when the daily report is regenerated."""
    for src in INTERNAL_DOCS:
        (TEXT_DIR / f"{src.doc_id}.txt").write_text(extract_source(src, None) + "\n", encoding="utf-8", newline="\n")
        print(f"{src.doc_id:24s} snapshot")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--raw-dir", type=Path)
    mode.add_argument(
        "--repair-committed",
        action="store_true",
        help="Apply the text-level extractor fixes (split dates, download labels) to the committed snapshots",
    )
    mode.add_argument(
        "--internal",
        action="store_true",
        help="Refresh only the snapshots of the project's own docs (then rebuild the index)",
    )
    parser.add_argument(
        "--only",
        nargs="+",
        help="Extract only these regulation doc_ids (leave existing text snapshots untouched)",
    )
    args = parser.parse_args()
    if args.repair_committed:
        for src in REGULATIONS:
            if args.only and src.doc_id not in args.only:
                continue
            path = TEXT_DIR / f"{src.doc_id}.txt"
            old = path.read_text(encoding="utf-8")
            new = repair_snapshot(old)
            if new != old:
                path.write_text(new, encoding="utf-8", newline="\n")
            print(f"{src.doc_id:24s} {'repaired' if new != old else 'unchanged'}")
        return
    if args.internal:
        snapshot_internal_docs()
        return
    TEXT_DIR.mkdir(parents=True, exist_ok=True)
    if args.only:
        by_id = {src.doc_id: src for src in REGULATIONS}
        unknown = sorted(set(args.only) - set(by_id))
        if unknown:
            raise SystemExit(f"Unknown regulation doc_id(s): {', '.join(unknown)}")
        targets = [by_id[doc_id] for doc_id in args.only]
    else:
        targets = list(REGULATIONS)
    for src in targets:
        text = extract_source(src, args.raw_dir)
        header = f"# {src.title} ({src.doc_number})\n# Nguồn: {src.url}\n# Truy cập: {src.accessed}\n\n"
        (TEXT_DIR / f"{src.doc_id}.txt").write_text(header + text + "\n", encoding="utf-8", newline="\n")
        print(f"{src.doc_id:24s} {len(text):>8,} chars")
    if not args.only:
        snapshot_internal_docs()
    write_sources_json()
    print(f"[OK] {len(targets)} regulations -> {TEXT_DIR}")


if __name__ == "__main__":
    main()
