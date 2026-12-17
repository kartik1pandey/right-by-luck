/* Playground: audit a query in the browser on the original database and its five audit copies. */
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = Charts.esc;
  const ALIAS = { small: ["Small model", "#6a4ce2"], mid: ["Mid model", "#00b894"], large: ["Large model", "#257de0"] };
  const TIMEOUT_MS = 25000, KEEP_BELOW = 30e6; // keep copies in memory only for small databases
  const S = { data: null, worker: null, opened: new Set(), src: "large", own: "SELECT " };
  const dbSel = $("p-db"), qSel = $("p-q"), ta = $("p-sql"), hl = $("p-hl"), out = $("p-out"), st = $("p-status"), lucky = $("p-lucky");
  const prog = $("p-prog"), bar = prog.firstElementChild;
  const mb = (n) => (n / 1e6).toFixed(n < 1e6 ? 2 : 1) + " MB";
  const isLucky = (q) => Object.values(q.preds).some((p) => p.ex && !p.audited);
  const dbInfo = (id) => S.data.dbs.find((d) => d.id === id);

  /* ---------- worker plumbing ---------- */
  function fresh() { if (S.worker) S.worker.terminate(); S.worker = new Worker("assets/js/audit-worker.js"); S.opened = new Set(); }
  function call(msg, timeout) {
    return new Promise((resolve, reject) => {
      let timer = null;
      const arm = () => { clearTimeout(timer); if (timeout) timer = setTimeout(() => { fresh(); reject(new Error("timeout")); }, timeout); };
      S.worker.onmessage = ({ data: d }) => {
        if (d.type === "bytes") {
          prog.classList.add("on");
          bar.style.width = d.total ? (100 * d.n) / d.total + "%" : "40%";
          st.textContent = `Downloading ${msg.label}… ${mb(d.n)}${d.total ? " of " + mb(d.total) : ""}`;
        } else if (d.type === "running") { prog.classList.remove("on"); arm(); st.textContent = `Running on ${msg.label}…`; }
        else if (d.type === "error") { clearTimeout(timer); prog.classList.remove("on"); reject(new Error(d.error)); }
        else { clearTimeout(timer); prog.classList.remove("on"); resolve(d); }
      };
      if (msg.type === "run" && msg.seed === null) arm(); // the original is already loaded: time the query now
      S.worker.postMessage(msg);
    });
  }
  const url = (db, name) => new URL(`data/db/${db}__${name}.sqlite.gz`, document.baseURI).href;
  async function openDb(db) {
    if (S.opened.has(db)) return;
    await call({ type: "open", db, url: url(db, "original"), label: "the original database" });
    S.opened.add(db);
  }

  /* ---------- editor with highlighting ---------- */
  function paint() { hl.innerHTML = window.hlSql(ta.value) + "\n"; hl.scrollTop = ta.scrollTop; }
  ta.addEventListener("input", () => { if (S.src !== "own") { S.src = "own"; buttons(); } S.own = ta.value; paint(); });
  ta.addEventListener("scroll", () => { hl.scrollTop = ta.scrollTop; hl.scrollLeft = ta.scrollLeft; });
  ta.addEventListener("keydown", (e) => {
    if (e.key === "Tab") { e.preventDefault(); const s = ta.selectionStart; ta.setRangeText("  ", s, ta.selectionEnd, "end"); ta.dispatchEvent(new Event("input")); }
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $("p-run").click(); }
  });

  /* ---------- question pickers ---------- */
  function fillDbs() {
    dbSel.innerHTML = S.data.dbs.map((d) => `<option value="${d.id}">${d.id.replace(/_/g, " ")}${d.finance ? " · finance" : ""}</option>`).join("");
    dbSel.value = "toxicology";
  }
  function fillQs() {
    const qs = S.data.questions.filter((q) => q.db === dbSel.value && (!lucky.checked || isLucky(q)));
    qSel.innerHTML = qs.length ? qs.map((q) => `<option value="${q.id}">#${q.id} · ${esc(q.question.slice(0, 64))}${q.question.length > 64 ? "…" : ""}</option>`).join("") : "<option value=''>No question matches</option>";
    const d = dbInfo(dbSel.value), f = d.files;
    const copies = Object.entries(f).filter(([k]) => k !== "original").map(([, v]) => v);
    $("p-size").textContent = `Download: original ${mb(f.original)}, each copy about ${mb(copies.reduce((a, b) => a + b, 0) / copies.length)} (fetched only when needed).${d.bytes > 60e6 ? " Large: best on a desktop connection." : ""}`;
    showQ();
  }
  const curQ = () => S.data.questions.find((q) => q.id === +qSel.value);
  function showQ() {
    const q = curQ();
    if (!q) { $("p-text").textContent = "No question matches this filter."; $("p-hint").textContent = ""; $("p-meta").innerHTML = ""; return; }
    const d = dbInfo(q.db);
    $("p-meta").innerHTML = `<span class="badge">#${q.id}</span><span class="badge">${esc(q.difficulty)}</span>${d.finance ? '<span class="badge fin">finance</span>' : ""}`;
    $("p-text").textContent = q.question;
    $("p-hint").textContent = q.evidence ? "Hint: " + q.evidence : "";
    if (S.src !== "gold" && S.src !== "own") {
      const l = Object.keys(q.preds).filter((a) => q.preds[a].ex && !q.preds[a].audited);
      S.src = l.length ? l[l.length - 1] : "large";
    }
    buttons(); load(); idle();
  }
  function buttons() {
    const q = curQ(); if (!q) return;
    const tag = (p) => (p.ex ? (p.audited ? "audited ✓" : "lucky") : "wrong");
    const b = [...Object.entries(q.preds).map(([a, p]) => [a, ALIAS[a][0], ALIAS[a][1], tag(p)]), ["gold", "Reference", "#e8f4ed", ""], ["own", "Your SQL", "#f2a600", ""]];
    $("p-srcs").innerHTML = b.map(([k, l, c, t]) => `<button class="src" data-k="${k}" aria-pressed="${S.src === k}"><span class="d" style="background:${c}"></span>${l}${t ? ` <span style="opacity:.6">· ${t}</span>` : ""}</button>`).join("");
  }
  function load() {
    const q = curQ();
    ta.value = S.src in q.preds ? q.preds[S.src].sql || "" : S.src === "gold" ? q.gold : S.own;
    $("p-file").textContent = S.src in q.preds ? `${S.src}-model.sql` : S.src === "gold" ? "reference.sql" : "your-query.sql";
    paint();
  }
  $("p-srcs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; S.src = b.dataset.k; buttons(); load(); });
  dbSel.onchange = fillQs; lucky.onchange = fillQs; qSel.onchange = showQ;

  /* ---------- results ---------- */
  const NAMES = ["Original database", "Audit copy 1", "Audit copy 2", "Audit copy 3", "Audit copy 4", "Audit copy 5"];
  const LABEL = { wait: "", running: "running", match: "rows match", mismatch: "rows differ", skip: "not used: gold returns no rows", notrun: "not needed" };
  function idle() {
    out.innerHTML = `<div class="out-empty"><div><svg viewBox="0 0 64 64" fill="none" stroke="#8eae9f" stroke-width="2"><ellipse cx="32" cy="16" rx="18" ry="7"/><path d="M14 16v32c0 3.9 8 7 18 7s18-3.1 18-7V16M14 32c0 3.9 8 7 18 7s18-3.1 18-7"/></svg>Run the audit to see the verdict on the original database<br>and on each of the five perturbed copies.</div></div>`;
  }
  function pipeline(steps) {
    return `<div class="pipeline">${NAMES.map((n, i) => {
      const s = steps[i] || { status: "wait" };
      const ic = { match: "✓", mismatch: "✗", skip: "–", notrun: "–" }[s.status] || "";
      const rows = s.pred && s.pred.ok && s.gold && s.gold.ok ? `${s.pred.n} vs ${s.gold.n} rows` : s.pred && !s.pred.ok ? "error" : "";
      return `<div class="pstep ${s.status}"><span class="ic">${ic}</span><span>${n}<small>${LABEL[s.status]}</small></span><span class="rv2">${rows}</span></div>`;
    }).join("")}</div>`;
  }
  const table = (r, other) => {
    if (!r) return "";
    if (!r.ok) return `<div class="err">${esc(r.error)}</div>`;
    if (!r.rows.length) return `<div class="status">0 rows</div>`;
    const O = other && other.ok ? new Set(other.rows.map((x) => JSON.stringify(x))) : null;
    return `<table class="rtab">${r.rows.slice(0, 8).map((x) => `<tr class="${O && !O.has(JSON.stringify(x)) ? "x" : ""}">${x.map((v) => `<td>${v === null ? "NULL" : esc(v)}</td>`).join("")}</tr>`).join("")}</table>${r.n > 8 ? `<div class="status" style="margin-top:6px">… ${r.n} rows in total</div>` : ""}`;
  };

  $("p-run").onclick = async () => {
    const q = curQ(); if (!q) return;
    const sql = ta.value, btn = $("p-run"), d = dbInfo(q.db), keep = d.bytes < KEEP_BELOW;
    const steps = [];
    btn.disabled = true;
    const draw = (extra = "") => (out.innerHTML = extra + pipeline(steps));
    draw();
    try {
      await openDb(q.db);
      steps[0] = { status: "running" }; draw(); st.textContent = "Running on the original database…";
      const r0 = (await call({ type: "run", db: q.db, seed: null, sql, gold: q.gold, label: "the original database" }, TIMEOUT_MS)).res;
      steps[0] = r0;
      const ex = r0.status === "match";
      let firstBad = null;
      for (let i = 0; i < S.data.seeds.length; i++) {
        if (!ex || (firstBad && !keep)) { steps[i + 1] = { status: "notrun" }; continue; }
        steps[i + 1] = { status: "running" }; draw();
        const seed = S.data.seeds[i];
        const r = (await call({ type: "run", db: q.db, seed, url: url(q.db, "all_s" + seed), sql, gold: q.gold, keep, label: `audit copy ${i + 1}` }, TIMEOUT_MS)).res;
        steps[i + 1] = r;
        if (r.status === "mismatch" && !firstBad) firstBad = i + 1;
        draw();
      }
      st.textContent = "";
      const valid = steps.slice(1).filter((s) => s.status === "match" || s.status === "mismatch").length;
      const audited = ex && steps.slice(1).every((s) => s.status !== "mismatch");
      const known = S.src in q.preds && ta.value === q.preds[S.src].sql ? q.preds[S.src] : null;
      const focus = firstBad ? steps[firstBad] : r0, fname = firstBad ? NAMES[firstBad] : NAMES[0];
      const final = `<div class="final">
          <div class="${ex ? "ok" : "no"}"><small>Execution accuracy · one database</small><b>${ex ? "✓ Correct" : "✗ Wrong"}</b></div>
          <div class="${audited ? "ok" : "no"}"><small>Audit · ${!ex ? "copies not needed" : firstBad && !keep ? "stopped at the first copy that differs" : `original + ${valid} valid copies`}</small><b>${audited ? "✓ Correct" : ex ? "✗ Right by luck" : "✗ Wrong"}</b></div></div>`;
      const rows = focus.gold ? `<h4 style="margin:18px 0 0;font-size:15px;letter-spacing:-.01em">${esc(fname)}${firstBad ? ": the rows differ" : ""}</h4>
          <div class="rowsdiff"><div><h4>Reference returns${focus.gold.ok ? ` · ${focus.gold.n} rows` : ""}</h4>${table(focus.gold, focus.pred)}</div><div><h4>This query returns${focus.pred && focus.pred.ok ? ` · ${focus.pred.n} rows` : ""}</h4>${table(focus.pred, focus.gold)}</div></div>` : "";
      const agree = known ? `<div class="agree">${known.ex === ex && known.audited === audited ? "✓ Same verdict as the study's offline run for this cached answer." : "This differs from the study's offline run, which recorded " + (known.ex ? (known.audited ? "audited-correct" : "right by luck") : "wrong") + (known.ex ? "" : " (for example a timeout)") + "."}</div>` : "";
      out.innerHTML = final + pipeline(steps) + rows + agree;
    } catch (e) {
      st.textContent = "";
      if (e.message === "timeout") { const i = steps.findIndex((s) => s && s.status === "running"); if (i >= 0) steps[i] = { status: "mismatch", pred: { ok: false, error: "timeout" } }; }
      draw(e.message === "timeout" ? `<div class="final"><div class="no" style="grid-column:1/-1"><small>Stopped</small><b>Query ran longer than 25 s</b></div></div>` : `<div class="err" style="margin-bottom:12px">${esc(e.message)}</div>`);
    } finally { btn.disabled = false; prog.classList.remove("on"); }
  };

  RBL.then(([, P]) => {
    S.data = P;
    fresh();
    fillDbs(); fillQs();
  });
})();
