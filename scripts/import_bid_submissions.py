"""Import bidder-level opening results for already collected food procurement awards."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
import os
import re
from xml.etree import ElementTree as ET

import pymysql

from .import_bid_day import amount, api_key, timestamp
from .import_bid_range import request
from .import_eat_submission_summary import PAGE_SIZE as EAT_PAGE_SIZE, PATH as EAT_PATH

G2B_PATH = "/1230000/as/ScsbidInfoService/getOpengResultListInfoOpengCompt"
PATHS = {"g2b": G2B_PATH, "eat": EAT_PATH}
PAGE_SIZE = 100


@dataclass(frozen=True)
class Opening:
    source: str
    notice_id: int
    notice_no: str
    notice_order: str
    lot_no: str
    rebid_no: str


def connect():
    return pymysql.connect(
        host=os.environ["BID_SQL_HOST"], port=int(os.environ.get("BID_SQL_PORT", "3306")),
        user=os.environ["BID_SQL_USER"], password=os.environ["BID_SQL_PASSWORD"], database="bid",
        charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor,
    )


def text(value):
    return str(value).strip() if value is not None else ""


def numeric_id(value, width=0):
    value = text(value)
    return str(int(value)).zfill(width) if value.isascii() and value.isdecimal() else value


def bidder_key(value):
    number = re.sub(r"[\s-]+", "", text(value))
    if not re.fullmatch(r"[0-9]{10}", number) or number == "0000000000":
        return None
    return hashlib.sha256(number.encode()).digest()


def field(value, size):
    return text(value)[:size] or None


def decode_page(source, payload):
    if source == "g2b":
        response = json.loads(payload).get("response") or {}
        code = text((response.get("header") or {}).get("resultCode"))
        body = response.get("body") or {}
        items = body.get("items") or []
        if isinstance(items, dict):
            items = [items]
        count = body.get("totalCount")
    else:
        root = ET.fromstring(payload)
        code = text(root.findtext("./header/resultCode"))
        count = root.findtext("./body/totalCount")
        items = [{child.tag: child.text for child in item} for item in root.findall("./body/items/item")]
        if code in ("5", "05") and root.findtext("./header/resultMsg") == "NO_DATA_ERROR":
            return 0, []
    if code not in ("00", "03"):
        raise RuntimeError(f"{source} API response code {code if code.isdecimal() else 'unknown'}")
    if count is None and code != "03":
        raise RuntimeError("API response has no totalCount")
    return int(count or 0), items


def source_row(opening, item):
    if opening.source == "g2b":
        scope = (text(item.get("bidNtceNo")), numeric_id(item.get("bidNtceOrd"), 3),
                 numeric_id(item.get("bidClsfcNo")), numeric_id(item.get("rbidNo"), 3))
        if scope != (opening.notice_no, opening.notice_order, opening.lot_no, opening.rebid_no):
            raise RuntimeError("G2B response does not match notice, order, lot and rebid")
        fields = ("prcbdrBizno", "prcbdrNm", "bidprcDt", "bidprcAmt", "bidprcrt",
                  "opengRank", "opengRsltDivNm", "rmrk")
    else:
        if item.get("etnBidNo") and text(item["etnBidNo"]) != opening.notice_no:
            raise RuntimeError("eaT response does not match requested notice")
        fields = ("bizNo", "shipperNm", "eftDt", "eftAmt", "eftRt", "rnk", "eftStat", "rmrkCn")
    registration, name, submitted, price, rate, rank, status, remark = (item.get(key) for key in fields)
    price = amount(price)
    if price is not None and (not price.is_finite() or price < 0):
        raise ValueError("invalid bid amount")
    rank = text(rank)
    return {
        "bidder_key": bidder_key(registration),
        "bidder_name": field(name, 255),
        "submitted_at": timestamp(submitted),
        "bid_amount": price,
        "bid_rate_pct": amount(rate),
        "opening_rank": int(rank) if re.fullmatch(r"[0-9]+", rank) and int(rank) > 0 else None,
        "source_status": field(status, 100),
        "source_remark": field(remark, 1000),
    }


def collect_opening(opening, key, org, org_code):
    page_size = EAT_PAGE_SIZE if opening.source == "eat" else PAGE_SIZE
    params = dict(serviceKey=key, numOfRows=page_size)
    if opening.source == "g2b":
        params.update(type="json", bidNtceNo=opening.notice_no, bidNtceOrd=opening.notice_order,
                      bidClsfcNo=opening.lot_no, rbidNo=opening.rebid_no)
    else:
        params.update(etnBidNo=opening.notice_no, useOrganNm=org, useOrganCd=org_code)
    page = 1
    collected = []
    seen = set()
    while True:
        total, items = decode_page(opening.source, request(PATHS[opening.source], {**params, "pageNo": page}))
        if page == 1:
            expected = total
        if total != expected or len(collected) + len(items) > expected or (not items and len(collected) < expected):
            raise RuntimeError("API pagination count mismatch")
        page_key = hashlib.sha256(json.dumps(items, sort_keys=True, ensure_ascii=False).encode()).digest()
        if items and page_key in seen:
            raise RuntimeError("API returned a duplicate page")
        seen.add(page_key)
        collected.extend(source_row(opening, item) for item in items)
        if len(collected) == expected:
            return collected, datetime.now(timezone.utc).replace(tzinfo=None)
        page += 1


def link_winners(opening, submissions, awards):
    linked = {}
    if opening.source == "eat":
        final_awards = [award for award in awards if award["result_status"] == "낙찰"]
        winners = [i for i, row in enumerate(submissions)
                   if row["source_status"] == "낙찰" and row["bid_amount"] and row["bid_amount"] > 0]
        # eaT detail does not expose a separate rebid number or the award ID.
        if len(awards) == len(final_awards) == len(winners) == 1:
            winner = winners[0]
            if final_awards[0]["award_amount"] in (None, submissions[winner]["bid_amount"]):
                linked[winner] = final_awards[0]["id"]
        return linked

    for award in awards:
        payload = json.loads(award["payload"])
        winner_key = bidder_key(payload.get("bidwinnrBizno"))
        price = award["award_amount"]
        if not winner_key or not price or price <= 0:
            continue
        # bid_award stores DECIMAL(20,2); compare at the same precision even
        # when the opening endpoint provides additional decimal places.
        indices = [i for i, row in enumerate(submissions)
                   if row["bidder_key"] == winner_key and row["bid_amount"] is not None
                   and row["bid_amount"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == price]
        if len(indices) == 1:
            index = indices[0]
            if index in linked:
                # The same submission could not uniquely identify either result.
                linked[index] = None
            else:
                linked[index] = award["id"]
    return {index: award_id for index, award_id in linked.items() if award_id is not None}


def selected_awards(cursor, opening):
    cursor.execute("""
        SELECT id, lot_no, rebid_no, award_amount, result_status, payload
        FROM bid_award WHERE notice_id=%s
    """, (opening.notice_id,))
    rows = cursor.fetchall()
    if opening.source == "eat":
        return rows
    return [row for row in rows if
            (numeric_id(row["lot_no"]), numeric_id(row["rebid_no"], 3)) == (opening.lot_no, opening.rebid_no)]


def link_status(submissions, awards, winners):
    if not submissions:
        return "no_data"
    if not awards:
        return "no_award"
    return "linked" if len(winners) == len(awards) else "unresolved"


def save_opening(cursor, opening, run_id, submissions, observed_at):
    awards = selected_awards(cursor, opening)
    winners = link_winners(opening, submissions, awards)
    state = link_status(submissions, awards, winners)
    cursor.execute("""
        INSERT INTO bid_opening_round
            (notice_id, lot_no, rebid_no, ingest_run_id, fetched_at, reported_count, award_link_status)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE id=LAST_INSERT_ID(id)
    """, (opening.notice_id, opening.lot_no, opening.rebid_no, run_id, observed_at, len(submissions), state))
    round_id = cursor.lastrowid
    cursor.execute("SELECT fetched_at, reported_count FROM bid_opening_round WHERE id=%s FOR UPDATE", (round_id,))
    previous = cursor.fetchone()
    if previous["fetched_at"] > observed_at:
        return 0, 0, "superseded"
    if previous["reported_count"] and not submissions:
        raise RuntimeError("API returned no rows for an opening with stored submissions")
    # Each successful request replaces one complete snapshot in a transaction.
    cursor.execute("DELETE FROM bid_submission WHERE opening_round_id=%s", (round_id,))
    values = []
    for index, row in enumerate(submissions):
        row_key = hashlib.sha256(json.dumps([index, row], default=str, sort_keys=True, ensure_ascii=False).encode()).digest()
        values.append((round_id, row_key, row["bidder_key"], row["bidder_name"], row["submitted_at"],
                       row["bid_amount"], row["bid_rate_pct"], row["opening_rank"], row["source_status"],
                       row["source_remark"], winners.get(index)))
    if values:
        cursor.executemany("""
            INSERT INTO bid_submission
                (opening_round_id, row_key, bidder_key, bidder_name, submitted_at, bid_amount, bid_rate_pct,
                 opening_rank, source_status, source_remark, winner_award_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, values)
    cursor.execute("""
        UPDATE bid_opening_round
        SET ingest_run_id=%s, fetched_at=%s, reported_count=%s, award_link_status=%s
        WHERE id=%s
    """, (run_id, observed_at, len(submissions), state, round_id))
    return len(submissions), len(winners), state


def targets(cursor, source, args):
    filters = ["n.source=%s"]
    params = [source]
    if args.start:
        filters.append("n.published_at >= %s")
        params.append(args.start)
    if args.end:
        filters.append("n.published_at < %s")
        params.append(args.end + timedelta(days=1))
    if args.notice_id:
        filters.append("n.id IN (" + ",".join(["%s"] * len(args.notice_id)) + ")")
        params.extend(args.notice_id)
    cursor.execute("""
        SELECT DISTINCT n.id, n.source_notice_no, n.source_notice_order, a.lot_no, a.rebid_no,
               DATE(n.published_at) AS published_on
        FROM bid_award a JOIN bid_notice n ON n.id=a.notice_id
        WHERE """ + " AND ".join(filters) + " ORDER BY n.id,a.lot_no,a.rebid_no", params)
    openings = {}
    for row in cursor.fetchall():
        lot = numeric_id(row["lot_no"]) if source == "g2b" else ""
        rebid = numeric_id(row["rebid_no"], 3) if source == "g2b" else ""
        order = numeric_id(row["source_notice_order"], 3) if source == "g2b" else row["source_notice_order"]
        opening = Opening(source, row["id"], row["source_notice_no"], order, lot, rebid)
        openings[opening] = row["published_on"]
    if args.resume:
        cursor.execute("""
            SELECT r.notice_id,r.lot_no,r.rebid_no
            FROM bid_opening_round r JOIN bid_notice n ON n.id=r.notice_id
            WHERE n.source=%s AND r.award_link_status='linked'
        """, (source,))
        completed = {(row["notice_id"], row["lot_no"], row["rebid_no"]) for row in cursor.fetchall()}
        openings = {item: value for item, value in openings.items()
                    if (item.notice_id, item.lot_no, item.rebid_no) not in completed}
    return dict(list(openings.items())[:args.limit])


def collect(source, args, key):
    with connect() as db, db.cursor() as cursor:
        openings = targets(cursor, source, args)
        if not openings:
            print(f"{source}: no eligible openings", flush=True)
            return True
        dates = [value for value in openings.values() if value] or [date.today()]
        cursor.execute("""
            INSERT INTO bid_ingest_run (source,operation,window_start,window_end)
            VALUES (%s,%s,%s,%s)
        """, (source, PATHS[source].rsplit("/", 1)[1], datetime.combine(min(dates), time.min),
              datetime.combine(max(dates), time.max)))
        run_id = cursor.lastrowid
        db.commit()

        def fetch(opening):
            try:
                if source == "g2b" and (not opening.notice_order or not opening.lot_no or not opening.rebid_no):
                    raise RuntimeError("G2B award is missing the exact opening scope")
                return collect_opening(opening, key, args.org, args.org_code), None
            except (RuntimeError, ValueError, ArithmeticError, ET.ParseError) as error:
                return None, str(error) if isinstance(error, RuntimeError) else type(error).__name__

        processed = read = written = linked = 0
        failures = []
        states = defaultdict(int)
        try:
            with ThreadPoolExecutor(max_workers=args.workers) as workers:
                pending = {workers.submit(fetch, opening): opening for opening in openings}
                for future in as_completed(pending):
                    opening = pending[future]
                    result, error = future.result()
                    processed += 1
                    if not error:
                        submissions, observed_at = result
                        read += len(submissions)
                        try:
                            count, winners, state = save_opening(cursor, opening, run_id, submissions, observed_at)
                            db.commit()
                            written += count
                            linked += winners
                            states[state] += 1
                        except (RuntimeError, pymysql.MySQLError) as exc:
                            db.rollback()
                            error = str(exc) if isinstance(exc, RuntimeError) else f"MariaDB error {exc.args[0]}"
                    if error:
                        failures.append(f"{opening.notice_no}/{opening.notice_order}/{opening.lot_no}/{opening.rebid_no}: {error}")
                    if processed % 50 == 0:
                        print(f"{source} run={run_id}: {processed}/{len(openings)} openings, {written} bids, {linked} winners, {len(failures)} errors", flush=True)
        finally:
            status = "succeeded" if processed == len(openings) and not failures else "failed"
            cursor.execute("""
                UPDATE bid_ingest_run SET status=%s,rows_read=%s,rows_written=%s,error_summary=%s,finished_at=NOW(6)
                WHERE id=%s
            """, (status, read, written, "; ".join(failures)[:1000] or None, run_id))
            db.commit()
        print(f"{source} run={run_id} openings={processed} bids={written} winners={linked} states={dict(states)} errors={len(failures)}", flush=True)
        for message in failures[:12]:
            print(message, flush=True)
        return not failures


def relink_saved(source, args):
    """Reconcile saved detail with DB awards without making any API calls."""
    with connect() as db, db.cursor() as cursor:
        openings = targets(cursor, source, args)
        db.commit()
        updated, linked = 0, 0
        for opening in openings:
            cursor.execute("""
                SELECT id FROM bid_opening_round
                WHERE notice_id=%s AND lot_no=%s AND rebid_no=%s FOR UPDATE
            """, (opening.notice_id, opening.lot_no, opening.rebid_no))
            stored = cursor.fetchone()
            if not stored:
                db.commit()
                continue
            round_id = stored["id"]
            cursor.execute("""
                SELECT row_key, bidder_key, bid_amount, source_status
                FROM bid_submission WHERE opening_round_id=%s ORDER BY row_key
            """, (round_id,))
            submissions = cursor.fetchall()
            awards = selected_awards(cursor, opening)
            winners = link_winners(opening, submissions, awards)
            cursor.execute("UPDATE bid_submission SET winner_award_id=NULL WHERE opening_round_id=%s AND winner_award_id IS NOT NULL",
                           (round_id,))
            if winners:
                cursor.executemany("""
                    UPDATE bid_submission SET winner_award_id=%s WHERE opening_round_id=%s AND row_key=%s
                """, [(award_id, round_id, submissions[index]["row_key"]) for index, award_id in winners.items()])
            cursor.execute("UPDATE bid_opening_round SET award_link_status=%s WHERE id=%s",
                           (link_status(submissions, awards, winners), round_id))
            db.commit()
            updated += 1
            linked += len(winners)
        print(f"{source}: reconciled {updated} saved openings, {linked} winners", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("g2b", "eat"))
    parser.add_argument("--start", type=date.fromisoformat, help="Published date, inclusive")
    parser.add_argument("--end", type=date.fromisoformat, help="Published date, inclusive")
    parser.add_argument("--notice-id", type=int, action="append")
    parser.add_argument("--limit", type=int, help="Maximum opening rounds per source")
    parser.add_argument("--resume", action="store_true", help="Skip openings already linked to a final award")
    parser.add_argument("--relink", action="store_true", help="Reconcile saved details and awards without API calls")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--org", default="조달청")
    parser.add_argument("--org-code", default="1230000")
    args = parser.parse_args()
    if (args.start and args.end and args.start > args.end) or (args.limit is not None and args.limit < 1):
        parser.error("invalid date range or limit")
    if not 1 <= args.workers <= 12:
        parser.error("--workers must be between 1 and 12")
    sources = [args.source] if args.source else PATHS
    if args.relink:
        for source in sources:
            relink_saved(source, args)
        return
    key = api_key()
    results = [collect(source, args, key) for source in sources]
    if not all(results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
