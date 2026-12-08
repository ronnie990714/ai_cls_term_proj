"""Identify a comparable price reference from G2B notice metadata."""
import re
from decimal import Decimal, InvalidOperation

UNIT_HINT = re.compile(r"단가\s*(?:계약|입찰|투찰|견적)")
TOTAL_HINT = re.compile(r"총액\s*(?:계약|입찰|투찰|견적)")
UNIT_ALIASES = {"㎏": "kg", "킬로그램": "kg", "1kg": "kg", "미": "미", "마리": "마리",
                "개": "개", "ea": "개", "봉": "봉", "팩": "팩", "포": "포", "병": "병",
                "상자": "상자", "box": "상자", "박스": "상자", "kg": "kg", "l": "L", "ℓ": "L"}
PRODUCT_LINE = re.compile(r"\[(\d+)\^\d{8,10}\^[^\[\]]+\]")


def positive(value):
    try:
        amount = Decimal(str(value).strip().replace(",", ""))
        return amount if amount.is_finite() and amount > 0 else None
    except (InvalidOperation, ValueError):
        return None


def g2b_reference(notice, raw):
    total = positive(notice.get("estimated_price"))
    title = notice.get("title") or ""
    text = " ".join(str(x or "") for x in (title, raw.get("sucsfbidMthdNm"), raw.get("cntrctCnclsMthdNm")))
    unit_hint, total_hint = bool(UNIT_HINT.search(text)), bool(TOTAL_HINT.search(text))
    if unit_hint and total_hint:
        return None
    if total_hint:
        return ("total", None, total, "총액 추정가격", "공고의 총액 표기") if total else None

    qty = positive(raw.get("prdctQty"))
    unit_price = positive(raw.get("prdctUprc"))
    count = len(PRODUCT_LINE.findall(str(raw.get("purchsObjPrdctList") or "")))
    raw_unit = str(raw.get("prdctUnit") or "").strip().lower()
    unit = UNIT_ALIASES.get(raw_unit)
    if unit_hint:
        if count <= 1 and unit and unit_price and (not total or unit_price < total or qty == 1):
            return "unit", unit, unit_price, f"품목단가 (원/{unit})", "공고의 단가 표기와 품목단가"
        return None

    if count == 1 and unit and qty and qty >= 4 and unit_price and total:
        if Decimal("0.75") <= qty * unit_price / total <= Decimal("1.35") and unit_price <= total / 4:
            return "unit", unit, unit_price, f"품목단가 (원/{unit})", "품목단가×수량과 추정 총액 규모 대조"
    return None
