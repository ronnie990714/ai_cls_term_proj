"use strict";

const byId = (id) => document.getElementById(id);
const escape = (value) => String(value ?? "").replace(/[&<>"']/g, (char) =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[char]);
const number = new Intl.NumberFormat("ko-KR");
const money = (amount) => amount == null ? "미확인" : number.format(amount) + "원";
const dateTime = (date) => date ? escape(date.replace("T", " ").slice(0, 16)) : "미확인";
const sources = {g2b: "나라장터", eat: "학교급식"};
let company = {name: "", bid_site_name: "", region: "", locality: "", office: "",
  licenses: [], license_inventory_confirmed: false, haccp: [], haccp_inventory_confirmed: false,
  cold_storage: "", ambient_storage: "", delivery_vehicle: "", vehicle_temperature: "",
  certificates: [], credentials_confirmed: false, prepared_documents: [], documents_confirmed: false};
try {
  const stored = JSON.parse(localStorage.getItem("bid-company") || "null");
  if (stored && Array.isArray(stored.certificates)) company = {...company, ...stored};
} catch (error) {
  console.warn("저장된 업체 정보를 읽을 수 없습니다.", error.name);
}
let page = 1, pages = 1, active = null, listVersion = 0, detailVersion = 0;
let searchQuery = "";
const matchFilter = byId("notice-matches");
const pendingFilter = byId("notice-pending");
const initialFilters = new URL(window.location.href).searchParams;
matchFilter.checked = initialFilters.get("matches") === "1";
pendingFilter.checked = initialFilters.get("pending") === "1";
byId("notice-match-options").hidden = !matchFilter.checked;

async function api(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : "요청을 처리하지 못했습니다.");
  }
  return response;
}

function post() {
  return {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(company)};
}

function showCompany() {
  byId("company-label").textContent = [company.name, company.bid_site_name, company.region, company.locality].filter(Boolean).join(" · ") || "업체 정보 미입력";
}

function badge(source) {
  return '<span class="tag ' + escape(source) + '">' + escape(sources[source]) + '</span>';
}

async function loadNotices() {
  const version = ++listVersion;
  const matches = matchFilter.checked;
  const list = byId("notices");
  const matchResult = byId("notice-match-result");
  list.setAttribute("aria-busy", "true");
  list.innerHTML = '<p class="empty">공고를 불러오는 중입니다.</p>';
  matchResult.hidden = true;
  byId("count").textContent = "";
  byId("previous").disabled = true;
  byId("next").disabled = true;
  try {
    const params = new URLSearchParams({q: searchQuery, source: byId("source").value, page});
    if (matches && pendingFilter.checked) params.set("include_pending", "true");
    const data = await (await (matches ? api("/api/notices/matches?" + params, post()) :
      api("/api/notices?" + params))).json();
    if (version !== listVersion) return;
    pages = Math.max(1, Math.ceil(data.total / data.page_size));
    byId("count").textContent = number.format(data.total) + "건";
    byId("page-label").textContent = page + " / " + pages;
    byId("previous").disabled = page <= 1;
    byId("next").disabled = page >= pages;
    if (matches && (data.excluded_pending || data.included_pending)) {
      matchResult.textContent = data.included_pending ?
        "추가 확인이 필요한 공고 " + number.format(data.included_pending) + "건을 함께 표시합니다." :
        "추가 확인이 필요한 공고 " + number.format(data.excluded_pending) + "건을 따로 볼 수 있습니다.";
      matchResult.hidden = false;
    }
    list.innerHTML = data.items.map((item) =>
      '<button class="notice" data-id="' + item.id + '" aria-current="' + (item.id === active) + '">' +
      badge(item.source) + (item.qualification_status ? ' <span class="state">' + escape(item.qualification_status) + '</span>' : "") + '<strong>' + escape(item.title) + '</strong><small>' +
      escape(item.announcing_org_name || item.demand_org_name || "기관 미확인") + ' · ' +
      dateTime(item.bid_closes_at) + '</small>' +
      (item.pending_reasons?.length ?
        '<small>확인 항목 ' + escape(item.pending_reasons.slice(0, 3).join(" · ")) +
        (item.pending_reasons.length > 3 ? " 외 " + (item.pending_reasons.length - 3) + "개" : "") + '</small>' : '') +
      '</button>').join("") ||
      (matches ? '<p class="empty">' + (data.excluded_pending ?
        '충족이 확인된 공고가 없습니다. 위에서 추가 확인 필요 공고도 볼 수 있습니다.' :
        '목록에 표시할 공고가 없습니다. 업체 정보나 검색 조건을 확인해 주세요.') + '</p>' :
        '<p class="empty">조건에 맞는 공고가 없습니다.</p>');
    if (!data.items.some((item) => item.id === active)) {
      active = null;
      ++detailVersion;
      if (data.items.length) selectNotice(data.items[0].id);
      else byId("detail").innerHTML = '<p class="empty">검토할 공고를 검색해 주세요.</p>';
    }
  } catch (error) {
    if (version === listVersion) {
      list.innerHTML = '<p class="empty">' + escape(error.message) + '</p>';
      byId("page-label").textContent = "";
      if (active === null) byId("detail").innerHTML = '<p class="empty">공고 목록을 불러오지 못했습니다.</p>';
    }
  } finally {
    if (version === listVersion) list.setAttribute("aria-busy", "false");
  }
}

function safeUrl(value) {
  try {
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) ? url.href : "";
  } catch {
    return "";
  }
}

function metric(label, value, caption = "") {
  return '<div class="metric"><span>' + escape(label) + '</span><strong>' + escape(value) +
    '</strong><span>' + escape(caption) + '</span></div>';
}

function showMLForecast(models = {}) {
  const comparisons = {improved: "기준선보다 오차 감소", worse: "기준선보다 오차 증가", tied: "기준선과 같은 오차"};
  const caption = (model) => (model.evaluation_samples > 0 && model.evaluation_samples < 5 ? "비교 표본 부족" :
    comparisons[model.comparison] || "기준선 비교 표본 없음") +
    (model.evaluation_samples ? " · " + model.evaluation_samples + "건" : "");
  const count = models.participants, price = models.award_amount;
  const estimates = [
    count && metric("ML 예상 참여업체 수", number.format(count.value) + "곳", caption(count)),
    price && metric("ML 예상 낙찰가", money(price.value) + (price.unit ? "/" + price.unit : ""), caption(price)),
  ].filter(Boolean);
  return estimates.length ? '<h4>ML 비교 예측</h4><div class="metrics">' + estimates.join("") + '</div>' : "";
}

function regionalMetric(market = {}) {
  if (!market.grade) return metric("지역 경쟁강도", "산출 보류", market.reason || "비교 표본을 확인할 수 없습니다.");
  return metric("지역 경쟁강도", market.grade + " · " + number.format(market.participation_pct) + "%",
    market.area + " · 예상 " + number.format(market.expected_participants) + "곳 / 과거 고유 " +
    number.format(market.observed_firms) + "곳 · " + market.forecast_method + " · 최근 " + market.lookback_days + "일");
}

const modelTargets = {participants: "참여업체 수", award_amount: "낙찰가"};

function maeText(groups = {}) {
  return Object.entries(groups).map(([unit, row]) =>
    (unit === "total" ? "총액" : unit) + " · 기준선 " + number.format(row.baseline_mae) +
    " / ML " + number.format(row.ml_mae) + " · " + row.paired + "건").join(" | ");
}

function connectRetraining(notice) {
  const panel = byId("model-maintenance");
  const status = byId("maintenance-status");
  const buttons = [...panel.querySelectorAll("[data-model-target]")];
  const url = "/api/forecast/retraining/" + notice.source;
  let requested = false;
  panel.addEventListener("toggle", async () => {
    if (!panel.open || requested) return;
    try {
      const state = await (await api(url)).json();
      if (!requested) status.textContent = Object.entries(state.models).map(([target, groups]) =>
        modelTargets[target] + " MAE " + (maeText(groups) || "비교 표본 부족") +
        (state.latest[target] ? " · 최근 실행 " + state.latest[target].message : "")).join("\n") ||
        "저장된 모델이 없습니다.";
    } catch (error) {
      if (!requested) status.textContent = error.message;
    }
  });
  for (const button of buttons) {
    button.addEventListener("click", async () => {
      requested = true;
      buttons.forEach((item) => { item.disabled = true; });
      status.textContent = "같은 시험 공고의 MAE를 다시 확인하고 있습니다.";
      try {
        const outcome = await (await api(url + "/" + button.dataset.modelTarget, {method:"POST"})).json();
        const current = maeText(outcome.current_mae);
        const candidate = maeText(outcome.candidate_mae);
        const message = [outcome.message, current && "기존 " + current, candidate && "후보 " + candidate].filter(Boolean).join("\n");
        if (outcome.status === "promoted" && active === notice.id && panel.isConnected) {
          await selectNotice(notice.id);
          const updated = byId("model-maintenance");
          if (active === notice.id && updated) updated.open = true;
        } else {
          status.textContent = message;
        }
      } catch (error) {
        status.textContent = error.message;
      } finally {
        buttons.forEach((item) => { item.disabled = false; });
      }
    });
  }
}

function reviewSummary(review, qualificationIssues, documentIssues) {
  const forecast = review.forecast;
  const market = forecast.regional_competition || {};
  const price = forecast.ml?.award_amount;
  const expected = market.expected_participants ?? forecast.ml?.participants?.value ?? forecast.competitors;
  const count = expected == null ? "예상 참여업체 수 보류" : "예상 " + number.format(expected) + "개사 참여";
  const competitionNote = market.grade ? count + " · " + market.area :
    expected == null ? market.reason || count : count + " · 지역 등급 보류";
  const priceValue = forecast.center != null ? money(forecast.center) + (forecast.price_unit ? "/" + forecast.price_unit : "") :
    price ? money(price.value) + (price.unit ? "/" + price.unit : "") : "산출 보류";
  const priceNote = forecast.center != null ? "유사 공고 " + number.format(forecast.price_samples) + "건 기준" :
    price ? "ML 참고값 · 통계 범위 보류" : forecast.message || "비교 가격 자료 부족";
  const issues = [
    qualificationIssues.length && "참가요건 " + number.format(qualificationIssues.length) + "건",
    documentIssues.length && "제출서류 " + number.format(documentIssues.length) + "건",
  ].filter(Boolean).join(" · ");
  const qualificationNote = issues ? "확인할 항목 · " + issues :
    review.document_checklist.some((item) => item.type === "documents") ? "확인된 보완 항목 없음" : "저장된 제출서류 조항 없음";
  const tone = review.overall === "미충족 항목 있음" ? "fail" :
    review.overall === "확인한 조건 충족" ? "pass" : "pending";
  const cards = [
    ["qualification-details", "참가요건·제출서류", review.overall, qualificationNote, tone],
    ["competition-details", "지역 경쟁강도", market.grade || "산출 보류", competitionNote, market.grade ? "neutral" : "pending"],
    ["price-details", "예상 낙찰가", priceValue, priceNote, priceValue === "산출 보류" ? "pending" : "neutral"],
  ];
  return '<nav class="review-summary" aria-label="입찰 판단 요약">' + cards.map(([target, label, value, note, state]) =>
    '<button type="button" class="review-card" data-review-section="' + target + '" data-tone="' + state + '">' +
    '<span class="review-card-label">' + escape(label) + '</span>' +
    '<strong>' + escape(value) + '</strong><span class="review-card-note">' + escape(note) + '</span></button>'
  ).join("") + '</nav>';
}

function showReview(review) {
  const n = review.notice, f = review.forecast, url = safeUrl(n.notice_url);
  const now = new Date();
  const closed = n.bid_closes_at && new Date(n.bid_closes_at + "+09:00") < now;
  const range = f.center == null ? "산출 보류" : money(f.lower) + " ~ " + money(f.upper) + (f.price_unit ? "/" + f.price_unit : "");
  const reportUrl = "/api/notices/" + n.id + "/report";
  const qualificationIssues = review.issues.filter((item) => item.type === "eligibility");
  const documentIssues = review.issues.filter((item) => item.type === "documents");
  const detail = byId("detail");
  detail.innerHTML =
    '<div class="detail-head">' + badge(n.source) +
    (closed ? '<span class="state">마감된 공고</span>' : '') +
    '<h2>' + escape(n.title) + '</h2><p>' + escape(n.source_notice_no) + ' ' + escape(n.source_notice_order) +
    ' · ' + escape(n.announcing_org_name || n.demand_org_name || "기관 미확인") +
    '</p><p>입찰 마감 ' + dateTime(n.bid_closes_at) + '</p>' +
    reviewSummary(review, qualificationIssues, documentIssues) + '<div class="actions">' +
    '<button id="download-report">검토 보고서 다운로드</button>' +
    (url ? '<a href="' + escape(url) + '" target="_blank" rel="noopener noreferrer">공고 원문 ↗</a>' :
      '<span class="muted">원문 링크 미수집</span>') + '<span id="report-status" aria-live="polite"></span></div></div>' +
    showQualification(review.overall, qualificationIssues) +
    '<div class="section"><h3>제출서류 준비</h3>' +
    showIssueGroups(documentIssues, "미준비") +
    (review.document_checklist.some((item) => item.type === "documents") ? '' :
      '<p class="caption">저장된 제출서류 조항이 없습니다.</p>') + '</div>' +
    '<section id="competition-details" tabindex="-1" class="section review-target" aria-labelledby="competition-title">' +
    '<h3 id="competition-title">경쟁강도 근거</h3><div class="metrics forecast-metrics">' +
    regionalMetric(f.regional_competition) +
    metric("통계 기준 예상 참여업체 수", f.competitors == null ? "산출 보류" : number.format(f.competitors) + "개사",
      "과거 참여업체 수 표본 " + number.format(f.competition_samples) + "건") + '</div></section>' +
    '<section id="price-details" tabindex="-1" class="section review-target" aria-labelledby="price-title">' +
    '<h3 id="price-title">예상 낙찰가 근거</h3><div class="metrics forecast-metrics">' +
    metric("투찰가 참고 범위", range, "과거 가격 표본 " + f.price_samples + "건") +
    metric(f.reference_label, money(f.reference_amount), f.price_basis_evidence) +
    '</div><p class="caption">' + escape(f.message) + '</p><p class="caption">비교 기준 ' +
    dateTime(f.cutoff) + ' (' + escape(f.cutoff_basis) + ', 한국시간) · 과거 결과 시점 '+ escape(f.availability_basis) + '</p>' + showMLForecast(f.ml) +
    '<details id="model-maintenance" class="model-maintenance"><summary>모델 성능 및 재학습</summary>' +
    '<p class="caption">같은 시험 공고 20건 이상에서 MAE가 기준보다 크게 증가하면 재학습합니다.</p>' +
    '<div class="actions"><button type="button" class="secondary" data-model-target="participants">참여업체 수 검증·재학습</button>' +
    '<button type="button" class="secondary" data-model-target="award_amount">낙찰가 검증·재학습</button></div>' +
    '<p id="maintenance-status" class="caption" aria-live="polite"></p></details></section>' +
    '<details class="section document-section"><summary>공고문 파일 관리</summary><div class="document-actions">' +
    '<label class="sr" for="document-file">공고문 파일</label><input type="file" id="document-file" accept=".hwp,.hwpx,.pdf,.docx,.txt">' +
    '<button id="analyze-document">근거 수집·저장</button></div><div id="document-result" aria-live="polite"></div>' +
    showFiles(review.evidence?.files || []) + '</details>';
  for (const button of detail.querySelectorAll("[data-review-section]")) {
    button.addEventListener("click", () => {
      const section = byId(button.dataset.reviewSection);
      section.focus({preventScroll: true});
      section.scrollIntoView({block: "start"});
    });
  }
  connectDocumentAnalysis(n);
  connectRetraining(n);
  byId("download-report").addEventListener("click", async () => {
    try {
      const response = await api(reportUrl, post());
      const blobUrl = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = blobUrl;
      const number = [n.source_notice_no, n.source_notice_order].filter(Boolean).join("-");
      link.download = "입찰검토-" + number.replace(/[^\w-]/g, "_") + ".docx";
      link.click();
      setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
    } catch (error) {
      const status = byId("report-status");
      if (status) status.textContent = error.message;
    }
  });
}

async function selectNotice(id, {reveal = false} = {}) {
  active = id;
  const version = ++detailVersion;
  for (const button of byId("notices").querySelectorAll("[data-id]")) {
    button.setAttribute("aria-current", String(Number(button.dataset.id) === active));
  }
  byId("detail").innerHTML = '<p class="empty">공고를 검토하는 중입니다.</p>';
  try {
    const result = await (await api("/api/notices/" + id + "/review", post())).json();
    if (detailVersion === version) {
      showReview(result);
      if (reveal && window.matchMedia("(max-width: 760px)").matches) {
        byId("detail").scrollIntoView({block: "start"});
      }
    }
  } catch (error) {
    if (detailVersion === version) byId("detail").innerHTML = '<p class="empty">' + escape(error.message) + '</p>';
  }
}

byId("notices").addEventListener("click", (event) => {
  const notice = event.target.closest("[data-id]");
  if (notice) selectNotice(Number(notice.dataset.id), {reveal: true});
});
byId("search").addEventListener("submit", (event) => {
  event.preventDefault(); searchQuery = byId("query").value; page = 1; loadNotices();
});
byId("source").addEventListener("change", () => { page = 1; loadNotices(); });
function reloadFilteredNotices() {
  page = 1;
  active = null;
  ++detailVersion;
  byId("detail").innerHTML = '<p class="empty">공고를 불러오는 중입니다.</p>';
  loadNotices();
}

function updateMatchFilters() {
  byId("notice-match-options").hidden = !matchFilter.checked;
  const url = new URL(window.location.href);
  if (matchFilter.checked) url.searchParams.set("matches", "1");
  else url.searchParams.delete("matches");
  if (matchFilter.checked && pendingFilter.checked) url.searchParams.set("pending", "1");
  else url.searchParams.delete("pending");
  window.history.replaceState(null, "", url);
  reloadFilteredNotices();
}

matchFilter.addEventListener("change", updateMatchFilters);
pendingFilter.addEventListener("change", updateMatchFilters);
byId("previous").addEventListener("click", () => { if (page > 1) { page--; loadNotices(); } });
byId("next").addEventListener("click", () => { if (page < pages) { page++; loadNotices(); } });
const profileFields = {
  "company-name": "name", "bid-site-name": "bid_site_name", region: "region", locality: "locality", office: "office",
  "cold-storage": "cold_storage", "ambient-storage": "ambient_storage", "delivery-vehicle": "delivery_vehicle",
  "vehicle-temperature": "vehicle_temperature", confirmed: "credentials_confirmed",
  "licenses-confirmed": "license_inventory_confirmed", "haccp-confirmed": "haccp_inventory_confirmed",
  "documents-confirmed": "documents_confirmed",
};
const profileEntries = {license: "licenses", haccp: "haccp"};

function addProfileEntry(kind, values = {}) {
  const container = byId(kind + "-entries");
  if (container.children.length >= 20) {
    showProfileError("항목은 최대 20개까지 등록할 수 있습니다.");
    return;
  }
  showProfileError("");
  const entry = byId(kind + "-entry-template").content.firstElementChild.cloneNode(true);
  for (const input of entry.querySelectorAll("[data-field]")) {
    if (values[input.dataset.field] != null) input.value = values[input.dataset.field];
  }
  entry.querySelector("[data-remove]").addEventListener("click", () => entry.remove());
  container.append(entry);
  return entry;
}

function showProfileError(message) {
  const box = byId("profile-error");
  box.textContent = message;
  box.hidden = !message;
}

for (const kind of Object.keys(profileEntries)) {
  byId("add-" + kind).addEventListener("click", () => addProfileEntry(kind)?.querySelector("input, select")?.focus());
}
byId("company-open").addEventListener("click", () => {
  for (const [id, key] of Object.entries(profileFields)) {
    const input = byId(id);
    if (input.type === "checkbox") input.checked = company[key];
    else input.value = company[key];
  }
  for (const [kind, key] of Object.entries(profileEntries)) {
    byId(kind + "-entries").replaceChildren();
    for (const entry of company[key]) addProfileEntry(kind, entry);
  }
  for (const [id, key] of [["certificates", "certificates"], ["prepared-documents", "prepared_documents"]]) {
    for (const input of byId(id).querySelectorAll("input")) input.checked = company[key].includes(input.value);
  }
  showProfileError("");
  byId("company").showModal();
});
byId("company-close").addEventListener("click", () => byId("company").close());
byId("company-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const updated = {};
  for (const [id, key] of Object.entries(profileFields)) {
    const input = byId(id);
    updated[key] = input.type === "checkbox" ? input.checked : input.value.trim();
  }
  for (const [kind, key] of Object.entries(profileEntries)) {
    updated[key] = [...byId(kind + "-entries").children].map((row) => Object.fromEntries(
      [...row.querySelectorAll("[data-field]")].map((input) =>
        [input.dataset.field, input.value.trim() || (input.dataset.field === "valid_from" ? null : "")])
    ));
  }
  if (updated.licenses.some((entry) => !entry.name && !entry.code)) {
    showProfileError("등록 업종명 또는 코드를 입력하세요.");
    return;
  }
  if (updated.haccp.some((entry) => !entry.product || (entry.valid_from && entry.valid_from > entry.valid_until))) {
    showProfileError("HACCP 적용 품목과 인증 유효기간을 확인하세요.");
    return;
  }
  if (updated.delivery_vehicle === "" || updated.delivery_vehicle === "none") updated.vehicle_temperature = "";
  updated.certificates = [...byId("certificates").querySelectorAll("input:checked")].map((input) => input.value);
  updated.prepared_documents = [...byId("prepared-documents").querySelectorAll("input:checked")].map((input) => input.value);
  localStorage.setItem("bid-company", JSON.stringify(updated));
  company = updated;
  showCompany();
  byId("company").close();
  if (matchFilter.checked) {
    reloadFilteredNotices();
  } else if (active !== null) {
    selectNotice(active);
  }
});
showCompany();
loadNotices();


function showQualification(state, issues) {
  const tone = state === "미충족 항목 있음" ? " fail" : state === "확인한 조건 충족" ? " pass" : "";
  return '<section id="qualification-details" tabindex="-1" class="section qualification review-target" aria-labelledby="qualification-title">' +
    '<h3 id="qualification-title">내 업체의 참가자격 <span class="state' + tone + '">' +
    escape(state) + '</span></h3>' + showIssueGroups(issues, "미충족") + '</section>';
}

function showIssueGroups(items, failure) {
  return [failure, "확인 필요"].map((state) => {
    const group = items.filter((item) => item.status === state);
    if (!group.length) return "";
    const urgent = state === failure;
    return '<details class="issue-group"' + (urgent ? ' open' : '') + '><summary>' +
      escape(state) + " " + group.length + '건</summary>' + group.map((item) => {
        const source = [item.file, item.location, item.section].filter(Boolean).join(" · ");
        const url = safeUrl(item.url);
        const details = [item.structure.stage, item.structure.timing].filter(Boolean);
        return '<div class="doc-item"><strong>' + escape(item.structure.label) + '</strong>' +
          (details.length ? '<p class="caption">' + escape(details.join(" · ")) + '</p>' : '') +
          '<p>' + escape(item.explanation) + '</p>' +
          (item.quote ? '<blockquote>' + escape(item.quote) + '</blockquote>' : '') +
          (url ? '<small><a target="_blank" rel="noopener noreferrer" href="' + escape(url) + '">' +
            escape(source || "공고 원문") + '</a></small>' : (source ? '<small>' + escape(source) + '</small>' : '')) +
          '</div>';
      }).join("") + '</details>';
  }).join("");
}

function showFiles(files) {
  const links = files.map((file) => {
    const url = safeUrl(file.url);
    return url ? '<li><a target="_blank" rel="noopener noreferrer" href="' + escape(url) + '">' +
      escape(file.filename) + '</a></li>' : "";
  }).filter(Boolean);
  return links.length ? '<ul class="file-list">' + links.join("") + '</ul>' : '';
}

function connectDocumentAnalysis(notice) {
  const button = byId("analyze-document");
  button.addEventListener("click", async () => {
    const output = byId("document-result");
    const file = byId("document-file").files[0];
    if (!file && notice.source === "eat") {
      output.textContent = "학교급식 공고문 파일을 첨부해 주세요.";
      return;
    }
    if (file && file.size > 10 * 1024 * 1024) {
      output.textContent = "공고문은 10MB 이하로 첨부해 주세요.";
      return;
    }
    button.disabled = true;
    output.textContent = "공고문에서 근거를 추출해 저장하는 중입니다.";
    try {
      const name = file ? "?filename=" + encodeURIComponent(file.name) : "";
      const response = await api("/api/notices/" + notice.id + "/document-evidence" + name,
        {method: "POST", body: file || undefined});
      await response.json();
      if (active === notice.id) await selectNotice(notice.id);
    } catch (error) {
      output.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
}
