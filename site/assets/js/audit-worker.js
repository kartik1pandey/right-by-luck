// Runs the audit off the main thread, with the same rule as src/audit.py.
// The original database is loaded once. Each audit copy is a small SQLite file holding only the
// perturbed tables; it ATTACHes the original as `orig`, as perturb.open_variant does, so tables
// it does not hold resolve to the original.
importScripts("../../vendor/sql-wasm.js");

const SQLP = initSqlJs({ locateFile: (f) => new URL("../../vendor/" + f, self.location.href).href });
const ORIG = {};   // db -> Database
const COPIES = {}; // db|seed -> Database (kept only for small databases)

async function fetchBytes(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`Could not download ${url.split("/").pop()} (HTTP ${r.status})`);
  const total = +r.headers.get("content-length") || 0;
  const reader = r.body.getReader();
  const parts = [];
  let n = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value);
    n += value.length;
    self.postMessage({ type: "bytes", n, total });
  }
  let buf = new Uint8Array(n);
  let o = 0;
  for (const p of parts) { buf.set(p, o); o += p.length; }
  if (buf[0] === 0x1f && buf[1] === 0x8b) { // gzip, unless the server already decoded it
    const s = new Blob([buf]).stream().pipeThrough(new DecompressionStream("gzip"));
    buf = new Uint8Array(await new Response(s).arrayBuffer());
  }
  return buf;
}

// Same normalisation as executor.py: floats to 6 decimals, integral floats to ints, blobs to hex.
function norm(v) {
  if (v === null || v === undefined) return null;
  if (typeof v === "number") return Number.isInteger(v) ? v : Math.round(v * 1e6) / 1e6;
  if (typeof v === "bigint") return v.toString();
  if (v instanceof Uint8Array) return "0x" + Array.from(v, (b) => b.toString(16).padStart(2, "0")).join("");
  return v;
}
function run(db, sql) {
  if (!sql || !sql.trim()) return { ok: false, error: "empty query" };
  try {
    const res = db.exec(sql);
    const last = res.length ? res[res.length - 1] : { columns: [], values: [] };
    return { ok: true, columns: last.columns, rows: last.values.map((r) => r.map(norm)) };
  } catch (e) {
    return { ok: false, error: String(e.message || e) };
  }
}
const key = (r) => JSON.stringify(r);
function sameSet(a, b) {
  const A = new Set(a.map(key)), B = new Set(b.map(key));
  if (A.size !== B.size) return false;
  for (const k of A) if (!B.has(k)) return false;
  return true;
}
const head = (r) => (r.ok ? { ok: true, n: r.rows.length, columns: r.columns, rows: r.rows.slice(0, 10) } : r);
function compare(db, gold, sql, isCopy) {
  const g = run(db, gold);
  if (isCopy && (!g.ok || g.rows.length === 0)) return { status: "skip", gold: head(g) }; // not a valid copy for this question
  const p = run(db, sql);
  const match = g.ok && p.ok && sameSet(p.rows, g.rows);
  const out = { status: match ? "match" : "mismatch", gold: head(g), pred: head(p) };
  if (!match && g.ok && p.ok) {
    const G = new Set(g.rows.map(key)), P = new Set(p.rows.map(key));
    out.goldOnly = g.rows.filter((r) => !P.has(key(r))).slice(0, 10);
    out.predOnly = p.rows.filter((r) => !G.has(key(r))).slice(0, 10);
  }
  return out;
}

self.onmessage = async ({ data: m }) => {
  try {
    const SQL = await SQLP;
    if (m.type === "open") {
      if (!ORIG[m.db]) {
        const d = new SQL.Database(await fetchBytes(m.url));
        d.run("PRAGMA query_only = 1");
        ORIG[m.db] = d;
      }
      self.postMessage({ type: "opened" });
    } else if (m.type === "run") {
      const orig = ORIG[m.db];
      let res;
      if (m.seed === null) {
        res = compare(orig, m.gold, m.sql, false);
      } else {
        const k = m.db + "|" + m.seed;
        let c = COPIES[k];
        if (!c) {
          c = new SQL.Database(await fetchBytes(m.url));
          c.run(`ATTACH DATABASE '/${orig.filename}' AS orig`);
          c.run("PRAGMA query_only = 1");
        }
        self.postMessage({ type: "running" }); // downloads are done: the query timer starts now
        res = compare(c, m.gold, m.sql, true);
        if (m.keep) COPIES[k] = c; else c.close();
      }
      self.postMessage({ type: "result", res });
    }
  } catch (e) {
    self.postMessage({ type: "error", error: String(e.message || e) });
  }
};
