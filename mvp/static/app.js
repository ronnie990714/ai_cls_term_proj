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
let haccpCategories = [];
try {
  const stored = JSON.parse(localStorage.getItem("bid-company") || "null");
  if (stored && Array.isArray(stored.certificates)) company = {...company, ...stored};
} catch (error) {
  console.warn("저장된 업체 정보를 읽을 수 없습니다.", error.name);
}
let page = 1, pages = 1, active = null, listVersion = 0, detailVersion = 0;
let searchQuery = "";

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
  try {
    const params = new URLSearchParams({q: searchQuery, source: byId("source").value, page});
    const data = await (await api("/api/notices?" + params)).json();
    if (version !== listVersion) return;
    pages = Math.max(1, Math.ceil(data.total / data.page_size));
    byId("count").textContent = number.format(data.total) + "건";
    byId("page-label").textContent = page + " / " + pages;
    byId("previous").disabled = page <= 1;
    byId("next").disabled = page >= pages;
    byId("notices").innerHTML = data.items.map((item) =>
      '<button class="notice" data-id="' + item.id + '" aria-current="' + (item.id === active) + '">' +
      badge(item.source) + '<strong>' + escape(item.title) + '</strong><small>' +
      escape(item.announcing_org_name || item.demand_org_name || "기관 미확인") + ' · ' +
      dateTime(item.bid_closes_at) + '</small></button>').join("") ||
      '<p class="empty">조건에 맞는 공고가 없습니다.</p>';
    if (!data.items.some((item) => item.id === active)) {
      active = null;
      ++detailVersion;
      if (data.items.length) selectNotice(data.items[0].id);
      else byId("detail").innerHTML = '<p class="empty">검토할 공고를 검색해 주세요.</p>';
    }
  } catch (error) {
    if (version === listVersion) byId("notices").innerHTML = '<p class="empty">' + escape(error.message) + '</p>';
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

function showReview(review) {
  const n = review.notice, f = review.forecast, url = safeUrl(n.notice_url);
  const now = new Date();
  const closed = n.bid_closes_at && new Date(n.bid_closes_at + "+09:00") < now;
  const range = f.center == null ? "산출 보류" : money(f.lower) + " ~ " + money(f.upper) + (f.price_unit ? "/" + f.price_unit : "");
  const reportUrl = "/api/notices/" + n.id + "/report";
  byId("detail").innerHTML =
    '<div class="detail-head">' + badge(n.source) +
    (closed ? '<span class="state">마감된 공고</span>' : '') +
    '<h2>' + escape(n.title) + '</h2><p>' + escape(n.source_notice_no) + ' ' + escape(n.source_notice_order) +
    ' · ' + escape(n.announcing_org_name || n.demand_org_name || "기관 미확인") +
    '</p><p>입찰 마감 ' + dateTime(n.bid_closes_at) + '</p><div class="actions">' +
    '<button id="download-report">검토 보고서 다운로드</button>' +
    (url ? '<a href="' + escape(url) + '" target="_blank" rel="noopener noreferrer">공고 원문 ↗</a>' :
      '<span class="muted">원문 링크 미수집</span>') + '<span id="report-status" aria-live="polite"></span></div></div>' +
    showQualification(review) +
    '<div class="section"><h3>제출서류 준비</h3>' +
    showIssueGroups(review.issues.filter((item) => item.type === "documents"), "미준비") +
    (review.document_checklist.some((item) => item.type === "documents") ? '' :
      '<p class="caption">저장된 제출서류 조항이 없습니다.</p>') + '</div>' +
    '<div class="section"><h3>투찰가와 경쟁도</h3><div class="metrics">' +
    metric("투찰가 참고 범위", range, "과거 가격 표본 " + f.price_samples + "건") +
    metric(f.reference_label, money(f.reference_amount), f.price_basis_evidence) +
    metric("예상 경쟁도", f.competition || "산출 보류", f.competitors == null ?
      "과거 표본 " + f.competition_samples + "건" : "참가·투찰 수 중앙값 " + f.competitors + "건") +
    '</div><p class="caption">' + escape(f.message) + '</p><p class="caption">비교 기준 ' +
    dateTime(f.cutoff) + ' (' + escape(f.cutoff_basis) + ', 한국시간) · 과거 결과 시점 '+ escape(f.availability_basis) + '</p>' + showMLForecast(f.ml) + '</div>' +
    '<details class="section document-section"><summary>공고문 파일 관리</summary><div class="document-actions">' +
    '<label class="sr" for="document-file">공고문 파일</label><input type="file" id="document-file" accept=".hwp,.hwpx,.pdf,.docx,.txt">' +
    '<button id="analyze-document">근거 수집·저장</button></div><div id="document-result" aria-live="polite"></div>' +
    showFiles(review.evidence?.files || []) + '</details>';
  connectDocumentAnalysis(n);
  byId("download-report").addEventListener("click", async () => {
    try {
      const response = await api(reportUrl, post());
      const blobUrl = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = blobUrl;
      link.download = "입찰검토-" + n.source_notice_no.replace(/[^\w-]/g, "_") + ".txt";
      link.click();
      setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
    } catch (error) {
      const status = byId("report-status");
      if (status) status.textContent = error.message;
    }
  });
}

async function selectNotice(id) {
  active = id;
  const version = ++detailVersion;
  for (const button of byId("notices").querySelectorAll("[data-id]")) {
    button.setAttribute("aria-current", String(Number(button.dataset.id) === active));
  }
  byId("detail").innerHTML = '<p class="empty">공고를 검토하는 중입니다.</p>';
  try {
    const result = await (await api("/api/notices/" + id + "/review", post())).json();
    if (detailVersion === version) showReview(result);
  } catch (error) {
    if (detailVersion === version) byId("detail").innerHTML = '<p class="empty">' + escape(error.message) + '</p>';
  }
}

byId("notices").addEventListener("click", (event) => {
  const notice = event.target.closest("[data-id]");
  if (notice) selectNotice(Number(notice.dataset.id));
});
byId("search").addEventListener("submit", (event) => {
  event.preventDefault(); searchQuery = byId("query").value; page = 1; loadNotices();
});
byId("source").addEventListener("change", () => { page = 1; loadNotices(); });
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
  const category = entry.querySelector('[data-field="category"]');
  if (category) for (const value of haccpCategories) category.add(new Option(value, value));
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
  if (active !== null) selectNotice(active);
});
async function prepareProfile() {
  const meta = await (await api("/api/meta")).json();
  haccpCategories = meta.haccp_categories;
  for (const id of ["cold-storage", "ambient-storage", "delivery-vehicle"]) {
    for (const [value, label] of [["", "확인 안 함"], ["owned", "보유"], ["leased", "임차"], ["none", "없음"]]) {
      byId(id).add(new Option(label, value));
    }
  }
  for (const region of meta.regions) byId("region").add(new Option(region, region));
  for (const [target, values] of [["certificates", meta.certificates], ["prepared-documents", meta.documents]]) {
    for (const value of values) {
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = value;
    label.append(input, " " + value);
    byId(target).append(label);
    }
  }
}
showCompany();
prepareProfile().catch((error) => { byId("company-open").disabled = true; console.warn(error.message); });
loadNotices();


function showQualification(review) {
  const issues = review.issues.filter((item) => item.type === "eligibility");
  const state = review.overall;
  const tone = state === "미충족 항목 있음" ? " fail" : state === "확인한 조건 충족" ? " pass" : "";
  return '<section class="section qualification"><h3>내 업체의 참가자격 <span class="state' + tone + '">' +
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
