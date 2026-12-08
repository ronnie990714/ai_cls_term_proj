"""Import one Korean calendar day of public bid notices into the local sqldb."""
import argparse
import hashlib
import json
import os
import re
import subprocess
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode, unquote
from urllib.request import urlopen
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://apis.data.go.kr"
ENDPOINTS = {
    "g2b": "/1230000/ad/BidPublicInfoService/getBidPblancListInfoThng",
    "eat": "/B552845/eaTPubServiceN4/eaTBidListN4",
}
PAGE_SIZE = 100


def api_key():
    if os.environ.get("DATA_API_KEY"):
        return unquote(os.environ["DATA_API_KEY"].strip())
    for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "DATA_API_KEY" and value.strip():
            return unquote(value.strip().strip("'\x22"))
    raise ValueError("DATA_API_KEY is missing")


def query_db(sql):
    if os.environ.get("BID_SQL_HOST"):
        return query_database(sql)
    command = [
        "docker", "exec", "-i", "sqldb", "sh", "-c",
        'MYSQL_PWD="${MARIADB_ROOT_PASSWORD:-$MYSQL_ROOT_PASSWORD}" '
        'mysql -uroot --default-character-set=utf8mb4 -N -B bid',
    ]
    result = subprocess.run(command, input=sql.encode(), capture_output=True)
    if result.returncode:
        match = re.search(rb"ERROR (\d+)", result.stderr)
        code = match[1].decode() if match else "unavailable"
        raise RuntimeError(f"MariaDB error {code}")
    return result.stdout.decode().strip()


def query_database(sql):
    import pymysql
    from pymysql.constants import CLIENT

    try:
        with pymysql.connect(host=os.environ["BID_SQL_HOST"], port=int(os.environ.get("BID_SQL_PORT","3306")),
                             user=os.environ["BID_SQL_USER"], password=os.environ["BID_SQL_PASSWORD"],
                             database="bid", charset="utf8mb4", autocommit=True,
                             client_flag=CLIENT.MULTI_STATEMENTS) as conn, conn.cursor() as cursor:
            cursor.execute(sql)
            output = []
            while True:
                if cursor.description:
                    output.extend("\t".join("NULL" if value is None else str(value) for value in row)
                                  for row in cursor.fetchall())
                if not cursor.nextset():
                    return "\n".join(output).strip()
    except pymysql.MySQLError as exc:
        code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else "unavailable"
        raise RuntimeError(f"MariaDB error {code}") from None


def literal(value):
    if value is None:
        return "NULL"
    return "CONVERT(UNHEX('" + str(value).encode().hex() + "') USING utf8mb4)"


def fetch_page(source, day, page, key, org):
    params = {"serviceKey": key, "pageNo": page, "numOfRows": PAGE_SIZE}
    if source == "g2b":
        params.update(inqryDiv=1, inqryBgnDt=day + "0000", inqryEndDt=day + "2359", type="json")
    else:
        params.update(ancmStsrDt=day, ancmEndDt=day, useOrganNm=org)

    with urlopen(BASE + ENDPOINTS[source] + "?" + urlencode(params), timeout=30) as response:
        content = response.read()

    if source == "g2b":
        result = json.loads(content).get("response")
        if not result or str(result["header"]["resultCode"]) != "00":
            raise ValueError("G2B did not return a successful result")
        body = result["body"]
        items = body["items"] or []
        if isinstance(items, dict):
            items = [items]
        return int(body["totalCount"]), [
            (item, json.dumps(item, ensure_ascii=False, sort_keys=True)) for item in items
        ]

    root = ET.fromstring(content)
    code = root.findtext("./header/resultCode")
    if code != "00":
        raise ValueError(f"eaT response code {code}" if (code or "").isdigit() else "eaT response error")
    return int(root.findtext("./body/totalCount")), [
        ({field.tag: field.text for field in item}, ET.tostring(item, encoding="unicode").strip())
        for item in root.findall("./body/items/item")
    ]


def timestamp(value, clock=None):
    if not value:
        return None
    whole_seconds = str(value).split(".", 1)[0]
    digits = re.sub(r"\D", "", whole_seconds)
    if clock and len(digits) in (8, 12, 14):
        time_digits = re.sub(r"\D", "", str(clock))
        if len(time_digits) in (4, 6):
            digits = digits[:8] + time_digits
    patterns = {8: "%Y%m%d", 12: "%Y%m%d%H%M", 14: "%Y%m%d%H%M%S"}
    if len(digits) not in patterns:
        raise ValueError("unsupported API date format")
    return datetime.strptime(digits, patterns[len(digits)])


def amount(value):
    if value is None or not str(value).strip():
        return None
    return Decimal(str(value).replace(",", ""))


def normalize(source, item):
    value = item.get
    if source == "g2b":
        return {
            "source_notice_no": item["bidNtceNo"],
            "source_notice_order": item["bidNtceOrd"],
            "title": item["bidNtceNm"],
            "announcing_org_code": value("ntceInsttCd"),
            "announcing_org_name": value("ntceInsttNm"),
            "demand_org_name": value("dminsttNm"),
            "source_status": value("ntceKindNm"),
            "published_at": timestamp(value("bidNtceDt")),
            "bid_starts_at": timestamp(value("bidBeginDt")),
            "bid_closes_at": timestamp(value("bidClseDt")),
            "opens_at": timestamp(value("opengDt")),
            "budget_amount": amount(value("asignBdgtAmt")),
            "estimated_price": amount(value("presmptPrce")),
            "notice_url": value("bidNtceDtlUrl"),
        }
    return {
        "source_notice_no": item["etnBidNo"],
        "source_notice_order": "",
        "title": item["bidNm"],
        "announcing_org_name": value("purrNm"),
        "demand_org_name": value("dmdOrganNm"),
        "source_status": value("etnBidSttNm"),
        "published_at": timestamp(value("ancmDt"), value("ancmHh")),
        "bid_starts_at": timestamp(value("bidBgngDt")),
        "bid_closes_at": timestamp(value("bidEndDt")),
        "opens_at": timestamp(value("bidOpenDt"), value("bidOpenHh")),
        "base_price": amount(value("bgngPrc")),
    }


def write_page(source, run_id, page, items):
    statements = ["START TRANSACTION;"]
    for item, payload in items:
        values = {"source": source, **normalize(source, item)}
        update_columns = list(values)[3:]
        columns = ", ".join(values)
        data = ", ".join(map(literal, values.values()))
        updates = ", ".join(f"{col}=VALUES({col})" for col in update_columns)
        digest = hashlib.sha256(payload.encode()).hexdigest()
        payload_format = "json" if source == "g2b" else "xml"
        statements.extend([
            f"INSERT INTO bid_notice ({columns}) VALUES ({data}) ON DUPLICATE KEY UPDATE "
            f"id=LAST_INSERT_ID(id), last_seen_at=CURRENT_TIMESTAMP(6), {updates};",
            "INSERT INTO bid_notice_raw (notice_id, ingest_run_id, payload_format, payload_sha256, payload) "
            f"VALUES (LAST_INSERT_ID(), {run_id}, '{payload_format}', UNHEX('{digest}'), {literal(payload)}) "
            "ON DUPLICATE KEY UPDATE id=id;",
        ])
    statements.append(
        f"UPDATE bid_ingest_run SET last_committed_page={page}, rows_read=rows_read+{len(items)}, "
        f"rows_written=rows_written+{len(items)} WHERE id={run_id};"
    )
    statements.append("COMMIT;")
    query_db("\n".join(statements))


def import_day(source, day, org):
    key = api_key()
    run_id = int(query_db(
        "INSERT INTO bid_ingest_run (source, operation, window_start, window_end) "
        f"VALUES ({literal(source)}, {literal(ENDPOINTS[source])}, '{day} 00:00:00', '{day} 23:59:59'); "
        "SELECT LAST_INSERT_ID();"
    ))
    count = 0
    seen = set()
    page = 1
    try:
        while True:
            total, items = fetch_page(source, day.strftime("%Y%m%d"), page, key, org)
            if page == 1:
                expected = total
            if total != expected or (not items and count < expected) or count + len(items) > expected:
                raise ValueError("API pagination count changed")
            write_page(source, run_id, page, items)
            for item, _ in items:
                identity = (item["bidNtceNo"], item["bidNtceOrd"]) if source == "g2b" else (item["etnBidNo"], "")
                seen.add(identity)
            count += len(items)
            if count == expected:
                break
            page += 1
    except Exception as exc:
        safe_error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        query_db(
            f"UPDATE bid_ingest_run SET status='failed', error_summary={literal(safe_error)}, "
            f"finished_at=CURRENT_TIMESTAMP(6) WHERE id={run_id};"
        )
        raise SystemExit(f"{source} run {run_id} failed on page {page}: {safe_error}") from None

    query_db(f"UPDATE bid_ingest_run SET status='succeeded', finished_at=CURRENT_TIMESTAMP(6) WHERE id={run_id};")
    print(f"{source} {day}: run={run_id} API rows={count} unique notices={len(seen)} pages={page}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=ENDPOINTS)
    parser.add_argument("day", type=date.fromisoformat)
    parser.add_argument("--eat-org", default="\uc870\ub2ec\uccad")
    args = parser.parse_args()
    import_day(args.source, args.day, args.eat_org)
