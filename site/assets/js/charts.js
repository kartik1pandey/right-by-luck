/* Small SVG chart kit: horizontal bars, lines, slope and interval charts.
   Every chart redraws at its container width and animates in when it scrolls into view. */
(() => {
  const NS = "http://www.w3.org/2000/svg";
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  // Draw at the container's width; redraw when it changes.
  function sized(el, draw) {
    let w = -1;
    const run = () => { const cw = Math.round(el.clientWidth); if (cw && cw !== w) { w = cw; draw(cw); } };
    const ro = new ResizeObserver(run);
    ro.observe(el);
    run();
    return () => { w = -1; run(); };
  }

  // Animate when visible; replay(el) re-triggers after a data switch.
  const io = new IntersectionObserver((es) => es.forEach((e) => {
    if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); }
  }), { threshold: 0.25 });
  function animate(el) { io.observe(el); }
  function replay(el) {
    if (!el.classList.contains("in")) return;
    el.classList.remove("in");
    void el.offsetWidth;
    requestAnimationFrame(() => el.classList.add("in"));
  }

  /* Horizontal bars. rows: {label, value, text, color, tip, tag, strong} */
  function hbars(el, rows, opt = {}) {
    const max = opt.max ?? Math.max(...rows.map((r) => r.value), 1e-9);
    return sized(el, (W) => {
      const small = W < 520;
      const LW = opt.labelW ?? Math.min(small ? 120 : 210, W * 0.36), VW = opt.valueW ?? (small ? 74 : 110);
      const RH = opt.rowH ?? 38, BH = opt.barH ?? 18, PW = Math.max(40, W - LW - VW - 16);
      const H = rows.length * RH;
      let s = `<svg width="${W}" height="${H}" role="img" aria-label="${esc(opt.aria || "Bar chart")}">`;
      for (let g = 0; g <= 4; g++) {
        const x = LW + (PW * g) / 4;
        s += `<line class="gridline" x1="${x}" x2="${x}" y1="0" y2="${H}" stroke-dasharray="${g ? "2 4" : ""}"/>`;
      }
      rows.forEach((r, i) => {
        const y = i * RH + (RH - BH) / 2, w = Math.max(r.value > 0 ? 3 : 0, (r.value / max) * PW);
        const tagW = r.tag ? r.tag.length * 6.4 + 12 : 0;
        const maxc = Math.floor((LW - 8 - (r.tag && !small ? tagW + 6 : 0)) / 6.9), lab = r.label.length > maxc ? r.label.slice(0, maxc - 1) + "…" : r.label;
        s += `<text class="lab-t" x="0" y="${y + BH / 2 + 4.5}" font-weight="${r.strong ? 600 : 400}">${esc(lab)}</text>`;
        if (r.tag && !small) {
          const tx = Math.min(LW - tagW - 8, lab.length * 7.2 + 8);
          s += `<rect x="${tx}" y="${y + BH / 2 - 9}" width="${tagW}" height="18" rx="9" fill="#e3f6ec"/><text x="${tx + tagW / 2}" y="${y + BH / 2 + 4}" font-size="11" font-weight="500" text-anchor="middle" fill="#00754a">${esc(r.tag)}</text>`;
        }
        s += `<rect x="${LW}" y="${y}" width="${PW}" height="${BH}" rx="5" fill="rgba(11,18,21,.035)"/>`;
        s += `<rect class="grow" style="transition-delay:${i * 60}ms" x="${LW}" y="${y}" width="${w}" height="${BH}" rx="5" fill="${r.color || "var(--luck)"}"/>`;
        s += `<rect x="0" y="${i * RH}" width="${W}" height="${RH}" fill="transparent" data-tip="${esc(r.tip || r.label + ": " + r.text)}"/>`;
        s += `<text class="val-t" x="${W}" y="${y + BH / 2 + 4.5}" text-anchor="end">${esc(r.text)}</text>`;
      });
      el.innerHTML = s + "</svg>";
    });
  }

  /* Lines with direct end labels. series: {name, color, vals[]}; xs: labels */
  function lines(el, series, xs, opt = {}) {
    return sized(el, (W) => {
      const H = opt.height || 320, L = 44, R = W < 520 ? 92 : 130, T = 14, B = 34;
      const ymax = opt.ymax, x = (i) => L + (i / (xs.length - 1)) * (W - L - R), y = (v) => T + (1 - v / ymax) * (H - T - B);
      let s = `<svg width="${W}" height="${H}" role="img" aria-label="${esc(opt.aria || "Line chart")}">`;
      for (let g = 0; g <= ymax + 1e-9; g += opt.step) {
        s += `<line class="gridline" x1="${L}" x2="${W - R + 8}" y1="${y(g)}" y2="${y(g)}" stroke-dasharray="${g ? "2 4" : ""}"/><text class="axis-t" x="${L - 10}" y="${y(g) + 4}" text-anchor="end">${opt.fmt(g)}</text>`;
      }
      xs.forEach((k, i) => (s += `<text class="axis-t" x="${x(i)}" y="${H - 10}" text-anchor="middle">${esc(opt.xfmt ? opt.xfmt(k) : k)}</text>`));
      const ends = series.map((se) => ({ se, y: y(se.vals.at(-1)) })).sort((a, b) => a.y - b.y);
      for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 18) ends[i].y = ends[i - 1].y + 18;
      series.forEach((se, si) => {
        const pts = se.vals.map((v, i) => `${x(i)},${y(v)}`).join(" ");
        s += `<polyline class="draw" style="transition-delay:${si * 120}ms" pathLength="1" fill="none" stroke="${se.color}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" points="${pts}"/>`;
        se.vals.forEach((v, i) => {
          s += `<circle class="pop" style="transition-delay:${400 + si * 120 + i * 90}ms" cx="${x(i)}" cy="${y(v)}" r="5" fill="${se.color}" stroke="#fff" stroke-width="2"/>`;
          s += `<circle cx="${x(i)}" cy="${y(v)}" r="15" fill="transparent" data-tip="${esc(se.name)} · ${esc(opt.xfmt ? opt.xfmt(xs[i]) : xs[i])}: ${opt.fmt(v, 1)}${se.tips ? " · " + esc(se.tips[i]) : ""}"/>`;
        });
      });
      ends.forEach((e) => (s += `<text class="lab-t" x="${W - R + 16}" y="${e.y + 4.5}"><tspan font-weight="600">${esc(e.se.name)}</tspan> ${opt.fmt(e.se.vals.at(-1), 1)}</text>`));
      el.innerHTML = s + "</svg>";
    });
  }

  /* Slope: items {name, color, a, b, av, bv} with ranks a (left) and b (right), 1 = best */
  function slope(el, items, opt = {}) {
    return sized(el, (W) => {
      const n = items.length, H = 70 + n * 64, padX = W < 420 ? 86 : 118, x1 = padX, x2 = W - padX;
      const y = (r) => 46 + (r - 1) * 64;
      let s = `<svg width="${W}" height="${H}" role="img" aria-label="${esc(opt.aria || "Rank change")}">`;
      s += `<text class="axis-t" x="${x1}" y="16" text-anchor="middle">${esc(opt.left)}</text><text class="axis-t" x="${x2}" y="16" text-anchor="middle">${esc(opt.right)}</text>`;
      s += `<line class="gridline" x1="${x1}" x2="${x1}" y1="28" y2="${H - 8}"/><line class="gridline" x1="${x2}" x2="${x2}" y1="28" y2="${H - 8}"/>`;
      items.forEach((it, i) => {
        s += `<line class="draw" pathLength="1" style="transition-delay:${i * 150}ms" x1="${x1}" y1="${y(it.a)}" x2="${x2}" y2="${y(it.b)}" stroke="${it.color}" stroke-width="3" stroke-linecap="round"/>`;
        s += `<circle cx="${x1}" cy="${y(it.a)}" r="7" fill="${it.color}" stroke="#fff" stroke-width="2.5"/><circle cx="${x2}" cy="${y(it.b)}" r="7" fill="${it.color}" stroke="#fff" stroke-width="2.5"/>`;
        s += `<text class="lab-t" x="${x1 - 16}" y="${y(it.a) - 2}" text-anchor="end" font-weight="600">${esc(it.name)}</text><text class="axis-t" x="${x1 - 16}" y="${y(it.a) + 14}" text-anchor="end">#${it.a} · ${esc(it.av)}</text>`;
        s += `<text class="lab-t" x="${x2 + 16}" y="${y(it.b) - 2}" font-weight="600">${esc(it.name)}</text><text class="axis-t" x="${x2 + 16}" y="${y(it.b) + 14}">#${it.b} · ${esc(it.bv)}</text>`;
        s += `<line x1="${x1}" y1="${y(it.a)}" x2="${x2}" y2="${y(it.b)}" stroke="transparent" stroke-width="18" data-tip="${esc(it.name)}: rank ${it.a} by EX (${esc(it.av)}), rank ${it.b} audited (${esc(it.bv)})"/>`;
      });
      el.innerHTML = s + "</svg>";
    });
  }

  /* Intervals: groups {name, rows:[{label, v, lo, hi, color}]} on a shared axis around zero */
  function intervals(el, groups, opt = {}) {
    return sized(el, (W) => {
      const small = W < 560, LW = small ? 96 : 210, VW = small ? 62 : 90, rowH = 30, gap = 22;
      const [lo, hi] = opt.domain, X = (v) => LW + ((v - lo) / (hi - lo)) * (W - LW - VW - 12);
      const H = groups.length * (2 * rowH + gap) + 30 + (small ? 18 * groups.length : 0);
      let s = `<svg width="${W}" height="${H}" role="img" aria-label="${esc(opt.aria || "Interval chart")}">`;
      const stp = small ? opt.step * 2 : opt.step;
      for (let t = Math.ceil(lo / stp) * stp; t <= hi; t += stp) {
        s += `<line class="gridline" x1="${X(t)}" x2="${X(t)}" y1="0" y2="${H - 24}" stroke-dasharray="${t ? "2 4" : ""}" ${t ? "" : 'stroke="#9aa6a0"'}/><text class="axis-t" x="${X(t)}" y="${H - 6}" text-anchor="middle">${t > 0 ? "+" : ""}${t}</text>`;
      }
      let yy = small ? 18 : 0;
      groups.forEach((g, gi) => {
        s += small ? `<text class="lab-t" x="0" y="${yy - 4}" font-weight="600">${esc(g.name)}</text>` : `<text class="lab-t" x="0" y="${yy + rowH / 2 + 8}" font-weight="600">${esc(g.name)}</text>`;
        g.rows.forEach((r, i) => {
          const y = yy + i * rowH + rowH / 2 + 4;
          s += `<text class="axis-t" x="${small ? 0 : 108}" y="${y + 4}">${small ? esc(r.label.split(" ")[0]) : esc(r.label)}</text>`;
          s += `<line class="grow-x" style="transition-delay:${gi * 120 + i * 60}ms" x1="${X(r.lo)}" x2="${X(r.hi)}" y1="${y}" y2="${y}" stroke="${r.color}" stroke-width="3" stroke-linecap="round" opacity=".45"/>`;
          s += `<circle class="pop" style="transition-delay:${300 + gi * 120 + i * 60}ms" cx="${X(r.v)}" cy="${y}" r="7" fill="${r.color}" stroke="#fff" stroke-width="2.5"/>`;
          s += `<rect x="${LW}" y="${y - rowH / 2}" width="${W - LW}" height="${rowH}" fill="transparent" data-tip="${esc(g.name)}, ${esc(r.label)}: ${r.v >= 0 ? "+" : ""}${r.v.toFixed(1)} pts (95% CI ${r.lo.toFixed(1)} to ${r.hi.toFixed(1)})"/>`;
          s += `<text class="val-t" x="${W}" y="${y + 4.5}" text-anchor="end">${r.v >= 0 ? "+" : ""}${r.v.toFixed(1)}</text>`;
        });
        yy += 2 * rowH + gap + (small ? 18 : 0);
      });
      el.innerHTML = s + "</svg>";
    });
  }

  window.Charts = { hbars, lines, slope, intervals, animate, replay, esc };
})();
