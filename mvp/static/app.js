"use strict";

const byId = (id) => document.getElementById(id);
const escape = (value) => String(value ?? "").replace(/[&<>"']/g, (char) =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[char]);
const number = new Intl.NumberFormat("ko-KR");
const money = (amount) => amount == null ? "미확인" : number.format(amount) + "원";
const dateTime = (date) => date ? escape(date.replace("T", " ").slice(0, 16)) : "미확인";
const sources = {g2b: "나라장터", eat: "학교급식"};
let company = {name: "", region: "", locality: "", certificates: [], credentials_confirmed: false};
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
  byId("company-label").textContent = [company.name, company.region, company.locality].filter(Boolean).join(" · ") || "업체 정보 미입력";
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

function showReview(review) {
  const n = review.notice, f = review.forecast, url = safeUrl(n.notice_url);
  const now = new Date();
  const closed = n.bid_closes_at && new Date(n.bid_closes_at + "+09:00") < now;
  const range = f.center == null ? "산출 보류" : money(f.lower) + " ~ " + money(f.upper) + (f.price_unit ? "/" + f.price_unit : "");
  const reportUrl = "/api/notices/" + n.id + "/report";
  const stateClass = (state) => state.startsWith("미충족") ? " fail" : state === "충족" ? " pass" : "";
  byId("detail").innerHTML =
    '<div class="detail-head">' + badge(n.source) +
    (closed ? '<span class="state">마감된 공고</span>' : '') +
    '<h2>' + escape(n.title) + '</h2><p>' + escape(n.source_notice_no) + ' ' + escape(n.source_notice_order) +
    ' · ' + escape(n.announcing_org_name || n.demand_org_name || "기관 미확인") +
    '</p><p>입찰 마감 ' + dateTime(n.bid_closes_at) + '</p><div class="actions">' +
    '<button id="download-report">검토 보고서 다운로드</button>' +
    (url ? '<a href="' + escape(url) + '" target="_blank" rel="noopener noreferrer">공고 원문 ↗</a>' :
      '<span class="muted">원문 링크 미수집</span>') + '<span id="report-status" aria-live="polite"></span></div></div>' +
    '<div class="section"><h3>참가자격 및 제출 서류 <span class="state' + stateClass(review.overall) +
    '">' + escape(review.overall) + '</span></h3>' + review.checks.map((check) =>
      '<div class="check"><div class="check-top"><strong>' + escape(check.label) + '</strong><span class="state' +
      stateClass(check.state) + '">' + escape(check.state) + '</span></div>' +
      (check.evidence ? '<p>' + escape(check.evidence) + '</p>' : '') +
      '<p class="muted">' + escape(check.note) + '</p></div>').join("") + '</div>' +
    '<div class="section document-section"><h3>저장된 공고문 근거</h3><p class="caption">' +
    (n.source === "eat" ? '학교급식 공고문을 등록할 때는 공고번호가 일치하는 파일을 첨부하세요.' : '수집된 근거를 표시합니다. 미수집 공고의 공식 첨부를 등록할 수 있습니다.') +
    '</p><div class="document-actions"><label class="sr" for="document-file">공고문 파일</label>' +
    '<input type="file" id="document-file" accept=".hwp,.hwpx,.pdf,.docx,.txt">' +
    '<button id="analyze-document">근거 수집·저장</button></div><div id="document-result" aria-live="polite"></div></div>' +
    '<div class="section"><h3>투찰가와 경쟁도</h3><div class="metrics">' +
    metric("투찰가 참고 범위", range, "과거 가격 표본 " + f.price_samples + "건") +
    metric(f.reference_label, money(f.reference_amount), f.price_basis_evidence) +
    metric("예상 경쟁도", f.competition || "산출 보류", f.competitors == null ?
      "과거 표본 " + f.competition_samples + "건" : "참가·투찰 수 중앙값 " + f.competitors + "건") +
    '</div><p class="caption">' + escape(f.message) + '</p><p class="caption">비교 기준 ' +
    dateTime(f.cutoff) + ' (' + escape(f.cutoff_basis) + ', 한국시간) · 과거 결과 시점 '+ escape(f.availability_basis) +'</p></div>';
  if (review.evidence) byId("document-result").innerHTML = showDocumentAnalysis(review.evidence);
  else byId("document-result").textContent = "아직 저장된 공고문 근거가 없습니다.";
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
byId("company-open").addEventListener("click", () => {
  byId("company-name").value = company.name;
  byId("region").value = company.region;
  byId("locality").value = company.locality;
  byId("confirmed").checked = company.credentials_confirmed;
  for (const input of byId("certificates").querySelectorAll("input")) {
    input.checked = company.certificates.includes(input.value);
  }
  byId("company").showModal();
});
byId("company-close").addEventListener("click", () => byId("company").close());
byId("company-form").addEventListener("submit", (event) => {
  event.preventDefault();
  company = {name: byId("company-name").value.trim(), region: byId("region").value, locality: byId("locality").value.trim(),
    certificates: [...byId("certificates").querySelectorAll("input:checked")].map((input) => input.value),
    credentials_confirmed: byId("confirmed").checked};
  localStorage.setItem("bid-company", JSON.stringify(company));
  showCompany();
  byId("company").close();
  if (active !== null) selectNotice(active);
});
async function prepareProfile() {
  const meta = await (await api("/api/meta")).json();
  for (const region of meta.regions) byId("region").add(new Option(region, region));
  for (const value of meta.certificates) {
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = value;
    label.append(input, " " + value);
    byId("certificates").append(label);
  }
}
showCompany();
prepareProfile().catch((error) => { byId("company-open").disabled = true; console.warn(error.message); });
loadNotices();


function showDocumentAnalysis(result) {
  const groups = {eligibility: "참가자격", documents: "필수 제출서류"};
  const title = "수집 단계에서 저장한 근거 · " + dateTime(result.extracted_at);
  return '<p class="caption">' + escape(title) +
    (result.message ? ' · ' + escape(result.message) : '') + '</p>' +
    (result.truncated ? '<p class="caption">분석 분량 제한으로 일부 원문이 포함되지 않았습니다.</p>' : '') +
    (result.skipped.length ? '<p class="caption">읽지 못한 첨부 ' + escape(result.skipped.join(", ")) + '</p>' : '') +
    Object.entries(groups).map(([type, header]) => {
      const items = result.items.filter((item) => item.type === type);
      return '<h4>' + escape(header) + '</h4>' + (items.length ? items.map((item) => {
        const url = safeUrl(item.url);
        const source = [item.file, item.location, item.section].filter(Boolean).map(escape).join(" · ");
        return '<div class="doc-item"><blockquote>' + escape(item.quote) +
          '</blockquote><small>' + (url ? '<a target="_blank" rel="noopener noreferrer" href="' + escape(url) +
          '">' + source + '</a>' : source) + '</small></div>';
      }).join("") : '<p class="muted">이 유형에서 확인된 근거 문구가 없습니다.</p>');
    }).join("");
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
      output.innerHTML = showDocumentAnalysis(await response.json());
    } catch (error) {
      output.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
}
