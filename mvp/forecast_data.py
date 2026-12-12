"""Public notice inputs and historical opening labels for both forecast paths."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time, timedelta
import json
import re
from xml.etree import ElementTree as ET

from mvp.price_basis import g2b_reference, positive


LEGACY_HISTORY = """
    SELECT n.id,n.source,n.title,n.bid_closes_at,n.base_price,n.estimated_price,a.award_amount,a.participant_count,
           (SELECT r.payload FROM bid_notice_raw r WHERE r.notice_id=n.id ORDER BY r.fetched_at DESC,r.id DESC LIMIT 1) AS notice_payload,
           a.opened_at,a.payload,s.first_rank_amount,s.first_rank_status,s.submission_count
    FROM bid_award a JOIN bid_notice n ON n.id=a.notice_id
    LEFT JOIN bid_eat_submission_summary s ON s.notice_id=n.id
    WHERE (SELECT COUNT(*) FROM bid_award other WHERE other.notice_id=n.id)=1
"""


def raw_fields(source, payload):
    if not payload:
        return {}
    if source == "g2b":
        return json.loads(payload)
    return {child.tag: child.text for child in ET.fromstring(payload)}



def published_result(source, row):
    raw = raw_fields(source, row["payload"])
    # eaT's dmRegDt was the export date in the imported dataset.
    value = raw.get("rgstDt" if source == "g2b" else "sucbdDt")
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    # Treat date-only or midnight stamps conservatively as available the next day.
    if source == "eat":
        stamp = datetime.combine(stamp.date() + timedelta(days=1), time.min)
    elif stamp.time() == time.min:
        stamp += timedelta(days=1)
    return max(stamp, row["opened_at"]) if row["opened_at"] else stamp



FOOD_GROUPS = (
    ("육류", r"축산|육류|한우|돼지|닭|돈육|가금|정육"),
    ("수산", r"수산|생선|해산|어류|멸치"),
    ("채소·과일", r"농산|채소|과일|청과|야채"),
    ("유제품", r"우유|유제품|요거트"),
    ("곡류", r"곡류|잡곡|쌀|양곡|찹쌀"),
    ("김치", r"김치"),
    ("공산품", r"공산품|가공|냉동식품"),
)


@dataclass(frozen=True)
class Subject:
    notice_id: int
    source: str
    cutoff: datetime
    published_at: datetime | None
    institution: str
    category: str
    mechanism: str
    notice_basis: float
    price_basis: float
    price_group: tuple | None
    lower_rate: float


@dataclass(frozen=True)
class Opening:
    subject: Subject
    available: datetime
    participants: int | None
    award_amount: float | None
    market_ratio: float | None
    market_spread: float | None
    notice: dict
    raw: dict


def subject_for(notice, raw, cutoff):
    source = notice["source"]
    if source == "g2b":
        raw_basis = positive(raw.get("presmptPrce"))
        safe_notice = {**notice, "title":raw.get("bidNtceNm") or notice["title"], "estimated_price":raw_basis}
        ref = g2b_reference(safe_notice, raw)
        institution = raw.get("dminsttCd") or raw.get("ntceInsttCd") or raw.get("dminsttNm")
        name = " ".join(str(raw.get(k) or "") for k in ("dtilPrdctClsfcNoNm","purchsObjPrdctList","bidNtceNm"))
        mechanism = " ".join(str(raw.get(k) or "") for k in ("cntrctCnclsMthdNm","sucsfbidMthdNm"))
        lower_rate = positive(raw.get("sucsfbidLwltRate"))
    else:
        raw_basis = positive(raw.get("bgngPrc"))
        ref = ("total", None, raw_basis) if raw_basis else None
        institution = raw.get("dmdOrganNm") or raw.get("purrNm")
        name = " ".join(str(raw.get(k) or "") for k in ("itemNm","bizSortNm","bidNm"))
        mechanism = raw.get("limitConditionNm") or raw.get("cntrctFormNm") or ""
        lower_rate = None
    category = next((label for label, pattern in FOOD_GROUPS if re.search(pattern,name)), "종합·기타")
    mechanism = next((word for word in ("수의","지명","제한","일반","지역") if word in mechanism), "")
    return Subject(notice["id"], source, cutoff, notice["published_at"], re.sub(r"\s+", "", institution or ""),
                   category, mechanism, float(raw_basis or 0), float(ref[2]) if ref else 0,
                   ref[:2] if ref else None, float(lower_rate) if lower_rate and lower_rate <= 100 else 0)


def metadata_at(query, notice, cutoff):
    """Choose a recorded pre-cutoff revision, or an unambiguous public archive version."""
    versions = query("""
        SELECT payload,fetched_at FROM bid_notice_raw WHERE notice_id=%s ORDER BY fetched_at,id
    """, (notice["id"],))
    return choose_metadata(notice, versions, cutoff)


def choose_metadata(notice, versions, cutoff):
    if not notice["published_at"] or notice["published_at"] >= cutoff:
        return None
    before = [v for v in versions if v["fetched_at"] < cutoff]
    if before:
        selected = before[-1]
    elif len(versions) == 1:
        # The sources provide public bid fields even in a later archive export.
        selected = versions[0]
    else:
        return None
    raw = raw_fields(notice["source"], selected["payload"])
    changed = raw.get("chgDt")
    if changed:
        try:
            if datetime.fromisoformat(changed) >= cutoff:
                return None
        except (TypeError, ValueError):
            return None
    return raw


def openings(query, source):
    rounds = query("""
        SELECT n.id,n.source,n.source_notice_no,n.title,n.published_at,n.bid_closes_at,
               n.estimated_price,n.base_price,r.id AS round_id,r.reported_count,
               b.rows_total,b.id_count,b.firms,b.winner_count,b.winner_bid,b.winner_id,
               b.avg_price,b.price_deviation
        FROM bid_opening_round r JOIN bid_notice n ON n.id=r.notice_id
        JOIN (SELECT notice_id FROM bid_opening_round GROUP BY notice_id HAVING COUNT(*)=1) single
          ON single.notice_id=n.id
        JOIN (
          SELECT opening_round_id,COUNT(*) rows_total,COUNT(bidder_key) id_count,
                 COUNT(DISTINCT bidder_key) firms,COUNT(winner_award_id) winner_count,
                 MAX(winner_award_id) winner_id,
                 MAX(CASE WHEN winner_award_id IS NOT NULL THEN bid_amount END) winner_bid,
                 AVG(CASE WHEN bid_amount>0 THEN bid_amount END) avg_price,
                 STDDEV_POP(CASE WHEN bid_amount>0 THEN bid_amount END) price_deviation
          FROM bid_submission GROUP BY opening_round_id
        ) b ON b.opening_round_id=r.id
        WHERE n.source=%s AND n.bid_closes_at IS NOT NULL AND r.reported_count=b.rows_total
    """, (source,))
    versions = defaultdict(list)
    for value in query("""
        SELECT v.notice_id,v.payload,v.fetched_at
        FROM bid_notice_raw v JOIN bid_notice n ON n.id=v.notice_id
        WHERE n.source=%s AND EXISTS (SELECT 1 FROM bid_opening_round r WHERE r.notice_id=n.id)
        ORDER BY v.notice_id,v.fetched_at,v.id
    """, (source,)):
        versions[value["notice_id"]].append(value)
    awards = defaultdict(list)
    for award in query("""
        SELECT a.id,a.notice_id,a.award_amount,a.opened_at,a.payload
        FROM bid_award a JOIN bid_notice n ON n.id=a.notice_id
        JOIN bid_opening_round r ON r.notice_id=n.id
            AND r.lot_no=COALESCE(a.lot_no,'') AND r.rebid_no=COALESCE(a.rebid_no,'')
        WHERE n.source=%s
    """, (source,)):
        awards[award["notice_id"]].append(award)

    for notice in rounds:
        cutoff = notice["bid_closes_at"]
        raw = choose_metadata(notice, versions[notice["id"]], cutoff)
        results = awards[notice["id"]]
        dates = [published_result(source, row) for row in results]
        if raw is None or not dates or not all(dates) or max(dates) <= cutoff:
            continue
        subject = subject_for(notice, raw, cutoff)
        amount = None
        if notice["winner_count"] == 1 and len(results) == 1 and results[0]["id"] == notice["winner_id"]:
            amount = positive(results[0]["award_amount"] if source == "g2b" else notice["winner_bid"])
        if amount and subject.price_basis:
            ratio = float(amount)/subject.price_basis
            if source == "g2b" and not 0.50 <= ratio <= 1.35:
                amount = None
        else:
            amount = None
        average = positive(notice["avg_price"])
        market_ratio = float(average)/subject.price_basis if average and subject.price_basis else None
        plausible = market_ratio is not None and 0.25 <= market_ratio <= 2
        spread = min(2.0, float(notice["price_deviation"] or 0)/float(average)) if plausible else None
        firms = notice["firms"] if notice["id_count"] == notice["rows_total"] and notice["firms"] else None
        yield Opening(subject, max(dates), firms, float(amount) if amount else None,
                      market_ratio if plausible else None, spread, notice, raw)
