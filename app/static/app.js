/* LabTracker Frontend — zero-dependency interactive SPA + SVG trend charts */

const state = {
  user: null,
  csrfToken: null,
  dashboard: null,
  uploads: [],
  users: [],
  view: "overview",
  overviewFilter: "all",
  overviewSearch: "",
  selectedPanel: "ALL",
  showAllCharts: false,
  glossarySearch: "",
  stagedUpload: null, // { filename, staging_id, lab_date, rows, raw_text_preview, warning }
};

const $ = (id) => document.getElementById(id);

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showToast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), 3200);
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.csrfToken && options.method && options.method !== "GET") {
    headers["X-CSRF-Token"] = state.csrfToken;
  }
  if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(path, { ...options, headers, credentials: "same-origin" });
  const isJson = (res.headers.get("content-type") || "").includes("application/json");
  const data = isJson ? await res.json() : null;
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    if (data && typeof data.detail === "string") {
      msg = data.detail;
    } else if (data && Array.isArray(data.detail) && data.detail.length) {
      msg = data.detail.map((d) => `${(d.loc || []).slice(-2).join(".")}: ${d.msg}`).join("; ");
    }
    const err = new Error(msg);
    err.status = res.status;
    throw err;
  }
  return data;
}

/* ---------- Auth & Bootstrap ---------- */

async function bootstrap() {
  try {
    const me = await api("/api/auth/me");
    if (!me.authenticated) {
      showAuthView();
      return;
    }
    state.user = me.user;
    state.csrfToken = me.csrf_token;
    await enterApp();
  } catch (err) {
    showAuthView();
  }
}

function showAuthView() {
  $("shell-view").classList.add("hidden");
  $("auth-view").classList.remove("hidden");
  $("login-username").focus();
}

async function enterApp() {
  $("auth-view").classList.add("hidden");
  $("shell-view").classList.remove("hidden");
  $("sidebar-display-name").textContent = state.user.display_name;
  $("sidebar-username").textContent = `@${state.user.username}`;
  $("nav-users").classList.toggle("hidden", !state.user.is_admin);
  await refreshDashboard();
  renderView();
}

async function refreshDashboard() {
  state.dashboard = await api("/api/dashboard");
}

/* ---------- SVG Trend Chart Engine ---------- */

function statusBadge(status) {
  const s = status || "-";
  const cls =
    s === "High" ? "badge-high" :
    s === "Low" ? "badge-low" :
    s === "Abnormal" ? "badge-abnormal" :
    s === "Normal" ? "badge-normal" : "badge-neutral";
  return `<span class="badge ${cls}">${esc(s)}</span>`;
}

function trendLabel(arrow) {
  if (arrow === "up") return "↑ Up";
  if (arrow === "down") return "↓ Down";
  if (arrow === "flat") return "→ Flat";
  return "—";
}

function buildTrendSvg(test, opts = {}) {
  const width = opts.width || 340;
  const height = opts.height || 148;
  const pad = { top: 14, right: 16, bottom: 26, left: 42 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  const points = test.history.filter((h) => typeof h.value_numeric === "number");
  if (points.length === 0) {
    return `<div class="muted small" style="padding:18px 0;">Qualitative result — no numeric trend graph.</div>`;
  }

  const latest = points[points.length - 1];
  const refLow = latest.ref_low;
  const refHigh = latest.ref_high;

  const vals = points.map((p) => p.value_numeric);
  const allY = [...vals];
  if (typeof refLow === "number") allY.push(refLow);
  if (typeof refHigh === "number") allY.push(refHigh);

  let yMin = Math.min(...allY);
  let yMax = Math.max(...allY);
  const span = yMax - yMin || Math.abs(yMax) * 0.2 || 10;
  yMin = Math.max(0, yMin - span * 0.18);
  yMax = yMax + span * 0.18;

  const xFor = (i) =>
    points.length === 1 ? pad.left + plotW / 2 : pad.left + (i / (points.length - 1)) * plotW;
  const yFor = (v) => pad.top + plotH - ((v - yMin) / (yMax - yMin)) * plotH;

  // Shaded reference band
  let refBand = "";
  let refLines = "";
  if (typeof refLow === "number" || typeof refHigh === "number") {
    const lo = typeof refLow === "number" ? refLow : yMin;
    const hi = typeof refHigh === "number" ? refHigh : yMax;
    const bandTop = yFor(Math.min(hi, yMax));
    const bandBottom = yFor(Math.max(lo, yMin));
    refBand = `<rect x="${pad.left}" y="${bandTop.toFixed(1)}" width="${plotW}" height="${Math.max(0, bandBottom - bandTop).toFixed(1)}" fill="#15803d" fill-opacity="0.10" />`;
    if (typeof refLow === "number") {
      const y = yFor(refLow).toFixed(1);
      refLines += `<line x1="${pad.left}" y1="${y}" x2="${pad.left + plotW}" y2="${y}" stroke="#b91c1c" stroke-opacity="0.55" stroke-dasharray="4 3" stroke-width="1" />`;
    }
    if (typeof refHigh === "number") {
      const y = yFor(refHigh).toFixed(1);
      refLines += `<line x1="${pad.left}" y1="${y}" x2="${pad.left + plotW}" y2="${y}" stroke="#b91c1c" stroke-opacity="0.55" stroke-dasharray="4 3" stroke-width="1" />`;
    }
  }

  // Horizontal gridlines (3 ticks)
  let grid = "";
  for (let i = 0; i <= 2; i++) {
    const v = yMin + ((yMax - yMin) * i) / 2;
    const y = yFor(v).toFixed(1);
    const label = Math.abs(v) >= 100 ? Math.round(v) : Number(v.toFixed(1));
    grid += `<line x1="${pad.left}" y1="${y}" x2="${pad.left + plotW}" y2="${y}" stroke="#e3e1da" stroke-width="1" />`;
    grid += `<text x="${pad.left - 6}" y="${Number(y) + 3}" text-anchor="end" fill="#72808d" font-size="10" font-family="IBM Plex Mono, monospace">${label}</text>`;
  }

  // Polyline
  const polyCoords = points.map((p, i) => `${xFor(i).toFixed(1)},${yFor(p.value_numeric).toFixed(1)}`).join(" ");
  const lineEl =
    points.length > 1
      ? `<polyline fill="none" stroke="#0f766e" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" points="${polyCoords}" />`
      : "";

  // X-axis labels (first, middle if >=4, last)
  const labelIndices = new Set([0, points.length - 1]);
  if (points.length >= 4) labelIndices.add(Math.floor(points.length / 2));
  let xLabels = "";
  points.forEach((p, i) => {
    if (!labelIndices.has(i)) return;
    const anchor = i === 0 ? "start" : i === points.length - 1 ? "end" : "middle";
    xLabels += `<text x="${xFor(i).toFixed(1)}" y="${height - 6}" text-anchor="${anchor}" fill="#72808d" font-size="10" font-family="IBM Plex Mono, monospace">${esc(p.date.slice(0, 7))}</text>`;
  });

  // Dots with hover data attributes
  const dots = points
    .map((p, i) => {
      const off = p.status === "High" || p.status === "Low" || p.status === "Abnormal";
      const fill = off ? "#b91c1c" : "#0f766e";
      const r = off ? 4.5 : 3.5;
      const tip = `${p.date} · ${p.value} ${p.unit || ""} (${p.status})${p.ref_range ? ` · Ref ${p.ref_range}` : ""}`;
      return `<circle cx="${xFor(i).toFixed(1)}" cy="${yFor(p.value_numeric).toFixed(1)}" r="${r}" fill="${fill}" stroke="#ffffff" stroke-width="1.5" class="chart-dot" data-tip="${esc(tip)}" />`;
    })
    .join("");

  return `
    <svg class="chart-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(test.test_name)} trend chart">
      ${grid}
      ${refBand}
      ${refLines}
      ${lineEl}
      ${dots}
      ${xLabels}
    </svg>
  `;
}

function renderChartCard(test) {
  const latest = test.latest;
  return `
    <article class="chart-box" data-open-test="${esc(test.test_name)}">
      <div class="chart-box-head">
        <div>
          <div class="chart-box-title">${esc(test.test_name)}</div>
          <div class="chart-box-reading">
            <strong class="${test.is_flagged ? "cell-flag" : ""}">${esc(latest.value)} ${esc(latest.unit)}</strong>
            <span class="muted small">${latest.ref_range ? `Ref ${esc(latest.ref_range)}` : ""}</span>
          </div>
        </div>
        ${statusBadge(latest.status)}
      </div>
      ${buildTrendSvg(test)}
    </article>
  `;
}

/* ---------- Views ---------- */

function setHeader(title, subtitle) {
  $("page-title").textContent = title;
  $("page-subtitle").textContent = subtitle || "";
}

function renderView() {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === state.view);
  });

  if (state.view === "overview") renderOverview();
  else if (state.view === "panels") renderPanels();
  else if (state.view === "upload") renderUpload();
  else if (state.view === "conclusion") renderConclusion();
  else if (state.view === "glossary") renderGlossary();
  else if (state.view === "users") renderUsers();
}

function renderOverview() {
  const d = state.dashboard;
  const dates = d.lab_dates_on_file;
  const spanText = dates.length
    ? `${dates.length} lab date${dates.length === 1 ? "" : "s"} on file (${dates[0]} to ${dates[dates.length - 1]})`
    : "No lab results uploaded yet";
  setHeader("Overview", `${d.patient} · ${spanText}`);

  if (d.test_count === 0) {
    $("main-content").innerHTML = `
      <section class="sheet empty-state">
        <h2>No lab results on file yet</h2>
        <p class="muted" style="max-width:46ch;">Upload a lab report PDF (password-protected or plain), import an existing lab-tracker Excel workbook, or enter your first panel manually.</p>
        <button class="btn btn-primary" data-go-upload="1">Upload your first lab report</button>
      </section>
    `;
    return;
  }

  const latestDate = dates[dates.length - 1] || "—";
  const watchCharts = d.tests.filter((t) => t.has_chart && (t.is_flagged || t.ever_off_range));

  const filteredTests = d.tests.filter((t) => {
    if (state.overviewFilter === "flagged" && !t.is_flagged) return false;
    if (state.overviewFilter === "normal" && t.is_flagged) return false;
    if (state.overviewSearch) {
      const q = state.overviewSearch.toLowerCase();
      return t.test_name.toLowerCase().includes(q) || t.category.toLowerCase().includes(q);
    }
    return true;
  });

  $("main-content").innerHTML = `
    <section class="summary-strip" aria-label="Record summary">
      <div class="summary-cell">
        <span class="summary-label">Currently flagged</span>
        <span class="summary-value ${d.flagged_count > 0 ? "is-flag" : "is-ok"}">${d.flagged_count}</span>
      </div>
      <div class="summary-cell">
        <span class="summary-label">Tests tracked</span>
        <span class="summary-value">${d.test_count}</span>
      </div>
      <div class="summary-cell">
        <span class="summary-label">Lab dates</span>
        <span class="summary-value">${dates.length}</span>
      </div>
      <div class="summary-cell">
        <span class="summary-label">Latest draw</span>
        <span class="summary-value mono" style="font-size:18px;padding-top:3px;">${esc(latestDate)}</span>
      </div>
    </section>

    ${watchCharts.length ? `
      <section class="sheet">
        <div class="sheet-header">
          <div>
            <h2>Flagged &amp; trending markers</h2>
            <p class="muted small">Markers that are currently or have previously been outside the reference range. Click any graph for full history.</p>
          </div>
          <button class="btn btn-ghost btn-sm" data-nav="panels">View all panels</button>
        </div>
        <div class="chart-grid">
          ${watchCharts.map(renderChartCard).join("")}
        </div>
      </section>
    ` : ""}

    <section class="sheet">
      <div class="sheet-header">
        <div>
          <h2>At a glance</h2>
          <p class="muted small">Flagged markers float to the top. Click any row to inspect its trend and plain-language notes.</p>
        </div>
        <div class="toolbar">
          <input type="search" id="overview-search" placeholder="Filter tests or panels..." value="${esc(state.overviewSearch)}" />
          <div class="pill-bar">
            <button class="pill ${state.overviewFilter === "all" ? "active" : ""}" data-ov-filter="all">All (${d.test_count})</button>
            <button class="pill ${state.overviewFilter === "flagged" ? "active" : ""}" data-ov-filter="flagged">Flagged (${d.flagged_count})</button>
            <button class="pill ${state.overviewFilter === "normal" ? "active" : ""}" data-ov-filter="normal">In Range</button>
          </div>
        </div>
      </div>

      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>Test</th>
              <th>Panel</th>
              <th>Latest Value</th>
              <th>Reference</th>
              <th>As Of</th>
              <th>Trend</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            ${filteredTests.map((t) => `
              <tr class="clickable" data-open-test="${esc(t.test_name)}">
                <td><strong>${esc(t.test_name)}</strong></td>
                <td class="muted">${esc(t.category)}</td>
                <td class="mono ${t.is_flagged ? "cell-flag" : ""}">${esc(t.latest.value)} ${esc(t.latest.unit)}</td>
                <td class="mono muted">${esc(t.latest.ref_range || "—")}</td>
                <td class="mono muted">${esc(t.latest.date || "—")}</td>
                <td class="small">${trendLabel(t.arrow)}</td>
                <td>${statusBadge(t.latest.status)}</td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>
    </section>
  `;
}

function renderPanels() {
  const d = state.dashboard;
  setHeader("Panels & Graphs", "Grouped by clinical panel with shaded reference bands and date-by-date comparisons.");

  if (!d.panels.length) {
    $("main-content").innerHTML = `<section class="sheet empty-state"><h2>No panels yet</h2><p class="muted">Upload lab results to generate panel graphs.</p></section>`;
    return;
  }

  const visiblePanels =
    state.selectedPanel === "ALL"
      ? d.panels
      : d.panels.filter((p) => p.category === state.selectedPanel);

  $("main-content").innerHTML = `
    <div class="sheet-header">
      <div class="pill-bar">
        <button class="pill ${state.selectedPanel === "ALL" ? "active" : ""}" data-panel-cat="ALL">All panels</button>
        ${d.panels.map((p) => `
          <button class="pill ${state.selectedPanel === p.category ? "active" : ""}" data-panel-cat="${esc(p.category)}">
            ${p.flagged_count > 0 ? `<span class="pill-dot"></span>` : ""}
            ${esc(p.category)} (${p.test_count})
          </button>
        `).join("")}
      </div>
      <label class="small muted" style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
        <input type="checkbox" id="toggle-all-charts" ${state.showAllCharts ? "checked" : ""} />
        Show graphs for normal-only tests too
      </label>
    </div>

    ${visiblePanels.map((panel) => {
      const charted = panel.tests.filter((t) => t.has_chart && (state.showAllCharts || t.is_flagged || t.ever_off_range));
      const dates = panel.dates.slice(-6);
      const flaggedOrEver = panel.tests.filter((t) => t.is_flagged || t.ever_off_range);
      return `
        <section class="sheet">
          <div class="sheet-header">
            <div>
              <h2>${esc(panel.category)}</h2>
              <p class="muted small">
                ${panel.flagged_count > 0
                  ? `${panel.flagged_count} of ${panel.test_count} tests currently out of range.`
                  : `All ${panel.test_count} tests in this panel are currently within range.`}
              </p>
            </div>
          </div>

          ${flaggedOrEver.length ? `
            <ul style="margin:0;padding-left:18px;display:flex;flex-direction:column;gap:5px;" class="small">
              ${flaggedOrEver.map((t) => `
                <li><strong>${esc(t.test_name)}:</strong> ${esc(t.conclusion || "")} <span class="muted">${esc(t.trend || "")}</span></li>
              `).join("")}
            </ul>
          ` : ""}

          ${charted.length ? `<div class="chart-grid">${charted.map(renderChartCard).join("")}</div>` : ""}

          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Test</th>
                  <th>Reference</th>
                  ${dates.map((dt) => `<th class="mono">${esc(dt)}</th>`).join("")}
                  <th>Trend</th>
                </tr>
              </thead>
              <tbody>
                ${panel.tests.map((t) => {
                  const byDate = Object.fromEntries(t.history.map((h) => [h.date, h]));
                  return `
                    <tr class="clickable" data-open-test="${esc(t.test_name)}">
                      <td><strong>${esc(t.test_name)}</strong> <span class="muted small">${t.latest.unit ? `(${esc(t.latest.unit)})` : ""}</span></td>
                      <td class="mono muted">${esc(t.latest.ref_range || "—")}</td>
                      ${dates.map((dt) => {
                        const r = byDate[dt];
                        if (!r) return `<td class="mono muted">—</td>`;
                        const off = r.status === "High" || r.status === "Low" || r.status === "Abnormal";
                        const suffix = r.status === "High" ? " H" : r.status === "Low" ? " L" : r.status === "Abnormal" ? " *" : "";
                        return `<td class="mono ${off ? "cell-flag" : ""}">${esc(r.value)}${suffix}</td>`;
                      }).join("")}
                      <td class="small">${trendLabel(t.arrow)}</td>
                    </tr>
                  `;
                }).join("")}
              </tbody>
            </table>
          </div>
        </section>
      `;
    }).join("")}
  `;
}

async function renderUpload() {
  setHeader("Upload Labs", "Upload a lab report PDF (plain or password-protected), import a lab-tracker .xlsx/.json file, or enter results manually.");

  try {
    const res = await api("/api/uploads");
    state.uploads = res.uploads || [];
  } catch (_) {
    state.uploads = [];
  }

  const staged = state.stagedUpload;

  $("main-content").innerHTML = `
    <section class="sheet">
      <div class="sheet-header">
        <div>
          <h2>Import lab report</h2>
          <p class="muted small">Original files are archived privately to your account. Extracted rows can be reviewed and edited before saving.</p>
        </div>
        <button class="btn btn-ghost btn-sm" id="manual-entry-btn">Start manual entry</button>
      </div>

      <div class="dropzone" id="dropzone">
        <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" style="color:var(--accent);">
          <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/>
        </svg>
        <div>
          <strong>Drop a PDF, scanned image, .xlsx, or .json file here</strong>
          <p class="muted small">Deterministic local extraction: text-layer PDF, encrypted portal PDF, or local Tesseract OCR for scans &amp; photos. Zero AI.</p>
        </div>
        <input type="file" id="file-input" accept=".pdf,.png,.jpg,.jpeg,.webp,.tif,.tiff,.xlsx,.xlsm,.json" class="hidden" />
        <button type="button" class="btn btn-ghost" id="pick-file-btn">Choose file</button>
      </div>

      <div class="upload-controls">
        <div class="field">
          <label for="pdf-password">PDF password (optional — only if your portal export is encrypted)</label>
          <input id="pdf-password" type="password" placeholder="e.g. YYYYMMDD date of birth" autocomplete="off" />
        </div>
        <button type="button" class="btn btn-primary" id="parse-file-btn" disabled>Extract results</button>
      </div>
      <label class="small muted" style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
        <input type="checkbox" id="force-ocr-check" />
        Force local OCR (use if a PDF has broken/garbled embedded text)
      </label>
      <div id="upload-status" class="small muted"></div>
      <div id="upload-error" class="form-error hidden"></div>
    </section>

    ${staged ? renderStagedEditor(staged) : ""}

    <section class="sheet">
      <div class="sheet-header">
        <h2>Archived uploads</h2>
        <span class="muted small">${state.uploads.length} file${state.uploads.length === 1 ? "" : "s"} archived</span>
      </div>
      ${state.uploads.length === 0
        ? `<p class="muted small">No files archived yet.</p>`
        : `
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Lab Date</th><th>File</th><th>Rows Imported</th><th>Uploaded</th><th></th></tr></thead>
              <tbody>
                ${state.uploads.map((u) => `
                  <tr>
                    <td class="mono">${esc(u.lab_date)}</td>
                    <td><strong>${esc(u.filename)}</strong></td>
                    <td class="mono">${u.rows_imported}</td>
                    <td class="mono muted small">${esc(u.uploaded_at.slice(0, 10))}</td>
                    <td style="text-align:right;"><a class="btn btn-ghost btn-sm" href="/api/uploads/${u.id}/download">Download</a></td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        `}
    </section>
  `;

  wireUploadHandlers();
}

function renderStagedEditor(staged) {
  const metaParts = [];
  if (staged.extraction_method) metaParts.push(`Method: ${staged.extraction_method}`);
  if (staged.pages_processed) metaParts.push(`${staged.pages_processed} page${staged.pages_processed === 1 ? "" : "s"}`);
  if (typeof staged.ocr_avg_confidence === "number") metaParts.push(`OCR confidence: ${staged.ocr_avg_confidence}%`);
  if (staged.lab_order_id) metaParts.push(`Lab ID: ${staged.lab_order_id}`);

  return `
    <section class="sheet" id="review-sheet">
      <div class="sheet-header">
        <div>
          <h2>Review &amp; confirm results</h2>
          <p class="muted small">${metaParts.length ? esc(metaParts.join(" · ")) : "Verify the draw date and values below before saving to your lab history."}</p>
        </div>
        <div class="toolbar">
          <button class="btn btn-ghost btn-sm" id="add-staged-row">+ Add row</button>
          <button class="btn btn-ghost btn-sm" id="discard-staged">Discard</button>
          <button class="btn btn-primary btn-sm" id="commit-staged">Save ${staged.rows.length} row${staged.rows.length === 1 ? "" : "s"}</button>
        </div>
      </div>

      ${staged.duplicate_upload ? `
        <div class="form-error" style="background:var(--warn-soft);border-color:#fde68a;color:var(--warn);">
          Possible duplicate report: Lab ID <strong>${esc(staged.lab_order_id)}</strong> was already imported on ${esc(staged.duplicate_upload.lab_date)} (${esc(staged.duplicate_upload.filename)}). Saving will update existing rows for the same date/test rather than duplicating them.
        </div>
      ` : ""}

      ${staged.warning ? `<div class="form-error" style="background:var(--warn-soft);border-color:#fde68a;color:var(--warn);">${esc(staged.warning)}</div>` : ""}

      <div style="display:grid;grid-template-columns:200px 1fr;gap:12px;">
        <div class="field">
          <label for="staged-date">Lab draw date</label>
          <input id="staged-date" type="date" value="${esc(staged.lab_date || new Date().toISOString().slice(0, 10))}" required />
        </div>
        <div class="field">
          <label for="staged-source">Source file label</label>
          <input id="staged-source" type="text" value="${esc(staged.filename || "Manual Entry")}" />
        </div>
      </div>

      <div class="table-wrap">
        <table class="data-table edit-table">
          <thead>
            <tr>
              <th style="min-width:190px;">Test Name</th>
              <th style="width:110px;">Value</th>
              <th style="width:105px;">Unit</th>
              <th style="width:125px;">Ref Range</th>
              <th style="width:110px;">Flag</th>
              <th style="width:44px;"></th>
            </tr>
          </thead>
          <tbody id="staged-rows-body">
            ${staged.rows.map((r, i) => `
              <tr data-row-idx="${i}">
                <td><input type="text" data-field="test_name" value="${esc(r.test_name)}" placeholder="e.g. LDL Cholesterol" /></td>
                <td><input type="text" data-field="value" value="${esc(r.value)}" placeholder="e.g. 124" /></td>
                <td><input type="text" data-field="unit" value="${esc(r.unit)}" placeholder="mg/dL" /></td>
                <td><input type="text" data-field="ref_range" value="${esc(r.ref_range)}" placeholder="<100" /></td>
                <td>
                  <select data-field="flag">
                    <option value="" ${!r.flag ? "selected" : ""}>Auto</option>
                    <option value="Normal" ${r.flag === "Normal" ? "selected" : ""}>Normal</option>
                    <option value="High" ${r.flag === "High" ? "selected" : ""}>High</option>
                    <option value="Low" ${r.flag === "Low" ? "selected" : ""}>Low</option>
                    <option value="Abnormal" ${r.flag === "Abnormal" ? "selected" : ""}>Abnormal</option>
                  </select>
                </td>
                <td><button type="button" class="icon-btn" data-del-row="${i}" aria-label="Remove row">×</button></td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>

      ${staged.unmatched_lines && staged.unmatched_lines.length ? `
        <details>
          <summary class="small muted" style="cursor:pointer;">Unmatched lines with numbers (${staged.unmatched_lines.length}) — inspect if any test was skipped</summary>
          <pre class="raw-preview" style="margin-top:8px;">${esc(staged.unmatched_lines.join("\n"))}</pre>
        </details>
      ` : ""}

      ${staged.raw_text_preview ? `
        <details>
          <summary class="small muted" style="cursor:pointer;">Inspect extracted layout text</summary>
          <pre class="raw-preview" style="margin-top:8px;">${esc(staged.raw_text_preview)}</pre>
        </details>
      ` : ""}
    </section>
  `;
}

function wireUploadHandlers() {
  let selectedFile = null;
  const fileInput = $("file-input");
  const parseBtn = $("parse-file-btn");
  const statusEl = $("upload-status");
  const errEl = $("upload-error");
  const dropzone = $("dropzone");

  const setFile = (f) => {
    selectedFile = f;
    parseBtn.disabled = !f;
    statusEl.textContent = f ? `Selected: ${f.name} (${(f.size / 1024).toFixed(1)} KB)` : "";
    errEl.classList.add("hidden");
  };

  $("pick-file-btn").onclick = () => fileInput.click();
  fileInput.onchange = () => { if (fileInput.files[0]) setFile(fileInput.files[0]); };

  dropzone.ondragover = (e) => { e.preventDefault(); dropzone.classList.add("dragover"); };
  dropzone.ondragleave = () => dropzone.classList.remove("dragover");
  dropzone.ondrop = (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    if (e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]);
  };

  parseBtn.onclick = async () => {
    if (!selectedFile) return;
    parseBtn.disabled = true;
    parseBtn.textContent = "Extracting...";
    errEl.classList.add("hidden");
    try {
      const fd = new FormData();
      fd.append("file", selectedFile);
      const pwd = $("pdf-password").value;
      if (pwd) fd.append("password", pwd);
      if ($("force-ocr-check").checked) fd.append("force_ocr", "true");
      const res = await api("/api/labs/parse", { method: "POST", body: fd });
      state.stagedUpload = {
        filename: res.filename,
        staging_id: res.staging_id,
        lab_date: res.detected_date || new Date().toISOString().slice(0, 10),
        lab_order_id: res.lab_order_id || "",
        extraction_method: res.extraction_method || "",
        pages_processed: res.pages_processed || 0,
        ocr_avg_confidence: res.ocr_avg_confidence,
        duplicate_upload: res.duplicate_upload || null,
        unmatched_lines: res.unmatched_lines || [],
        rows: res.rows.length ? res.rows : [{ test_name: "", value: "", unit: "", ref_range: "", flag: "" }],
        raw_text_preview: res.raw_text_preview || "",
        warning: res.warning || (res.rows.length === 0 ? "No structured rows were auto-detected. Use the extracted layout text below to enter rows manually." : ""),
      };
      renderUpload();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
      parseBtn.disabled = false;
      parseBtn.textContent = "Extract results";
    }
  };

  $("manual-entry-btn").onclick = () => {
    state.stagedUpload = {
      filename: "Manual Entry",
      staging_id: null,
      lab_date: new Date().toISOString().slice(0, 10),
      rows: [
        { test_name: "Total Cholesterol", value: "", unit: "mg/dL", ref_range: "<200", flag: "" },
        { test_name: "LDL Cholesterol", value: "", unit: "mg/dL", ref_range: "<100", flag: "" },
      ],
      raw_text_preview: "",
      warning: "",
    };
    renderUpload();
  };

  if (!state.stagedUpload) return;

  const syncStagedFromDom = () => {
    const tbody = $("staged-rows-body");
    if (!tbody) return;
    state.stagedUpload.lab_date = $("staged-date").value;
    state.stagedUpload.filename = $("staged-source").value;
    const rows = [];
    tbody.querySelectorAll("tr").forEach((tr) => {
      const r = {};
      tr.querySelectorAll("[data-field]").forEach((el) => { r[el.dataset.field] = el.value; });
      const orig = state.stagedUpload.rows[Number(tr.dataset.rowIdx)];
      if (orig && orig.date) r.date = orig.date;
      rows.push(r);
    });
    state.stagedUpload.rows = rows;
  };

  $("add-staged-row").onclick = () => {
    syncStagedFromDom();
    state.stagedUpload.rows.push({ test_name: "", value: "", unit: "", ref_range: "", flag: "" });
    renderUpload();
  };

  $("discard-staged").onclick = () => {
    state.stagedUpload = null;
    renderUpload();
  };

  $("staged-rows-body").onclick = (e) => {
    const del = e.target.closest("[data-del-row]");
    if (!del) return;
    syncStagedFromDom();
    state.stagedUpload.rows.splice(Number(del.dataset.delRow), 1);
    renderUpload();
  };

  $("commit-staged").onclick = async () => {
    syncStagedFromDom();
    const cleaned = state.stagedUpload.rows
      .filter((r) => r.test_name.trim() && r.value.trim())
      .map((r) => {
        const num = Number(r.value.replace(/[<>≤≥,\s]/g, ""));
        return {
          date: r.date || null,
          test_name: r.test_name.trim(),
          value: r.value.trim(),
          value_numeric: Number.isFinite(num) && r.value.match(/\d/) ? num : null,
          unit: r.unit.trim(),
          ref_range: r.ref_range.trim(),
          flag: r.flag.trim(),
        };
      });
    if (!cleaned.length) {
      showToast("Add at least one test name and value before saving.");
      return;
    }
    try {
      const res = await api("/api/labs/commit", {
        method: "POST",
        body: JSON.stringify({
          lab_date: state.stagedUpload.lab_date,
          source_file: state.stagedUpload.filename,
          lab_order_id: state.stagedUpload.lab_order_id || "",
          staging_id: state.stagedUpload.staging_id,
          rows: cleaned,
        }),
      });
      state.stagedUpload = null;
      await refreshDashboard();
      showToast(`Saved ${res.added} new and ${res.updated} updated reading(s).`);
      state.view = "overview";
      renderView();
    } catch (err) {
      showToast(err.message);
    }
  };
}

function renderConclusion() {
  const c = state.dashboard.overall_conclusion;
  setHeader("Overall Conclusion", "Data-driven lifestyle guidance synthesized from your most recent flagged markers.");

  if (!c.major_findings.length && !c.minor_notes.length) {
    $("main-content").innerHTML = `
      <section class="sheet">
        <h2>All tracked markers are within range</h2>
        <p class="muted">Every test currently on file is within its reference range. Keep up routine checkups and balanced daily habits.</p>
        <p class="disclaimer">${esc(c.disclaimer)}</p>
      </section>
    `;
    return;
  }

  $("main-content").innerHTML = `
    <section class="sheet">
      ${c.major_findings.map((f) => `
        <div class="finding-block">
          <h2>${esc(f.title)}</h2>
          <div class="finding-columns">
            <div>
              <h3>Steps moving forward</h3>
              <ul>${f.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>
            </div>
            <div>
              <h3>Diet</h3>
              <ul>${f.diet.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>
            </div>
            <div>
              <h3>Habits to build</h3>
              <ul>${f.habits.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>
            </div>
          </div>
        </div>
      `).join("")}

      ${c.minor_notes.length ? `
        <div class="finding-block">
          <h2>Other minor findings</h2>
          <ul style="margin:0;padding-left:18px;color:var(--ink-secondary);display:flex;flex-direction:column;gap:6px;">
            ${c.minor_notes.map((n) => `<li>${esc(n)}</li>`).join("")}
          </ul>
        </div>
      ` : ""}

      ${c.general_habits.length ? `
        <div class="finding-block">
          <h2>General habits worth keeping</h2>
          <ul style="margin:0;padding-left:18px;color:var(--ink-secondary);display:flex;flex-direction:column;gap:6px;">
            ${c.general_habits.map((h) => `<li>${esc(h)}</li>`).join("")}
          </ul>
        </div>
      ` : ""}

      <p class="disclaimer">${esc(c.disclaimer)}</p>
    </section>
  `;
}

function renderGlossary() {
  const d = state.dashboard;
  setHeader("About These Tests", "Plain-language reference for every marker on your record.");

  const q = state.glossarySearch.toLowerCase();
  const panels = d.panels
    .map((p) => ({
      ...p,
      tests: p.tests.filter(
        (t) =>
          !q ||
          t.test_name.toLowerCase().includes(q) ||
          (t.description && t.description.about.toLowerCase().includes(q))
      ),
    }))
    .filter((p) => p.tests.length > 0);

  $("main-content").innerHTML = `
    <div class="toolbar">
      <input type="search" id="glossary-search" placeholder="Search test descriptions..." value="${esc(state.glossarySearch)}" style="min-width:280px;" />
    </div>
    ${panels.map((p) => `
      <section class="sheet">
        <h2>${esc(p.category)}</h2>
        <div>
          ${p.tests.map((t) => `
            <div class="glossary-item">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
                <strong>${esc(t.test_name)}</strong>
                ${statusBadge(t.latest.status)}
              </div>
              ${t.description
                ? `<p class="small">${esc(t.description.about)}</p>
                   ${t.description.watch_for ? `<p class="small muted"><em>Watch for:</em> ${esc(t.description.watch_for)}</p>` : ""}`
                : `<p class="small muted">No plain-language description on file yet.</p>`}
            </div>
          `).join("")}
        </div>
      </section>
    `).join("")}
  `;
}

async function renderUsers() {
  setHeader("Registered Users", "Manage private accounts allowed to sign in and track their own labs.");
  try {
    const res = await api("/api/admin/users");
    state.users = res.users || [];
  } catch (err) {
    showToast(err.message);
    return;
  }

  $("main-content").innerHTML = `
    <section class="sheet">
      <h2>Register a new user</h2>
      <form id="create-user-form" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;align-items:end;">
        <div class="field">
          <label for="new-u-name">Display name</label>
          <input id="new-u-name" type="text" placeholder="e.g. Mom" required />
        </div>
        <div class="field">
          <label for="new-u-user">Username</label>
          <input id="new-u-user" type="text" placeholder="e.g. mom" pattern="[a-zA-Z0-9._-]+" required />
        </div>
        <div class="field">
          <label for="new-u-pass">Initial password</label>
          <input id="new-u-pass" type="password" minlength="8" placeholder="Min 8 chars" required />
        </div>
        <div class="field">
          <label style="display:inline-flex;align-items:center;gap:6px;padding-bottom:9px;cursor:pointer;">
            <input id="new-u-admin" type="checkbox" /> Admin role
          </label>
        </div>
        <button type="submit" class="btn btn-primary">Create account</button>
      </form>
      <div id="create-user-error" class="form-error hidden"></div>
    </section>

    <section class="sheet">
      <h2>Accounts (${state.users.length})</h2>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>Name</th><th>Username</th><th>Role</th><th>Readings</th><th>Status</th><th></th></tr></thead>
          <tbody>
            ${state.users.map((u) => `
              <tr>
                <td><strong>${esc(u.display_name)}</strong></td>
                <td class="mono muted">@${esc(u.username)}</td>
                <td>${u.is_admin ? `<span class="badge badge-normal">Admin</span>` : `<span class="badge badge-neutral">Member</span>`}</td>
                <td class="mono">${u.reading_count}</td>
                <td>${u.is_active ? `<span class="badge badge-normal">Active</span>` : `<span class="badge badge-high">Disabled</span>`}</td>
                <td style="text-align:right;white-space:nowrap;">
                  ${u.id !== state.user.id ? `
                    <button class="btn btn-ghost btn-sm" data-toggle-user="${u.id}" data-active="${u.is_active ? "0" : "1"}">${u.is_active ? "Disable" : "Enable"}</button>
                    <button class="btn btn-danger btn-sm" data-del-user="${u.id}" data-uname="${esc(u.username)}">Delete</button>
                  ` : `<span class="muted small">Current session</span>`}
                </td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>
    </section>
  `;

  $("create-user-form").onsubmit = async (e) => {
    e.preventDefault();
    const errEl = $("create-user-error");
    errEl.classList.add("hidden");
    try {
      await api("/api/admin/users", {
        method: "POST",
        body: JSON.stringify({
          display_name: $("new-u-name").value.trim(),
          username: $("new-u-user").value.trim(),
          password: $("new-u-pass").value,
          is_admin: $("new-u-admin").checked,
        }),
      });
      showToast("Account created.");
      renderUsers();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  };
}

/* ---------- Test Detail Drawer ---------- */

function openTestDrawer(testName) {
  const test = state.dashboard.tests.find((t) => t.test_name === testName);
  if (!test) return;

  $("drawer-title").textContent = test.test_name;
  $("drawer-category").textContent = test.category;

  $("drawer-body").innerHTML = `
    <div style="display:flex;align-items:baseline;justify-content:space-between;gap:12px;">
      <div class="mono" style="font-size:24px;font-weight:700;">
        <span class="${test.is_flagged ? "cell-flag" : ""}">${esc(test.latest.value)}</span>
        <span class="muted" style="font-size:14px;font-weight:400;">${esc(test.latest.unit)}</span>
      </div>
      ${statusBadge(test.latest.status)}
    </div>

    ${test.conclusion ? `<p class="small"><strong>Summary:</strong> ${esc(test.conclusion)} <span class="muted">${esc(test.trend || "")}</span></p>` : ""}

    <div style="background:var(--surface-subtle);border:1px solid var(--border);border-radius:var(--radius-sm);padding:12px;">
      ${buildTrendSvg(test, { width: 460, height: 185 })}
    </div>

    <div>
      <h3 style="margin-bottom:8px;">All readings (${test.history.length})</h3>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>Date</th><th>Value</th><th>Ref Range</th><th>Status</th><th></th></tr></thead>
          <tbody>
            ${[...test.history].reverse().map((h) => `
              <tr>
                <td class="mono">${esc(h.date)}</td>
                <td class="mono ${h.status !== "Normal" && h.status !== "-" ? "cell-flag" : ""}">${esc(h.value)} ${esc(h.unit)}</td>
                <td class="mono muted">${esc(h.ref_range || "—")}</td>
                <td>${statusBadge(h.status)}</td>
                <td style="text-align:right;">
                  <button class="text-btn danger-text" data-del-reading="${h.id}" data-test-name="${esc(test.test_name)}">Delete</button>
                </td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>
    </div>

    ${test.description ? `
      <div style="border-top:1px solid var(--border);padding-top:14px;display:flex;flex-direction:column;gap:6px;">
        <h3>About this test</h3>
        <p class="small">${esc(test.description.about)}</p>
        ${test.description.watch_for ? `<p class="small muted"><em>Watch for:</em> ${esc(test.description.watch_for)}</p>` : ""}
      </div>
    ` : ""}
  `;

  $("drawer-backdrop").classList.remove("hidden");
  $("test-drawer").classList.remove("hidden");
}

function closeDrawer() {
  $("drawer-backdrop").classList.add("hidden");
  $("test-drawer").classList.add("hidden");
}

/* ---------- Global Event Wiring ---------- */

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = $("login-error");
  const btn = $("login-submit");
  errEl.classList.add("hidden");
  btn.disabled = true;
  btn.textContent = "Signing in...";
  try {
    const res = await api("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({
        username: $("login-username").value.trim(),
        password: $("login-password").value,
      }),
    });
    state.user = res.user;
    state.csrfToken = res.csrf_token;
    $("login-password").value = "";
    await enterApp();
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = "Sign in";
  }
});

$("logout-btn").addEventListener("click", async () => {
  try { await api("/api/auth/logout", { method: "POST" }); } catch (_) {}
  state.user = null;
  state.csrfToken = null;
  state.dashboard = null;
  showAuthView();
});

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.view = btn.dataset.view;
    $("sidebar").classList.remove("open");
    renderView();
  });
});

$("topbar-upload-btn").addEventListener("click", () => {
  state.view = "upload";
  renderView();
});

$("open-nav-btn").addEventListener("click", () => $("sidebar").classList.add("open"));
$("close-nav-btn").addEventListener("click", () => $("sidebar").classList.remove("open"));
$("drawer-close").addEventListener("click", closeDrawer);
$("drawer-backdrop").addEventListener("click", closeDrawer);

// Password modal
const closePwdModal = () => $("password-modal").classList.add("hidden");
$("open-password-btn").addEventListener("click", () => {
  $("pwd-error").classList.add("hidden");
  $("password-form").reset();
  $("password-modal").classList.remove("hidden");
});
$("close-password-btn").addEventListener("click", closePwdModal);
$("cancel-password-btn").addEventListener("click", closePwdModal);
$("password-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = $("pwd-error");
  errEl.classList.add("hidden");
  try {
    await api("/api/auth/change-password", {
      method: "POST",
      body: JSON.stringify({
        current_password: $("pwd-current").value,
        new_password: $("pwd-new").value,
      }),
    });
    closePwdModal();
    showToast("Password updated.");
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  }
});

// Delegated interactions inside main content
$("main-content").addEventListener("click", async (e) => {
  const openTest = e.target.closest("[data-open-test]");
  if (openTest) { openTestDrawer(openTest.dataset.openTest); return; }

  const navBtn = e.target.closest("[data-nav]");
  if (navBtn) { state.view = navBtn.dataset.nav; renderView(); return; }

  const goUp = e.target.closest("[data-go-upload]");
  if (goUp) { state.view = "upload"; renderView(); return; }

  const ovFilter = e.target.closest("[data-ov-filter]");
  if (ovFilter) { state.overviewFilter = ovFilter.dataset.ovFilter; renderOverview(); return; }

  const panelCat = e.target.closest("[data-panel-cat]");
  if (panelCat) { state.selectedPanel = panelCat.dataset.panelCat; renderPanels(); return; }

  const toggleUser = e.target.closest("[data-toggle-user]");
  if (toggleUser) {
    await api(`/api/admin/users/${toggleUser.dataset.toggleUser}`, {
      method: "PATCH",
      body: JSON.stringify({ is_active: toggleUser.dataset.active === "1" }),
    });
    showToast("Account updated.");
    renderUsers();
    return;
  }

  const delUser = e.target.closest("[data-del-user]");
  if (delUser) {
    if (!confirm(`Delete account @${delUser.dataset.uname} and all of their lab records?`)) return;
    await api(`/api/admin/users/${delUser.dataset.delUser}`, { method: "DELETE" });
    showToast("Account deleted.");
    renderUsers();
  }
});

$("main-content").addEventListener("input", (e) => {
  if (e.target.id === "overview-search") {
    state.overviewSearch = e.target.value;
    renderOverview();
    const input = $("overview-search");
    if (input) { input.focus(); input.setSelectionRange(input.value.length, input.value.length); }
  } else if (e.target.id === "glossary-search") {
    state.glossarySearch = e.target.value;
    renderGlossary();
    const input = $("glossary-search");
    if (input) { input.focus(); input.setSelectionRange(input.value.length, input.value.length); }
  }
});

$("main-content").addEventListener("change", (e) => {
  if (e.target.id === "toggle-all-charts") {
    state.showAllCharts = e.target.checked;
    renderPanels();
  }
});

// Delete reading inside drawer
$("drawer-body").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-del-reading]");
  if (!btn) return;
  if (!confirm("Delete this lab reading?")) return;
  try {
    await api(`/api/labs/result/${btn.dataset.delReading}`, { method: "DELETE" });
    await refreshDashboard();
    const stillExists = state.dashboard.tests.some((t) => t.test_name === btn.dataset.testName);
    if (stillExists) openTestDrawer(btn.dataset.testName);
    else closeDrawer();
    renderView();
    showToast("Reading deleted.");
  } catch (err) {
    showToast(err.message);
  }
});

// Interactive SVG chart hover tooltip
document.addEventListener("mousemove", (e) => {
  const tip = $("chart-tooltip");
  const dot = e.target.closest && e.target.closest(".chart-dot");
  if (!dot) {
    tip.classList.add("hidden");
    return;
  }
  tip.textContent = dot.dataset.tip;
  tip.style.left = `${Math.min(window.innerWidth - 240, e.clientX + 12)}px`;
  tip.style.top = `${Math.max(12, e.clientY - 36)}px`;
  tip.classList.remove("hidden");
});

bootstrap();
