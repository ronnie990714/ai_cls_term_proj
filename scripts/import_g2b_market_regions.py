"""Collect official G2B eligible-region records by notice number and revision."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json

from scripts.import_bid_day import api_key, timestamp
from scripts.import_bid_range import request
from scripts.import_bid_submissions import connect

PATH = "/1230000/ad/BidPublicInfoService/getBidPblancListInfoPrtcptPsblRgn"
PAGE_SIZE = 100


def fetch(notice, key):
    page,items = 1,[]
    while True:
        response = json.loads(request(PATH,dict(serviceKey=key,type="json",inqryDiv=2,
                                                 bidNtceNo=notice["source_notice_no"],bidNtceOrd=notice["source_notice_order"],
                                                 pageNo=page,numOfRows=PAGE_SIZE))).get("response") or {}
        code = str((response.get("header") or {}).get("resultCode"))
        if code not in ("00","03"):
            raise RuntimeError("region API response error")
        body = response.get("body") or {}
        new = body.get("items") or []
        if isinstance(new,dict):
            new = [new]
        total = int(body.get("totalCount") or 0)
        if page==1:
            expected = total
        if total!=expected or len(items)+len(new)>expected or (not new and len(items)<expected):
            raise RuntimeError("region API pagination mismatch")
        for item in new:
            if (item.get("bidNtceNo"),item.get("bidNtceOrd")) != (notice["source_notice_no"],notice["source_notice_order"]):
                raise RuntimeError("region API notice scope mismatch")
        items.extend(new)
        if len(items)==expected:
            break
        page += 1
    names = sorted({row["prtcptPsblRgnNm"].strip() for row in items if row.get("prtcptPsblRgnNm")})
    days = [timestamp(row.get("rgstDt")) for row in items]
    if items and (not all(days) or not all(row.get("prtcptPsblRgnNm","").strip() for row in items)):
        raise RuntimeError("region API record has incomplete metadata")
    return names,max(days) if days else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit",type=int)
    parser.add_argument("--workers",type=int,default=6)
    args = parser.parse_args()
    if not 1 <= args.workers <= 10 or (args.limit is not None and args.limit < 1):
        parser.error("invalid worker count or limit")
    key = api_key()
    with connect() as db,db.cursor() as cursor:
        cursor.execute("""
            SELECT n.id,n.source_notice_no,n.source_notice_order
            FROM bid_notice n JOIN bid_food_notice f ON f.notice_id=n.id
            LEFT JOIN bid_notice_market_region m ON m.notice_id=n.id
            WHERE n.source='g2b' AND m.notice_id IS NULL
              AND (n.bid_closes_at>=NOW() OR EXISTS(SELECT 1 FROM bid_opening_round o WHERE o.notice_id=n.id))
            ORDER BY n.bid_closes_at DESC,n.id
        """)
        notices = cursor.fetchall()[:args.limit]
        failures,matched,done = [],0,0
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            pending = {pool.submit(fetch,notice,key):notice for notice in notices}
            for future in as_completed(pending):
                notice = pending[future]
                try:
                    names,registered = future.result()
                except (RuntimeError,ValueError,TypeError) as error:
                    failures.append((notice["source_notice_no"],str(error) if isinstance(error,RuntimeError) else type(error).__name__))
                else:
                    cursor.execute("""
                        INSERT IGNORE INTO bid_notice_market_region (notice_id,areas_json,registered_at)
                        VALUES (%s,%s,%s)
                    """, (notice["id"],json.dumps(names,ensure_ascii=False),registered))
                    db.commit()
                    matched += bool(names)
                done += 1
                if done % 100 == 0:
                    print(f"processed={done}/{len(notices)} with regions={matched} errors={len(failures)}",flush=True)
        print(f"processed={done} with regions={matched} errors={len(failures)}",flush=True)
        for item in failures[:10]:
            print(*item,flush=True)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
