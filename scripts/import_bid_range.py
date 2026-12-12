"""Collect food notices and their award outcomes for aligned source windows."""
import argparse
import hashlib
import json
import re
import time
from datetime import date, timedelta
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen
from xml.etree import ElementTree as ET

if __package__:
    from .import_bid_day import BASE, ENDPOINTS, amount, api_key, literal, normalize, query_db, timestamp
else:
    from import_bid_day import BASE, ENDPOINTS, amount, api_key, literal, normalize, query_db, timestamp

AWARDS = {
    "g2b": "/1230000/as/ScsbidInfoService/getScsbidListSttusThng",
    "eat": "/B552845/eaTPubServiceN4/eaTSucbdListN4",
}
PAGE_SIZE = 200
FOOD_NAME = re.compile(r"식자재|식재료|급식품|농산물|수산물|축산물|가공식품|간편식|부식|육류|곡류|김치|우유|생수|도시락|쌀[ (]|쌀$|식료품|간식")
NON_FOOD = re.compile(r"보관함|냉장고|냉동고|세척기|정수기|급식기구|조리기구|자판기|디스펜서|운송용역|포장용기|검사시약|식자재관리\s*시스템|지게차|이앙기|착즙기|검사장비|건조기|수출용\s*박스|부식\s*시험|실험실\s*소모품|저온저장고")
CODE_50 = re.compile(r"(?<!\d)50\d{6}(?:\d{2})?(?!\d)")


def food_reason(source, item):
    if source == "eat":
        return "eat"
    codes = CODE_50.findall(" ".join(str(item.get(name) or "") for name in
                                   ("dtilPrdctClsfcNo", "purchsObjPrdctList")))
    if any(not code.startswith("502115") for code in codes):
        return "food_code"
    title = item.get("bidNtceNm") or ""
    if FOOD_NAME.search(title) and not NON_FOOD.search(title):
        return "food_title"
    return None


def windows(start, end, days):
    while start <= end:
        stop = min(end, start + timedelta(days=days-1))
        yield start, stop
        start = stop + timedelta(days=1)


def request(path, params):
    url = BASE + path + "?" + urlencode(params)
    for attempt in range(3):
        try:
            with urlopen(url, timeout=30) as response:
                return response.read()
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise RuntimeError(f"API HTTP {exc.code}") from None
        except (OSError, HTTPException):
            if attempt == 2:
                raise RuntimeError("API connection timed out or failed") from None
        time.sleep(2 ** attempt)


def page_data(source, kind, start, end, page, key, org):
    path = (ENDPOINTS if kind == "notice" else AWARDS)[source]
    first, last = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")
    params = dict(serviceKey=key, pageNo=page, numOfRows=PAGE_SIZE)
    if source == "g2b":
        params.update(inqryDiv=1, inqryBgnDt=first+"0000", inqryEndDt=last+"2359", type="json")
        parsed = json.loads(request(path, params)).get("response")
        if not parsed or str(parsed["header"]["resultCode"]) not in ("00", "03"):
            raise RuntimeError("G2B API returned an error")
        body = parsed.get("body") or {}
        items = body.get("items") or []
        if isinstance(items, dict):
            items = [items]
        return int(body.get("totalCount") or 0), [
            (item, json.dumps(item, ensure_ascii=False, sort_keys=True)) for item in items]
    params["useOrganNm"] = org
    if kind == "notice":
        params.update(ancmStsrDt=first, ancmEndDt=last)
    else:
        params.update(bidOpentStsrDt=first, bidOpentEndDt=last)
    root = ET.fromstring(request(path, params))
    code = root.findtext("./header/resultCode")
    if code == "5" and root.findtext("./header/resultMsg") == "NO_DATA_ERROR":
        return 0, []
    if code not in ("00", "03"):
        raise RuntimeError(f"eaT API code {code if (code or '').isdigit() else 'unknown'}")
    return int(root.findtext("./body/totalCount") or 0), [
        ({child.tag: child.text for child in item}, ET.tostring(item, encoding="unicode").strip())
        for item in root.findall("./body/items/item")]


def insert_values(table, values, updates):
    columns = ", ".join(values)
    data = ", ".join(literal(value) for value in values.values())
    return f"INSERT INTO {table} ({columns}) VALUES ({data}) ON DUPLICATE KEY UPDATE {updates};"


def notice_statements(source, item, payload, run_id, classification):
    values = {"source": source, **normalize(source, item)}
    updates = ", ".join(f"{name}=VALUES({name})" for name in list(values)[3:])
    digest = hashlib.sha256(payload.encode()).hexdigest()
    format_name = "json" if source == "g2b" else "xml"
    return [
        insert_values("bid_notice", values, f"id=LAST_INSERT_ID(id), last_seen_at=NOW(6), {updates}"),
        f"INSERT INTO bid_food_notice VALUES (LAST_INSERT_ID(), '{classification}') "
        "ON DUPLICATE KEY UPDATE classification=VALUES(classification);",
        "INSERT INTO bid_notice_raw (notice_id, ingest_run_id, payload_format, payload_sha256, payload) "
        f"VALUES (LAST_INSERT_ID(), {run_id}, '{format_name}', UNHEX('{digest}'), {literal(payload)}) "
        "ON DUPLICATE KEY UPDATE id=id;",
    ]


def award_statement(source, item, payload, notice_id, run_id):
    field = item.get
    if source == "g2b":
        identity = [field("bidClsfcNo"), field("rbidNo"), field("bidwinnrBizno") or field("bidwinnrNm")]
        values = dict(lot_no=field("bidClsfcNo"), rebid_no=field("rbidNo"),
                      opened_at=timestamp(field("rlOpengDt")), award_amount=amount(field("sucsfbidAmt")),
                      award_rate_pct=amount(field("sucsfbidRate")), participant_count=amount(field("prtcptCnum")),
                      awarded_on=timestamp(field("fnlSucsfDate")))
    else:
        opened = timestamp(field("bidOpenDt"), field("bidOpenHh"))
        identity = [str(opened)]
        values = dict(opened_at=opened, estimated_opening_price=amount(field("etnBidPlnprc")),
                      result_status=field("bidRstSortNm"), awarded_on=timestamp(field("sucbdDt")))
    if values["awarded_on"]:
        values["awarded_on"] = values["awarded_on"].date()
    digest = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
    columns = ", ".join(values)
    data = ", ".join(literal(value) for value in values.values())
    updates = ", ".join(f"{name}=VALUES({name})" for name in values)
    return (
        f"INSERT INTO bid_award (notice_id, ingest_run_id, result_key, payload, {columns}) "
        f"VALUES ({notice_id}, {run_id}, UNHEX('{digest}'), {literal(payload)}, {data}) "
        f"ON DUPLICATE KEY UPDATE payload=VALUES(payload), {updates};"
    )


def cohort(source, start, end):
    rows = query_db(
        "SELECT n.source_notice_no, n.source_notice_order, n.id FROM bid_food_notice f "
        "JOIN bid_notice n ON n.id=f.notice_id "
        f"WHERE n.source='{source}' AND n.published_at >= '{start}' "
        f"AND n.published_at < '{end + timedelta(days=1)}';"
    )
    return {(no, order): int(row_id) for no, order, row_id in (line.split("\t") for line in rows.splitlines())}


def collect(source, kind, start, end, key, org, notice_ids=None):
    path = (ENDPOINTS if kind == "notice" else AWARDS)[source]
    run_id = int(query_db(
        "INSERT INTO bid_ingest_run (source, operation, window_start, window_end) "
        f"VALUES ({literal(source)}, {literal(path.rsplit('/', 1)[1])}, "
        f"'{start} 00:00:00', '{end} 23:59:59'); SELECT LAST_INSERT_ID();"))
    page, read, written = 1, 0, 0
    try:
        while True:
            total, items = page_data(source, kind, start, end, page, key, org)
            if page == 1:
                expected = total
            if expected != total or read+len(items) > total or (not items and read < total):
                raise RuntimeError("API pagination count mismatch")
            statements = ["START TRANSACTION;"]
            selected = 0
            for item, payload in items:
                if kind == "notice":
                    classification = food_reason(source, item)
                    if not classification:
                        continue
                    statements.extend(notice_statements(source, item, payload, run_id, classification))
                else:
                    identity = ((str(item["bidNtceNo"]), str(item["bidNtceOrd"])) if source == "g2b"
                                else (item["etnBidNo"], ""))
                    notice_id = notice_ids.get(identity)
                    if not notice_id:
                        continue
                    statements.append(award_statement(source, item, payload, notice_id, run_id))
                selected += 1
            read += len(items)
            written += selected
            statements.extend([
                f"UPDATE bid_ingest_run SET last_committed_page={page}, rows_read={read}, "
                f"rows_written={written} WHERE id={run_id};", "COMMIT;"])
            query_db("\n".join(statements))
            if read == expected:
                break
            page += 1
    except Exception as exc:
        summary = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        query_db(f"UPDATE bid_ingest_run SET status='failed', error_summary={literal(summary)}, "
                 f"finished_at=NOW(6) WHERE id={run_id};")
        raise RuntimeError(f"{source} {kind} {start}..{end} page {page}: {summary}") from None
    query_db(f"UPDATE bid_ingest_run SET status='succeeded', finished_at=NOW(6) WHERE id={run_id};")
    print(f"{source} {kind} {start}..{end}: run={run_id} read={read} selected={written}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    parser.add_argument("--award-end", type=date.fromisoformat)
    parser.add_argument("--source", choices=("g2b", "eat"))
    parser.add_argument("--kind", choices=("notice", "award"))
    parser.add_argument("--eat-org", default="\uc870\ub2ec\uccad")
    args = parser.parse_args()
    if args.start > args.end or (args.award_end and args.award_end < args.end):
        parser.error("invalid date range")
    key = api_key()
    failures = []
    for source in ([args.source] if args.source else ENDPOINTS):
        for kind in ([args.kind] if args.kind else ("notice", "award")):
            stop = (args.award_end or args.end) if kind == "award" else args.end
            ids = cohort(source, args.start, args.end) if kind == "award" else None
            for first, last in windows(args.start, stop, 7):
                try:
                    collect(source, kind, first, last, key, args.eat_org, ids)
                except RuntimeError as exc:
                    failures.append(str(exc))
    if failures:
        raise SystemExit("\n".join(failures))


if __name__ == "__main__":
    main()
