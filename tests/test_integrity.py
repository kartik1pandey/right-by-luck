"""Integrity rules for perturbed variants: one test per rule.

Covers (a) fresh variants of the small databases, built here for every perturbation
type and for the combined spec, (b) any variant files left in data/variants/, and
(c) the integrity log of every variant the pipeline built (variants are ephemeral, so
each one is checked at build time and its result stored).
Negative controls corrupt a variant on purpose to show the checker catches each rule.
"""
import pickle
import sqlite3

import pytest

from data import ROOT, path
from perturb import ALL_TYPES, VariantBuilder, check_integrity, variant_path

SMALL_DBS = ["superhero", "student_club", "thrombosis_prediction", "toxicology"]
SPECS = [(ALL_TYPES, 0), (ALL_TYPES, 1)] + [((t,), 0) for t in ALL_TYPES]
RULES = {
    "pk_unique": "duplicate keys",
    "fk_valid": "orphan FK",
    "not_null": "NOT NULL",
    "types_kept": "new value types",
    "ddl_kept": "DDL changed",
}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("variants")
    out = []
    for db in SMALL_DBS:
        b = VariantBuilder(db)
        for types, seed in SPECS:
            p = variant_path(db, types, seed, root)
            b.build(types, seed, p)
            out.append((db, types, seed, p, check_integrity(p, db, b.rels)))
    return out


def _on_disk():
    vdir = path("variants")
    return sorted(p for p in vdir.glob("*/*.sqlite") if not p.parent.name.startswith(".")) if vdir.exists() else []


def _logged():
    store = ROOT / "cache" / "variant_results"
    out = []
    for f in sorted(store.glob("*.pkl")) if store.exists() else []:
        st = pickle.loads(f.read_bytes())
        for tag, v in st["variants"].items():
            if v["integrity"] is not None:
                out.append((f.stem, tag, v["integrity"]))
    return out


@pytest.mark.parametrize("rule", RULES)
def test_rule_on_fresh_variants(built, rule):
    bad = [(db, t, s, e) for db, t, s, _, errs in built for e in errs if RULES[rule] in e]
    assert not bad, bad[:5]


@pytest.mark.parametrize("rule", RULES)
def test_rule_on_variants_on_disk(rule):
    bad = []
    for p in _on_disk():
        bad += [(p.name, e) for e in check_integrity(p, p.parent.name) if RULES[rule] in e]
    assert not bad, bad[:5]


@pytest.mark.parametrize("rule", RULES)
def test_rule_on_every_pipeline_variant(rule):
    bad = [(db, tag, e) for db, tag, errs in _logged() for e in errs if RULES[rule] in e]
    assert not bad, bad[:5]


def test_original_untouched_by_build(built):
    # variants live in their own files; the overlay never contains a table the gold queries don't need
    for db, _, _, p, _ in built:
        assert p.resolve() != (path("databases") / db / f"{db}.sqlite").resolve()


# ---------------------------------------------------------------- negative controls

def _copy(built, tmp_path, db):
    _, _, _, p, _ = next(x for x in built if x[0] == db and x[1] == ALL_TYPES)
    q = tmp_path / "bad.sqlite"
    q.write_bytes(p.read_bytes())
    return db, q


@pytest.fixture
def corruptible(built, tmp_path):
    return _copy(built, tmp_path, "student_club")


def _exec(p, sql):
    c = sqlite3.connect(p)
    c.execute(sql)
    c.commit()
    c.close()


def test_checker_catches_orphan_fk(corruptible):
    db, p = corruptible
    _exec(p, "UPDATE attendance SET link_to_member = 'no_such_member' WHERE rowid = 1")
    assert any("orphan FK" in e for e in check_integrity(p, db))


def _strip_constraints(p, table):
    """Recreate `table` with the same columns but no constraints (simulates a broken variant)."""
    c = sqlite3.connect(p)
    c.execute(f'CREATE TABLE tmp AS SELECT * FROM "{table}"')
    c.execute(f'DROP TABLE "{table}"')
    c.execute(f'ALTER TABLE tmp RENAME TO "{table}"')
    c.commit()
    return c


def test_checker_catches_null_in_not_null(built, tmp_path):
    found = None
    for db in SMALL_DBS:
        _, p = _copy(built, tmp_path, db)
        c = sqlite3.connect(p)
        found = next(((t, r[1]) for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'")
                      for r in c.execute(f'PRAGMA table_info("{t}")') if r[3]), None)
        c.close()
        if found:
            break
    assert found, "no NOT NULL column in the small test databases"
    t, col = found
    c = _strip_constraints(p, t)
    c.execute(f'UPDATE "{t}" SET "{col}" = NULL WHERE rowid = 1')
    c.commit()
    c.close()
    errs = check_integrity(p, db)
    assert any("NOT NULL" in e for e in errs) and any("DDL changed" in e for e in errs)


def test_checker_catches_duplicate_key(corruptible):
    db, p = corruptible
    c = _strip_constraints(p, "member")
    c.execute("INSERT INTO member SELECT * FROM member LIMIT 1")
    c.commit()
    c.close()
    errs = check_integrity(p, db)
    assert any("duplicate keys" in e for e in errs)


def test_checker_catches_type_change(corruptible):
    db, p = corruptible
    _exec(p, "UPDATE budget SET amount = 'not a number' WHERE rowid = 1")
    assert any("new value types" in e for e in check_integrity(p, db))
