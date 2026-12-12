"""Fill the editable fields in the project's Word report template."""
from io import BytesIO
from pathlib import Path
import re
from xml.dom import minidom
from zipfile import ZipFile

TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "나라장터_맞춤공고_양식.docx"
WORD_XML = "word/document.xml"
WORD_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _clean(text):
    return " ".join(re.sub(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", str(text)).split())


def _set_text(node, value):
    while node.firstChild:
        node.removeChild(node.firstChild)
    if value != "":
        node.appendChild(node.ownerDocument.createTextNode(_clean(value)))


def _tag(control):
    return control.getElementsByTagName("w:tag")[0].getAttribute("w:val")


def _paragraph_text(paragraph, value, run_index=0):
    runs = [node for node in paragraph.childNodes if node.nodeName == "w:r"]
    for index, run in enumerate(runs):
        for text in run.getElementsByTagName("w:t"):
            _set_text(text, value if index == run_index else "")
    for node in list(paragraph.childNodes):
        if node.nodeName == "w:sdt":
            paragraph.removeChild(node)


def _short(value, limit=68):
    value = _clean(value)
    return value if len(value) <= limit else value[:limit - 1] + "…"


def _money(value):
    if value is None:
        return None
    number = f"{value:,.2f}"
    return number.rstrip("0").rstrip(".")


def _time(value):
    return value.strftime("%Y.%m.%d %H:%M") if value else "미확인"


def _location(item):
    return " / ".join(filter(None, (item.get("file"), item.get("location"), item.get("section"))))


def _dedupe(items):
    return list({(item["type"], re.sub(r"\s+", "", item["quote"])): item for item in reversed(items)}.values())[::-1]


def _doc_names(item):
    return item["structure"]["items"] or ["원문에서 제출 항목 확인"]


def _selection(checks, docs, company):
    selectors = (
        lambda x: x["structure"]["rule"] == "license" or "업종" in x["quote"],
        lambda x: x["structure"]["rule"] == "region" or "소재지" in x["quote"],
        lambda x: bool(re.search(r"납품실적|납품 실적|유사 실적", x["quote"])),
        lambda x: bool(re.search(r"기술인력|인력|영양사|위생사", x["quote"])),
    )
    area = " ".join(filter(None, (company.region, company.locality)))
    entered = [
        ", ".join(license.name or license.code for license in company.licenses),
        " / ".join(filter(None, (company.bid_site_name, area))),
        "",
        "",
    ]
    api_fields = ({"indstrytyLmtYn"}, {"lmtCndtnCdDtl", "rgnLmtBidLocplcJdgmBssNm"}, set(), set())
    data = {}
    priority = {"미충족": 0, "확인 필요": 1, "충족": 2}
    for index, (select, fields, proof) in enumerate(zip(selectors, api_fields, entered), 1):
        candidates = [(x["status"], x["quote"]) for x in docs if select(x)]
        candidates.extend((x["state"], x["evidence"]) for x in checks if x["field"] in fields
                          and (not candidates or x["state"] == "미충족"))
        if candidates:
            status, condition = min(candidates, key=lambda x: priority.get(x[0], 3))
        else:
            status, condition = "확인 필요", "원문에서 해당 조건 확인"
        data[f"condition_{index}_1"] = _short(condition, 33)
        data[f"condition_{index}_2"] = _short(proof or "등록된 증빙 없음", 28)
        data[f"condition_{index}_3"] = status
    return data


def _reference(items):
    if not items:
        return "원문 근거 미수집"
    item = items[0]
    return " / ".join(filter(None, (_short(item.get("file") or "원문", 23),
                                   item.get("location"), _short(item.get("section") or "", 14))))


def _competition(forecast):
    market = forecast["regional_competition"]
    count = market.get("expected_participants")
    if count is None:
        count = forecast.get("ml", {}).get("participants", {}).get("value", forecast["competitors"])
    if market.get("grade"):
        note = (f"{market['area']} / 최근 365일 / 관측 업체 {market['observed_firms']}개사 "
                f"중 예상 {market['participation_pct']}%")
    else:
        note = market["reason"]
    return market.get("grade", "보류"), count, note


def _overview(result, company, generated_at, eligibility, documents):
    notice, forecast = result["notice"], result["forecast"]
    evidence = result["evidence"]
    order = notice["source_notice_order"]
    number = "-".join(str(v) for v in (notice["source_notice_no"], order) if v)
    version = f"{order}차" if order else "차수 미제공"
    if evidence and evidence.get("extracted_at"):
        version += f" / 근거 {_time(evidence['extracted_at'])}"
    checked = [x["status"] for x in eligibility]
    for x in result["checks"]:
        if x["state"] not in ("충족", "미충족", "확인 필요"):
            continue
        covered = {"lmtCndtnCdDtl": "region", "haccp": "certificate"}.get(x["field"])
        if x["state"] == "미충족" or not any(y["structure"]["rule"] == covered for y in eligibility):
            checked.append(x["state"])
    fit = {"확인한 조건 충족": "높음", "미충족 항목 있음": "미충족",
           "추가 확인 필요": "확인 필요"}[result["overall"]]
    award = forecast.get("ml", {}).get("award_amount", {})
    unit = forecast["price_unit"]
    price_unit = f"원/{unit}" if unit else "원"
    grade, count, note = _competition(forecast)
    base = _money(notice["base_price"])
    reference = forecast["reference_amount"]
    bounds = f" / 기준금액 {_money(reference / 2)}~{_money(reference * 2)}{price_unit}" if reference and reference > 0 else ""
    source = "나라장터" if notice["source"] == "g2b" else "학교급식"
    stats_price = _money(forecast["center"])
    price = stats_price or _money(award.get("value"))
    model_unit = f"원/{award['unit']}" if award.get("unit") else "원"
    win_reason = ("참가 요건을 먼저 확인해야 합니다." if fit != "높음" else
                  "기업을 식별할 수 있는 검증된 투찰·낙찰 이력이 없습니다.")
    names = list(dict.fromkeys(name for item in documents for name in _doc_names(item)))
    if not names:
        names = ["확인된 서류 없음"]
    if len(names) > 3:
        names = names[:2] + [f"외 {len(names) - 2}개 항목은 원문 근거 상세 참조"]
    next_action = ("미충족 요건을 먼저 확인하고 참여 여부를 결정하세요." if fit == "미충족" else
                   "공고 원문과 미확인 증빙, 제출 기한을 대조하세요.")
    values = {
        "as_of": _time(generated_at), "company": _short(company.name or "업체명 미입력", 65),
        "agency": _short(notice["announcing_org_name"] or notice["demand_org_name"] or "발주기관 미확인", 65),
        "notice_id": number, "version": version, "notice_title": notice["title"],
        "review_status": result["overall"], "deadline": _time(notice["bid_closes_at"]),
        "base": base or "미확인", "tax": "부가세 포함 여부 원문 확인",
        "fit": fit, "n_req": len(checked), "n_pass": checked.count("충족"), "win_estimate": "보류",
        "win_short": win_reason, "award_estimate": price + (price_unit if stats_price else model_unit) if price else "보류",
        "price_short": f"유사 공고 {forecast['price_samples']}건" if stats_price else
        ("ML 참고값 / 통계 범위 보류" if award else _short(forecast["message"])),
        "rule_ref": _reference(eligibility),
        "comparables": f"{_time(forecast['cutoff'])} 이전 / {source} / 동일 가격 기준{bounds}",
        "competition": grade, "bidder_count": count if count is not None else "", "competition_note": _short(note, 125),
        "bids": "", "wins": "", "win_basis": win_reason, "N": forecast["price_samples"],
        "med": _money(forecast.get("median_ratio")), "price": stats_price,
        "q1": _money(forecast["lower"]), "q3": _money(forecast["upper"]),
        "file_ref": _reference(documents), "next_action": next_action,
        **{f"doc{i}": _short(names[i-1], 24) if i <= len(names) else "" for i in range(1, 4)},
        **_selection(result["checks"], eligibility, company),
    }
    return values, award, stats_price, price_unit


def _append_detail(doc, notice, evidence, issues, documents, award, stats_price):
    body = doc.getElementsByTagName("w:body")[0]
    anchor = doc.getElementsByTagName("w:sectPr")[-1]
    original = [p for p in body.childNodes if p.nodeName == "w:p"]
    heading = next(p for p in original if any(t.firstChild and t.firstChild.data == "낙찰 전망의 근거"
                                             for t in p.getElementsByTagName("w:t")))
    footnote = original[-1]

    def add(lines, base=footnote, *, new_page=False):
        node = base.cloneNode(deep=True)
        for key in ("w14:paraId", "w14:textId"):
            if node.hasAttribute(key):
                node.removeAttribute(key)
        _paragraph_text(node, lines[0])
        run = node.getElementsByTagName("w:r")[0]
        for line in lines[1:]:
            run.appendChild(doc.createElement("w:br"))
            text = doc.createElement("w:t")
            _set_text(text, line)
            run.appendChild(text)
        if new_page:
            properties = node.getElementsByTagName("w:pPr")[0]
            page_break = doc.createElement("w:pageBreakBefore")
            # Insert before the existing spacing/indentation fields in Word's paragraph schema.
            before = next((child for child in properties.childNodes if child.nodeName not in
                           ("w:pStyle", "w:keepNext", "w:keepLines")), None)
            properties.insertBefore(page_break, before)
        body.insertBefore(node, anchor)

    add(["원문 근거 상세"], heading, new_page=True)
    # Keep the supplied interpretation notes with the detailed evidence so they cannot occupy a page alone.
    for note in original[-2:]:
        body.insertBefore(note, anchor)
    if notice.get("notice_url"):
        add(["공고 원문  " + notice["notice_url"]])
    if not evidence or evidence["truncated"] or evidence["skipped"]:
        add(["수집한 원문이 없거나 일부 첨부를 읽지 못했습니다. 원문을 추가 확인하세요."])
    if award and stats_price:
        model_unit = f"원/{award['unit']}" if award.get("unit") else "원"
        add([f"ML 예상 낙찰가 참고값  {_money(award['value'])}{model_unit}"])
    files = {}
    for item in [*(x for x in issues if x["type"] == "eligibility"), *documents]:
        names = " / ".join(_doc_names(item)) if item["type"] == "documents" else item["structure"]["label"]
        parts = [names, item["status"], item["structure"].get("stage"), item["structure"].get("timing")]
        lines = [" / ".join(filter(None, parts)), item.get("explanation"), _location(item), item.get("quote")]
        add([line for line in lines if line])
        if item.get("url") and item["url"] != notice.get("notice_url"):
            files.setdefault(item["url"], item.get("file") or "첨부 원문")
    if files:
        add(["공고 첨부 원문"], heading)
        for url, name in files.items():
            add([name, url])


def build_report(result, company, generated_at):
    eligibility = _dedupe([x for x in result["document_checklist"] if x["type"] == "eligibility"])
    documents = _dedupe([x for x in result["document_checklist"] if x["type"] == "documents"])
    values, award, stats_price, price_unit = _overview(result, company, generated_at, eligibility, documents)
    output = BytesIO()
    with ZipFile(TEMPLATE) as source, ZipFile(output, "w") as target:
        doc = minidom.parseString(source.read(WORD_XML))
        controls = {_tag(node): node for node in doc.getElementsByTagName("w:sdt")}
        if result["notice"]["source"] != "g2b":
            for text in doc.getElementsByTagName("w:t"):
                if text.firstChild and text.firstChild.data == "나라장터 맞춤 공고 리포트":
                    _set_text(text, "학교급식 맞춤 공고 리포트")
                    break
        def paragraph(tag):
            return controls[tag].parentNode
        for text in paragraph("n_req").getElementsByTagName("w:t"):
            if text.firstChild and text.firstChild.data == "필수 ":
                text.firstChild.data = "대조한 "
        _paragraph_text(paragraph("bids"), "기업별 참여·낙찰 실적 확인 보류")
        if values["base"] == "미확인":
            # Deadline and base price share a paragraph. Keep the deadline field and hide only the won suffix.
            for child in paragraph("base").childNodes:
                if child.nodeName == "w:r":
                    for text in child.getElementsByTagName("w:t"):
                        if text.firstChild and text.firstChild.data.strip() == "원":
                            text.firstChild.data = " / "
        if values["bidder_count"] == "":
            _paragraph_text(paragraph("bidder_count"), f"{values['competition']} / 예상 참여업체 수 보류 / "
                            + values["competition_note"])
        if not stats_price:
            _paragraph_text(paragraph("N"), result["forecast"]["message"])
            _paragraph_text(paragraph("price"), "표본에 기반한 중앙 50% 범위는 산출 보류")
        else:
            for node in paragraph("price").getElementsByTagName("w:t"):
                if node.firstChild:
                    node.firstChild.data = node.firstChild.data.replace("원", price_unit)
            for node in paragraph("N").getElementsByTagName("w:t"):
                if node.firstChild:
                    node.firstChild.data = node.firstChild.data.replace("기초금액", result["forecast"]["reference_label"])
            for node in paragraph("price").getElementsByTagName("w:t"):
                if node.firstChild:
                    node.firstChild.data = node.firstChild.data.replace("기초금액", result["forecast"]["reference_label"])
        checklist_paragraph = paragraph("doc1")
        if not values["doc2"] or not values["doc3"]:
            _paragraph_text(checklist_paragraph, "   ".join("□ " + values[k] for k in ("doc1", "doc2", "doc3") if values[k]))
        # Only the main XML changes. Word styles, controls, and page setup come from the supplied template.
        for node in doc.getElementsByTagName("w:sdt"):
            value = values[_tag(node)]
            _set_text(node.getElementsByTagName("w:t")[0], "" if value is None else value)
        _append_detail(doc, result["notice"], result["evidence"], result["issues"], documents, award, stats_price)
        for part in source.infolist():
            target.writestr(part, doc.toxml(encoding="utf-8") if part.filename == WORD_XML else source.read(part))
    return output.getvalue()

