/* Right by Luck — page behaviour. All numbers come from data/results.json (exported from results/). */
(() => {
  const $ = (id) => document.getElementById(id);
  const { esc } = Charts;
  const pc = (x, d = 1) => (x * 100).toFixed(d) + "%";
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const MODEL = {
    small: { name: "Small", color: "var(--m-small)", hex: "#6a4ce2", desc: "30B MoE · 3B active" },
    mid: { name: "Mid", color: "var(--m-mid)", hex: "#00b894", desc: "code model" },
    large: { name: "Large", color: "var(--m-large)", hex: "#257de0", desc: "120B MoE · 12B active" },
  };
  const alias = (src) => src.split(":")[1];

  window.RBL = Promise.all([
    fetch("data/results.json").then((r) => r.json()),
    fetch("data/play.json").then((r) => r.json()),
  ]);

  /* ---------- nav ---------- */
  const nav = $("nav");
  const onScroll = () => nav.classList.toggle("scrolled", scrollY > 12);
  addEventListener("scroll", onScroll, { passive: true }); onScroll();
  $("menu-btn").onclick = () => {
    const open = nav.classList.toggle("open");
    $("menu-btn").setAttribute("aria-expanded", open);
  };
  $("nav-links").onclick = (e) => { if (e.target.closest("a")) { nav.classList.remove("open"); $("menu-btn").setAttribute("aria-expanded", false); } };
  if (window.SITE?.REPO_URL && /^https:\/\//.test(SITE.REPO_URL)) { const a = $("repo-link"); a.href = SITE.REPO_URL; a.hidden = false; }

  /* ---------- reveal on scroll ---------- */
  const rio = new IntersectionObserver((es) => es.forEach((e) => {
    if (e.isIntersecting) { e.target.classList.add("in"); rio.unobserve(e.target); }
  }), { threshold: 0.12, rootMargin: "0px 0px -6% 0px" });
  const watch = () => document.querySelectorAll(".rv:not(.in)").forEach((el) => rio.observe(el));
  watch();

  /* ---------- tooltip ---------- */
  const tip = $("tip");
  document.addEventListener("pointermove", (e) => {
    const t = e.target.closest("[data-tip]");
    if (!t) { tip.classList.remove("on"); return; }
    tip.textContent = t.getAttribute("data-tip");
    const x = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 10), y = e.clientY + 18;
    tip.style.left = x + "px"; tip.style.top = (y + tip.offsetHeight > innerHeight ? e.clientY - tip.offsetHeight - 12 : y) + "px";
    tip.classList.add("on");
  }, { passive: true });
  addEventListener("scroll", () => tip.classList.remove("on"), { passive: true });

  /* ---------- hero background: grid cells light up like perturbed values ---------- */
  (function rain() {
    const cv = $("rain"), ctx = cv.getContext("2d");
    if (reduce) return;
    const cells = [];
    let W = 0, H = 0, dpr = 1, last = 0, run = true;
    const size = () => { dpr = Math.min(2, devicePixelRatio || 1); W = cv.clientWidth; H = cv.clientHeight; cv.width = W * dpr; cv.height = H * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0); };
    new ResizeObserver(size).observe(cv); size();
    new IntersectionObserver(([e]) => { run = e.isIntersecting; if (run) requestAnimationFrame(tick); }).observe(cv);
    function tick(t) {
      if (!run) return;
      if (t - last > 140 && cells.length < 26) {
        last = t;
        const c = Math.floor(Math.random() * (W / 56)), r = Math.floor(Math.random() * (H / 56));
        cells.push({ x: c * 56, y: r * 56, t0: t, bad: Math.random() < 0.28 });
      }
      ctx.clearRect(0, 0, W, H);
      for (let i = cells.length - 1; i >= 0; i--) {
        const c = cells[i], p = (t - c.t0) / 2600;
        if (p >= 1) { cells.splice(i, 1); continue; }
        const a = Math.sin(p * Math.PI) * (c.bad ? 0.22 : 0.16);
        ctx.fillStyle = c.bad ? `rgba(244,114,48,${a})` : `rgba(0,168,98,${a})`;
        ctx.fillRect(c.x + 1, c.y + 1, 55, 55);
      }
      requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);
  })();

  /* ---------- SQL highlighting (shared with the playground) ---------- */
  const KW = /^(select|from|where|and|or|not|in|is|null|as|on|join|left|right|inner|outer|cross|group|by|order|having|limit|offset|distinct|case|when|then|else|end|with|union|all|exists|between|like|asc|desc|cast|count|sum|avg|min|max|round|iif|coalesce|ifnull|substr|strftime|real|integer|text|over|partition)$/i;
  function hlSql(sql) {
    return (sql || "").replace(/(--[^\n]*)|('(?:[^']|'')*'|"[^"]*"|`[^`]*`)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][A-Za-z0-9_]*)|([^\w'"`-]+|-)/g, (m, c, s, n, w) => {
      if (c) return `<span class="tk-c">${esc(c)}</span>`;
      if (s) return `<span class="tk-s">${esc(s)}</span>`;
      if (n) return `<span class="tk-n">${esc(n)}</span>`;
      if (w) return KW.test(w) ? `<span class="tk-k">${esc(w)}</span>` : esc(w);
      return esc(m);
    });
  }
  window.hlSql = hlSql;

  /* ---------- token diff (LCS) ---------- */
  const toks = (s) => (s || "").match(/'[^']*'|"[^"]*"|`[^`]*`|\w+|[^\s\w]/g) || [];
  function lcsKeep(a, b) {
    const n = a.length, m = b.length, dp = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
      dp[i][j] = a[i].toLowerCase() === b[j].toLowerCase() ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    const ka = new Set(), kb = new Set();
    for (let i = 0, j = 0; i < n && j < m;) {
      if (a[i].toLowerCase() === b[j].toLowerCase()) { ka.add(i); kb.add(j); i++; j++; }
      else if (dp[i + 1][j] >= dp[i][j + 1]) i++; else j++;
    }
    return [ka, kb];
  }
  function markSql(sql, keep) {
    let out = "", rest = sql || "", i = 0;
    for (const t of toks(sql)) {
      const p = rest.indexOf(t);
      out += esc(rest.slice(0, p)) + (keep.has(i) ? esc(t) : `<mark>${esc(t)}</mark>`);
      rest = rest.slice(p + t.length); i++;
    }
    return out + esc(rest);
  }
  const rowsTxt = (r) => !r ? "" : !r.ok ? "error: " + (r.error || "") :
    r.rows.slice(0, 3).map((x) => "(" + x.map((v) => (v === null ? "NULL" : String(v))).join(", ") + ")").join(" ") + (r.n > 3 ? `  … ${r.n} rows` : "");

  /* ---------- count-up ---------- */
  function countUp(el, target, fmt, prefix = "") {
    const f = { pct1: (v) => (v * 100).toFixed(1) + "%", pct0: (v) => Math.round(v * 100) + "%", int: (v) => String(Math.round(v)) }[fmt];
    if (reduce) { el.textContent = prefix + f(target); return; }
    const t0 = performance.now(), D = 1400;
    const step = (t) => {
      const p = Math.min(1, (t - t0) / D), e = 1 - Math.pow(1 - p, 3);
      el.textContent = prefix + f(target * e);
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  RBL.then(([R, P]) => {
    const H = R.headline, best = H.best_ex_model, E6 = R.e6;
    const counts = { best_ex: best.ex, best_aud: best.audited, pooled_luck: H.pooled_luck_rate,
      true_share: H.estimated_truly_wrong_share_of_ex_correct, false_alarms: E6.rewrites.false_alarms };
    const cio = new IntersectionObserver((es) => es.forEach((e) => {
      if (!e.isIntersecting) return;
      e.target.querySelectorAll("[data-count]").forEach((el) => countUp(el, counts[el.dataset.count], el.dataset.fmt, el.dataset.prefix || ""));
      cio.unobserve(e.target);
    }), { threshold: 0.4 });
    cio.observe($("stats"));

    $("f-meta").textContent = `${R.meta.e0.n_kept} of ${R.meta.e0.n_questions} questions kept (${R.meta.e0.n_dropped} gold query timed out). K = ${R.meta.k} copies per database.`;
    $("f-models").textContent = "Models: " + Object.values(R.meta.models).join(", ");
    $("bib-copy").onclick = async () => {
      try { await navigator.clipboard.writeText($("bib").textContent); $("bib-copy").textContent = "Copied"; }
      catch { $("bib-copy").textContent = "Select and copy"; }
      setTimeout(() => ($("bib-copy").textContent = "Copy"), 1800);
    };

    hero(R);
    findings(R);
    how(R, P);
    explore(R);
    semantic(R);
    cases(R);
    validation(R);
    faq(R);
    watch();
  }).catch((e) => console.error("Could not load data", e));

  /* ---------- hero animation: a real lucky query ---------- */
  function hero(R) {
    const c = R.cases.find((x) => x.id === "base:mid|228") || R.cases.find((x) => x.manual?.truly_wrong) || R.cases[0];
    $("hv-title").textContent = `${c.db_id} · question ${c.question_id} · ${MODEL[c.alias].name.toLowerCase()} model`;
    const vals = (r) => (r && r.ok ? r.rows.map((x) => x.join(", ")).slice(0, 1).join("") + (r.n > 1 ? "…" : "") : "error");
    const seed = +c.variant.tag.replace(/\D+/g, "");
    const n = 6, known = c.failed_variants === c.n_valid;
    const tiles = Array.from({ length: n }, (_, i) => {
      if (i === 0) return { name: "Original", ok: true, v: `${vals(c.original.pred)} = ${vals(c.original.gold)}` };
      if (i - 1 === seed) return { name: "Copy " + i, ok: false, v: `${vals(c.variant.pred)} ≠ ${vals(c.variant.gold)}` };
      return { name: "Copy " + i, ok: known ? false : null, v: known ? "≠" : "" };
    });
    const dbIcon = '<svg class="db" viewBox="0 0 26 30" fill="none" stroke="currentColor" stroke-width="1.6"><ellipse cx="13" cy="6" rx="10" ry="4"/><path d="M3 6v18c0 2.2 4.5 4 10 4s10-1.8 10-4V6M3 15c0 2.2 4.5 4 10 4s10-1.8 10-4"/></svg>';
    $("hv-checks").innerHTML = tiles.map((t) => `<div class="chk">${dbIcon}<b>${t.name}</b><span class="v"></span></div>`).join("");
    $("hv-note").textContent = `Real case from the study: ${c.manual?.reason || "the model's query returns the same rows by coincidence"}.`;
    const els = [...$("hv-checks").children], q = $("hv-q"), sql = c.pred_sql.replace(/\n\s*/g, "\n").trim();
    const exB = $("hv-ex"), audB = $("hv-aud");
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
    const setBox = (el, cls, txt) => { el.className = "vbox " + (cls || ""); el.querySelector("b").textContent = txt; };
    let visible = true;
    new IntersectionObserver(([e]) => (visible = e.isIntersecting)).observe($("hv-q"));
    async function loop() {
      for (;;) {
        els.forEach((e) => { e.className = "chk"; e.querySelector(".v").textContent = ""; });
        setBox(exB, "", "…"); setBox(audB, "", "…");
        if (reduce) { q.innerHTML = hlSql(sql); }
        else for (let i = 0; i <= sql.length; i += 3) { q.innerHTML = hlSql(sql.slice(0, i)) + '<span class="caret"></span>'; await sleep(16); }
        q.innerHTML = hlSql(sql);
        for (let i = 0; i < n; i++) {
          const t = tiles[i], el = els[i];
          el.classList.add("run"); await sleep(reduce ? 0 : 650);
          el.classList.remove("run");
          if (t.ok !== null) el.classList.add(t.ok ? "ok" : "bad");
          el.querySelector(".v").textContent = t.v;
          if (i === 0) setBox(exB, "ok", "✓ Correct");
        }
        setBox(audB, "bad", "✗ Right by luck");
        await sleep(6500);
        while (!visible) await sleep(500);
        if (reduce) return;
      }
    }
    loop();
  }

  /* ---------- findings ---------- */
  function findings(R) {
    const main = R.e2.filter((r) => r.subset === "all").sort((a, b) => b.ex - a.ex), MAX = 0.4;
    $("mbars").innerHTML = main.map((r) => {
      const m = MODEL[alias(r.source)];
      return `<div class="mbar"><div class="who"><b>${m.name} model</b><span data-v="${pc(r.ex)} → ${pc(r.audited)} · ${r.n_luck}/${r.n_ex_correct} lucky">${m.desc}</span></div>
        <div class="mtrack"><div class="rail"></div>
          <div class="mfill" data-w="${(r.ex / MAX) * 100}"><div class="a" style="width:${(r.audited / r.ex) * 100}%" data-tip="Audited accuracy ${pc(r.audited)} (95% CI ${pc(r.audited_lo)}–${pc(r.audited_hi)})"></div><div class="l" style="flex:1" data-tip="Right by luck: ${r.n_luck} answers, ${r.inflation_pp.toFixed(1)} points (luck rate ${pc(r.luck_rate)}, 95% CI ${pc(r.luck_rate_lo)}–${pc(r.luck_rate_hi)})"></div></div>
          <div class="mlab" style="left:${(r.ex / MAX) * 100}%"><b>${pc(r.ex)}</b> → <b>${pc(r.audited)}</b> · ${r.n_luck}/${r.n_ex_correct} lucky</div></div></div>`;
    }).join("");
    const card = $("main-card");
    new IntersectionObserver(([e], o) => {
      if (!e.isIntersecting) return;
      card.querySelectorAll(".mfill").forEach((f) => (f.style.width = f.dataset.w + "%"));
      card.classList.add("in"); o.disconnect();
    }, { threshold: 0.3 }).observe(card);

    const items = main.map((r) => ({ name: MODEL[alias(r.source)].name, color: MODEL[alias(r.source)].hex, a: r.rank_ex, b: r.rank_audited, av: pc(r.ex), bv: pc(r.audited) }));
    Charts.slope($("slope"), items, { left: "Execution accuracy", right: "Audited", aria: "Model ranks before and after the audit" });
    Charts.animate($("slope"));
    const pw = R.e2_pairwise.filter((r) => r.metric === "audited");
    const smallest = pw.reduce((a, b) => (Math.abs(a.diff) < Math.abs(b.diff) ? a : b));
    $("rank-note").textContent = `No swaps: every pairwise gap stays significant after the audit (paired bootstrap). The smallest, ${MODEL[alias(smallest.b)].name.toLowerCase()} over ${MODEL[alias(smallest.a)].name.toLowerCase()}, is ${(-smallest.diff * 100).toFixed(1)} points (95% CI ${(-smallest.hi * 100).toFixed(1)} to ${(-smallest.lo * 100).toFixed(1)}).`;
  }

  /* ---------- how it works ---------- */
  function how(R, P) {
    const main = R.e2.filter((r) => r.subset === "all").sort((a, b) => b.ex - a.ex);
    $("vis-models").innerHTML = main.map((r) => {
      const a = alias(r.source), m = MODEL[a];
      return `<div class="model-row"><div class="av" style="background:${m.hex}">${m.name[0]}</div><div><b>${esc(R.meta.models[a])}</b><span>${m.desc}</span></div><div class="bar"><i style="--w:${(r.ex / 0.4) * 100}%;background:${m.hex}"></i></div><b class="num" style="width:52px;text-align:right">${pc(r.ex)}</b></div>`;
    }).join("");

    // real rows: original vs first audit copy
    const S = P.sample, tbl = $("vis-table"), chips = [...$("vis-perts").children];
    let showCopy = false;
    function drawTable() {
      const used = new Set();
      let h = `<tr>${S.cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>`;
      S.original.forEach((row, i) => {
        const cp = S.copy[i];
        if (showCopy && !cp) { used.add("delete"); h += `<tr class="del">${row.map((v) => `<td>${esc(v)}</td>`).join("")}</tr>`; return; }
        h += "<tr>" + row.map((v, j) => {
          if (!showCopy) return `<td>${esc(v)}</td>`;
          const w = cp[j];
          if (w === null && v !== null) { used.add("null"); return `<td class="nul">NULL</td>`; }
          if (w !== v) { used.add("shuffle"); return `<td class="chg">${esc(w)}</td>`; }
          return `<td>${esc(w)}</td>`;
        }).join("") + "</tr>";
      });
      if (showCopy) S.inserted.forEach((row) => { used.add("insert"); h += `<tr class="new">${row.map((v) => `<td>${v === null ? "NULL" : esc(v)}</td>`).join("")}</tr>`; });
      tbl.innerHTML = h;
      chips.forEach((c) => c.classList.toggle("on", used.has(c.textContent)));
      $("vis-pt-title").textContent = `${S.table} table · ${showCopy ? "audit copy 1" : "original"}`;
    }
    drawTable();
    if (!reduce) setInterval(() => { showCopy = !showCopy; drawTable(); }, 2600);
    else { showCopy = true; drawTable(); }

    const c = R.cases.find((x) => x.id === "base:mid|228") || R.cases[0];
    const seed = +c.variant.tag.replace(/\D+/g, ""), all = c.failed_variants === c.n_valid;
    const v = (r) => (r && r.ok ? r.rows.map((x) => x.join(", "))[0] : "–");
    $("vis-run-sub").textContent = `“${c.question.slice(0, 90)}${c.question.length > 90 ? "…" : ""}”`;
    $("vis-runs").innerHTML = `<div class="runline" style="background:transparent;color:var(--muted);padding:0 12px"><span>database</span><span>gold</span><span>model</span><span></span></div>` +
      Array.from({ length: 6 }, (_, i) => {
        const ok = i === 0, isSeed = i - 1 === seed;
        const g = ok ? v(c.original.gold) : isSeed ? v(c.variant.gold) : "…", p = ok ? v(c.original.pred) : isSeed ? v(c.variant.pred) : "…";
        const st = ok ? ["var(--good)", "✓"] : (isSeed || all) ? ["var(--bad)", "✗"] : ["#9aa6a0", "?"];
        return `<div class="runline"><span>${i ? "copy " + i : "original"}</span><span>${esc(g)}</span><span>${esc(p)}</span><span class="st" style="background:${st[0]}">${st[1]}</span></div>`;
      }).join("");
    $("vis-run-cap").textContent = `This ${MODEL[c.alias].name.toLowerCase()}-model answer fails on ${c.failed_variants} of ${c.n_valid} valid copies; values shown where the study stored them.`;

    const steps = [...document.querySelectorAll("#how-steps .step")], cards = [...document.querySelectorAll(".vis-card")];
    const set = (i) => { steps.forEach((s, j) => s.classList.toggle("on", j === i)); cards.forEach((c, j) => c.classList.toggle("on", j === i)); };
    set(0);
    const sio = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) set(+e.target.dataset.s); }), { rootMargin: "-45% 0px -45% 0px" });
    steps.forEach((s) => sio.observe(s));
  }

  /* ---------- explore tabs ---------- */
  function explore(R) {
    const el = $("ex-chart");
    let tab = "db", model = "large";
    const fin = new Set(R.meta.finance_dbs);
    const conf = R.cases.filter((c) => c.manual?.truly_wrong);
    function render() {
      $("ex-model").style.visibility = tab === "db" || tab === "type" ? "visible" : "hidden";
      const src = "base:" + model, mname = MODEL[model].name.toLowerCase();
      el.innerHTML = "";
      if (tab === "db") {
        const rows = R.e3.filter((r) => r.source === src && r.dimension === "db_id" && r.n_ex_correct > 0).sort((a, b) => b.luck_rate - a.luck_rate || b.n_ex_correct - a.n_ex_correct);
        const none = R.e3.filter((r) => r.source === src && r.dimension === "db_id" && r.n_ex_correct === 0).map((r) => r.group.replace(/_/g, " "));
        const finRow = R.e3.find((r) => r.source === src && r.dimension === "finance" && r.group === "finance");
        $("ex-title").textContent = `Luck rate by database, ${mname} model`;
        $("ex-sub").textContent = "Right-by-luck answers over execution-accurate answers. Finance databases are tagged.";
        Charts.hbars(el, rows.map((r) => ({ label: r.group.replace(/_/g, " "), value: r.luck_rate, text: `${pc(r.luck_rate, 0)} · ${r.n_luck}/${r.n_ex_correct}`,
          color: fin.has(r.group) ? "var(--brand)" : "var(--luck)", tag: fin.has(r.group) ? "finance" : "", strong: fin.has(r.group),
          tip: `${r.group}: ${r.n_luck} of ${r.n_ex_correct} EX-correct answers right by luck (95% CI ${pc(r.luck_rate_lo, 0)}–${pc(r.luck_rate_hi, 0)})` })), { max: 1, aria: "Luck rate by database" });
        $("ex-note").textContent = (finRow ? `Finance subset: ${finRow.n_luck} of ${finRow.n_ex_correct} execution-accurate answers right by luck. ` : "") + (none.length ? `No execution-accurate answers on: ${none.join(", ")}.` : "");
      } else if (tab === "k") {
        const ks = [...new Set(R.e4.map((r) => r.k))].sort((a, b) => a - b);
        const ser = [["base:small", "Small", MODEL.small.hex], ["base:mid", "Mid", MODEL.mid.hex], ["base:large", "Large", MODEL.large.hex], ["mutant", "Mutants", "#f2a600"]]
          .map(([s, name, color]) => ({ name, color, vals: ks.map((k) => R.e4.find((r) => r.source === s && r.k === k).luck_rate), tips: ks.map((k) => { const r = R.e4.find((x) => x.source === s && x.k === k); return `${r.n_luck}/${r.n_ex_correct}`; }) }));
        $("ex-title").textContent = "More copies catch more luck";
        $("ex-sub").textContent = "Luck rate as the number of perturbed copies K grows. Mutants are gold queries with a planted bug that still pass on the original.";
        Charts.lines(el, ser, ks, { ymax: 0.5, step: 0.1, fmt: (v, d = 0) => (v * 100).toFixed(d) + "%", xfmt: (k) => "K = " + k, aria: "Luck rate by number of copies" });
        $("ex-note").textContent = "Gains flatten after K = 5, the setting used for every headline number.";
      } else if (tab === "type") {
        const rows = R.e5.filter((r) => r.source === src).sort((a, b) => (a.perturbation === "all") - (b.perturbation === "all") || b.luck_rate - a.luck_rate);
        $("ex-title").textContent = `Which perturbation catches most, ${mname} model`;
        $("ex-sub").textContent = "Luck rate when every copy uses a single perturbation type, against all five combined.";
        Charts.hbars(el, rows.map((r) => ({ label: r.perturbation === "all" ? "all five combined" : r.perturbation, value: r.luck_rate, text: `${pc(r.luck_rate)} · ${r.n_luck}/${r.n_ex_correct}`,
          color: r.perturbation === "all" ? "var(--ink)" : "var(--luck)", strong: r.perturbation === "all" })), { max: 0.5, aria: "Luck rate by perturbation type" });
        $("ex-note").textContent = "No single perturbation finds everything; combining them catches the most.";
      } else {
        const cnt = {};
        conf.forEach((c) => (cnt[c.manual.category] = (cnt[c.manual.category] || 0) + 1));
        const rows = Object.entries(cnt).sort((a, b) => b[1] - a[1]);
        $("ex-title").textContent = "What was actually wrong";
        $("ex-sub").textContent = `Error type of the ${conf.length} flagged answers confirmed wrong in the manual check, all models.`;
        Charts.hbars(el, rows.map(([k, v]) => ({ label: k.replace(/_/g, " "), value: v, text: `${v} of ${conf.length}`, color: "var(--aud)" })), { aria: "Confirmed error types" });
        $("ex-note").textContent = `The automatic AST labeller agreed with the manual label on ${pc(R.e7_manual.primary_agreement, 0)} of 50 cases, so manual labels are shown.`;
      }
      Charts.replay(el);
    }
    Charts.animate(el);
    const tabs = (id, key, fn) => $(id).addEventListener("click", (e) => {
      const b = e.target.closest("button"); if (!b) return;
      [...$(id).children].forEach((x) => x.setAttribute("aria-selected", x === b));
      fn(b.dataset[key]); render();
    });
    tabs("ex-tabs", "t", (v) => (tab = v));
    tabs("ex-model", "m", (v) => (model = v));
    render();
  }

  function semantic(R) {
    const el = $("sem-chart");
    Charts.intervals(el, R.e8.map((r) => ({ name: MODEL[r.model].name + " model", rows: [
      { label: "EX gain", v: r.ex_gain_pp, lo: r.ex_gain_lo_pp, hi: r.ex_gain_hi_pp, color: "#f47230" },
      { label: "Audited gain", v: r.audited_gain_pp, lo: r.audited_gain_lo_pp, hi: r.audited_gain_hi_pp, color: "#257de0" }] })),
      { domain: [-6, 10], step: 2, aria: "Gain from column descriptions" });
    Charts.animate(el);
    const L = R.e8.find((r) => r.model === "large");
    $("sem-explain").innerHTML = `For every model the audited gain is smaller than the EX gain. For the large model the difference is significant: <b>${L.audited_minus_ex_gain_pp.toFixed(1)} points</b> (95% CI ${L.audited_minus_ex_gain_lo_pp.toFixed(1)} to ${L.audited_minus_ex_gain_hi_pp.toFixed(1)}), and its luck rate rises from ${pc(L.luck_rate_base)} to ${pc(L.luck_rate_semantic)}. Descriptions make some answers pass by luck rather than by being right.`;
  }

  /* ---------- cases ---------- */
  function cases(R) {
    const order = (c) => (c.manual ? (c.manual.truly_wrong ? 0 : 2) : 1);
    const sorted = R.cases.slice().sort((a, b) => order(a) - order(b) || b.finance - a.finance);
    let filter = "wrong", cur = null;
    const list = $("c-list");
    function render() {
      const items = sorted.filter((c) => filter === "all" || (filter === "wrong" ? c.manual?.truly_wrong : c.manual && !c.manual.truly_wrong));
      if (!items.includes(cur)) cur = items[0];
      $("c-count").textContent = `${items.length} case${items.length === 1 ? "" : "s"}`;
      list.innerHTML = items.map((c, i) => `<button aria-pressed="${c === cur}" data-i="${i}">${esc(c.question.slice(0, 96))}${c.question.length > 96 ? "…" : ""}
        <span class="tags"><span class="tg">${MODEL[c.alias].name} model</span><span class="tg">${esc(c.db_id.replace(/_/g, " "))}</span>${c.finance ? '<span class="tg fin">finance</span>' : ""}${c.manual ? (c.manual.truly_wrong ? '<span class="tg bad">confirmed wrong</span>' : '<span class="tg ok">false alarm</span>') : ""}</span></button>`).join("");
      list.onclick = (e) => { const b = e.target.closest("button"); if (b) { cur = items[+b.dataset.i]; render(); } };
      detail(cur);
    }
    function detail(c) {
      const d = $("c-detail");
      if (!c) { d.innerHTML = ""; return; }
      const [ka, kb] = lcsKeep(toks(c.gold_sql), toks(c.pred_sql));
      const copy = "copy " + (+c.variant.tag.replace(/\D+/g, "") + 1);
      d.innerHTML = `<article class="review">
        <div class="review-h"><div class="meta">Question ${c.question_id} · ${esc(c.db_id)} · ${esc(c.difficulty)} · ${MODEL[c.alias].name} model (${esc(c.model)})</div>
          <h3>${esc(c.question)}</h3>${c.evidence ? `<div class="hint">Hint given to the model: ${esc(c.evidence)}</div>` : ""}</div>
        <div class="diff"><div class="gold"><h4>Reference SQL (gold)</h4><pre>${markSql(c.gold_sql, ka)}</pre></div><div class="pred"><h4>Model's SQL</h4><pre>${markSql(c.pred_sql, kb)}</pre></div></div>
        <div class="outcome"><div class="oc ok"><b>✓ Original database: same rows</b><code>gold  ${esc(rowsTxt(c.original.gold))}</code><code>model ${esc(rowsTxt(c.original.pred))}</code></div>
          <div class="oc no"><b>✗ Audit ${esc(copy)}: rows differ</b><code>gold  ${esc(rowsTxt(c.variant.gold))}</code><code>model ${esc(rowsTxt(c.variant.pred))}</code></div></div>
        <div class="verdict">${c.manual ? `<b>${c.manual.truly_wrong ? "Manual check: truly wrong." : "Manual check: false alarm, the query is acceptable."}</b> ${esc(c.manual.reason.replace(/[.\s]*$/, "."))}` : "Not in the manual sample."} Fails on ${c.failed_variants} of ${c.n_valid} valid copies.</div>
      </article>`;
    }
    $("c-filter").addEventListener("click", (e) => {
      const b = e.target.closest("button"); if (!b) return;
      [...$("c-filter").children].forEach((x) => x.setAttribute("aria-selected", x === b));
      filter = b.dataset.f; render();
    });
    render();
  }

  /* ---------- validation ---------- */
  function validation(R) {
    const E6 = R.e6, M = E6.mutants.all, hc = E6.human_check;
    const ic = {
      check: '<svg viewBox="0 0 24 24" fill="none" stroke="#00a862" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
      bug: '<svg viewBox="0 0 24 24" fill="none" stroke="#00a862" stroke-width="2" stroke-linecap="round"><rect x="7" y="7" width="10" height="13" rx="5"/><path d="M12 7V4M7 12H3M21 12h-4M7 17l-3 2M17 17l3 2M7 9L4 7M17 9l3-2"/></svg>',
      eye: '<svg viewBox="0 0 24 24" fill="none" stroke="#f47230" stroke-width="2" stroke-linecap="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>',
    };
    $("vgrid").innerHTML = [
      ["check", pc(E6.gold_vs_gold.luck_rate, 0), `of ${E6.gold_vs_gold.n} gold queries flagged when audited against themselves`, ""],
      ["check", `${E6.rewrites.false_alarms}/${E6.rewrites.n}`, "hand-written equivalent rewrites wrongly rejected (aliases, JOIN ↔ subquery, IN ↔ EXISTS)", ""],
      ["bug", pc(M.caught_audit, 0), `of ${M.ex_correct.toLocaleString()} lucky mutants caught, against ${pc(M.caught_strict_ex)} for strict EX`, ""],
      ["eye", pc(hc.precision, 0), `of 50 real flags confirmed wrong by hand (95% CI ${pc(hc.precision_ci[0], 0)}–${pc(hc.precision_ci[1], 0)}): the audit over-flags`, "warn"],
    ].map(([i, b, p, cls], k) => `<div class="vcard rv d${k} ${cls}"><div class="ico">${ic[i]}</div><div class="big">${esc(b)}</div><p>${esc(p)}</p></div>`).join("");
    const ops = Object.entries(E6.mutants).filter(([k]) => k !== "all").sort((a, b) => b[1].caught_audit - a[1].caught_audit);
    const mut = $("mut-chart");
    Charts.hbars(mut, ops.map(([k, v]) => ({ label: k.replace(/_/g, " "), value: v.caught_audit, text: `${pc(v.caught_audit, 0)} of ${v.ex_correct}`, color: "var(--aud)",
      tip: `${k}: audit catches ${pc(v.caught_audit)} of ${v.ex_correct} lucky mutants (95% CI ${pc(v.caught_audit_ci[0], 0)}–${pc(v.caught_audit_ci[1], 0)})` })), { max: 1, aria: "Mutants caught by operator" });
    Charts.animate(mut);
    $("cmp-sub").textContent = `Share of the ${M.ex_correct.toLocaleString()} lucky mutants each method rejects. EX catches none by construction.`;
    const cmp = $("cmp-chart");
    Charts.hbars(cmp, [["Execution accuracy", M.caught_ex, "#9aa6a0"], ["Strict EX", M.caught_strict_ex, "#9aa6a0"], ["Audit", M.caught_audit, "var(--brand)"], ["Audit or strict EX", M.caught_audit_or_strict, "var(--brand)"]]
      .map(([k, v, c]) => ({ label: k, value: v, text: pc(v), color: c, strong: k.startsWith("Audit") })), { max: 0.4, labelW: 150, valueW: 60, aria: "Audit vs strict EX" });
    Charts.animate(cmp);
    $("human-note").textContent = `Manual check: ${hc.sample}; ${hc.reviewer}.`;
  }

  /* ---------- FAQ ---------- */
  function faq(R) {
    const H = R.headline, hc = R.e6.human_check, m = R.e6.mutants;
    const qa = [
      [`Is ${pc(H.pooled_luck_rate, 0)} the real error rate?`, `No. It is an upper bound. The audit flags ${H.pooled_n_luck} of ${H.pooled_n_ex_correct} execution-accurate answers, but a manual check found only ${pc(hc.precision, 0)} of 50 flags truly wrong (95% CI ${pc(hc.precision_ci[0], 0)}–${pc(hc.precision_ci[1], 0)}). Multiplying the two gives about ${pc(H.estimated_truly_wrong_share_of_ex_correct, 0)} of "correct" answers truly wrong, a point estimate without an interval.`],
      ["Why does the audit flag correct queries?", "Perturbed copies can break assumptions that hold in the real data, such as a column that is never NULL in practice or a table that stores each pair once. Queries that differ from gold only in such details return different rows on a copy and get flagged."],
      ["Did the leaderboard change?", "No. The gaps between models are larger than the luck each one carries, and every pairwise difference stays significant after the audit. With only three models this is a statement about these models, not about leaderboards in general."],
      ["Who did the manual check?", `${hc.reviewer.charAt(0).toUpperCase() + hc.reviewer.slice(1)}. The labels and reasons are published in controls/human_check.csv so that an independent person can re-label them.`],
      ["Which models were tested?", `${Object.entries(R.meta.models).map(([k, v]) => `${MODEL[k].name}: ${v}`).join("; ")}. NVIDIA NIM offered no working dense 8B or 70B chat model, so sizes are ranked by active parameters.`],
      ["What can the audit miss?", `Bugs that no perturbation exposes. Swapping an inner join for a left join is caught in only ${pc(m.inner_to_left_join.caught_audit, 0)} of mutants, because every inserted row keeps a valid foreign key. The study covers SQLite only, ${R.meta.e0.n_kept} questions, three models and five copies.`],
      ["Can a timeout change a verdict?", "Yes. A query close to the 30-second limit can time out on a busy machine and finish on a quiet one. The playground keeps the study's recorded verdict for such queries and stops any query after 25 seconds."],
      ["Why are most questions labelled challenging?", "This Mini-Dev release labels 459 of 499 kept questions as challenging, so the difficulty breakdown says little. BIRD also has known annotation errors: a gold query can itself be wrong."],
    ];
    $("faq-list").innerHTML = qa.map(([q, a], i) => `<details ${i === 0 ? "open" : ""}><summary>${esc(q)}</summary><div class="ans">${esc(a)}</div></details>`).join("");
  }
})();
