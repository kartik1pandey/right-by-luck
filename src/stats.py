"""Bootstrap confidence intervals, McNemar test and paired bootstrap differences.

All resampling is over questions, with a fixed seed from config.yaml.
"""
from __future__ import annotations

import numpy as np
from scipy.stats import binomtest

from data import config


def _rng(offset: int = 0) -> np.random.Generator:
    return np.random.default_rng(config()["stats"]["bootstrap_seed"] + offset)


def _idx(n: int, b: int | None = None, offset: int = 0) -> np.ndarray:
    b = b or config()["stats"]["bootstrap_resamples"]
    return _rng(offset).integers(0, n, size=(b, n))


def mean_ci(x, alpha: float = 0.05) -> tuple[float, float, float]:
    """Mean of a 0/1 (or numeric) array with a percentile bootstrap CI."""
    x = np.asarray(x, dtype=float)
    if len(x) == 0:
        return (float("nan"),) * 3
    m = x[_idx(len(x))].mean(axis=1)
    return float(x.mean()), float(np.quantile(m, alpha / 2)), float(np.quantile(m, 1 - alpha / 2))


def ratio_ci(num, den, alpha: float = 0.05) -> tuple[float, float, float]:
    """sum(num)/sum(den) (e.g. luck rate = #luck / #EX-correct), bootstrapped over questions."""
    num, den = np.asarray(num, dtype=float), np.asarray(den, dtype=float)
    if den.sum() == 0:
        return (float("nan"),) * 3
    idx = _idx(len(num))
    n, d = num[idx].sum(axis=1), den[idx].sum(axis=1)
    r = np.divide(n, d, out=np.full_like(n, np.nan), where=d > 0)
    return float(num.sum() / den.sum()), float(np.nanquantile(r, alpha / 2)), float(np.nanquantile(r, 1 - alpha / 2))


def mcnemar(a, b) -> dict:
    """Exact McNemar test for paired binary judgments a (e.g. EX) and b (audited)."""
    a, b = np.asarray(a, dtype=bool), np.asarray(b, dtype=bool)
    n01, n10 = int((~a & b).sum()), int((a & ~b).sum())
    p = 1.0 if n01 + n10 == 0 else binomtest(n10, n01 + n10, 0.5).pvalue
    return {"a_only": n10, "b_only": n01, "p_value": float(p)}


def paired_diff(a, b, alpha: float = 0.05) -> dict:
    """Paired bootstrap of mean(a) - mean(b) over the same questions."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    idx = _idx(len(a), offset=1)
    d = a[idx].mean(axis=1) - b[idx].mean(axis=1)
    lo, hi = np.quantile(d, alpha / 2), np.quantile(d, 1 - alpha / 2)
    p = 2 * min((d <= 0).mean(), (d >= 0).mean())
    return {"diff": float(a.mean() - b.mean()), "lo": float(lo), "hi": float(hi),
            "p_value": float(min(1.0, p)), "significant": bool(lo > 0 or hi < 0)}
