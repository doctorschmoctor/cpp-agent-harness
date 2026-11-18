"""Paired block bootstrap for the candidate/base latency ratio."""

from __future__ import annotations

import math

import numpy as np


def block_ratios(base_ms, cand_ms):
    return [c / b for b, c in zip(base_ms, cand_ms)]


def bootstrap_ucb(base_ms, cand_ms, resamples: int, seed: int, confidence: float) -> dict:
    """One-sided upper confidence bound on the geometric-mean candidate/base ratio.

    Each block contributes one paired log ratio log(cand/base) of its
    per-block medians. Blocks are resampled with replacement (numpy PCG64,
    fixed seed); the statistic is the mean log ratio; the bound is the
    `confidence` quantile of the bootstrap distribution (percentile method),
    exponentiated back to a ratio.
    """
    if len(base_ms) != len(cand_ms) or not base_ms:
        raise ValueError("need equally many base and candidate blocks")
    logs = np.log(np.asarray(cand_ms, dtype=float) / np.asarray(base_ms, dtype=float))
    rng = np.random.Generator(np.random.PCG64(seed))
    idx = rng.integers(0, len(logs), size=(resamples, len(logs)))
    means = logs[idx].mean(axis=1)
    return {
        "ratio_ucb": float(math.exp(np.quantile(means, confidence))),
        "ratio_geomean": float(math.exp(logs.mean())),
        "ratio_median": float(np.median(np.exp(logs))),
    }
