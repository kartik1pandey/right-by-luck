"""Auditor controls on the real pipeline store (cache/variant_results).

- gold vs gold: auditing gold against itself gives 0% luck rate
- rewrites: the 30 hand-written equivalent rewrites are all accepted (0 false alarms)
- the audit rule: a fake prediction that differs on one variant is right-by-luck
"""
import json
from types import SimpleNamespace

import pytest

import audit
from data import ROOT
from variants_run import STORE, main_specs, spec_tag, sql_key


def _complete_dbs():
    import pickle
    tags = {spec_tag(t, s) for t, s in main_specs()}
    out = []
    for f in STORE.glob("*.pkl") if STORE.exists() else []:
        st = pickle.loads(f.read_bytes())
        if tags <= set(st["variants"]):
            out.append(f.stem)
    return sorted(out)


DBS = _complete_dbs()
needs_store = pytest.mark.skipif(not DBS, reason="run src/variants_run.py first")


@needs_store
def test_gold_vs_gold_zero_luck():
    df = audit.judge_source("gold", dbs=DBS)
    assert len(df) > 0
    assert df.ex.all() and df.strict_ex.all() and df.audited.all()
    assert df.luck.sum() == 0


@needs_store
def test_rewrites_accepted():
    try:
        df = audit.judge_source("rewrite", dbs=DBS)
    except KeyError as e:
        pytest.skip(f"rewrites not yet evaluated: {e}")
    df = df[df.sql.notna()]
    if df.empty:
        pytest.skip("no rewrites for the completed databases")
    flagged = df[~df.audited][["question_id", "style", "ex", "first_divergent"]].to_dict("records")
    assert not flagged, flagged


def test_audit_rule(monkeypatch):
    """EX-correct but different on one valid variant -> right by luck; invalid variants ignored."""
    fp = lambda h, n=1, ok=True: SimpleNamespace(ok=ok, n=n, set_h=h, multi_h=h, ord_h=h)  # noqa: E731
    gold, pred = "SELECT g", "SELECT p"
    specs = [(("delete",), 0), (("delete",), 1), (("delete",), 2)]
    tags = [spec_tag(t, s) for t, s in specs]
    store = {"original": {sql_key(gold): fp("A"), sql_key(pred): fp("A")},
             "variants": {
                 tags[0]: {"results": {sql_key(gold): fp("B"), sql_key(pred): fp("B")}},
                 tags[1]: {"results": {sql_key(gold): fp("C", n=0), sql_key(pred): fp("X")}},  # invalid
                 tags[2]: {"results": {sql_key(gold): fp("D"), sql_key(pred): fp("E")}}}}
    monkeypatch.setattr(audit, "_store", lambda db: store)
    j = audit.judge_one("x", pred, gold, specs)
    assert j["ex"] and not j["audited"] and j["luck"]
    assert j["n_valid"] == 2 and j["first_divergent"] == tags[2]
    j2 = audit.judge_one("x", pred, gold, specs[:2])
    assert j2["audited"] and not j2["luck"]  # the only disagreement is on an invalid variant
