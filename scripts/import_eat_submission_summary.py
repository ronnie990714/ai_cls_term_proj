"""Collect eaT submission counts and rank-one price candidates for linked results."""
import argparse
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from xml.etree import ElementTree as ET

if __package__:
    from .import_bid_day import amount, api_key, literal, query_db
    from .import_bid_range import insert_values, request
else:
    from import_bid_day import amount, api_key, literal, query_db
    from import_bid_range import insert_values, request

PATH = "/B552845/eaTPubServiceN4/eaTBdngListN4"
PAGE_SIZE = 200


def summarize(notice_no, key, org, org_code):
    page = 1
    read = 0
    rank_one = []
    while True:
        root = ET.fromstring(request(PATH, dict(
            serviceKey=key, pageNo=page, numOfRows=PAGE_SIZE, etnBidNo=notice_no,
            useOrganNm=org, useOrganCd=org_code)))
        code = root.findtext("./header/resultCode") or ""
        if code not in ("00", "03"):
            raise RuntimeError(f"eaT API result {code if code.isdigit() else 'unknown'}")
        total = int(root.findtext("./body/totalCount") or 0)
        items = root.findall("./body/items/item")
        if page == 1:
            expected = total
        if expected != total or read+len(items) > total or (not items and read < total):
            raise RuntimeError("eaT submission count mismatch")
        for item in items:
            if re.fullmatch(r"0*1", (item.findtext("rnk") or "").strip()):
                rank_one.append(item)
        read += len(items)
        if read == total:
            break
        page += 1
    candidate = rank_one[0] if len(rank_one) == 1 else ET.Element("empty")
    return dict(
        submission_count=total,
        first_rank_count=len(rank_one),
        first_rank_amount=amount(candidate.findtext("eftAmt")),
        first_rank_rate_pct=amount(candidate.findtext("eftRt")),
        first_rank_status=candidate.findtext("eftStat"),
        first_rank_remark=candidate.findtext("rmrkCn"),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--org", default="\uc870\ub2ec\uccad")
    parser.add_argument("--org-code", default="1230000")
    args = parser.parse_args()
    if args.start > args.end:
        parser.error("invalid date range")
    key = api_key()
    resume_filter = ("AND NOT EXISTS (SELECT 1 FROM bid_eat_submission_summary s "
                     "WHERE s.notice_id=n.id) ") if args.resume else ""
    notices = query_db(
        "SELECT DISTINCT n.id, n.source_notice_no FROM bid_award a JOIN bid_notice n ON n.id=a.notice_id "
        f"WHERE n.source='eat' AND n.published_at >= '{args.start}' "
        f"AND n.published_at < '{args.end + timedelta(days=1)}' {resume_filter}ORDER BY n.id;")
    run_id = int(query_db(
        "INSERT INTO bid_ingest_run (source,operation,window_start,window_end) "
        f"VALUES ('eat','eaTBdngListN4','{args.start} 00:00:00','{args.end} 23:59:59'); "
        "SELECT LAST_INSERT_ID();"))
    failures = []
    written = 0
    def load(line):
        notice_id, notice_no = line.split("\t", 1)
        try:
            summary = summarize(notice_no, key, args.org, args.org_code)
            return notice_id, summary, None
        except (RuntimeError, ArithmeticError, ValueError, ET.ParseError) as exc:
            error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            return notice_id, None, error

    with ThreadPoolExecutor(max_workers=6) as workers:
        for notice_id, summary, error in workers.map(load, notices.splitlines()):
            if error:
                failures.append(f"{notice_id}: {error}")
                continue
            values = {"notice_id": notice_id, "ingest_run_id": run_id, **summary}
            updates = ", ".join(f"{name}=VALUES({name})" for name in list(values)[1:])
            query_db(insert_values("bid_eat_submission_summary", values, updates))
            written += 1
            if written % 20 == 0:
                print(f"eaT submission run={run_id} written={written}", flush=True)
    status = "failed" if failures else "succeeded"
    query_db(f"UPDATE bid_ingest_run SET status='{status}', rows_read={len(notices.splitlines())}, "
             f"rows_written={written}, error_summary={literal(', '.join(failures)[:1000] or None)}, "
             f"finished_at=NOW(6) WHERE id={run_id};")
    print(f"eaT submission run={run_id} written={written} failed={len(failures)}", flush=True)
    if failures:
        raise SystemExit("\n".join(failures))


if __name__ == "__main__":
    main()
