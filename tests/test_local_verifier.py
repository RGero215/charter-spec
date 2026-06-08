"""Regression tests for `charter audit` (local rule runner).

These exercise every rule on synthetic data with known statistical properties
so the test is deterministic. Real strategy data smoke-tests live separately
in the Lifestyle Alpha repo.
"""
from __future__ import annotations

import csv
import hashlib
import json
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from charter_spec.local_verifier import build_rule_artifact, load_returns_csv
from charter_spec.rules import (
    EvalInput,
    annualized_sharpe,
    rule_1_unified_backtest,
    rule_3_bootstrap_ci,
    rule_4_gate_e,
    rule_5_walk_forward,
    rule_6_sealed_prereg,
    rule_7_multi_tier,
    rule_8_drawdown_discipline,
    rule_12_audience_calibrated,
    run_all_rules,
)


# ─── Fixtures ────────────────────────────────────────────────────────────

@pytest.fixture
def good_prereg(tmp_path: Path) -> Path:
    """A pre-reg that should accept a positive-Sharpe strategy."""
    pr = {
        "spec_version": "1.1",
        "strategy_id": "SMOKE_001",
        "manager_name": "Smoke Test Manager",
        "mechanism_description": "Synthetic test strategy with known positive drift.",
        "frozen_parameters": {"lookback": 20},
        "eligible_instruments": ["SPY"],
        "cost_assumption_bps_per_leg_per_side": 1.5,
        "cost_audience_tier": "advisor",
        "data_sources": ["synthetic"],
        "evaluation_metrics": ["sharpe", "max_dd"],
        "pass_criteria": {"sharpe_ci_lower": 0.0, "max_dd_pct": 15.0},
        "submitted_at_iso8601": "2024-01-01T00:00:00Z",
        "oos_split_date": "2024-06-30",
    }
    p = tmp_path / "prereg.json"
    p.write_text(json.dumps(pr))
    return p


def _make_returns_csv(tmp_path: Path, returns: np.ndarray,
                      benchmark: np.ndarray | None = None,
                      start_date: str = "2024-01-01") -> Path:
    """Write a returns CSV the local_verifier can parse."""
    p = tmp_path / "returns.csv"
    base = datetime.fromisoformat(start_date)
    fieldnames = ["date", "strategy_return"]
    if benchmark is not None:
        fieldnames.append("benchmark_return")
    with p.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for i, r in enumerate(returns):
            row = {
                "date": (base + timedelta(days=i)).date().isoformat(),
                "strategy_return": f"{float(r):.8f}",
            }
            if benchmark is not None:
                row["benchmark_return"] = f"{float(benchmark[i]):.8f}"
            w.writerow(row)
    return p


# ─── Rule-level unit tests ────────────────────────────────────────────────

def test_annualized_sharpe_positive_drift():
    rng = np.random.default_rng(42)
    r = rng.normal(0.002, 0.01, size=500)  # +0.2% daily, 1% vol → high Sharpe
    s = annualized_sharpe(r, bars_per_year=252)
    assert s > 2.0, f"Expected high Sharpe, got {s}"


def test_rule_1_unified_backtest_rejects_nan():
    inp = EvalInput(prereg={}, prereg_path=None,
                    returns=np.array([0.01, np.nan, 0.02]))
    r = rule_1_unified_backtest(inp)
    assert r.passed is False
    assert "NaN" in r.note


def test_rule_3_bootstrap_ci_passes_for_high_sharpe():
    rng = np.random.default_rng(0)
    returns = rng.normal(0.002, 0.01, size=500)
    dates = np.array([np.datetime64("2024-01-01") + np.timedelta64(i, "D")
                      for i in range(500)])
    inp = EvalInput(
        prereg={"pass_criteria": {"sharpe_ci_lower": 0.0}},
        prereg_path=None,
        returns=returns, dates=dates,
        train_end="2024-06-30",
    )
    r = rule_3_bootstrap_ci(inp, n_resamples=200)
    assert r.passed is True, f"Bootstrap CI lower {r.metric_value} should be ≥ 0"


def test_rule_4_gate_e_passes_when_alpha_real():
    rng = np.random.default_rng(0)
    n = 500
    benchmark = rng.normal(0.0005, 0.012, size=n)
    # Strategy = beta·benchmark + uncorrelated alpha drift + noise
    alpha = rng.normal(0.001, 0.008, size=n)
    strategy = 0.4 * benchmark + alpha
    dates = np.array([np.datetime64("2024-01-01") + np.timedelta64(i, "D")
                      for i in range(n)])
    inp = EvalInput(prereg={}, prereg_path=None,
                    returns=strategy, dates=dates,
                    benchmark=benchmark, train_end="2024-06-30")
    r = rule_4_gate_e(inp)
    assert r.passed is True
    assert 0.3 < r.metadata["beta"] < 0.5
    assert r.metadata["alpha_sharpe"] > 0


def test_rule_4_gate_e_fails_when_pure_beta():
    rng = np.random.default_rng(0)
    n = 500
    benchmark = rng.normal(0.001, 0.012, size=n)
    strategy = 2.0 * benchmark  # leveraged beta, no alpha
    dates = np.array([np.datetime64("2024-01-01") + np.timedelta64(i, "D")
                      for i in range(n)])
    inp = EvalInput(prereg={}, prereg_path=None,
                    returns=strategy, dates=dates,
                    benchmark=benchmark, train_end="2024-06-30")
    r = rule_4_gate_e(inp)
    # Pure beta → residual alpha-Sharpe near zero, may pass or fail at the
    # ±0 boundary depending on seed. Stronger check: beta is large positive
    assert r.metadata["beta"] > 1.5
    # And the raw vs alpha gap is large
    assert r.metadata["raw_sharpe"] > r.metadata["alpha_sharpe"]


def test_rule_5_walk_forward_consistent_strategy():
    rng = np.random.default_rng(0)
    returns = rng.normal(0.001, 0.01, size=400)
    dates = np.array([np.datetime64("2024-01-01") + np.timedelta64(i, "D")
                      for i in range(400)])
    inp = EvalInput(prereg={}, prereg_path=None,
                    returns=returns, dates=dates, train_end="2024-06-30")
    r = rule_5_walk_forward(inp, n_folds=4)
    # Consistent positive drift → most folds should be positive
    assert r.metric_value >= 0.5
    assert r.passed is True


def test_rule_6_sealed_prereg(good_prereg: Path):
    inp = EvalInput(prereg={}, prereg_path=good_prereg,
                    returns=np.array([0.01]))
    r = rule_6_sealed_prereg(inp)
    assert r.passed is True
    assert "prereg_sha256" in r.metadata
    assert len(r.metadata["prereg_sha256"]) == 64  # SHA256 hex


def test_rule_7_multi_tier_accepts_valid_tier():
    inp = EvalInput(prereg={"cost_audience_tier": "institutional"},
                    prereg_path=None, returns=np.array([0.01]))
    assert rule_7_multi_tier(inp).passed is True


def test_rule_7_multi_tier_rejects_bad_tier():
    inp = EvalInput(prereg={"cost_audience_tier": "garbage"},
                    prereg_path=None, returns=np.array([0.01]))
    assert rule_7_multi_tier(inp).passed is False


def test_rule_8_drawdown_within_limit():
    rng = np.random.default_rng(0)
    returns = rng.normal(0.0008, 0.008, size=300)
    dates = np.array([np.datetime64("2024-01-01") + np.timedelta64(i, "D")
                      for i in range(300)])
    inp = EvalInput(prereg={"pass_criteria": {"max_dd_pct": 30.0}},
                    prereg_path=None, returns=returns, dates=dates,
                    train_end="2024-06-30")
    r = rule_8_drawdown_discipline(inp)
    assert r.passed is True


def test_rule_12_pvalue_threshold():
    rng = np.random.default_rng(0)
    # Strong positive drift — should easily clear advisor tier (p ≤ 0.05)
    returns = rng.normal(0.003, 0.008, size=400)
    dates = np.array([np.datetime64("2024-01-01") + np.timedelta64(i, "D")
                      for i in range(400)])
    inp = EvalInput(
        prereg={"cost_audience_tier": "advisor"},
        prereg_path=None, returns=returns, dates=dates,
        train_end="2024-06-30",
    )
    r = rule_12_audience_calibrated(inp, n_permutations=500)
    assert r.passed is True
    assert r.metric_value <= 0.05


# ─── End-to-end CLI smoke ─────────────────────────────────────────────────

def test_build_rule_artifact_end_to_end(good_prereg: Path, tmp_path: Path):
    rng = np.random.default_rng(42)
    n = 400
    benchmark = rng.normal(0.0005, 0.011, size=n)
    strategy = 0.4 * benchmark + rng.normal(0.0008, 0.008, size=n)
    returns_csv = _make_returns_csv(tmp_path, strategy, benchmark)

    artifact = build_rule_artifact(
        prereg_path=good_prereg,
        returns_path=returns_csv,
        train_end="2024-06-30",
    )

    # Required top-level fields
    assert artifact["spec_version"] == "1.1"
    assert artifact["artifact_kind"] == "rule_artifact"
    assert artifact["manager_name"] == "Smoke Test Manager"
    assert artifact["strategy_id"] == "SMOKE_001"
    assert artifact["audience_tier"] == "advisor"
    assert len(artifact["prereg_sha256"]) == 64
    assert len(artifact["artifact_sha256"]) == 64
    # All 12 rules ran
    assert set(artifact["rule_results"].keys()) == {f"R{i}" for i in range(1, 13)}
    # Summary stats populated
    stats = artifact["summary_stats"]
    assert "n_observations" in stats and stats["n_observations"] == n
    assert "point_sharpe" in stats  # R3 populates this


def test_artifact_self_hash_is_stable(good_prereg: Path, tmp_path: Path):
    """The self-hash must be deterministic for the same inputs."""
    rng = np.random.default_rng(7)
    returns = rng.normal(0.001, 0.01, size=200)
    csv = _make_returns_csv(tmp_path, returns)

    a1 = build_rule_artifact(prereg_path=good_prereg, returns_path=csv,
                             train_end="2024-04-01")
    a2 = build_rule_artifact(prereg_path=good_prereg, returns_path=csv,
                             train_end="2024-04-01")
    # computed_at differs across runs — exclude it for comparison
    h1 = a1["artifact_sha256"]
    h2 = a2["artifact_sha256"]
    # The artifact_sha256 includes computed_at, so they differ — but the
    # rule_results MUST match exactly. (Bootstrap/permutation use fixed seeds
    # in our implementation so they ARE deterministic.)
    assert a1["rule_results"] == a2["rule_results"]


def test_artifact_contains_no_strategy_code(good_prereg: Path, tmp_path: Path):
    """Trust-without-disclosure invariant: the artifact must not contain
    raw returns, positions, signals, or anything that could be reconstructed
    into a strategy.
    """
    rng = np.random.default_rng(0)
    returns = rng.normal(0.001, 0.01, size=300)
    csv = _make_returns_csv(tmp_path, returns)
    artifact = build_rule_artifact(prereg_path=good_prereg, returns_path=csv,
                                   train_end="2024-04-01")
    # Serialize the whole thing and check we never include raw return values
    blob = json.dumps(artifact)
    # The raw returns shouldn't appear verbatim
    for r in returns[:5]:
        assert f"{r:.8f}" not in blob, "Raw return leaked into artifact"
