"""Save source clauses before staff review, without invoking an LLM."""
import argparse
from pathlib import Path
import sys

from fastapi import HTTPException

from mvp.app import rows, store_notice_document
from mvp.notice_document import MAX_BYTES
from mvp.stored_evidence import PARSER_VERSION


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notice-id", type=int, action="append")
    parser.add_argument("--file", type=Path)
    parser.add_argument("--limit", type=int, default=25)
    args = parser.parse_args()
    if args.limit < 1 or args.limit > 1000 or (args.file and len(args.notice_id or []) != 1):
        parser.error("--limit must be 1..1000; --file requires exactly one --notice-id")
    upload = b""
    if args.file:
        with args.file.open("rb") as stream:
            upload = stream.read(MAX_BYTES + 1)
        if not upload or len(upload) > MAX_BYTES:
            parser.error("upload must contain 1 byte to 10 MB")
    ids = args.notice_id
    if not ids:
        records = rows("""
            SELECT n.id FROM bid_notice n JOIN bid_food_notice f ON f.notice_id=n.id
            JOIN bid_notice_raw r ON r.id=(SELECT recent.id FROM bid_notice_raw recent
                 WHERE recent.notice_id=n.id ORDER BY recent.fetched_at DESC,recent.id DESC LIMIT 1)
            WHERE n.source='g2b' AND NOT EXISTS (
                SELECT 1 FROM bid_document_extract e WHERE e.notice_id=n.id
                AND e.notice_raw_id=r.id AND e.parser_version=%s)
            ORDER BY n.published_at DESC,n.id DESC LIMIT %s
        """, (PARSER_VERSION, args.limit))
        ids = [row["id"] for row in records]
    failures = []
    for notice_id in ids:
        try:
            result = store_notice_document(notice_id, upload, args.file.name if args.file else "")
            print(f"{notice_id} extract={result['extract_id']} requirements={len(result['items'])}", flush=True)
        except HTTPException as exc:
            print(f"{notice_id} HTTP {exc.status_code}: {exc.detail}", file=sys.stderr, flush=True)
            failures.append(notice_id)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
