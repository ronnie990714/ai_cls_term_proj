"""Local public procurement review MVP."""
import json
import os
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import cache
from html import escape
from pathlib import Path
from string import Template
from typing import Literal
from statistics import median, quantiles
from zoneinfo import ZoneInfo

import pymysql
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from mvp.price_basis import g2b_reference
from mvp.forecast_data import LEGACY_HISTORY, openings, published_result, raw_fields
from mvp.forecast_model import live_forecast
from mvp.forecast_maintenance import RetrainingBusy, retraining_state, run_retraining
from mvp.market_competition import REGIONS, REGION_ALIASES, regional_competition
from mvp import checklist, notice_document, stored_evidence
from starlette.concurrency import run_in_threadpool

ROOT = Path(__file__).resolve().parent.parent
SEOUL = ZoneInfo("Asia/Seoul")
app = FastAPI(title="공공입찰 검토")
app.mount("/static", StaticFiles(directory=ROOT / "mvp/static"), name="static")

SOURCE = {"g2b": "나라장터", "eat": "학교급식"}
PRICE = {"g2b": ("estimated_price", "추정가격"), "eat": ("base_price", "기초가격")}
REGION = "|".join(REGIONS)
REGION_RULE = re.compile(rf"^(?:본점|사업장)(?:의)?\s*소재지\s*[:：]?\s*({REGION})\s*(?:한정|소재|이어야\s*함)?[.]?$")
CERTIFICATES = ("HACCP", "집단급식소 식품판매업", "축산물판매업", "식육포장처리업", "중소기업 확인서")
CERT_RULE = re.compile(
    r"^(?:필수\s*)?(HACCP|집단급식소 식품판매업|축산물판매업|식육포장처리업|중소기업 확인서)"
    r"\s*(?:인증|신고|증명서|등록|허가)?\s*(?:보유|소지|필수|제출)(?:\s*(?:필수|대상|업체))?[.]?$",
    re.IGNORECASE,
)


EAT_REGION = re.compile(r"^([가-힣]+)/([가-힣]+)$")
CERTIFICATES += ("축산물HACCP", "수산물HACCP", "가금류HACCP", "김치HACCP", "농산물HACCP")


def eat_region_check(evidence, company):
    region = REGION_ALIASES.get(re.sub(r"\s+", "", company.region))
    if not region:
        return "확인 필요", "투찰 사업장의 시·도를 입력하면 허용 지역과 대조합니다."

    allowed = set()
    unrecognized = False
    for part in evidence.split(","):
        entry = EAT_REGION.fullmatch(re.sub(r"\s+", "", part))
        if not entry or entry[1] not in REGION_ALIASES:
            unrecognized = True
            continue
        if REGION_ALIASES[entry[1]] == region:
            allowed.add(entry[2])

    # The listed areas are alternatives. An explicit match is sufficient even
    # if a different entry uses a regional grouping we cannot resolve.
    if "전체" in allowed:
        return "충족", f"공고의 허용 지역이 {region} 전체입니다."
    locality = re.sub(r"\s+", "", company.locality)
    if locality and locality in allowed:
        return "충족", "투찰 사업장 소재지가 공고의 허용 지역에 포함됩니다."
    if unrecognized:
        return "확인 필요", "일부 지역 표기를 확인할 수 없습니다. 공고 원문에서 허용 지역을 확인하세요."
    if not allowed:
        return "미충족", f"입력한 소재지 {region}가 허용 목록에 없습니다."
    return "확인 필요", "공고에 표시된 시·군·구 단위와 입력 주소를 대조하세요."


class BusinessLicense(BaseModel):
    name: str = Field(default="", max_length=100)
    code: str = Field(default="", max_length=30)

    @model_validator(mode="after")
    def require_name_or_code(self):
        self.name, self.code = self.name.strip(), self.code.strip()
        if not self.code and not self.name:
            raise ValueError("등록 업종명 또는 업종코드를 입력하세요.")
        return self


class HaccpCertificate(BaseModel):
    category: str = Field(default="", max_length=30)
    product: str = Field(min_length=1, max_length=100)
    holder: Literal["own", "supplier"] = "own"
    valid_from: date | None = None
    valid_until: date

    @model_validator(mode="after")
    def check_validity(self):
        self.product = self.product.strip()
        if not self.product:
            raise ValueError("HACCP 적용 품목을 입력하세요.")
        if self.valid_from and self.valid_from > self.valid_until:
            raise ValueError("HACCP 유효 종료일은 시작일 이후여야 합니다.")
        return self


Availability = Literal["", "owned", "leased", "none"]
AVAILABILITY_LABELS = (("", "확인 안 함"), ("owned", "보유"), ("leased", "임차"), ("none", "없음"))


class Company(BaseModel):
    name: str = Field(default="", max_length=100)
    bid_site_name: str = Field(default="", max_length=100)
    region: str = Field(default="", max_length=30)
    locality: str = Field(default="", max_length=40)
    office: Literal["", "main", "branch"] = ""
    licenses: list[BusinessLicense] = Field(default_factory=list, max_length=20)
    license_inventory_confirmed: bool = False
    haccp: list[HaccpCertificate] = Field(default_factory=list, max_length=20)
    haccp_inventory_confirmed: bool = False
    cold_storage: Availability = ""
    ambient_storage: Availability = ""
    delivery_vehicle: Availability = ""
    vehicle_temperature: Literal["", "cold", "ambient"] = ""
    certificates: list[str] = Field(default_factory=list, max_length=10)
    credentials_confirmed: bool = False
    prepared_documents: list[str] = Field(default_factory=list, max_length=20)
    documents_confirmed: bool = False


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
    closes = notice.get("bid_closes_at")
    reference_date = closes.date() if closes else None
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
        elif notice["source"] == "eat" and key == "qlfcLmtItmCd":
            conditions = [part.strip() for part in evidence.split(",")
                          if part.strip() and re.sub(r"\s+", "", part) not in ("선택안함", "제한없음")]
            haccp = next((part for part in conditions if checklist.HACCP_CLAUSE.fullmatch(part)), None)
            if haccp:
                state, note, _, _ = checklist.match_haccp(
                    company, raw.get("certKndCd"), "또는" in haccp, reference_date)
                checks.append(dict(label="HACCP 인증", field="haccp", evidence=haccp, state=state, note=note))
                conditions.remove(haccp)
            if not conditions:
                continue
            evidence = ", ".join(conditions)
            if re.fullmatch(r"수요기관별\s*1개\s*식품군에만\s*입찰\s*가능[.]?", evidence):
                label = "수요기관별 식품군 중복 입찰"
                note = "같은 수요기관의 다른 식품군에 이미 투찰했는지 확인하세요."
        elif notice["source"] == "eat" and key == "certKndCd":
            continue  # The product is part of the HACCP requirement.
        elif region and company.region in REGIONS:
            state = "충족" if company.region == region[1] else "미충족"
            note = f"입력한 사업장 소재지 {company.region} 기준"
        elif cert and company.credentials_confirmed:
            state = "충족" if cert[1].casefold() in {x.casefold() for x in company.certificates} else "미충족"
            note = f"입력한 보유 증빙 목록에서 {cert[1]} 대조"
        elif key in ("indstrytyLmtYn", "prdctClsfcLmtYn") and evidence == "N":
            state, note = "해당 제한 표시 없음", "API의 이 제한 항목이 N으로 표시됐습니다."
        checks.append(dict(label=label, field=key, evidence=evidence[:2000], state=state, note=note))
    return checks


def candidate_api_checks(checks, document_checks):
    rules = {row["structure"]["rule"] for row in document_checks if row["type"] == "eligibility"}
    covered = {"haccp": "certificate", "lmtCndtnCdDtl": "region"}
    return (check for check in checks
            if check["state"] == "미충족" or covered.get(check["field"]) not in rules)


def match_document_conditions(notice, raw, company, items):
    closes = notice["bid_closes_at"]
    reference_date = closes.date() if closes else None
    return [checklist.match_clause(item, company, eat_region_check, raw, reference_date) for item in items]


def qualification_result(checks, document_checks, evidence):
    states = {row["status"] for row in document_checks if row["type"] == "eligibility"}
    states.update(check["state"] for check in candidate_api_checks(checks, document_checks))
    missing_evidence = not evidence or evidence["truncated"] or bool(evidence["skipped"]) or not any(
        row["type"] == "eligibility" for row in document_checks)
    has_match = "충족" in states
    overall = ("미충족 항목 있음" if "미충족" in states else
               "추가 확인 필요" if missing_evidence or "확인 필요" in states or not has_match else
               "확인한 조건 충족")
    return overall, has_match, missing_evidence


def qualification_summary(checks, document_checks, evidence, notice_url):
    overall, _, missing_evidence = qualification_result(checks, document_checks, evidence)
    document_issues = []
    seen = set()
    for row in document_checks:
        if row["status"] not in ("미충족", "미준비", "확인 필요"):
            continue
        key = (row["type"], row["status"], re.sub(r"\s+", "", row["quote"]))
        if key not in seen:
            seen.add(key)
            document_issues.append(row)
    for check in candidate_api_checks(checks, document_checks):
        if check["state"] in ("미충족", "확인 필요"):
            document_issues.append({"type":"eligibility", "status":check["state"],
                                    "structure":{"label":check["label"]}, "explanation":check["note"],
                                    "quote":check["evidence"], "file":"공고 API", "url":notice_url})
    if missing_evidence:
        document_issues.append({"type":"eligibility", "status":"확인 필요",
                                "structure":{"label":"공고문 확인"},
                                "explanation":"수집된 원문에서 일부 참가자격을 확인할 수 없습니다.",
                                "url":notice_url})
    return overall, sorted(document_issues, key=lambda item: item["status"] == "확인 필요")


def estimate(notice, notice_raw=None, *, historical_rows=None, as_of=None):
    source = notice["source"]
    price_field, label = PRICE[source]
    cutoff = notice["bid_closes_at"]
    cutoff_basis = "입찰 마감"
    now = as_of if as_of is not None else datetime.now(SEOUL).replace(tzinfo=None)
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

    if historical_rows is None:
        historical_rows = rows(
            LEGACY_HISTORY + " AND n.source=%s AND n.id<>%s AND a.opened_at<%s AND n.bid_closes_at<%s",
            (source, notice["id"], cutoff, cutoff),
        )
    examples = (item for item in historical_rows if item["source"] == source and item["id"] != notice["id"]
                and item["opened_at"] and item["opened_at"] < cutoff
                and item["bid_closes_at"] and item["bid_closes_at"] < cutoff)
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
    checks = evaluation(notice, raw, company)
    evidence = read_evidence(notice_id, notice.pop("raw_id"))
    document_checks = match_document_conditions(notice, raw, company, evidence["items"] if evidence else [])
    overall, issues = qualification_summary(checks, document_checks, evidence, notice["notice_url"])
    forecast = estimate(notice, raw)

    @cache
    def history():
        return list(openings(rows, notice["source"]))

    forecast["ml"] = live_forecast(rows, notice, forecast["cutoff"], history)
    market = regional_competition(rows, notice, forecast, history)
    forecast["regional_competition"] = market
    forecast["competition"] = market.get("grade")
    return dict(notice=notice, overall=overall, checks=checks, forecast=forecast,
                evidence=evidence, document_checklist=document_checks, issues=issues)


def html_options(values):
    return "".join(f'<option value="{escape(value)}">{escape(label)}</option>' for value, label in values)


def html_checkboxes(values):
    return "".join(f'<label><input type="checkbox" value="{escape(value)}"> {escape(value)}</label>'
                   for value in values)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def index():
    template = Template((ROOT / "mvp/templates/index.html").read_text(encoding="utf-8"))
    return template.substitute(
        region_options=html_options((region, region) for region in REGIONS),
        availability_options=html_options(AVAILABILITY_LABELS),
        haccp_options=html_options((category, category) for category in checklist.HACCP_PRODUCTS),
        certificate_options=html_checkboxes(CERTIFICATES),
        document_options=html_checkboxes(checklist.DOCUMENTS),
    )


NOTICE_FIELDS = """
    SELECT n.id,n.source,n.title,n.source_notice_no,n.source_notice_order,n.announcing_org_name,
           n.demand_org_name,n.bid_closes_at,n.source_status,n.base_price,n.estimated_price
"""
NOTICE_RELATION = " FROM bid_food_notice f JOIN bid_notice n ON n.id=f.notice_id"
NOTICE_ORDER = " ORDER BY n.published_at DESC,n.id DESC"
NOTICE_PAGE_SIZE = 15


def notice_filter(q, source):
    terms, params = [], []
    if source:
        terms.append("n.source=%s")
        params.append(source)
    if q.strip():
        terms.append("LOCATE(%s, CONCAT_WS(' ',n.title,n.announcing_org_name,n.demand_org_name,n.source_notice_no))>0")
        params.append(q.strip())
    return (" WHERE " + " AND ".join(terms) if terms else ""), params


@app.get("/api/notices")
def notices(q: str = Query("", max_length=100), source: str = Query("", pattern="^(g2b|eat)?$"),
            page: int = Query(1, ge=1, le=10000)):
    where, params = notice_filter(q, source)
    count = rows("SELECT COUNT(*) AS total" + NOTICE_RELATION + where, params)[0]["total"]
    data = rows(NOTICE_FIELDS + NOTICE_RELATION + where + NOTICE_ORDER + " LIMIT %s OFFSET %s",
                [*params, NOTICE_PAGE_SIZE, (page-1)*NOTICE_PAGE_SIZE])
    return {"total": count, "items": data, "page_size": NOTICE_PAGE_SIZE}


@app.post("/api/notices/matches")
def matching_notices(company: Company, q: str = Query("", max_length=100),
                     source: str = Query("", pattern="^(g2b|eat)?$"), page: int = Query(1, ge=1, le=10000),
                     include_pending: bool = False):
    where, params = notice_filter(q, source)
    notices = rows(NOTICE_FIELDS + ", raw.payload, e.id AS evidence_id, e.truncated, e.skipped_json "
                  + NOTICE_RELATION + """
        LEFT JOIN bid_notice_raw raw ON raw.id=(
            SELECT r.id FROM bid_notice_raw r WHERE r.notice_id=n.id
            ORDER BY r.fetched_at DESC,r.id DESC LIMIT 1
        )
        LEFT JOIN bid_document_extract e ON e.id=(
            SELECT d.id FROM bid_document_extract d
            WHERE d.notice_id=n.id AND d.notice_raw_id=raw.id AND d.parser_version=%s
            ORDER BY d.id DESC LIMIT 1
        )
    """ + where + NOTICE_ORDER, [stored_evidence.PARSER_VERSION, *params])
    evidence_ids = [n["evidence_id"] for n in notices if n["evidence_id"] is not None]
    items = defaultdict(list)
    if evidence_ids:
        placeholders = ",".join(["%s"] * len(evidence_ids))
        for item in rows("""
            SELECT extract_id,kind AS type,clause_label AS section,quotation AS quote,structured_json
            FROM bid_document_requirement
            WHERE kind='eligibility' AND extract_id IN (""" + placeholders + ") ORDER BY extract_id,sequence_no",
            evidence_ids):
            extract_id = item.pop("extract_id")
            item["structure"] = json.loads(item.pop("structured_json") or "null")
            items[extract_id].append(item)

    matched = []
    pending_count = 0
    for notice in notices:
        raw = raw_fields(notice["source"], notice.pop("payload"))
        extract = notice.pop("evidence_id")
        truncated, skipped = notice.pop("truncated"), notice.pop("skipped_json")
        checks = evaluation(notice, raw, company)
        document_checks = match_document_conditions(notice, raw, company, items.get(extract, ()))
        evidence = {"truncated": truncated, "skipped": json.loads(skipped)} if extract is not None else None
        overall, has_match, _ = qualification_result(checks, document_checks, evidence)
        pending = overall == "추가 확인 필요" and has_match
        if pending:
            pending_count += 1
        if overall == "확인한 조건 충족" or (include_pending and pending):
            notice["qualification_status"] = overall
            if pending:
                _, issues = qualification_summary(checks, document_checks, evidence, None)
                notice["pending_reasons"] = list(dict.fromkeys(
                    issue["structure"]["label"] for issue in issues if issue["status"] == "확인 필요"))
            matched.append(notice)

    start = (page-1)*NOTICE_PAGE_SIZE
    return {"total": len(matched), "items": matched[start:start+NOTICE_PAGE_SIZE], "page_size": NOTICE_PAGE_SIZE,
            "excluded_pending": 0 if include_pending else pending_count,
            "included_pending": pending_count if include_pending else 0}


@app.get("/api/meta")
def metadata():
    return {"regions": REGIONS, "certificates": CERTIFICATES, "sources": SOURCE, "documents": list(checklist.DOCUMENTS),
            "haccp_categories": checklist.HACCP_PRODUCTS}


@app.get("/api/forecast/retraining/{source}")
def forecast_retraining_state(source: Literal["g2b", "eat"]):
    return retraining_state(rows, source)


@app.post("/api/forecast/retraining/{source}/{target}")
def retrain_forecast(source: Literal["g2b", "eat"], target: Literal["participants", "award_amount"]):
    try:
        return run_retraining(connect_db, rows, source, target)
    except RetrainingBusy:
        raise HTTPException(409, "다른 모델의 재학습 요청을 처리 중입니다.") from None
    except pymysql.MySQLError:
        raise HTTPException(503, "모델 저장소에 연결할 수 없습니다.") from None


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
             "투찰 사업장  " + (company.bid_site_name or "미입력"),
             "업체 소재지  " + (" ".join(filter(None, (company.region, company.locality))) or "미입력"),
             "입찰 마감  " + str(n["bid_closes_at"] or "미확인"), "",
             "참가자격  " + result["overall"]]
    for check in result["checks"]:
        lines += [f"- {check['label']} · {check['state']}",
                  f"  {check['evidence'] or check['note']}"]
    evidence = result["evidence"]
    lines += ["", "원문 근거 체크리스트"]
    if evidence and evidence["items"]:
        for item in result["document_checklist"]:
            label = notice_document.LABELS[item["type"]]
            lines.append(f"- {label} | {item['status']} | {item['structure']['stage']}")
            if item["structure"].get("timing"):
                lines.append(f"  제출 시점  {item['structure']['timing']}")
            if item["structure"]["items"]:
                lines.append("  요구 항목  " + ", ".join(item["structure"]["items"]))
            if item["matched"]:
                lines.append("  입력과 일치  " + ", ".join(item["matched"]))
            lines.append(f"  {item['explanation']}")
            lines.append(f"  {item['file']} | {item['location']} | {item['section']}")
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
              f"통계 기준 예상 참여업체 수  {f['competitors']}곳"
              if f["competitors"] is not None else "통계 기준 예상 참여업체 수  산출 보류",
              f"참여업체 수 표본  {f['competition_samples']}건", f["message"]]
    market = f["regional_competition"]
    if "grade" in market:
        lines.append(f"지역 경쟁강도  {market['grade']} · {market['area']} · "
                     f"예상 {market['expected_participants']}곳 / 관측 {market['observed_firms']}곳 "
                     f"({market['participation_pct']}%, 과거 {market['sample_count']}공고)")
    else:
        lines.append("지역 경쟁강도  산출 보류 · " + market["reason"])
    ml = f.get("ml", {})
    if "participants" in ml:
        lines.append(f"ML 예상 참여업체 수  {ml['participants']['value']}곳")
    if "award_amount" in ml:
        price = ml["award_amount"]
        unit = f"/{price['unit']}" if price["unit"] else ""
        lines.append(f"ML 예상 낙찰가  {price['value']:,}원{unit}")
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


def store_notice_document(notice_id, upload=b"", filename="", force=False, source_url=None):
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
        prepared = stored_evidence.prepare(raw, upload, Path(filename).name, record["source_notice_no"],
                                           record["source"], source_url)
    except notice_document.DocumentError as exc:
        raise HTTPException(422, str(exc)) from None
    try:
        with connect_db() as conn, conn.cursor() as cursor:
            stored_evidence.save(cursor, notice_id, record["raw_id"], upload, prepared)
            conn.commit()
            return stored_evidence.latest(cursor, notice_id, record["raw_id"])
    except pymysql.MySQLError:
        raise HTTPException(503, "공고문 근거를 저장할 수 없습니다.") from None
