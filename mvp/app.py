"""Local public procurement review MVP."""
import json
import os
import re
from datetime import datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from statistics import median, quantiles
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

import pymysql
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from mvp.price_basis import g2b_reference
from mvp import notice_document, stored_evidence
from starlette.concurrency import run_in_threadpool

ROOT = Path(__file__).resolve().parent.parent
SEOUL = ZoneInfo("Asia/Seoul")
app = FastAPI(title="공공입찰 검토")
app.mount("/static", StaticFiles(directory=ROOT / "mvp/static"), name="static")

SOURCE = {"g2b": "나라장터", "eat": "학교급식"}
PRICE = {"g2b": ("estimated_price", "추정가격"), "eat": ("base_price", "기초가격")}
REGIONS = ("서울특별시", "부산광역시", "대구광역시", "인천광역시", "광주광역시", "대전광역시",
           "울산광역시", "세종특별자치시", "경기도", "강원특별자치도", "충청북도", "충청남도",
           "전북특별자치도", "전라남도", "경상북도", "경상남도", "제주특별자치도")
REGION = "|".join(REGIONS)
REGION_RULE = re.compile(rf"^(?:본점|사업장)(?:의)?\s*소재지\s*[:：]?\s*({REGION})\s*(?:한정|소재|이어야\s*함)?[.]?$")
CERTIFICATES = ("HACCP", "집단급식소 식품판매업", "축산물판매업", "식육포장처리업", "중소기업 확인서")
CERT_RULE = re.compile(
    r"^(?:필수\s*)?(HACCP|집단급식소 식품판매업|축산물판매업|식육포장처리업|중소기업 확인서)"
    r"\s*(?:인증|신고|증명서|등록|허가)?\s*(?:보유|소지|필수|제출)(?:\s*(?:필수|대상|업체))?[.]?$",
    re.IGNORECASE,
)


REGION_ALIASES = dict(zip(
    ("서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "경기",
     "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주"), REGIONS, strict=True))
REGION_ALIASES.update({region: region for region in REGIONS})
EAT_REGION = re.compile(r"^([가-힣]+)/([가-힣]+)$")
CERTIFICATES += ("축산물HACCP", "수산물HACCP", "가금류HACCP", "김치HACCP", "농산물HACCP")


def eat_region_check(evidence, company):
    entries = []
    for part in evidence.split(","):
        entry = EAT_REGION.fullmatch(re.sub(r"\s+", "", part))
        if not entry or entry[1] not in REGION_ALIASES:
            return "확인 필요", "시·도와 시·군·구 제한을 공고 원문에서 확인하세요."
        entries.append((REGION_ALIASES[entry[1]], entry[2]))
    if company.region not in REGIONS:
        return "확인 필요", "업체 소재지를 입력하면 허용 지역과 대조합니다."
    allowed = {locality for region, locality in entries if region == company.region}
    locality = re.sub(r"\s+", "", company.locality)
    if not allowed:
        return "미충족", f"입력한 소재지 {company.region}가 허용 목록에 없습니다."
    if "전체" in allowed or locality in allowed:
        return "충족", "입력한 업체 소재지가 원천 API의 허용 목록에 있습니다."
    return "확인 필요", "공고에 표시된 시·군·구 단위와 입력 주소를 대조하세요."


class Company(BaseModel):
    name: str = Field(default="", max_length=100)
    region: str = Field(default="", max_length=30)
    locality: str = Field(default="", max_length=40)
    certificates: list[str] = Field(default_factory=list, max_length=10)
    credentials_confirmed: bool = False


def settings():
    path = ROOT / ".env.mvp"
    values = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.startswith("BID_DB_"):
                values[key] = value.strip()
    return {key: os.environ.get(key, values.get(key, default)) for key, default in {
        "BID_DB_HOST": "127.0.0.1", "BID_DB_PORT": "3379", "BID_DB_USER": "bid_mvp",
        "BID_DB_PASSWORD": "", "BID_DB_NAME": "bid",
    }.items()}


def connect_db():
    cfg = settings()
    return pymysql.connect(host=cfg["BID_DB_HOST"], port=int(cfg["BID_DB_PORT"]),
                           user=cfg["BID_DB_USER"], password=cfg["BID_DB_PASSWORD"],
                           database=cfg["BID_DB_NAME"], cursorclass=pymysql.cursors.DictCursor,
                           charset="utf8mb4", connect_timeout=4, read_timeout=15)


def rows(sql, params=()):
    try:
        with connect_db() as conn, conn.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchall()
    except pymysql.MySQLError:
        raise HTTPException(503, "MariaDB 연결을 확인해 주세요.") from None


def raw_fields(source, payload):
    if not payload:
        return {}
    if source == "g2b":
        return json.loads(payload)
    return {child.tag: child.text for child in ET.fromstring(payload)}


def evaluation(notice, raw, company):
    checks = []
    if notice["source"] == "g2b":
        fields = [
            ("업종 제한 표시", "indstrytyLmtYn"),
            ("지역제한 판단 기준", "rgnLmtBidLocplcJdgmBssNm"),
            ("세부품명 제한 표시", "prdctClsfcLmtYn"),
        ]
    else:
        fields = [
            ("경쟁 방식", "limitConditionNm"),
            ("지역 제한", "lmtCndtnCdDtl"),
            ("자격 제한 항목", "qlfcLmtItmCd"),
            ("인증 종류", "certKndCd"),
            ("기타 자격 조건", "etcQlfcLmtCn"),
        ]
    for label, key in fields:
        evidence = str(raw.get(key) or "").strip()
        if not evidence:
            continue
        state, note = "확인 필요", "공고 원문과 업체 증빙을 대조하세요."
        region = REGION_RULE.fullmatch(evidence)
        cert = CERT_RULE.fullmatch(evidence)
        if notice["source"] == "eat" and key == "lmtCndtnCdDtl":
            state, note = eat_region_check(evidence, company)
        elif notice["source"] == "eat" and key == "limitConditionNm":
            state, note = "공고 정보", "원천 API에 표시된 경쟁 방식입니다."
        elif notice["source"] == "eat" and key == "qlfcLmtItmCd" and evidence == "HACCP인증업체로 참가자격 제한":
            specific = raw.get("certKndCd")
            required = specific if specific and specific != "선택안함" else "HACCP"
            if company.credentials_confirmed and required in CERTIFICATES:
                held = required in company.certificates
                if required == "HACCP":
                    held = any("HACCP" in proof for proof in company.certificates)
                state = "충족" if held else "미충족"
                note = f"입력한 보유 목록에서 {required} 증빙 대조"
            else:
                note = f"보유 증빙에 {required} 인증을 입력하고 증빙 목록을 확인하세요."
        elif region and company.region in REGIONS:
            state = "충족" if company.region == region[1] else "미충족"
            note = f"입력한 사업장 소재지 {company.region} 기준"
        elif cert and company.credentials_confirmed:
            state = "충족" if cert[1].casefold() in {x.casefold() for x in company.certificates} else "미충족"
            note = f"입력한 보유 증빙 목록에서 {cert[1]} 대조"
        elif key in ("indstrytyLmtYn", "prdctClsfcLmtYn") and evidence == "N":
            state, note = "해당 제한 표시 없음", "API의 이 제한 항목이 N으로 표시됐습니다."
        checks.append(dict(label=label, field=key, evidence=evidence[:2000], state=state, note=note))
    checks.append(dict(label="공고 원문 및 제출 서류", field=None, evidence=None,
                       state="확인 필요", note="원문에서 업종 등록, 인허가, 지역 범위, 필수 제출 서류와 마감일을 확인하세요."))
    overall = "미충족 항목 있음" if any(item["state"] == "미충족" for item in checks) else "추가 확인 필요"
    return overall, checks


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


def estimate(notice, notice_raw=None):
    source = notice["source"]
    price_field, label = PRICE[source]
    cutoff = notice["bid_closes_at"]
    cutoff_basis = "입찰 마감"
    now = datetime.now(SEOUL).replace(tzinfo=None)
    if cutoff and cutoff > now:
        cutoff, cutoff_basis = now, "조회 시각"
    basis = notice[price_field]
    price_type, price_unit, type_evidence = "total", None, "공공급식 기초가격"
    if source == "g2b":
        if notice_raw is None:
            current_raw = rows("SELECT payload FROM bid_notice_raw WHERE notice_id=%s ORDER BY fetched_at DESC,id DESC LIMIT 1", (notice["id"],))
            notice_raw = raw_fields(source, current_raw[0]["payload"]) if current_raw else {}
        reference = g2b_reference(notice, notice_raw)
        if reference:
            price_type, price_unit, basis, label, type_evidence = reference
        else:
            price_type, basis, label, type_evidence = None, None, "가격 기준", "단가·총액의 근거 부족"
    output = dict(cutoff=cutoff, cutoff_basis=cutoff_basis, reference_label=label, reference_amount=basis,
                  price_type=price_type, price_unit=price_unit, price_basis_evidence=type_evidence,
                  availability_basis="결과 등록 시각" if source == "g2b" else "최종 낙찰일 다음날",
                  price_samples=0, competition_samples=0, lower=None, center=None, upper=None,
                  competitors=None, competition=None, message="과거 비교 표본이 3건 이상이면 범위를 표시합니다.")
    if not cutoff:
        output["message"] = "입찰 마감 시각이 없어 당시 확인 가능했던 표본을 판별할 수 없습니다."
        return output

    examples = rows("""
        SELECT n.id,n.title,n.base_price,n.estimated_price,a.award_amount,a.participant_count,
               (SELECT r.payload FROM bid_notice_raw r WHERE r.notice_id=n.id ORDER BY r.fetched_at DESC,r.id DESC LIMIT 1) AS notice_payload,
               a.opened_at, a.payload, s.first_rank_amount, s.first_rank_status, s.submission_count
        FROM bid_award a JOIN bid_notice n ON n.id=a.notice_id
        LEFT JOIN bid_eat_submission_summary s ON s.notice_id=n.id
        WHERE n.source=%s AND n.id<>%s AND a.opened_at<%s AND n.bid_closes_at<%s
          AND (SELECT COUNT(*) FROM bid_award other WHERE other.notice_id=n.id)=1
    """, (source, notice["id"], cutoff, cutoff))
    comparable = []
    competitors = []
    competition_basis = notice[price_field]
    for item in examples:
        available = published_result(source, item)
        if available is None or available >= cutoff:
            continue
        reference = item[price_field]
        participant_count = item["participant_count"] or item["submission_count"] or 0
        if participant_count > 0 and (
            not competition_basis or not reference or competition_basis / 2 <= reference <= competition_basis * 2
        ):
            competitors.append(int(participant_count))
        if source == "g2b":
            candidate = g2b_reference(item, raw_fields(source, item["notice_payload"]))
            if not candidate or candidate[:2] != (price_type, price_unit):
                continue
            reference = candidate[2]
        if basis and reference and basis / 2 <= reference <= basis * 2:
            comparable.append((item, reference))
    output["competition_samples"] = len(competitors)
    if len(competitors) >= 3:
        expected = int(median(competitors) + 0.5)
        output.update(competitors=expected, competition="낮음" if expected < 5 else "보통" if expected < 15 else "높음")

    ratios = []
    for item, denominator in comparable:
        price = item["award_amount"] if source == "g2b" else (
            item["first_rank_amount"] if item["first_rank_status"] == "낙찰" else None)
        if price and price > 0 and denominator and denominator > 0:
            ratio = price / denominator
            # Only G2B has mixed award bases in the current dataset.
            if source != "g2b" or Decimal("0.50") <= ratio <= Decimal("1.35"):
                ratios.append(ratio)
    output["price_samples"] = len(ratios)
    if source == "g2b" and price_type is None:
        output["message"] = "단가·총액 구분을 확인할 수 없어 가격 산출을 보류합니다."
    elif not basis or basis <= 0:
        output["message"] = f"공고에 {label}이 없어 금액 범위를 계산할 수 없습니다."
    elif len(ratios) >= 3:
        low, center, high = quantiles(ratios, n=4, method="inclusive")
        precision = 2 if price_type == "unit" else None
        output.update(lower=round(basis*low, precision), center=round(basis*center, precision),
                      upper=round(basis*high, precision),
                      message=f"같은 출처의 유사 규모 공고에서 실제 낙찰금액/{label} 비율의 중앙 50%를 적용했습니다.")
    return output


def review(notice_id, company):
    result = rows("""
        SELECT n.*, f.classification,
               (SELECT recent.id FROM bid_notice_raw recent WHERE recent.notice_id=n.id
                ORDER BY recent.fetched_at DESC,recent.id DESC LIMIT 1) AS raw_id,
               (SELECT r.payload FROM bid_notice_raw r WHERE r.notice_id=n.id
                ORDER BY r.fetched_at DESC, r.id DESC LIMIT 1) AS payload
        FROM bid_food_notice f JOIN bid_notice n ON n.id=f.notice_id WHERE n.id=%s
    """, (notice_id,))
    if not result:
        raise HTTPException(404, "공고를 찾을 수 없습니다.")
    notice = result[0]
    raw = raw_fields(notice["source"], notice.pop("payload"))
    overall, checks = evaluation(notice, raw, company)
    return dict(notice=notice, overall=overall, checks=checks, forecast=estimate(notice, raw),
                evidence=read_evidence(notice_id, notice.pop("raw_id")))


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(ROOT / "mvp/static/index.html")


@app.get("/api/notices")
def notices(q: str = Query("", max_length=100), source: str = Query("", pattern="^(g2b|eat)?$"),
            page: int = Query(1, ge=1, le=10000)):
    terms, params = [], []
    if source:
        terms.append("n.source=%s")
        params.append(source)
    if q.strip():
        terms.append("LOCATE(%s, CONCAT_WS(' ',n.title,n.announcing_org_name,n.demand_org_name,n.source_notice_no))>0")
        params.append(q.strip())
    where = " WHERE " + " AND ".join(terms) if terms else ""
    relation = " FROM bid_food_notice f JOIN bid_notice n ON n.id=f.notice_id"
    count = rows("SELECT COUNT(*) AS total" + relation + where, params)[0]["total"]
    data = rows("""
        SELECT n.id,n.source,n.title,n.source_notice_no,n.source_notice_order,n.announcing_org_name,
               n.demand_org_name,n.bid_closes_at,n.source_status,n.base_price,n.estimated_price
    """ + relation + where + " ORDER BY n.published_at DESC,n.id DESC LIMIT 15 OFFSET %s",
        [*params, (page-1)*15])
    return {"total": count, "items": data, "page_size": 15}


@app.get("/api/meta")
def metadata():
    return {"regions": REGIONS, "certificates": CERTIFICATES, "sources": SOURCE}


@app.post("/api/notices/{notice_id}/review")
def review_notice(notice_id: int, company: Company):
    return review(notice_id, company)


@app.post("/api/notices/{notice_id}/report", response_class=PlainTextResponse)
def report(notice_id: int, company: Company):
    result = review(notice_id, company)
    n, f = result["notice"], result["forecast"]
    lines = ["공공입찰 검토 보고서", n["title"],
             f"{SOURCE[n['source']]} | {n['source_notice_no']} {n['source_notice_order']}",
             "업체  " + (company.name.strip() or "미입력"),
             "업체 소재지  " + (" ".join(filter(None, (company.region, company.locality))) or "미입력"),
             "입찰 마감  " + str(n["bid_closes_at"] or "미확인"), "",
             "참가자격  " + result["overall"]]
    for check in result["checks"]:
        lines += [f"- {check['label']} · {check['state']}",
                  f"  {check['evidence'] or check['note']}"]
    evidence = result["evidence"]
    lines += ["", "저장된 공고문 근거"]
    if evidence and evidence["items"]:
        for item in evidence["items"]:
            label = notice_document.LABELS[item["type"]]
            lines.append(f"- {label} | {item['file']} | {item['location']} | {item['section']}")
            lines.append(f"  {item['quote']}")
            if item["url"]:
                lines.append(f"  {item['url']}")
    else:
        lines.append("검토 가능한 문서 근거가 아직 등록되지 않았습니다.")
    if evidence and (evidence["truncated"] or evidence["skipped"]):
        lines.append("읽지 못한 첨부 또는 생략된 범위가 있습니다. 원문을 확인하세요.")
    if n["notice_url"]:
        lines.append(f"공고 원문  {n['notice_url']}")
    lines += ["", f"비교 기준 시각  {f['cutoff'] or '미확인'} ({f['cutoff_basis']})",
              f"투찰가 참고 범위  {f['lower']:,}~{f['upper']:,}원{'/'+f['price_unit'] if f['price_unit'] else ''}" if f["center"] is not None else "투찰가 참고 범위  산출 보류",
              f"과거 결과 시점 기준  {f['availability_basis']}",
              f"가격 기준  {f['price_basis_evidence']}",
              f"가격 표본  {f['price_samples']}건",
              f"경쟁도  {f['competition']} · 과거 참가/투찰 수 중앙값 {f['competitors']}건"
              if f["competitors"] is not None else "경쟁도  산출 보류",
              f"경쟁도 표본  {f['competition_samples']}건", f["message"]]
    return "\n".join(lines) + "\n"


@app.get("/health")
def health():
    rows("SELECT id FROM bid_document_extract LIMIT 1")
    return {"status": "ok"}


@app.get("/api/notices/{notice_id}/document-evidence")
def document_evidence(notice_id: int):
    return read_evidence(notice_id, document_record(notice_id)["raw_id"])


@app.post("/api/notices/{notice_id}/document-evidence")
async def collect_document_evidence(notice_id: int, request: Request, filename: str = Query("", max_length=200)):
    upload = bytearray()
    async for part in request.stream():
        upload.extend(part)
        if len(upload) > notice_document.MAX_BYTES:
            raise HTTPException(413, "공고문은 10MB 이하로 첨부해 주세요.")
    return await run_in_threadpool(store_notice_document, notice_id, bytes(upload), filename)


def document_record(notice_id):
    records = rows("""
        SELECT n.source,n.source_notice_no,r.id AS raw_id,r.payload
        FROM bid_food_notice f JOIN bid_notice n ON n.id=f.notice_id
        LEFT JOIN bid_notice_raw r ON r.id=(SELECT recent.id FROM bid_notice_raw recent
            WHERE recent.notice_id=n.id ORDER BY recent.fetched_at DESC,recent.id DESC LIMIT 1)
        WHERE n.id=%s
    """, (notice_id,))
    if not records:
        raise HTTPException(404, "공고를 찾을 수 없습니다.")
    return records[0]


def read_evidence(notice_id, raw_id):
    try:
        with connect_db() as conn, conn.cursor() as cursor:
            return stored_evidence.latest(cursor, notice_id, raw_id)
    except pymysql.MySQLError:
        raise HTTPException(503, "저장된 근거를 조회할 수 없습니다.") from None


def store_notice_document(notice_id, upload=b"", filename="", force=False):
    record = document_record(notice_id)
    if not record["raw_id"]:
        raise HTTPException(422, "원천 공고 레코드를 먼저 수집해 주세요.")
    current = read_evidence(notice_id, record["raw_id"])
    if current and not upload and not force:
        return current
    if upload and (not filename or Path(filename).suffix.lower() not in notice_document.FORMATS):
        raise HTTPException(422, "지원 형식은 PDF, HWP, HWPX, DOCX, TXT입니다.")
    if not upload and record["source"] == "eat":
        raise HTTPException(422, "학교급식 API에는 첨부 링크가 없어 공고문 파일이 필요합니다.")
    raw = raw_fields(record["source"], record["payload"]) if record["source"] == "g2b" else {}
    try:
        prepared = stored_evidence.prepare(raw, upload, Path(filename).name, record["source_notice_no"])
    except notice_document.DocumentError as exc:
        raise HTTPException(422, str(exc)) from None
    try:
        with connect_db() as conn, conn.cursor() as cursor:
            stored_evidence.save(cursor, notice_id, record["raw_id"], upload, prepared)
            conn.commit()
            return stored_evidence.latest(cursor, notice_id, record["raw_id"])
    except pymysql.MySQLError:
        raise HTTPException(503, "공고문 근거를 저장할 수 없습니다.") from None
