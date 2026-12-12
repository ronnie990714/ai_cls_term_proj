"""Conservative evidence matching for persisted notice clauses."""
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from mvp.notice_document import compact

DOCUMENTS = {
    "전자입찰서": r"(?:전자\s*)?입찰서(?!약)",
    "납품 제안서": r"(?:납품\s*|공급\s*)?제안서",
    "산출내역서": r"산출\s*내역서",
    "계약이행보증증권": r"계약\s*이행\s*(?:보증|보험)\s*증권",
    "사업자등록증": r"사업자\s*등록증",
    "영업신고증": r"(?:집단급식소\s*식품판매업\s*)?영업\s*신고증",
    "납품실적증명서": r"(?:납품\s*)?실적\s*증명서",
    "HACCP 인증서": r"HACCP\s*인증서",
    "청렴계약이행서약서": r"청렴(?:계약\s*이행)?\s*서약서",
    "중소기업 확인서": r"중소기업\s*확인서",
    "소기업 확인서": r"소기업\s*확인서",
    "소상공인 확인서": r"소상공인\s*확인서",
    "인감증명서": r"인감\s*증명서",
}
DOCUMENT_REGEX = re.compile("|".join(f"(?P<d{i}>{p})" for i, p in enumerate(DOCUMENTS.values())), re.I)
EAT_REGION = re.compile(
    r"지역\s*제한\s*경쟁(?:입니다)?[.]?\s*\((?P<places>[가-힣]+\s*/\s*[가-힣]+"
    r"(?:\s*,\s*[가-힣]+\s*/\s*[가-힣]+)*)\)"
    r"\s*(?:\((?P<office>지사\s*투찰\s*(?:허용\s*안\s*함|불가|허용함))\))?[.]?$"
)
HACCP_PRODUCTS = ("축산물", "수산물", "가금류", "김치", "농산물")
HACCP_CLAUSE = re.compile(
    r"HACCP\s*인증업체(?:\s*(?P<alternative>또는\s*HACCP\s*제품\s*취급업체))?로"
    r"\s*참가\s*자격(?:을)?\s*제한(?:합니다|됩니다)?[.]?"
    r"\s*(?:\(품목\s*:\s*(?P<product>[가-힣\s]+)\))?[.]?$",
    re.I,
)
LICENSE_CODES = {"집단급식소 식품판매업": "5246"}
FOOD_LICENSE = re.compile(
    r"(?:「식품위생법」에\s*의한\s*)?집단급식소\s*식품판매업\s*(?:등록증|신고증)\s*"
    r"(?:을\s*)?보유한\s*업체(?:이어야\s*함|이어야\s*합니다)?[.]?$"
)
FACILITY_LABELS = {
    "cold_storage": "냉장·냉동 창고",
    "ambient_storage": "상온 창고",
    "delivery_vehicle": "배송차량",
}
COLD_VEHICLE = re.compile(r"냉(?:동|장)\s*[·ㆍ,·/]?\s*(?:냉(?:동|장)\s*)?(?:차량|탑차)|냉탑차")
# An exact requirement establishes necessity. Other mentions can include options or exceptions.
VEHICLE_REQUIRED = re.compile(r"납품\s+냉장\s*[·ㆍ,/]\s*냉동\s+차량\s+확보\s+및\s+온도기록\s+관리[.]?$")
CLAUSE_MARK = re.compile(r"^(?:[가나다라마바사아자차카타파하][.)]\s*|\d+[.)]\s*|[①-⑮○●□▪ㆍ·※\-]\s*)+")
COMPLEX_DOCUMENT = re.compile(r"또는|다만|면제|갈음|간주|적용대상|해당(?:되는)?\s*(?:경우|업체)|재입찰|유찰|생략|동의|미제출")
REQUIRED_DOCUMENT = re.compile(r"제출\s*(?:하여야|해야|합니다|바랍니다|할 것|필수)|\d+\s*부")
AFTER_AWARD = re.compile(r"낙찰\s*통보|낙찰\s*후|계약\s*체결\s*시|선정\s*후|계약\s*시")
TIMING = re.compile(r"(?:낙찰\s*통보\s*(?:이후|후)\s*\d+\s*일\s*이내|입찰서\s*제출\s*마감(?:일시|일)?\s*(?:전까지|까지)|계약\s*체결\s*시)")
PROOF_TERMS = re.compile(r"HACCP|(?:영업|사업자)\s*(?:등록|신고)|납품\s*실적|인허가|소재지|행정\s*처분|공공급식\s*전자조달시스템",re.I)


def structure(kind, quote, section="", source=""):
    clause = CLAUSE_MARK.sub("", compact(quote))
    if kind == "eligibility":
        region = EAT_REGION.fullmatch(clause)
        if region and source == "eat":
            office = re.sub(r"\s+", "", region["office"] or "")
            return {"rule":"region","label":"지역 제한","stage":"참가","items":[re.sub(r"\s+", "", p) for p in region["places"].split(",")],
                    "main_office_only":office in ("지사투찰허용안함","지사투찰불가")}
        haccp = HACCP_CLAUSE.fullmatch(clause)
        if haccp:
            return {"rule":"certificate","label":"HACCP 인증","stage":"참가","items":["HACCP"],
                    "product": re.sub(r"\s+", "", haccp["product"] or ""), "allows_supplier": bool(haccp["alternative"])}
        if FOOD_LICENSE.fullmatch(clause):
            return {"rule":"license","label":"집단급식소 식품판매업","stage":"참가","items":["집단급식소 식품판매업"]}
        if VEHICLE_REQUIRED.fullmatch(clause):
            return {"rule":"delivery","label":"냉장·냉동 배송차량","stage":"참가","items":["배송차량"]}
        facilities = []
        if COLD_VEHICLE.search(clause) or re.search(r"배송\s*차량|납품\s*차량", clause):
            facilities.append("delivery_vehicle")
        if re.search(r"냉(?:장|동).{0,6}(?:창고|보관시설)|냉장고|냉동고", clause):
            facilities.append("cold_storage")
        if re.search(r"상온\s*(?:창고|보관시설)", clause):
            facilities.append("ambient_storage")
        if facilities:
            return {"rule":"facility_review","label":"시설·차량 조건","stage":"참가",
                    "items":[FACILITY_LABELS[key] for key in facilities],"facilities":facilities}
        terms = list(dict.fromkeys(compact(x.group()) for x in PROOF_TERMS.finditer(clause)))
        return {"rule":"manual","label":"자격 조건","stage":"참가","items":terms}

    names = list(DOCUMENTS)
    requirements = list(dict.fromkeys(names[int(m.lastgroup[1:])] for m in DOCUMENT_REGEX.finditer(clause)))
    # Two documents such as an estimate worksheet and a bond may form one requirement.
    # Additional words in the subject can represent a document outside this vocabulary.
    subject = re.split(r"은\s|는\s|을\s|를\s|각\s*\d+\s*부|\d+\s*부",clause,maxsplit=1)[0]
    remainder = DOCUMENT_REGEX.sub("", subject)
    remainder = re.sub(r"\s+|및|와|과|사본|원본|[\(\),ㆍ·/]", "", remainder)
    exact_subject = bool(requirements) and not remainder
    stage = "낙찰·계약 후" if AFTER_AWARD.search(clause) else (
        "입찰 제출" if re.search(r"입찰서|견적서|입찰\s*마감", clause) or "입찰서 제출" in section else "단계 확인 필요")
    timing = TIMING.search(clause)
    return {"rule":"document" if exact_subject and REQUIRED_DOCUMENT.search(clause)
            and not COMPLEX_DOCUMENT.search(clause) else "manual",
            "label":"제출 서류", "stage":stage,"timing":timing[0] if timing else None, "items":requirements}


def match_haccp(company, product, allows_supplier, reference_date):
    product = re.sub(r"\s+|HACCP", "", product or "", flags=re.I)
    required = [product + " HACCP" if product and product != "선택안함" else "HACCP"]
    if product == "선택안함":
        product = ""
    if product and product not in HACCP_PRODUCTS:
        return "확인 필요", "공고가 지정한 인증 품목을 등록한 적용 품목과 대조하세요.", [], required
    eligible = [entry for entry in company.haccp if allows_supplier or entry.holder == "own"]
    applicable = [entry for entry in eligible if not product or entry.category == product]
    today = datetime.now(ZoneInfo("Asia/Seoul")).date()
    current = [entry for entry in applicable if entry.valid_until >= reference_date
               and (not entry.valid_from or entry.valid_from <= reference_date)
               and (entry.valid_from or reference_date >= today)] if reference_date else []
    if current:
        matched = [entry.product for entry in current]
        return "충족", f"입찰 마감일({reference_date.isoformat()}) 기준 적용 품목과 인증 유효기간이 일치합니다.", matched, required
    if applicable and not reference_date:
        return "확인 필요", "공고의 자격 기준일을 확인하면 유효기간을 대조할 수 있습니다.", [], required
    if reference_date and any(not entry.valid_from and entry.valid_until >= reference_date for entry in applicable
                              if reference_date < today):
        return "확인 필요", "지난 공고의 자격을 확인하려면 인증 유효 시작일도 입력하세요.", [], required
    if product and any(not entry.category for entry in eligible):
        return "확인 필요", "등록한 HACCP 인증의 품목 분류를 입력하세요.", [], required
    if company.haccp_inventory_confirmed:
        reason = "공고 기준일에 유효한 인증이 없습니다." if applicable else "요구 품목 또는 인증 주체와 일치하는 인증이 없습니다."
        return "미충족", reason, [], required
    return "확인 필요", "업체 정보에 적용 품목, 인증 주체와 유효기간을 입력하세요.", [], required


def match_clause(item, company, region_checker, raw, reference_date=None):
    rule = item.get("structure") or structure(item["type"], item["quote"], item["section"])
    required = list(rule["items"])
    matched = []
    status, explanation = "확인 필요", "원문 조건과 증빙을 담당자가 대조해야 합니다."
    if rule["rule"] == "region":
        verdict, reason = region_checker(" , ".join(required),company)
        if rule["main_office_only"] and not company.office:
            explanation = "지사 투찰이 제한됩니다. 투찰 사업장의 본점·지점 여부를 입력하세요."
        elif rule["main_office_only"] and company.office == "branch":
            status, explanation = "미충족", "공고의 지사 투찰 제한에 해당합니다. 선택한 투찰 사업장은 지점입니다."
        else:
            status, explanation = verdict, reason
    elif rule["rule"] == "license":
        if company.licenses or company.license_inventory_confirmed:
            matched = [entry.name or entry.code for entry in company.licenses
                       if any(entry.code == LICENSE_CODES.get(name) if entry.code else
                              re.sub(r"\s+", "", entry.name) == re.sub(r"\s+", "", name) for name in required)]
            if matched:
                status, explanation = "충족", "선택한 투찰 사업장의 등록 업종·인허가가 일치합니다."
            elif company.license_inventory_confirmed:
                status, explanation = "미충족", "선택한 투찰 사업장의 인허가 목록에 요구 업종이 없습니다."
            else:
                explanation = "선택한 투찰 사업장의 등록 업종·인허가를 확인해 주세요."
        else:
            # Compatibility with profiles saved before per-site licenses were added.
            matched = [name for name in required if name in company.certificates]
            if company.credentials_confirmed:
                status = "충족" if matched else "미충족"
            explanation = ("기존 증빙 목록과 대조했습니다. 투찰 사업장의 등록 업종·인허가도 확인하세요."
                           if company.credentials_confirmed else "투찰 사업장의 등록 업종·인허가를 입력해 주세요.")
    elif rule["rule"] == "certificate":
        product = rule.get("product") or str(raw.get("certKndCd") or "")
        status, explanation, matched, required = match_haccp(company, product, rule.get("allows_supplier", False), reference_date)
    elif rule["rule"] == "delivery":
        if company.delivery_vehicle == "none" or company.delivery_vehicle in ("owned", "leased") and company.vehicle_temperature == "ambient":
            status, explanation = "미충족", "등록한 배송차량 정보로는 냉장·냉동 차량을 확보하지 못했습니다."
        elif company.delivery_vehicle and company.vehicle_temperature == "cold":
            explanation = "냉장·냉동 차량을 등록했습니다. 원문의 온도기록 관리 요건을 확인하세요."
        else:
            explanation = "냉장·냉동 배송차량 확보 여부와 온도기록 관리 요건을 확인하세요."
    elif rule["rule"] == "facility_review":
        states = {"owned":"보유", "leased":"임차", "none":"없음"}
        inputs = [f"{FACILITY_LABELS[key]} {states.get(getattr(company, key), '미입력')}" for key in rule["facilities"]]
        explanation = "입력 정보 " + " · ".join(inputs) + ". 원문에서 요구하는 시설 사양이나 차량 조건을 확인하세요."
    elif rule["rule"] == "document" or (item["type"] == "documents" and required):
        matched = [name for name in required if name in company.prepared_documents]
        if rule["rule"] == "document":
            if len(matched) == len(required):
                status, explanation = "준비 확인", "입력한 준비 목록과 일치합니다. 제출 여부는 담당자가 확인하세요."
            elif company.documents_confirmed:
                status, explanation = "미준비", "준비했다고 확인한 목록에 없는 제출서류가 있습니다."
            else:
                explanation = "준비한 제출서류를 입력해 주세요."
        elif matched:
            explanation = "준비 목록과 일치하는 서류가 있지만 제출 범위·예외는 원문에서 확인하세요."
    return {**item,"structure":{**rule,"items":required},"matched":matched,"status":status,"explanation":explanation}
