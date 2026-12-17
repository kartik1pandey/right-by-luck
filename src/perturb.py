"""Perturbed database variants ("overlays") and their integrity checks.

A variant is a small SQLite file holding perturbed copies of the tables the gold
queries touch (plus their FK children). At query time the variant is opened as
`main` and the untouched original is ATTACHed read-only as `orig`; SQLite resolves
unqualified table names in main before attached schemas, so queries see the
perturbed tables first. Originals are never written.

Each variant is deterministic in (db_id, types, seed).
"""
from __future__ import annotations

import datetime as dt
import random
import re
import sqlite3
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import sqlglot
from sqlglot import exp

sys.path.insert(0, str(Path(__file__).parent))
from data import config, db_path, load_questions, path  # noqa: E402
from executor import connect_ro  # noqa: E402

ALL_TYPES = ("delete", "shuffle", "null", "insert", "boundary")  # application order


# ------------------------------------------------------------------ schema model

@dataclass
class Table:
    name: str
    ddl: str
    cols: list[str]
    decl_types: dict[str, str]
    notnull: set[str]
    pk: list[str]
    int_pk_alias: bool                       # single INTEGER PRIMARY KEY (rowid alias)
    uniques: list[list[str]] = field(default_factory=list)   # incl. pk
    fks: list[tuple[str, str, str]] = field(default_factory=list)  # (col, parent_table, parent_col)
    index_ddl: list[str] = field(default_factory=list)


def _q(n: str) -> str:
    return '"' + n.replace('"', '""') + '"'


def load_schema(conn: sqlite3.Connection, schema: str = "main") -> dict[str, Table]:
    s = _q(schema)
    tabs: dict[str, Table] = {}
    rows = conn.execute(f"SELECT name, sql FROM {s}.sqlite_master WHERE type='table' "
                        "AND name NOT LIKE 'sqlite_%'").fetchall()
    for name, ddl in rows:
        info = conn.execute(f"PRAGMA {s}.table_info({_q(name)})").fetchall()
        cols = [r[1] for r in info]
        pk = [r[1] for r in sorted((r for r in info if r[5]), key=lambda r: r[5])]
        alias = len(pk) == 1 and next(r[2] for r in info if r[1] == pk[0]).upper() == "INTEGER"
        t = Table(name=name, ddl=ddl, cols=cols,
                  decl_types={r[1]: (r[2] or "") for r in info},
                  notnull={r[1] for r in info if r[3]} | ({pk[0]} if alias else set()),
                  pk=pk, int_pk_alias=alias)
        if pk:
            t.uniques.append(pk)
        for idx in conn.execute(f"PRAGMA {s}.index_list({_q(name)})").fetchall():
            if idx[2]:  # unique
                icols = [r[2] for r in conn.execute(f"PRAGMA {s}.index_info({_q(idx[1])})")]
                if icols and icols not in t.uniques and None not in icols:
                    t.uniques.append(icols)
        tabs[name.lower()] = t
    for t in tabs.values():
        for r in conn.execute(f"PRAGMA {s}.foreign_key_list({_q(t.name)})").fetchall():
            parent = r[2].lower()
            if parent not in tabs:
                continue
            pcol = r[4] or (tabs[parent].pk[0] if tabs[parent].pk else None)
            if pcol is None:
                continue
            pcol = _match_col(tabs[parent], pcol) or pcol
            ccol = _match_col(t, r[3]) or r[3]
            t.fks.append((ccol, tabs[parent].name, pcol))
        t.index_ddl = [r[0] for r in conn.execute(
            f"SELECT sql FROM {s}.sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
            (t.name,))]
    return tabs


def _match_col(t: Table, name: str) -> str | None:
    lo = name.lower()
    return next((c for c in t.cols if c.lower() == lo), None)


# ------------------------------------------------------------ gold-SQL analysis

def _parse(sql: str):
    try:
        return sqlglot.parse_one(sql, read="sqlite")
    except Exception:  # noqa: BLE001
        return None


def _alias_map(tree, tabs: dict[str, Table]) -> dict[str, str]:
    m = {}
    for t in tree.find_all(exp.Table):
        real = t.name.lower()
        if real in tabs:
            m[real] = real
            if t.alias:
                m[t.alias.lower()] = real
    return m


def _resolve(col: exp.Column, amap: dict[str, str], tabs: dict[str, Table]) -> tuple[str, str] | None:
    if col.table:
        tl = amap.get(col.table.lower())
        if tl and _match_col(tabs[tl], col.name):
            return tl, _match_col(tabs[tl], col.name)
        return None
    cands = [tl for tl in set(amap.values()) if _match_col(tabs[tl], col.name)]
    if len(cands) == 1:
        return cands[0], _match_col(tabs[cands[0]], col.name)
    return None


@dataclass
class GoldInfo:
    tables: set[str]                                     # lower-case table names
    join_pairs: set[tuple[tuple[str, str], tuple[str, str]]]
    literals: list[tuple[str, str, object, str]]         # (table, col, value, op)


def analyse_gold(db_id: str, tabs: dict[str, Table]) -> GoldInfo:
    info = GoldInfo(set(), set(), [])
    for q in load_questions():
        if q["db_id"] != db_id:
            continue
        tree = _parse(q["SQL"])
        if tree is None:
            continue
        amap = _alias_map(tree, tabs)
        info.tables |= set(amap.values())
        for eq in tree.find_all(exp.EQ):
            a, b = eq.left, eq.right
            if isinstance(a, exp.Column) and isinstance(b, exp.Column):
                ra, rb = _resolve(a, amap, tabs), _resolve(b, amap, tabs)
                if ra and rb and ra[0] != rb[0]:
                    info.join_pairs.add(tuple(sorted((ra, rb))))
        info.literals += _literals(tree, amap, tabs)
    return info


_CMP = {exp.EQ: "=", exp.NEQ: "!=", exp.GT: ">", exp.GTE: ">=", exp.LT: "<", exp.LTE: "<="}


def _lit_value(node) -> object | None:
    if isinstance(node, exp.Neg) and isinstance(node.this, exp.Literal):
        v = _lit_value(node.this)
        return -v if isinstance(v, (int, float)) else None
    if not isinstance(node, exp.Literal):
        return None
    if node.is_string:
        return node.this
    try:
        return int(node.this)
    except ValueError:
        try:
            return float(node.this)
        except ValueError:
            return None


def _col_of(node) -> tuple[exp.Column | None, str | None]:
    """Column, plus a 'year' marker for strftime('%Y', col) / SUBSTR(col,1,4)."""
    if isinstance(node, exp.Column):
        return node, None
    if isinstance(node, exp.Cast):
        return _col_of(node.this)
    if isinstance(node, (exp.TimeToStr, exp.Anonymous, exp.Substring, exp.Year)):
        cols = list(node.find_all(exp.Column))
        txt = node.sql(dialect="sqlite").lower()
        if len(cols) == 1 and ("%y" in txt or "substr" in txt and ", 1, 4" in txt or isinstance(node, exp.Year)):
            return cols[0], "year"
    return None, None


def _literals(tree, amap, tabs) -> list[tuple[str, str, object, str]]:
    out = []

    def add(colnode, valnode, op):
        col, kind = _col_of(colnode)
        v = _lit_value(valnode)
        if col is None or v is None:
            return
        r = _resolve(col, amap, tabs)
        if r:
            out.append((r[0], r[1], v, "year" if kind == "year" else op))

    for cls, op in _CMP.items():
        for n in tree.find_all(cls):
            add(n.left, n.right, op)
            add(n.right, n.left, op)
    for n in tree.find_all(exp.Between):
        add(n.this, n.args.get("low"), ">=")
        add(n.this, n.args.get("high"), "<=")
    for n in tree.find_all(exp.In):
        for e in n.expressions:
            add(n.this, e, "=")
    for n in tree.find_all(exp.Like):
        add(n.this, n.expression, "like")
    return out


# ----------------------------------------------------------------- perturbation

def _neighbours(v: object, op: str) -> list[object]:
    """The literal itself plus values just next to it (Zhong et al. 2020 neighbours)."""
    if op == "like":
        s = str(v)
        core = s.replace("%", "").replace("_", "")
        return [s.replace("%", "x").replace("_", "y"), core] if core else []
    if op == "year":
        try:
            y = int(str(v)[:4])
        except ValueError:
            return []
        return [f"{yy}-06-15" for yy in (y - 1, y, y + 1)]
    if isinstance(v, bool):
        return [v]
    if isinstance(v, int):
        return [v - 1, v, v + 1]
    if isinstance(v, float):
        dec = len(repr(v).split(".")[1]) if "." in repr(v) else 0
        step = 10 ** -max(dec, 1)
        return [round(v - step, dec + 1), v, round(v + step, dec + 1)]
    s = str(v)
    for fmt, delta in (("%Y-%m-%d %H:%M:%S", dt.timedelta(seconds=1)),
                       ("%Y-%m-%d", dt.timedelta(days=1)), ("%Y-%m", None), ("%Y", None)):
        try:
            d = dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
        if delta is not None:
            return [(d - delta).strftime(fmt), s, (d + delta).strftime(fmt)]
        if fmt == "%Y":
            return [str(d.year - 1), s, str(d.year + 1)]
        return [s]
    return [s, s.upper() if s.upper() != s else s.lower()]


def _coerce(v: object, example: object) -> object | None:
    """Make v the same Python/SQLite type as existing values of the column."""
    if example is None or type(v) is type(example):
        return v
    try:
        if isinstance(example, int):
            f = float(v)
            return int(f) if f.is_integer() else None
        if isinstance(example, float):
            return float(v)
        if isinstance(example, str):
            return str(v)
    except (TypeError, ValueError):
        return None
    return None


Rel = tuple[str, str, str, str]  # (child_table, child_col, parent_table, parent_col), lower-case tables


def relations(tabs: dict[str, Table], gold: GoldInfo) -> list[Rel]:
    """Declared FKs plus FKs inferred from gold-query joins (one side a single-column key)."""
    rels: set[Rel] = set()
    for tl, t in tabs.items():
        for c, p, pc in t.fks:
            rels.add((tl, c, p.lower(), pc))
    single_keys = {tl: {u[0] for u in t.uniques if len(u) == 1} for tl, t in tabs.items()}
    for (ta, ca), (tb, cb) in gold.join_pairs:
        a_key, b_key = ca in single_keys[ta], cb in single_keys[tb]
        if b_key and not a_key:
            rels.add((ta, ca, tb, cb))
        elif a_key and not b_key:
            rels.add((tb, cb, ta, ca))
    return sorted(r for r in rels if r[0] != r[2])


class VariantBuilder:
    def __init__(self, db_id: str):
        cfg = config()
        self.db_id = db_id
        self.p = cfg["perturb"]
        self.orig = db_path(db_id)
        with connect_ro(self.orig) as c:
            self.tabs = load_schema(c)
        self.gold = analyse_gold(db_id, self.tabs)
        self.rels = relations(self.tabs, self.gold)
        self.targets = self._target_tables()
        self.key_cols = self._key_cols()
        self.order = self._parents_first()
        self._cache: dict[str, list[list]] = {}

    # -- which tables / columns
    def _target_tables(self) -> list[str]:
        tgt = set(self.gold.tables)
        changed = True
        while changed:  # children of perturbed parents must be perturbed too (cascade safety)
            changed = False
            for ch, _, par, _ in self.rels:
                if par in tgt and ch not in tgt:
                    tgt.add(ch)
                    changed = True
        return sorted(tgt)

    def _key_cols(self) -> dict[str, set[str]]:
        keys: dict[str, set[str]] = defaultdict(set)
        for tl, t in self.tabs.items():
            keys[tl] |= set(t.pk)
            for u in t.uniques:
                keys[tl] |= set(u)
        for ch, c, par, pc in self.rels:
            keys[ch].add(c)
            keys[par].add(pc)
        for (ta, ca), (tb, cb) in self.gold.join_pairs:  # all join columns stay put
            keys[ta].add(ca)
            keys[tb].add(cb)
        return keys

    def _parents_first(self) -> list[str]:
        order, seen = [], set()
        parents = defaultdict(set)
        for ch, _, par, _ in self.rels:
            if ch in self.targets:
                parents[ch].add(par)

        def visit(t, stack=()):
            if t in seen or t in stack:
                return
            for p in sorted(parents[t]):
                if p in self.targets:
                    visit(p, stack + (t,))
            seen.add(t)
            order.append(t)

        for t in self.targets:
            visit(t)
        return order

    def rows(self, tl: str) -> list[list]:
        """Original rows of a table; cached only for the duration of one build()."""
        if tl not in self._cache:
            t = self.tabs[tl]
            with connect_ro(self.orig) as c:
                self._cache[tl] = [list(r) for r in c.execute(
                    f"SELECT {', '.join(_q(x) for x in t.cols)} FROM {_q(t.name)}")]
        return self._cache[tl]

    def _col_idx(self, tl: str, col: str) -> int:
        return self.tabs[tl].cols.index(col)

    def _values(self, data, tl: str, col: str) -> set:
        rows = data[tl] if tl in data else self.rows(tl)
        i = self._col_idx(tl, col)
        return {r[i] for r in rows}

    # -- build
    def build(self, types: tuple[str, ...], seed: int, out: Path) -> dict:
        types = tuple(t for t in ALL_TYPES if t in types)
        rng = random.Random(f"{self.db_id}|{','.join(types)}|{seed}")
        data = {tl: [r[:] for r in self.rows(tl)] for tl in self.targets}
        self._counters: dict[tuple[str, str], object] = {}
        stats = defaultdict(int)
        try:
            for t in types:
                getattr(self, f"_{t}")(data, rng, stats)
            self._write(data, out)
        finally:
            self._cache.clear()  # keep peak memory to ~one copy of the data
        return dict(stats)

    def _delete(self, data, rng, stats):
        frac = self.p["delete_frac"]
        orig_children = defaultdict(set)  # (parent, pcol) -> values referenced by child rows
        for ch, c, par, pc in self.rels:
            if par in data:
                orig_children[(par, pc)] |= self._values({}, ch, c) - {None}
        for tl in self.targets:
            rows = data[tl]
            prot = [(self._col_idx(tl, pc), vals) for (par, pc), vals in orig_children.items() if par == tl]
            free = [i for i, r in enumerate(rows) if not any(r[j] in vals for j, vals in prot)]
            n = min(len(free), int(round(len(rows) * frac)))
            if n == 0:
                continue
            drop = set(rng.sample(free, n))
            data[tl] = [r for i, r in enumerate(rows) if i not in drop]
            stats["deleted"] += n
        self._cascade(data, stats)

    def _cascade(self, data, stats):
        changed = True
        while changed:
            changed = False
            for ch, c, par, pc in self.rels:
                if ch not in data or par not in data:
                    continue
                alive, before = self._values(data, par, pc), self._values({}, par, pc)
                ci = self._col_idx(ch, c)
                keep = [r for r in data[ch] if r[ci] is None or r[ci] in alive or r[ci] not in before]
                if len(keep) != len(data[ch]):
                    stats["cascade_deleted"] += len(data[ch]) - len(keep)
                    data[ch] = keep
                    changed = True

    def _eligible(self, tl: str) -> list[str]:
        return [c for c in self.tabs[tl].cols if c not in self.key_cols.get(tl, set())]

    def _shuffle(self, data, rng, stats):
        for tl in self.targets:
            rows = data[tl]
            for c in self._eligible(tl):
                if rng.random() >= self.p["shuffle_col_prob"] or len(rows) < 2:
                    continue
                i = self._col_idx(tl, c)
                vals = [r[i] for r in rows]
                rng.shuffle(vals)
                for r, v in zip(rows, vals):
                    r[i] = v
                stats["shuffled_cols"] += 1

    def _null(self, data, rng, stats):
        lo, hi = self.p["null_frac"]
        for tl in self.targets:
            rows, t = data[tl], self.tabs[tl]
            for c in self._eligible(tl):
                if c in t.notnull or not rows:
                    continue
                i = self._col_idx(tl, c)
                k = int(len(rows) * rng.uniform(lo, hi))
                for j in rng.sample(range(len(rows)), k):
                    rows[j][i] = None
                stats["nulled"] += k

    # -- synthetic rows
    def _fresh(self, tl: str, col: str, like: object, rows: list[list]) -> object:
        key = (tl, col)
        i = self._col_idx(tl, col)
        if key not in self._counters:
            nums = [r[i] for r in rows if isinstance(r[i], (int, float)) and not isinstance(r[i], bool)]
            self._counters[key] = (max(nums) if nums else 0) + 1
        if isinstance(like, (int, float)) and not isinstance(like, bool):
            v = self._counters[key]
            self._counters[key] = v + 1
            return int(v) if isinstance(like, int) else float(v)
        n = self._counters[key]
        self._counters[key] = n + 1
        return f"{like}_syn{n}"

    def _new_row(self, tl, rows, rng, template, taken, parent_vals, keep=()) -> list | None:
        t = self.tabs[tl]
        row = template[:] if template is not None else \
            [rows[rng.randrange(len(rows))][i] for i in range(len(t.cols))]  # per-column sample
        for ch, c, par, pc in self.rels:
            if ch != tl:
                continue
            i = self._col_idx(tl, c)
            pv = parent_vals[(par, pc)]
            if c in keep:
                if row[i] is not None and row[i] not in pv:
                    return None
            elif pv:
                row[i] = pv[rng.randrange(len(pv))]
        if t.int_pk_alias:
            row[self._col_idx(tl, t.pk[0])] = None  # SQLite assigns a fresh rowid
        fk_cols = {c for ch, c, _, _ in self.rels if ch == tl}
        for u, seen in zip(t.uniques, taken):
            if t.int_pk_alias and u == t.pk:
                continue
            idx = [self._col_idx(tl, c) for c in u]
            key = tuple(row[i] for i in idx)
            if key in seen:
                j = next((self._col_idx(tl, c) for c in u if c not in fk_cols and c not in keep), None)
                if j is None:
                    return None
                row[j] = self._fresh(tl, t.cols[j], row[j], rows)
                key = tuple(row[i] for i in idx)
                if key in seen:
                    return None
            seen.add(key)
        return row

    def _taken(self, tl, rows):
        t = self.tabs[tl]
        return [{tuple(r[self._col_idx(tl, c)] for c in u) for r in rows} for u in t.uniques]

    def _parent_vals(self, data, tl) -> dict:
        return {(par, pc): sorted((v for v in self._values(data, par, pc) if v is not None), key=repr)
                for ch, _, par, pc in self.rels if ch == tl}

    def _insert(self, data, rng, stats):
        lo, hi = self.p["insert_frac"]
        for tl in self.order:  # parents first, so children can point at new parent rows
            rows = data[tl]
            if not rows:
                continue
            n = max(1, int(len(rows) * rng.uniform(lo, hi)))
            taken, pv = self._taken(tl, rows), self._parent_vals(data, tl)
            new = [r for r in (self._new_row(tl, rows, rng, None, taken, pv) for _ in range(n)) if r]
            rows.extend(new)
            stats["inserted"] += len(new)

    def _boundary(self, data, rng, stats):
        by_table = defaultdict(set)
        for tl, c, v, op in self.gold.literals:
            if tl in data:
                by_table[tl].add((c, v, op))
        for tl in self.order:
            rows = data[tl]
            if tl not in by_table or not rows:
                continue
            taken, pv = self._taken(tl, rows), self._parent_vals(data, tl)
            new = []
            for c, v, op in sorted(by_table[tl], key=repr):
                i = self._col_idx(tl, c)
                example = next((r[i] for r in rows if r[i] is not None), None)
                for nv in _neighbours(v, op):
                    nv = _coerce(nv, example)
                    if nv is None:
                        continue
                    row = rows[rng.randrange(len(rows))][:]
                    row[i] = nv
                    row = self._new_row(tl, rows, rng, row, taken, pv, keep=(c,))
                    if row is not None and row[i] == nv:
                        new.append(row)
            rows.extend(new)
            stats["boundary_rows"] += len(new)

    def _write(self, data, out: Path):
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.exists():
            out.unlink()
        c = sqlite3.connect(out)
        c.execute("PRAGMA journal_mode=OFF")
        c.execute("PRAGMA synchronous=OFF")
        for tl in self.targets:
            t = self.tabs[tl]
            c.execute(t.ddl)
            ph = ", ".join("?" * len(t.cols))
            c.executemany(f"INSERT INTO {_q(t.name)} ({', '.join(_q(x) for x in t.cols)}) VALUES ({ph})",
                          data[tl])
            for ix in t.index_ddl:
                c.execute(ix)
        c.commit()
        c.close()


# --------------------------------------------------------------- open / check

def open_variant(variant: Path, db_id: str) -> sqlite3.Connection:
    """Variant overlay as main, original attached read-only as `orig`."""
    conn = connect_ro(variant)
    conn.execute("ATTACH DATABASE ? AS orig", (f"file:{db_path(db_id).resolve().as_posix()}?mode=ro",))
    return conn


def _type_profile(conn: sqlite3.Connection, schema: str, t: Table) -> tuple[dict, dict]:
    """One scan: per column, the set of SQLite value types and the NULL count."""
    parts = []
    for c in t.cols:
        parts += [f"group_concat(DISTINCT typeof({_q(c)}))", f"SUM({_q(c)} IS NULL)"]
    r = conn.execute(f"SELECT {', '.join(parts)} FROM {_q(schema)}.{_q(t.name)}").fetchone()
    types = {c: set((r[2 * i] or "").split(",")) - {""} for i, c in enumerate(t.cols)}
    nulls = {c: int(r[2 * i + 1] or 0) for i, c in enumerate(t.cols)}
    return types, nulls


_ORIG_TYPES: dict = {}


def _orig_type_profile(db_id: str, table: str, cols: tuple) -> dict:
    key = (db_id, table, cols)
    if key not in _ORIG_TYPES:
        with connect_ro(db_path(db_id)) as c:
            t = load_schema(c)[table.lower()]
            _ORIG_TYPES[key] = _type_profile(c, "main", t)[0]
    return _ORIG_TYPES[key]


def check_integrity(variant: Path, db_id: str, rels: list[Rel] | None = None) -> list[str]:
    """Return a list of violations (empty = OK). Rules: PK/unique keys unique, FKs (declared
    and gold-join-inferred) point to existing parents (no new orphans), NOT NULL respected,
    DDL and value types kept."""
    errs: list[str] = []
    conn = open_variant(variant, db_id)
    try:
        orig_tabs = load_schema(conn, "orig")
        var_tabs = load_schema(conn, "main")

        def src(tl):
            return "main" if tl in var_tabs else "orig"

        for tl, vt in var_tabs.items():
            ot = orig_tabs[tl]
            name = _q(vt.name)
            if vt.ddl != ot.ddl:
                errs.append(f"{tl}: DDL changed")
            for u in ot.uniques:  # constraints come from the original schema
                cols = ", ".join(_q(c) for c in u)
                nn = " AND ".join(f"{_q(c)} IS NOT NULL" for c in u)
                dup = conn.execute(f"SELECT COUNT(*) FROM (SELECT {cols} FROM main.{name} WHERE {nn} "
                                   f"GROUP BY {cols} HAVING COUNT(*) > 1)").fetchone()[0]
                if dup:
                    errs.append(f"{tl}: {dup} duplicate keys on {u}")
            vtypes, vnulls = _type_profile(conn, "main", vt)
            otypes = _orig_type_profile(db_id, vt.name, tuple(vt.cols))
            for c in ot.notnull:
                if vnulls[c]:
                    errs.append(f"{tl}.{c}: {vnulls[c]} NULLs in NOT NULL column")
            for c in vt.cols:
                extra = vtypes[c] - otypes[c] - ({"null"} if c not in ot.notnull else set())
                if extra:
                    errs.append(f"{tl}.{c}: new value types {sorted(extra)}")
        if rels is None:
            rels = relations(orig_tabs, analyse_gold(db_id, orig_tabs))
        for ch, c, pl, pc in rels:
            if ch not in var_tabs:
                continue
            name, p = _q(var_tabs[ch].name), orig_tabs[pl].name
            q = (f"SELECT DISTINCT ch.{_q(c)} FROM {{0}}.{name} ch WHERE ch.{_q(c)} IS NOT NULL "
                 f"AND ch.{_q(c)} NOT IN (SELECT {_q(pc)} FROM {{1}}.{_q(p)} WHERE {_q(pc)} IS NOT NULL)")
            orphans = {r[0] for r in conn.execute(q.format("main", src(pl)))}
            pre = {r[0] for r in conn.execute(q.format("orig", "orig"))}
            new = orphans - pre
            if new:
                errs.append(f"{ch}.{c}: {len(new)} new orphan FK values -> {p}.{pc}")
    finally:
        conn.close()
    return errs


def variant_path(db_id: str, types: tuple[str, ...], seed: int, root: Path | None = None) -> Path:
    tag = "all" if set(types) == set(ALL_TYPES) else "+".join(t for t in ALL_TYPES if t in types)
    return (root or path("variants")) / db_id / f"{tag}_s{seed}.sqlite"


def main() -> None:
    import argparse
    import json
    import time
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", nargs="*")
    ap.add_argument("--k", type=int, default=config()["audit"]["k"])
    args = ap.parse_args()
    dbs = args.db or sorted({q["db_id"] for q in load_questions()})
    for db in dbs:
        t0 = time.time()
        b = VariantBuilder(db)
        print(f"{db}: targets={b.targets} rels={len(b.rels)} literals={len(b.gold.literals)}", flush=True)
        for s in range(args.k):
            out = variant_path(db, ALL_TYPES, s)
            st = b.build(ALL_TYPES, s, out)
            errs = check_integrity(out, db, b.rels)
            print(f"  seed {s}: {json.dumps(st)} size={out.stat().st_size / 1e6:.1f}MB "
                  f"integrity={'OK' if not errs else errs[:5]}", flush=True)
        print(f"  {time.time() - t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()
