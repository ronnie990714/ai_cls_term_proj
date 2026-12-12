"""Competition relative to the observed bidder pool in the same admissible area."""
from datetime import timedelta
import json
import re
from statistics import median

from mvp.forecast_data import metadata_at

REGIONS = ("서울특별시", "부산광역시", "대구광역시", "인천광역시", "광주광역시", "대전광역시", "울산광역시",
           "세종특별자치시", "경기도", "강원특별자치도", "충청북도", "충청남도", "전북특별자치도",
           "전라남도", "경상북도", "경상남도", "제주특별자치도")
REGION_ALIASES = dict(zip(
    ("서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "경기",
     "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주"), REGIONS, strict=True))
REGION_ALIASES.update({region:region for region in REGIONS})
REGION_ALIASES.update({"강원도":"강원특별자치도","전라북도":"전북특별자치도","제주도":"제주특별자치도"})
LOOKBACK_DAYS = 365
MIN_OPENINGS = 3
EAT_AREA = re.compile(r"([가-힣]+)/([가-힣]+)")
G2B_AREAS = tuple(sorted(REGION_ALIASES,key=len,reverse=True))


def normalized_scope(entries):
    areas = set(entries)
    province_wide = {region for region,district in areas if district == "전체"}
    return tuple(sorted((region,district) for region,district in areas
                        if district == "전체" or region not in province_wide))


def eat_market_scope(raw):
    if raw.get("lmtCndtnCd") != "지역제한경쟁":
        return ()
    entries = []
    for part in (raw.get("lmtCndtnCdDtl") or "").split(","):
        match = EAT_AREA.fullmatch(re.sub(r"\s+","",part))
        if not match:
            return ()
        region = REGION_ALIASES.get(match[1])
        if match[1] == "전남광주":
            region = "전남·광주권"
        if not region:
            return ()
        entries.append((region,match[2]))
    return normalized_scope(entries)


def g2b_market_scope(names):
    entries = []
    for name in names:
        value = str(name).strip()
        result = next(((REGION_ALIASES[region],value[len(region):].strip() or "전체")
                       for region in G2B_AREAS if value == region or value.startswith(region+" ")),None)
        if result is None:
            return ()
        entries.append(result)
    return normalized_scope(entries)


def regional_competition(query, notice, forecast, history):
    cutoff = forecast["cutoff"]
    source = notice["source"]
    if not cutoff:
        return {"reason":"입찰 기준 시각을 확인할 수 없습니다."}

    if source == "g2b":
        official = {row["notice_id"]:row for row in query(
            "SELECT notice_id,areas_json,registered_at FROM bid_notice_market_region WHERE registered_at<%s",
            (cutoff,))}
        def notice_scope(notice_id, at):
            entry = official.get(notice_id)
            return (g2b_market_scope(json.loads(entry["areas_json"]))
                    if entry and entry["registered_at"]<at else ())
        scope = notice_scope(notice["id"],cutoff)
    else:
        raw = metadata_at(query,notice,cutoff)
        scope = eat_market_scope(raw or {})
    if not scope:
        return {"reason":"공고의 참가 허용 지역을 확인할 수 없습니다."}

    start = cutoff-timedelta(days=LOOKBACK_DAYS)
    candidates = []
    for item in history():
        previous = item.subject
        if previous.notice_id == notice["id"] or item.participants is None:
            continue
        if not start <= previous.cutoff < cutoff or item.available >= cutoff:
            continue
        other = (notice_scope(previous.notice_id,previous.cutoff) if source=="g2b"
                 else eat_market_scope(item.raw))
        if other == scope:
            candidates.append(item)
    area = " · ".join(region if district=="전체" else f"{region} {district}" for region,district in scope)
    result = {"area":area,"sample_count":len(candidates),"lookback_days":LOOKBACK_DAYS}
    if len(candidates) < MIN_OPENINGS:
        return {**result,"reason":"같은 허용 지역에서 확인된 과거 개찰이 3건 미만입니다."}
    ml = forecast["ml"].get("participants")
    reliable_ml = ml and ml["comparison"] == "improved" and ml["evaluation_samples"] >= 20
    expected = ml["value"] if reliable_ml else int(median(item.participants for item in candidates)+0.5)
    result.update(expected_participants=expected,forecast_method="ML" if reliable_ml else "같은 지역 중앙값")
    round_ids = [item.notice["round_id"] for item in candidates]
    marks = ",".join(["%s"]*len(round_ids))
    observed = query("SELECT COUNT(DISTINCT bidder_key) AS firms FROM bid_submission "
                     "WHERE opening_round_id IN ("+marks+")",round_ids)[0]["firms"]
    if not observed:
        return {**result,"observed_firms":observed,"reason":"과거 고유 투찰업체 수가 확인되지 않았습니다."}
    ratio = 100*expected/observed
    return {**result,"observed_firms":observed,"participation_pct":round(ratio,2),
            "grade":"낮음" if ratio<10 else "보통" if ratio<25 else "높음"}
