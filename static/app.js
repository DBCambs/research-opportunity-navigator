"use strict";
const $ = (q, root = document) => root.querySelector(q);
const $$ = (q, root = document) => [...root.querySelectorAll(q)];
const h = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (ch) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        ch
      ],
  );
const paths = {
  compass: '<circle cx="12" cy="12" r="9"/><path d="m16 7-2.5 6.5L7 17l3-7z"/>',
  profile:
    '<circle cx="12" cy="8" r="3.5"/><path d="M5 21v-2a7 7 0 0 1 14 0v2"/>',
  save: '<path d="M6 3h12v18l-6-4-6 4z"/>',
  mail: '<rect x="2.5" y="5" width="19" height="14" rx="2"/><path d="m3 6 9 7 9-7"/>',
  refresh: '<path d="M20 7a8 8 0 1 0 0 9M20 2v5h-5"/>',
  calendar:
    '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 2v6m10-6v6M3 11h18"/>',
  award:
    '<rect x="2" y="5" width="20" height="14" rx="2"/><circle cx="12" cy="12" r="3"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  leaf: '<path d="M20 4C8 3 2 9 6 16c5 7 14 1 14-12zM5 21l10-12"/>',
  back: '<path d="m13 5-7 7 7 7m-7-7h16"/>',
};
const icon = (k) =>
  `<span class="icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${paths[k] || ""}</svg></span>`;
$$("[data-icon]").forEach((e) => (e.innerHTML = icon(e.dataset.icon)));
const badge = (v, cls = "") => `<span class="badge ${cls}">${h(v)}</span>`;
const main = $("#main");
let state,
  page = "explore",
  origin = location.pathname === "/example" ? "example" : "live",
  calls = [],
  marks = [],
  current,
  ideaList = [],
  ideaMode = "",
  digest,
  mail,
  epoch = 0,
  timer;
let filters = { text: "", status: "", fit: "", closed: false };
const api = async (action, args = {}) => {
  const res = await fetch("/api/" + action, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Workspace-Key": $("meta[name=workspace-key]").content,
    },
    body: JSON.stringify({ pid: state?.pid, ...args }),
  });
  const data = await res.json();
  if (!res.ok)
    throw Error(
      data.error || "The local service could not complete this request.",
    );
  return data;
};
function notice(msg) {
  clearTimeout(timer);
  $("#notice").textContent = msg;
  timer = setTimeout(() => ($("#notice").textContent = ""), 7500);
}
function download(name, data, type = "application/json") {
  const url = URL.createObjectURL(
    new Blob(
      [typeof data === "string" ? data : JSON.stringify(data, null, 2)],
      { type },
    ),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
function applyState(s) {
  state = s;
  $("#switch").innerHTML = Object.entries(s.profiles)
    .map(
      ([k, v]) =>
        `<option value="${h(k)}" ${k === s.pid ? "selected" : ""}>${h(v)}</option>`,
    )
    .join("");
}
function head(title, subtitle) {
  return `<div class="pagehead"><h1>${h(title)}</h1><p>${h(subtitle)}</p></div>`;
}
function sourceName(source) {
  if (source?.startsWith("Publisher · https://"))
    return (
      "Publisher · " + new URL(source.slice("Publisher · ".length)).hostname
    );
  return source || "";
}
function sourceLink(c) {
  return c.url && /^https:\/\//.test(c.url)
    ? `<a href="${h(c.url)}" target="_blank" rel="noopener noreferrer">${c.lead ? "Review publisher page" : c.source === "Dementia Researcher" ? "Directory listing" : c.source === "Pasted locally" ? "Researcher-supplied source" : "Original funding call"}</a>`
    : "Researcher-supplied text";
}
function dateLabel(v) {
  if (!v) return "";
  if (v.length === 10) return v;
  const d = new Date(v);
  return isNaN(d)
    ? v
    : d.toLocaleString("en-GB", {
        timeZone: "Europe/London",
        dateStyle: "medium",
        timeStyle: "short",
      }) + " UK time";
}
function money(c) {
  if (c.amount == null)
    return c.amount_note ? "See funding terms" : "Amount unconfirmed";
  const fmt = (x) =>
    c.currency
      ? new Intl.NumberFormat("en-GB", {
          style: "currency",
          currency: c.currency,
          maximumFractionDigits: 0,
        }).format(x)
      : String(x);
  return (
    (c.amount_min ? fmt(c.amount_min) + "–" : "") +
    fmt(c.amount) +
    " · " +
    ({ total: "total award", annual: "annual", programme: "programme budget" }[
      c.basis
    ] || "basis unknown")
  );
}
function when(c) {
  return c.deadline
    ? dateLabel(c.deadline)
    : c.status === "Rolling"
      ? "Rolling deadline"
      : "Deadline unconfirmed";
}
function tracked(cid, kind = "call", o = origin) {
  return marks.find((m) => m.origin === o && m.cid === cid && m.kind === kind);
}
function selectMode() {
  return `<div class="seg" aria-label="Funding collection"><button data-mode="live" aria-pressed="${origin === "live"}">Live workspace</button><button data-mode="example" aria-pressed="${origin === "example"}">Try an example</button></div>`;
}

function ukRoleOptions(value) {
  return `<option value="">All UK roles</option>${state.uk_host_roles.map(role => `<option ${value === role ? "selected" : ""}>${h(role)}</option>`).join("")}`;
}
function scopeControls(profile) {
  const selected = Array.isArray(profile.search_sources)
    ? profile.search_sources
    : Object.keys(state.catalog);
  const buttons = [
    ["ukri", "UKRI only"],
    ["core", "UKRI + Wellcome"],
    ["uk", "UK-focused"],
    ["all", "All catalogues"],
  ];
  return `<div class="actions">${buttons.map(([key, label]) => `<button class="sm" type="button" data-preset="${key}">${label}</button>`).join("")}</div>
  <fieldset class="coverage-options"><legend>Search these sources</legend>${Object.entries(
    state.catalog,
  )
    .map(
      ([name, description]) =>
        `<label class="coverage-option"><input type="checkbox" name="search_sources" aria-label="${h(name)}" value="${h(name)}" ${selected.includes(name) ? "checked" : ""}><span><strong>${h(name)}</strong><small>${h(description)}</small></span></label>`,
    )
    .join("")}</fieldset>
  <div class="grid"><label>Search depth<select name="search_depth" aria-label="Search depth">${[
    ["quick", "Quick · short scan"],
    ["standard", "Standard · wider sample"],
    ["deep", "Deep · widest coverage"],
  ]
    .map(
      ([v, label]) =>
        `<option value="${v}" ${v === (profile.search_depth || "standard") ? "selected" : ""}>${label}</option>`,
    )
    .join("")}</select></label>
  ${page === "profile" ? `<label>UK institution role<select name="uk_host_role">${ukRoleOptions(profile.uk_host_role)}</select></label>` : `<input type="hidden" name="uk_host_role" value="${h(profile.uk_host_role || "")}">`}
  <label>EU and US portal keyword<input name="portal_query" maxlength="160" value="${h(profile.portal_query || "")}" placeholder="e.g. cognition"><small>Sent to the selected EU and US portals. Leave blank to browse across topics.</small></label></div>
  <details><summary>Add another funder or publisher</summary><label class="check"><input type="checkbox" name="include_feeds" ${profile.include_feeds !== false ? "checked" : ""}>Include these publishers in this search</label><label class="formlabel">Public funding directories or RSS/Atom feeds · one URL per line<textarea name="search_feeds" maxlength="8192" placeholder="https://">${h(profile.search_feeds || "")}</textarea></label><p class="hint">Use up to eight public URLs. For a funder without a feed, paste its funding directory page. The app looks for grant and fellowship links on that page. Leads need a check against the funder’s terms.</p></details>`;
}
function scopeData(form) {
  const values = new FormData(form);
  return {
    include_feeds: values.has("include_feeds"),
    search_sources: values.getAll("search_sources"),
    search_depth: values.get("search_depth"),
    uk_host_role: values.get("uk_host_role"),
    portal_query: values.get("portal_query"),
    search_feeds: values.get("search_feeds"),
  };
}
function coveragePanel() {
  const p = state.profile;
  const names = p.search_sources;
  const feedCount = ((p.include_feeds && p.search_feeds) || "")
    .split("\n")
    .filter(Boolean).length;
  const label =
    names.length === Object.keys(state.catalog).length
      ? "All " + names.length + " catalogues"
      : names.length <= 2
        ? names.join(" + ")
        : names.length + " catalogues";
  return `<details class="section coverage-panel"><summary>Search coverage <span>${h(label)}${feedCount ? " + " + feedCount + " publishers" : ""} · ${h(p.search_depth)}${p.uk_host_role ? " · " + h(p.uk_host_role) : ""}</span></summary>
  <form id="coverageform">${scopeControls(p)}<button class="primary">Save coverage & search</button><p class="hint">Applies to this profile’s explorer and scheduled digests. Deep searches can take longer.</p></form></details>`;
}

function sourceReport() {
  const src = state.sources;
  const unchecked = [
    ...state.profile.search_sources,
    ...(state.profile.include_feeds ? state.profile.search_feeds : "")
      .split("\n")
      .filter(Boolean)
      .map((u) => "Publisher · " + u),
  ].filter((n) => !src.some((r) => r.source === n));
  return `<details class="section"><summary>Source coverage &amp; retrieval status</summary><p>Retrieval counts apply to this profile’s selected sources, depth and portal keyword. Partial failures can leave earlier records in the cache.</p>${unchecked.length ? `<p>Awaiting retrieval: ${h(unchecked.join(", "))}.</p>` : ""}${src.length ? `<div class="source-table">${src.map((r) => `<div><strong>${h(r.source)}</strong> · ${h(r.count)} records retrieved · ${h(dateLabel(r.checked))}<br>${r.error ? `<strong>Retrieval issue.</strong> ${h(r.error)} Earlier successful records remain available.` : "Retrieval successful."}</div>`).join("")}</div>` : "<p>No retrieval attempted yet.</p>"}</details>`;
}
function addPanel() {
  return `<details class="section"><summary>Assess a supplied call</summary><p>Open a recently retrieved catalogue URL, fetch a UKRI or Wellcome scheme directly, or paste a call from another publisher. Pasted text stays in this profile.</p><form id="addform" class="grid"><label class="wide">Official call URL<input type="url" name="url" placeholder="https://"></label><label class="wide">Title for pasted text<input name="title" maxlength="400"></label><label class="wide">Source link for pasted text (optional)<input type="url" name="reference_url" placeholder="https://"></label><label>Call objectives<textarea name="summary"></textarea></label><label>Eligibility conditions<textarea name="eligibility"></textarea></label><div><button class="primary">Assess call</button></div></form></details>`;
}
async function navigate(next) {
  const guard = ++epoch;
  page = next;
  $$("nav button").forEach((b) =>
    b.setAttribute(
      "aria-current",
      b.dataset.page === (next === "detail" ? "explore" : next)
        ? "page"
        : "false",
    ),
  );
  main.innerHTML = '<p class="loading" role="status">Loading workspace…</p>';
  if (next === "profile") {
    profileForm(state.profile);
    return;
  }
  if (next === "explore") {
    const data = await api("results", { origin, closed: filters.closed });
    if (guard !== epoch) return;
    calls = data.calls;
    visibleCount = 10;
    marks = data.marks;
    const sample = origin === "example";
    main.innerHTML = `<div class="hero">${badge(sample ? "Worked example" : "Funding discovery")}<h1>Opportunity explorer</h1><p>${sample ? "Explore three funding calls through Dr Daniel Bor’s research on cognition, consciousness and ageing." : "Find funding calls, check the evidence and turn a shortlist into feasible research ideas."}</p></div>
      <div class="between">${selectMode()}${sample ? "" : `<button data-act="refresh" class="primary">${icon("refresh")}Refresh funding</button>`}</div>
      ${
        sample
          ? '<p class="hint">Stored source snapshots and a fixed public profile. Your profile edits apply in the live workspace.</p>'
          : `<p class="hint">${
              state.sources.length
                ? "Viewing cached funding records. Last refresh " +
                  h(
                    dateLabel(
                      state.sources
                        .map((x) => x.checked)
                        .sort()
                        .at(-1),
                    ),
                  ) +
                  "."
                : "No retrieval yet for this coverage. Refresh funding to search the selected catalogues."
            }</p>`
      }
      ${sample ? "" : coveragePanel()}
      <div class="toolbar"><label class="search">Search calls<input id="search" type="search" placeholder="Title, topic or funder" value="${h(filters.text)}"></label><label>Status<select id="status">${["", "Open", "Rolling", "Uncertain", "Closed"].map((v) => `<option ${v === filters.status ? "selected" : ""} value="${v}">${v || "All statuses"}</option>`).join("")}</select></label>${sample ? "" : `<label>UK institution role<select id="ukrole">${ukRoleOptions(state.profile.uk_host_role)}</select></label>`}<label>Research fit<select id="fit"><option value="">All fits</option>${[...new Set(calls.map((c) => c.assessment.fit))].map((x) => `<option ${x === filters.fit ? "selected" : ""}>${h(x)}</option>`).join("")}</select></label>${sample ? "" : `<label class="check"><input type="checkbox" id="closed" ${filters.closed ? "checked" : ""}>Include closed</label>`}</div>
      <div class="between result-head"><h2>${sample ? "Example opportunities" : "Best matches for your profile"}</h2><small id="count"></small></div><div class="cards" id="cards"></div>${sample ? "" : addPanel()}${sample ? "" : sourceReport()}`;
    drawCards();
    return;
  }
  if (next === "saved") {
    const data = await api("saved");
    if (guard !== epoch) return;
    marks = data.marks;
    const saved = marks.filter((m) => m.state === "saved"),
      dismissed = marks.filter((m) => m.state === "dismissed");
    const item = (m) =>
      `<div class="listitem"><div class="chips">${badge(m.origin === "example" ? "Worked example" : "Live workspace")}${badge(m.kind === "call" ? "Opportunity" : "Research idea", "neutral")}</div><h3>${h(m.body.title)}</h3><p class="tight">${h(m.body.question || m.body.funder || "")}</p><details><summary>Read saved snapshot</summary>${m.kind === "call" ? `<p>${h(m.body.summary)}</p><p>Checked ${h(dateLabel(m.body.checked))} · ${h(m.body.status)} at retrieval</p>` : `<p>${h(m.body.mode)} · ${h(m.body.call_title)}</p><dl>${ideaFields(m.body)}</dl>`}${sourceLink(m.body)}</details><div class="actions"><button class="sm" data-open="${h(m.cid)}" data-origin="${m.origin}">Open call</button><button class="sm" data-unmark="${h(m.cid)}" data-kind="${h(m.kind)}" data-origin="${m.origin}">${m.state === "dismissed" ? "Restore" : "Remove from saved"}</button><button class="sm" data-exportmark="${h(m.cid)}" data-kind="${h(m.kind)}" data-origin="${m.origin}">Export</button></div></div>`;
    main.innerHTML =
      head(
        "Saved library",
        "Opportunities and proposal drafts saved for " +
          state.profile.name +
          ".",
      ) +
      `<div class="section"><div class="between"><h2>Saved items</h2><button data-act="export-saved" ${saved.length ? "" : "disabled"}>Export library</button></div>${saved.length ? saved.map(item).join("") : "<p>Your shortlist is empty. Save an opportunity or idea from its detail page.</p>"}</div><details class="section"><summary>Dismissed items (${dismissed.length})</summary>${dismissed.map(item).join("") || "<p>No dismissed items.</p>"}</details>`;
    return;
  }
  if (next === "digest") {
    const [preview, settings] = await Promise.all([
      api("preview", { origin }),
      api("mail"),
    ]);
    if (guard !== epoch) return;
    digest = preview;
    mail = settings;
    drawDigest();
    return;
  }
}
let visibleCount = 10;
function drawCards() {
  const filtered = calls.filter(
    (c) =>
      (!filters.status || c.status === filters.status) &&
      (!filters.fit || c.assessment.fit === filters.fit) &&
      [c.title, c.funder, c.source, c.summary]
        .join(" ")
        .toLowerCase()
        .includes(filters.text.toLowerCase()),
  );
  $("#count").textContent =
    "Showing " + Math.min(visibleCount, filtered.length) + " of " + filtered.length;
  $("#cards").innerHTML =
    filtered
      .slice(0, visibleCount)
      .map(
        (
          c,
        ) => `<article class="card"><div><div class="source">${h(c.funder)}${c.source && c.source !== c.funder && origin === "live" ? " · " + h(sourceName(c.source)) : ""}</div><h3><button data-open="${h(c.id)}">${h(c.title)}</button></h3><div class="chips">${c.lead ? badge(c.lead_kind || "Publisher lead", "neutral") : ""}${badge(c.status, c.status === "Closed" ? "warn" : "open")}${badge(c.assessment.fit)}${c.change === "New" || c.change === "Updated" ? badge(c.change, "neutral") : ""}</div></div>
  <button class="save sm" data-save="${h(c.id)}">${icon("save")}${tracked(c.id)?.state === "saved" ? "Saved" : "Save"}</button><div class="cardbody"><p>${h(origin === "live" ? c.ranking.reason : (c.summary || "No summary available.").slice(0, 210))}${origin !== "live" && (c.summary || "").length > 210 ? "…" : ""}</p><div class="meta"><span>${icon("calendar")}${h(when(c))}</span><span>${icon("award")}${h(money(c))}</span>${c.duration ? `<span>${icon("clock")}${h(c.duration)} months · see terms</span>` : ""}</div></div></article>`,
      )
      .join("") ||
    `<div class="empty"><h3>No matching calls</h3><p>${state.sources.length || origin === "example" ? "Try broader preferences or filters. Check source coverage below for failed requests." : "Refresh funding or select “Try an example” to explore three verified snapshots."}</p></div>`;
  if (filtered.length > visibleCount)
    $("#cards").insertAdjacentHTML(
      "beforeend",
      `<button data-act="more">Show more calls (${visibleCount} of ${filtered.length})</button>`,
    );
}
async function detail(id) {
  const guard = ++epoch;
  page = "detail";
  main.innerHTML =
    '<p class="loading" role="status">Reading the opportunity…</p>';
  const [c, m] = await Promise.all([
    api("detail", { origin, cid: id }),
    api("saved"),
  ]);
  if (guard !== epoch) return;
  current = c;
  marks = m.marks;
  const a = c.assessment;
  ideaList = [];
  ideaMode = "";
  const bullets = (arr) => (arr || []).map((x) => `<li>${h(x)}</li>`).join("");
  main.innerHTML = `<button class="quiet" data-page="explore">${icon("back")}Explorer</button>
   <div class="hero"><div class="chips">${badge(origin === "example" ? "Worked example" : sourceName(c.source) || "Cached record")}${badge(c.status)}</div><h1>${h(c.title)}</h1><p>${h(c.funder)}</p></div>
   <div class="actions"><button class="primary" data-save="${h(c.id)}">${icon("save")}${tracked(c.id)?.state === "saved" ? "Saved" : "Save opportunity"}</button><button data-act="dismiss-call">Dismiss call</button><button data-act="export-call">Export call</button>${sourceLink(c)}</div>
   <section class="detail"><h2>Call brief</h2><p>${h(c.summary)}</p>${c.source_note ? `<p class="notice">${h(c.source_note)}</p>` : ""}${c.detail_level ? `<p class="hint">Grants.gov evidence: ${h(c.detail_level)}${c.details_checked ? " · synopsis checked " + h(dateLabel(c.details_checked)) : ""}</p>` : ""}${["listing", "cached synopsis"].includes(c.detail_level) ? '<button data-act="synopsis">Retrieve official synopsis</button>' : ""}<dl><dt>Award</dt><dd>${h(money(c))}${c.amount_note ? " · " + h(c.amount_note) : ""}</dd><dt>Duration</dt><dd>${h(c.duration_note || (c.duration ? c.duration + " months" : "Unconfirmed"))}</dd><dt>Deadline</dt><dd>${h(when(c))}${c.deadline_note ? " · " + h(c.deadline_note) : ""}</dd><dt>Checked</dt><dd>${h(dateLabel(c.checked))}</dd></dl></section>
   <section class="detail"><h2>Research fit</h2>${badge(a.fit)}<p>${h(a.fit_reason)}</p>${c.example_fit ? `<p><strong>Worked example.</strong> ${h(c.example_fit)}</p>` : ""}</section><section class="detail"><h2>Eligibility evidence</h2>${badge(a.eligibility, "warn")}<p class="hint">Preliminary assessment. The funder makes the eligibility decision.</p><h3>UK institution role</h3><p>${h(a.uk_host.role)}</p>${a.uk_host.quote ? `<blockquote>${h(a.uk_host.quote)}</blockquote>${sourceLink(c)}` : "<p>The recorded terms do not establish a UK host role. Check the current call guidance.</p>"}<h3>Conditions checked</h3><ul>${bullets(a.checks)}</ul><h3>Still to confirm</h3><ul>${bullets(a.missing) || "<li>Confirm the assessment with your research office.</li>"}</ul><details><summary>Source evidence</summary><blockquote>${h(c.eligibility || "No eligibility text available.")}</blockquote>${sourceLink(c)}</details></section>
   <section class="detail"><div class="between"><h2>Research ideas</h2>${badge(origin === "example" ? "Worked example" : "Provisional")}</div><p>${origin === "example" ? "Explore three proposals grounded in the fixed example profile." : "Draft three directions from this call and your saved profile. Local drafting works without an API key."}</p><div class="actions"><button data-act="ideas" class="primary">${origin === "example" ? "Explore three ideas" : "Draft three ideas locally"}</button>${origin === "live" && state.ai ? '<button data-act="live-ideas">Generate with AI</button>' : ""}</div>${origin === "live" ? '<p class="hint">' + (state.ai ? "AI generation sends selected profile and call information to OpenAI." : "Optional AI generation and feedback require an OpenAI API key. See the README for setup.") + "</p>" : ""}<div id="ideas"></div></section>`;
  if (c.lead) {
    main.lastElementChild.innerHTML = `<h2>Assess this lead</h2><p>Read the publisher’s scheme page and paste the objectives and applicant criteria to assess eligibility and draft projects.</p><form class="grid" id="addform"><label>Call title<input name="title" value="${h(c.title)}" required></label><label>Publisher link<input name="reference_url" type="url" value="${h(c.url)}"></label><label>Call objectives<textarea name="summary" required></textarea></label><label>Eligibility conditions<textarea name="eligibility"></textarea></label><div><button class="primary">Assess pasted call</button></div></form>`;
  }
  main.focus();
  window.scrollTo(0, 0);
}
function ideaFields(idea) {
  const fields = {
    question: "Research question",
    fit: "Call objective",
    grounding: "Profile evidence",
    method: "Proposed method",
    outputs: "Likely outputs",
    missing: "Resources to confirm",
    uncertainty: "Main uncertainty",
    next_step: "Practical next step",
    scope: "Budget and duration",
  };
  return Object.entries(fields)
    .map(([key, label]) => `<dt>${label}</dt><dd>${h(idea[key])}</dd>`)
    .join("");
}
function drawIdeas() {
  $("#ideas").innerHTML =
    ideaList
      .map((v, i) =>
        tracked(current.id, "idea" + i)?.state === "dismissed"
          ? ""
          : `<article class="section"><div class="topline">${badge(v.kind)}${badge(ideaMode, "neutral")}</div><h3>${h(v.title)}</h3><dl>${ideaFields(v)}</dl><div class="actions"><button data-idea="${i}" data-state="saved">${tracked(current.id, "idea" + i)?.state === "saved" ? "Saved idea" : "Save idea"}</button><button data-idea="${i}" data-state="dismissed">Dismiss</button><button data-exportidea="${i}">Export idea</button></div></article>`,
      )
      .join("") +
    (origin === "live" && state.ai
      ? '<label class="formlabel">Feedback for the next AI draft<textarea id="feedback" maxlength="2000"></textarea></label><button data-act="refine">Refine three ideas with AI</button>'
      : "");
}

const labels = {
  name: "Profile name",
  institution: "Institution",
  country: "Institution country",
  role: "Current role",
  stage: "Career stage and contract information",
  interests: "Research interests",
  methods: "Methods",
  expertise: "Expertise · editable",
  directions: "Future research directions",
  publications: "Publications or research summary",
  scholar_url: "Google Scholar link",
  orcid_url: "ORCID link",
  institution_url: "Institutional profile link",
  datasets: "Available datasets",
  equipment: "Available equipment",
  collaborators: "Confirmed collaborators",
  resources: "Other resources",
  excluded: "Excluded topics or directions",
  currency: "Award currency",
  min_amount: "Minimum total award",
  max_amount: "Maximum total award",
  grant_type: "Grant type",
  priority_topics: "Priority topics (comma-separated phrases)",
  preferred_funders: "Preferred funders",
  excluded_funders: "Excluded funders",
  geography: "Geographic terms in call text",
  institutional_restriction: "Institutional terms in call text",
  applicant_role: "Applicant role",
  deadline_from: "Earliest deadline",
  deadline_to: "Latest deadline",
  prep_days: "Minimum preparation days",
  duration_min: "Minimum published duration (months)",
  duration_max: "Maximum published duration (months)",
  collaboration: "Willingness to collaborate",
  orientation: "Research direction",
  max_digest: "Maximum opportunities per digest",
};
const choices = {
  currency: ["GBP", "EUR", "USD", "CAD", "AUD"],
  grant_type: [
    "",
    "Project",
    "Fellowship",
    "Pilot",
    "Equipment",
    "Networking",
    "Other",
  ],
  applicant_role: ["Principal investigator", "Collaborator", "Co-lead"],
  collaboration: [
    "Consider new collaborations",
    "Existing team only",
    "Actively seeking collaborators",
  ],
  orientation: ["Balanced", "Established", "Exploratory"],
};
const longFields = [
  "interests",
  "methods",
  "expertise",
  "directions",
  "publications",
  "datasets",
  "equipment",
  "collaborators",
  "resources",
  "excluded",
  "stage",
];
function profileForm(p, isNew = false) {
  const field = (k) => {
    const val = p[k] || "";
    let input;
    if (choices[k])
      input = `<select name="${k}">${choices[k].map((x) => `<option value="${h(x)}" ${x === val ? "selected" : ""}>${h(x || "Any type")}</option>`).join("")}</select>`;
    else if (longFields.includes(k))
      input = `<textarea name="${k}" maxlength="16000">${h(val)}</textarea>`;
    else {
      const type = k.includes("_url")
        ? "url"
        : k.startsWith("deadline_")
          ? "date"
          : /^(min_amount|max_amount|prep_days|duration_min|duration_max|max_digest)$/.test(
                k,
              )
            ? "number"
            : "text";
      input = `<input type="${type}" name="${k}" value="${h(val)}" ${k === "name" ? "required" : ""} ${type === "number" ? 'min="' + (k === "max_digest" ? 1 : 0) + '" step="1"' : ""} ${k === "max_digest" ? 'max="50"' : ""}>`;
    }
    return `<label>${labels[k]}${input}</label>`;
  };
  const group = (title, keys, note = "") =>
    `<details class="section"><summary>${title}</summary>${note ? `<p class="hint">${note}</p>` : ""}<div class="grid">${keys.map(field).join("")}</div></details>`;
  main.innerHTML =
    head(
      isNew ? "New researcher profile" : "Researcher profile",
      "Your research background, available resources and funding preferences stay in this workspace.",
    ) +
    `<div class="actions"><button data-act="new-profile">New profile</button><button data-act="copy-example">Use public example as new profile</button><button data-act="export-profile">Export active profile</button><button data-act="import-profile">Import profile</button><input type="file" accept=".json,application/json" hidden id="profile-file"></div>
 <form id="profileform" data-new="${isNew}"><section class="section"><h2>Research background</h2><p class="hint">Enter what you know. Blank fields remain unconfirmed.</p><div class="grid">${["name", "institution", "country", "role", "interests", "methods", "expertise", "directions"].map(field).join("")}</div><button type="button" class="sm" data-act="suggest">Suggest expertise from supplied text</button><p class="hint">Suggestions appear in the editable expertise field for your review before saving.</p></section>
 ${group("Career stage, publications & profile links", ["stage", "publications", "institution_url", "orcid_url", "scholar_url"], "Links are stored for reference. Paste publications or a summary to use them in a draft.")}
 ${group("Resources & exclusions", ["datasets", "equipment", "collaborators", "resources", "excluded"], "Only list resources and collaborations you can draw on.")}
 <details class="section"><summary>Search coverage</summary>${scopeControls(p)}</details>
 ${group("Funding preferences", ["priority_topics", "currency", "min_amount", "max_amount", "grant_type", "preferred_funders", "excluded_funders", "geography", "institutional_restriction", "applicant_role", "deadline_from", "deadline_to", "prep_days", "duration_min", "duration_max", "collaboration", "orientation", "max_digest"], "Amount filters use overlapping total award ranges in the selected currency. Annual, programme and unknown amounts drop out when a limit is set. Duration compares the published figure. Deadline filters require a dated deadline. Separate funder names or alternative call-text terms with commas. Among potentially viable calls, more matching priority phrases rank first, then research fit, preferred funders and shared research terms.")}
 <button class="primary">Save profile & preferences</button></form>
 <details class="section"><summary>Local data settings</summary><p>Clear all profiles, saved items, cached results and delivery history on this computer. Export anything you want to keep first. Your local credentials file is managed separately.</p><label class="formlabel">Type CLEAR to erase the workspace<input id="clear-confirm" maxlength="5"></label><button class="danger" data-act="clear">Clear saved data</button></details>`;
}
function drawDigest() {
  const opts = (arr, val) =>
    arr
      .map(
        ([k, n]) =>
          `<option value="${h(k)}" ${String(k) === String(val) ? "selected" : ""}>${h(n)}</option>`,
      )
      .join("");
  main.innerHTML =
    head(
      "Digest & delivery",
      "Preview a funding digest, download a copy or configure scheduled delivery.",
    ) +
    selectMode() +
    `<section class="section"><div class="between"><h2>${origin === "example" ? "Example digest" : "Digest preview"}</h2><button data-act="download-digest">Download digest</button></div><p class="hint">${origin === "example" ? "Fixed public example. Scheduled delivery uses your live workspace." : "Weekly digests include calls first discovered by this installation in the last seven days. Previously emailed calls only return if you choose updates or reminders. Older cache entries with unknown discovery dates are skipped."}</p><pre>${h(digest.text)}</pre></section>
 <section class="section"><div class="between"><h2>Email settings</h2>${badge(mail.status, mail.configured ? "open" : "neutral")}</div><p class="hint">Next run: ${h(mail.next_run ? dateLabel(mail.next_run) : "Inactive")} · Background service: ${mail.background_active ? "running" : "no recent heartbeat"}</p>
 <p>Scheduled delivery requires this computer to be awake, online and running the background worker.</p>
 <details><summary>Connect email and start the worker</summary><p>Use Resend with a verified sender address. Set <code>RESEND_API_KEY</code> and <code>RESEND_FROM</code> in <code>~/.config/research-opportunity-navigator/config.env</code>, then restart the app. Credentials stay outside the browser. Full setup is in MAIL.md.</p><p>For Linux start-on-login, run <code>.venv/bin/python mailer.py install-service</code> to install and start the service. A foreground worker can run with <code>./launch worker</code>.</p></details>
 <form id="mailform"><div class="grid"><label>Recipient email<input type="email" name="recipient" value="${h(mail.recipient)}"></label><label>Frequency<select name="frequency">${opts(
   ["manual", "daily", "weekly", "fortnightly", "monthly"].map((x) => [
     x,
     x[0].toUpperCase() + x.slice(1),
   ]),
   mail.frequency,
 )}</select></label><label>Weekly / fortnightly day<select name="day">${opts(
   [
     "Monday",
     "Tuesday",
     "Wednesday",
     "Thursday",
     "Friday",
     "Saturday",
     "Sunday",
   ].map((x, i) => [i, x]),
   mail.day,
 )}</select></label><label>Monthly day<input type="number" name="month_day" min="1" max="31" value="${h(mail.month_day)}"></label><label>Local time<input type="time" name="time" value="${h(mail.time)}" required></label><label>Time zone<input name="timezone" value="${h(mail.timezone)}" required></label><label>Digest content<select name="mode">${opts(
   [
     ["new", "New only"],
     ["new_updated", "New and materially updated"],
   ],
   mail.mode,
 )}</select></label><label>Maximum items per message<input type="number" min="1" max="50" name="max_items" value="${h(mail.max_items)}"></label><label class="check"><input type="checkbox" name="reminders" ${mail.reminders ? "checked" : ""}>Remind me within 7 days of a deadline</label></div>
 <div class="actions"><button class="primary" value="">Save settings</button><button value="${mail.state === "paused" ? "resume" : "enable"}" ${mail.configured && mail.state !== "enabled" ? "" : "disabled"}>${mail.state === "paused" ? "Resume" : "Enable delivery"}</button><button value="pause" ${mail.state === "enabled" ? "" : "disabled"}>Pause</button><button value="disable" ${mail.state === "disabled" ? "disabled" : ""}>Disable</button></div></form>
 <details><summary>Test email preview</summary><pre>${h(mail.test_preview || "Research Opportunity Navigator test message. Check the saved recipient before sending.")}</pre><p>Recipient: ${h(mail.recipient || "No recipient saved")}</p><button data-act="test-mail" ${mail.configured && mail.recipient ? "" : "disabled"}>Send test email</button></details></section>
 <section class="section"><h2>Delivery history</h2>${mail.history.length ? mail.history.map((r) => `<p><strong>${h(r.outcome)}</strong> · ${h(dateLabel(r.at))}<br>${h(r.detail)}</p>`).join("") : "<p>No delivery attempts recorded for this profile.</p>"}</section>`;
}
async function handleClick(b) {
  const a = b.dataset.act;
  if (b.dataset.preset) {
    const key = b.dataset.preset;
    b.closest("form")
      .querySelectorAll('input[name="search_sources"]')
      .forEach((input) => {
        input.checked =
          key === "all" ||
          (key === "uk" && state.uk_sources.includes(input.value)) ||
          (key === "core" && ["UKRI", "Wellcome"].includes(input.value)) ||
          (key === "ukri" && input.value === "UKRI");
      });
    b.closest("form").elements.include_feeds.checked = key === "all";
    return;
  }
  if (a === "more") {
    visibleCount += 10;
    drawCards();
    return;
  }
  if (b.dataset.page) {
    await navigate(b.dataset.page);
    window.scrollTo(0, 0);
    return;
  }
  if (b.dataset.mode) {
    origin = b.dataset.mode;
    filters = { text: "", status: "", fit: "", closed: false };
    history.replaceState(null, "", origin === "example" ? "/example" : "/");
    await navigate(page === "digest" ? "digest" : "explore");
    return;
  }
  if (b.dataset.open) {
    origin = b.dataset.origin || origin;
    await detail(b.dataset.open);
    return;
  }
  if (b.dataset.save) {
    const cid = b.dataset.save;
    const saved = tracked(cid)?.state === "saved";
    marks = (
      await api("mark", {
        origin,
        cid,
        kind: "call",
        state: saved ? "clear" : "saved",
      })
    ).marks;
    if (page === "detail") {
      b.innerHTML = icon("save") + (saved ? "Save opportunity" : "Saved");
    } else drawCards();
    notice(saved ? "Removed from saved library." : "Opportunity saved.");
    return;
  }
  if (b.dataset.unmark) {
    const m = marks.find(
      (x) =>
        x.cid === b.dataset.unmark &&
        x.kind === b.dataset.kind &&
        x.origin === b.dataset.origin,
    );
    await api("mark", {
      origin: m.origin,
      cid: m.cid,
      kind: m.kind,
      state: "clear",
      idea: m.body,
    });
    await navigate("saved");
    return;
  }
  if (b.dataset.exportmark) {
    const m = marks.find(
      (x) =>
        x.cid === b.dataset.exportmark &&
        x.kind === b.dataset.kind &&
        x.origin === b.dataset.origin,
    );
    download("saved-research-item.json", m);
    return;
  }
  if (b.dataset.idea !== undefined) {
    const i = Number(b.dataset.idea);
    marks = (
      await api("mark", {
        origin,
        cid: current.id,
        kind: "idea" + i,
        state: b.dataset.state,
        idea: ideaList[i],
        mode: ideaMode,
      })
    ).marks;
    drawIdeas();
    notice(b.dataset.state === "saved" ? "Idea saved." : "Idea dismissed.");
    return;
  }
  if (b.dataset.exportidea !== undefined) {
    download("research-idea.json", {
      mode: ideaMode,
      source: current.url,
      profile: origin === "example" ? state.sample.name : state.profile.name,
      idea: ideaList[Number(b.dataset.exportidea)],
    });
    return;
  }
  if (a === "refresh") {
    b.textContent = "Retrieving funding…";
    const r = await api("refresh");
    applyState(await api("state"));
    await navigate("explore");
    notice(r.message);
    return;
  }
  if (a === "synopsis") {
    await api("synopsis", { cid: current.id });
    await detail(current.id);
    return;
  }
  if (a === "dismiss-call") {
    await api("mark", {
      origin,
      cid: current.id,
      kind: "call",
      state: "dismissed",
    });
    await navigate("explore");
    notice("Call dismissed. Restore it in Saved library.");
    return;
  }
  if (a === "export-call") {
    download("funding-call.json", { origin, ...current });
    return;
  }
  if (a === "export-saved") {
    download(
      "saved-library.json",
      marks.filter((x) => x.state === "saved"),
    );
    return;
  }
  if (["ideas", "live-ideas", "refine"].includes(a)) {
    const id = current.id,
      g = epoch;
    b.textContent = "Preparing ideas…";
    try {
      const r = await api("ideas", {
        origin,
        cid: id,
        live: a !== "ideas",
        feedback: $("#feedback")?.value || "",
        previous: a === "refine" ? ideaList : undefined,
      });
      if (g !== epoch) return;
      ideaList = r.ideas;
      ideaMode = r.mode;
      drawIdeas();
      $("#ideas").scrollIntoView({ block: "start" });
    } finally {
      b.textContent =
        a === "ideas"
          ? origin === "example"
            ? "Explore three ideas"
            : "Draft three ideas locally"
          : a === "refine"
            ? "Refine three ideas with AI"
            : "Generate with AI";
    }
    return;
  }
  if (a === "new-profile") {
    profileForm({ name: "", max_digest: "5" }, true);
    return;
  }
  if (a === "copy-example") {
    profileForm(state.sample, true);
    notice("Editable copy ready. Save to create a new local profile.");
    return;
  }
  if (a === "export-profile") {
    download("researcher-profile.json", state.profile);
    return;
  }
  if (a === "import-profile") {
    $("#profile-file").click();
    return;
  }
  if (a === "suggest") {
    const f = $("#profileform"),
      text = [
        f.elements.publications.value,
        f.elements.methods.value,
        f.elements.interests.value,
      ]
        .join(" ")
        .toLowerCase();
    const vocab = [
      "working memory",
      "chunking",
      "attention",
      "neuroimaging",
      "cognitive reserve",
      "dementia",
      "neural complexity",
      "information theory",
      "consciousness",
      "psychology",
      "qualitative interviews",
      "machine learning",
      "statistics",
      "ethnography",
      "economics",
      "climate science",
      "modelling",
    ];
    const found = vocab.filter(
      (t) =>
        text.includes(t) &&
        !f.elements.expertise.value.toLowerCase().includes(t),
    );
    if (found.length) {
      f.elements.expertise.value = [
        f.elements.expertise.value,
        found.join("; "),
      ]
        .filter(Boolean)
        .join("; ");
    }
    notice(
      found.length
        ? "Suggested terms added. Review and edit before saving."
        : "No additional terms matched the local vocabulary. You can enter expertise directly.",
    );
    return;
  }
  if (a === "download-digest") {
    download("funding-digest.txt", digest.text, "text/plain");
    return;
  }
  if (a === "test-mail") {
    const r = await api("mail-test");
    await navigate("digest");
    notice(
      r.detail || r.outcome || "Test attempt recorded. See delivery history.",
    );
    return;
  }
  if (a === "clear") {
    applyState(await api("clear", { confirmation: $("#clear-confirm").value }));
    origin = "live";
    await navigate("explore");
    notice("Local workspace cleared.");
    return;
  }
}
document.addEventListener("click", async (e) => {
  const b = e.target.closest("button");
  if (!b || !Object.keys(b.dataset).length) return;
  e.preventDefault();
  b.disabled = true;
  try {
    await handleClick(b);
  } catch (err) {
    notice(err.message);
  } finally {
    b.disabled = false;
  }
});
document.addEventListener("input", (e) => {
  if (e.target.name === "search_feeds" && e.target.value.trim())
    e.target.form.elements.include_feeds.checked = true;
  if (e.target.id === "search") {
    filters.text = e.target.value;
    drawCards();
  }
});
document.addEventListener("change", async (e) => {
  try {
    if (e.target.id === "ukrole") {
      e.target.disabled = true;
      applyState(await api("uk-host-role", { role: e.target.value }));
      await navigate("explore");
      return;
    }
    if (e.target.id === "status") {
      filters.status = e.target.value;
      if (filters.status === "Closed" && !filters.closed && origin === "live") {
        filters.closed = true;
        await navigate("explore");
      } else drawCards();
    }
    if (e.target.id === "fit") {
      filters.fit = e.target.value;
      drawCards();
    }
    if (e.target.id === "closed") {
      filters.closed = e.target.checked;
      if (!filters.closed && filters.status === "Closed") filters.status = "";
      await navigate("explore");
    }
    if (e.target.id === "switch") {
      applyState(await api("switch", { pid: e.target.value }));
      await navigate(page === "detail" ? "explore" : page);
    }
    if (e.target.id === "profile-file") {
      const f = e.target.files[0];
      if (!f) return;
      if (f.size > 200000) throw Error("Profile file exceeds 200 KB.");
      const p = JSON.parse(await f.text());
      if (typeof p.name !== "string" || !p.name.trim())
        throw Error("The file must contain a named researcher profile.");
      profileForm(p, true);
      notice("Imported profile ready for review. Save to keep it.");
    }
  } catch (err) {
    notice(err.message);
  }
});
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target,
    button = e.submitter,
    data = Object.fromEntries(new FormData(form));
  if (button) button.disabled = true;
  try {
    if (form.id === "coverageform") {
      const pid = state.pid;
      const settings = scopeData(form);
      button.textContent = "Searching selected sources…";
      try {
        applyState(await api("coverage", { pid, settings }));
        const result = await api("refresh", { pid });
        if (state.pid === pid && page === "explore") {
          applyState(await api("state"));
          await navigate("explore");
          notice(result.message);
        }
      } finally {
        button.textContent = "Save coverage & search";
      }
    }
    if (form.id === "profileform") {
      applyState(
        await api("profile", {
          pid: form.dataset.new === "true" ? "" : state.pid,
          profile: { ...data, ...scopeData(form) },
        }),
      );
      origin = "live";
      history.replaceState(null, "", "/");
      await navigate("explore");
      notice("Profile and funding preferences saved.");
    }
    if (form.id === "mailform") {
      await api("mail-save", {
        settings: {
          ...data,
          reminders: form.elements.reminders.checked,
          action: button?.value || "",
        },
      });
      await navigate("digest");
      notice("Email settings saved.");
    }
    if (form.id === "addform") {
      const r = await api("add-call", data);
      origin = "live";
      await detail(r.id);
    }
  } catch (err) {
    notice(err.message);
  } finally {
    if (button) button.disabled = false;
  }
});
(async () => {
  try {
    applyState(await api("state"));
    await navigate("explore");
  } catch (err) {
    main.textContent = "Could not load workspace. " + err.message;
  }
})();
