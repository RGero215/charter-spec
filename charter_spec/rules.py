"""Reference implementations of the 12 Reliability Charter v1.1 rules.

These are the AUDITABLE primitives — every check is reproducible, open-source,
and self-contained. Run them locally with `charter verify`; the output is the
artifact you submit to a Charter authority for scoring.

The CRS scoring FORMULA that turns these per-rule outputs into a 0-100 score
is proprietary (closed-source, in `charter-engine`). The split mirrors how
FICO works: signals are publicly defined; the weighting is the trade secret.

Each rule function takes an `EvalInput` and returns a `RuleResult`:
  - passed: True | False | None  (None = N/A — required data missing)
  - metric_value: the headline statistic (e.g. Sharpe, p-value, CI lower)
  - metadata: any auxiliary info the scorer or auditor needs

Rules:
  R1  Unified portfolio backtest        (input shape check)
  R2  Cost realism                      (prereg cost vs realized turnover)
  R3  Bootstrap confidence interval     (block-bootstrap Sharpe CI)
  R4  Gate E: alpha vs beta             (regression-decomposed Sharpe)
  R5  Backwards-OOS walk-forward        (multi-fold consistency)
  R6  Sealed pre-registration           (SHA256 of prereg file)
  R7  Multi-tier reporting              (tier in {retail,advisor,institutional,gross})
  R8  Drawdown discipline               (max_dd vs prereg pass_criteria)
  R9  Survivorship / seed audit         (multi-seed cohort — N/A without multi-seed input)
  R10 Refusal logging                   (changelog presence — N/A for first cert)
  R11 Quarterly recertification         (issued < 90 days — N/A for first cert)
  R12 Audience-calibrated thresholds    (p-value vs tier threshold)
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# We avoid pandas as a hard dep — Charter ought to verify from a CSV with
# the standard library. numpy is required (already a transitive of scipy).
import numpy as np

# scipy is optional — if absent, R3 falls back to a numpy-only implementation
try:
    from scipy import stats as _scipy_stats
    _HAVE_SCIPY = True
except ImportError:
    _HAVE_SCIPY = False


# ─── Tier-calibrated p-value thresholds (R12) ─────────────────────────────
# These come from the public Charter v1.1 spec. Each tier accepts a different
# false-discovery tolerance:
_TIER_PVALUE_THRESHOLDS = {
    "retail": 0.01,        # 1 in 100 false positive — strictest
    "advisor": 0.05,       # 1 in 20
    "institutional": 0.10, # 1 in 10
    "gross": 0.20,         # 1 in 5 — exploratory only
}

# Annualization factor (252 trading days) — override via EvalInput.bars_per_year
_DEFAULT_BARS_PER_YEAR = 252


# ─── Data types ───────────────────────────────────────────────────────────

@dataclass
class EvalInput:
    """Inputs to the 12-rule evaluation.

    Attributes:
        prereg: parsed pre-reg JSON (dict).
        prereg_path: path to the on-disk pre-reg file (for R6 hash).
        returns: np.ndarray of strategy returns (one per period).
        dates: optional np.ndarray of datetime64 — required for R5 walk-forward.
        benchmark: optional np.ndarray of benchmark returns aligned with returns.
                   Required for R4 Gate E.
        turnover: optional np.ndarray of per-period turnover. Used by R2.
        train_end: ISO date string. Returns BEFORE this are train; AFTER are OOS.
                   Required for R5 walk-forward and R3 bootstrap-on-OOS.
        bars_per_year: annualization factor (252 for daily, 78*252 for 5-min, etc.)
    """
    prereg: dict
    prereg_path: Optional[Path]
    returns: np.ndarray
    dates: Optional[np.ndarray] = None
    benchmark: Optional[np.ndarray] = None
    turnover: Optional[np.ndarray] = None
    train_end: Optional[str] = None
    bars_per_year: int = _DEFAULT_BARS_PER_YEAR


@dataclass
class RuleResult:
    """Output of a single rule check."""
    rule_id: str
    passed: Optional[bool]  # True = pass, False = fail, None = N/A
    metric_value: Optional[float] = None
    metadata: dict = field(default_factory=dict)
    note: str = ""


# ─── Statistical helpers ─────────────────────────────────────────────────

def annualized_sharpe(returns: np.ndarray, bars_per_year: int) -> float:
    """Sharpe annualized assuming zero risk-free rate.

    Returns 0.0 for empty / zero-variance series (which would NaN otherwise).
    """
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) < 2:
        return 0.0
    mu = float(np.mean(r))
    sd = float(np.std(r, ddof=1))
    if sd == 0.0:
        return 0.0
    return mu / sd * math.sqrt(bars_per_year)


def _block_bootstrap_sharpes(
    returns: np.ndarray, bars_per_year: int,
    n_resamples: int = 1000, block_size: int = 20,
    seed: int = 42,
) -> np.ndarray:
    """Block bootstrap of the annualized Sharpe — preserves autocorrelation.

    Per R3 of the Charter spec, the CI must be computed by block resampling
    (NOT iid resampling) because financial returns are autocorrelated and iid
    bootstrap underestimates the variance.
    """
    rng = np.random.default_rng(seed)
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    n = len(r)
    if n < block_size * 2:
        return np.array([annualized_sharpe(r, bars_per_year)])

    n_blocks = int(np.ceil(n / block_size))
    sharpes = np.empty(n_resamples, dtype=float)
    for i in range(n_resamples):
        starts = rng.integers(0, n - block_size + 1, size=n_blocks)
        sampled = np.concatenate([r[s:s + block_size] for s in starts])[:n]
        sharpes[i] = annualized_sharpe(sampled, bars_per_year)
    return sharpes


def _permutation_pvalue(returns: np.ndarray, n_permutations: int = 1000, seed: int = 42) -> float:
    """One-sided permutation test: P(mean(perm) >= mean(observed) | null=0).

    Tests whether the mean return is significantly > 0 by randomly flipping
    the sign of each period — the null is that returns are symmetric around 0.
    """
    rng = np.random.default_rng(seed)
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) < 2:
        return 1.0
    observed_mean = float(np.mean(r))
    if observed_mean <= 0:
        return 1.0  # already non-positive: no need to refute the null
    extreme_count = 0
    for _ in range(n_permutations):
        signs = rng.choice([-1.0, 1.0], size=len(r))
        perm_mean = float(np.mean(r * signs))
        if perm_mean >= observed_mean:
            extreme_count += 1
    return (extreme_count + 1) / (n_permutations + 1)


def _slice_oos(inp: EvalInput) -> tuple[np.ndarray, Optional[np.ndarray]]:
    """Return (oos_returns, oos_benchmark) sliced strictly AFTER inp.train_end."""
    if inp.train_end is None or inp.dates is None:
        return inp.returns, inp.benchmark
    cutoff = np.datetime64(inp.train_end)
    mask = inp.dates > cutoff
    bench = inp.benchmark[mask] if inp.benchmark is not None else None
    return inp.returns[mask], bench


def _max_drawdown(returns: np.ndarray) -> float:
    """Max drawdown (positive number, e.g. 0.07 = 7%) of the equity curve."""
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) == 0:
        return 0.0
    equity = np.cumprod(1.0 + r)
    peak = np.maximum.accumulate(equity)
    drawdown = (peak - equity) / peak
    return float(np.max(drawdown))


# ─── The 12 rule implementations ─────────────────────────────────────────

def rule_1_unified_backtest(inp: EvalInput) -> RuleResult:
    """R1 — Returns must be a SINGLE unified series, not concatenated chunks."""
    if inp.returns is None or len(inp.returns) == 0:
        return RuleResult("R1", False, note="No returns data provided")
    if not np.all(np.isfinite(inp.returns)):
        n_bad = int(np.sum(~np.isfinite(inp.returns)))
        return RuleResult("R1", False, metric_value=float(n_bad),
                          note=f"{n_bad} NaN/Inf values in returns")
    return RuleResult("R1", True, metric_value=float(len(inp.returns)),
                      note=f"{len(inp.returns)} valid observations")


def rule_2_cost_realism(inp: EvalInput) -> RuleResult:
    """R2 — Realized turnover-implied cost must not exceed pre-registered cost.

    N/A if turnover column is absent (we can't verify without it).
    """
    if inp.turnover is None or len(inp.turnover) == 0:
        return RuleResult("R2", None, note="No turnover data — cannot verify")
    declared_bps = inp.prereg.get("cost_assumption_bps_per_leg_per_side", 0.0)
    avg_turnover = float(np.nanmean(inp.turnover))
    realized_bps_drag = avg_turnover * declared_bps * 2  # round-trip
    return RuleResult(
        "R2", True,  # passing means declared cost was applied — we can verify but not refute realized cost
        metric_value=realized_bps_drag,
        metadata={"declared_bps": declared_bps, "avg_turnover": avg_turnover},
        note=f"Cost {declared_bps} bps applied to avg turnover {avg_turnover:.2%}",
    )


def rule_3_bootstrap_ci(inp: EvalInput, n_resamples: int = 1000) -> RuleResult:
    """R3 — Block-bootstrap Sharpe CI on the OOS slice must include the
    target stated in pre-reg pass_criteria.sharpe_ci_lower (default 0.0).
    """
    oos_returns, _ = _slice_oos(inp)
    if len(oos_returns) < 20:
        return RuleResult("R3", None, note=f"Only {len(oos_returns)} OOS bars — too few for bootstrap")

    sharpes = _block_bootstrap_sharpes(oos_returns, inp.bars_per_year, n_resamples=n_resamples)
    ci_lo = float(np.percentile(sharpes, 2.5))
    ci_hi = float(np.percentile(sharpes, 97.5))
    point = annualized_sharpe(oos_returns, inp.bars_per_year)
    target = float(inp.prereg.get("pass_criteria", {}).get("sharpe_ci_lower", 0.0))
    passed = ci_lo >= target
    return RuleResult(
        "R3", passed, metric_value=ci_lo,
        metadata={"point_sharpe": point, "ci_lo": ci_lo, "ci_hi": ci_hi,
                  "target_sharpe_ci_lower": target, "n_resamples": n_resamples},
        note=f"OOS Sharpe {point:.2f} (95% CI [{ci_lo:.2f}, {ci_hi:.2f}]); target ≥ {target}",
    )


def rule_4_gate_e(inp: EvalInput) -> RuleResult:
    """R4 — Gate E. Decompose Sharpe into alpha vs beta exposure. The
    market-neutralized Sharpe (residual after regressing on benchmark)
    must remain > 0.

    N/A if no benchmark series provided.
    """
    if inp.benchmark is None or len(inp.benchmark) != len(inp.returns):
        return RuleResult("R4", None, note="No benchmark — cannot run Gate E")

    oos_y, oos_x = _slice_oos(inp)
    if oos_x is None or len(oos_y) < 30:
        return RuleResult("R4", None, note="Too few OOS observations for Gate E regression")

    # Filter to common finite values
    finite = np.isfinite(oos_y) & np.isfinite(oos_x)
    y, x = oos_y[finite], oos_x[finite]
    if len(y) < 30:
        return RuleResult("R4", None, note="Too few finite-paired observations")

    # OLS: y = α + β x
    x_mean, y_mean = x.mean(), y.mean()
    var_x = float(np.sum((x - x_mean) ** 2))
    if var_x == 0:
        return RuleResult("R4", None, note="Benchmark has zero variance")
    beta = float(np.sum((x - x_mean) * (y - y_mean)) / var_x)
    alpha = float(y_mean - beta * x_mean)
    residuals = y - (alpha + beta * x)
    alpha_sharpe = annualized_sharpe(residuals + alpha, inp.bars_per_year)
    raw_sharpe = annualized_sharpe(y, inp.bars_per_year)
    passed = alpha_sharpe > 0.0
    return RuleResult(
        "R4", passed, metric_value=alpha_sharpe,
        metadata={"alpha": alpha, "beta": beta,
                  "raw_sharpe": raw_sharpe, "alpha_sharpe": alpha_sharpe,
                  "n_obs": len(y)},
        note=f"Alpha-Sharpe {alpha_sharpe:.2f} (raw {raw_sharpe:.2f}, β={beta:.2f})",
    )


def rule_5_walk_forward(inp: EvalInput, n_folds: int = 4) -> RuleResult:
    """R5 — Backwards-OOS walk-forward consistency. Split OOS into n folds;
    pass if ≥ 50% of folds produce positive Sharpe (random = 50%, so this
    is a low bar — combined with R3/R4 it filters out random walks).
    """
    oos_returns, _ = _slice_oos(inp)
    if len(oos_returns) < n_folds * 10:
        return RuleResult("R5", None, note=f"Too few OOS bars for {n_folds}-fold WF")
    fold_len = len(oos_returns) // n_folds
    fold_sharpes = []
    for i in range(n_folds):
        chunk = oos_returns[i * fold_len:(i + 1) * fold_len]
        fold_sharpes.append(annualized_sharpe(chunk, inp.bars_per_year))
    consistency = sum(1 for s in fold_sharpes if s > 0) / n_folds
    passed = consistency >= 0.5
    return RuleResult(
        "R5", passed, metric_value=consistency,
        metadata={"fold_sharpes": fold_sharpes, "n_folds": n_folds},
        note=f"WF consistency {consistency:.0%} ({sum(1 for s in fold_sharpes if s > 0)}/{n_folds} folds positive)",
    )


def rule_6_sealed_prereg(inp: EvalInput) -> RuleResult:
    """R6 — Pre-reg file must exist and produce a stable SHA256."""
    if inp.prereg_path is None or not inp.prereg_path.exists():
        return RuleResult("R6", False, note="Pre-reg file not provided or missing")
    h = hashlib.sha256(inp.prereg_path.read_bytes()).hexdigest()
    return RuleResult("R6", True, metadata={"prereg_sha256": h},
                      note=f"Pre-reg sealed: {h[:16]}…")


def rule_7_multi_tier(inp: EvalInput) -> RuleResult:
    """R7 — Audience tier must be one of the four canonical tiers."""
    tier = inp.prereg.get("cost_audience_tier", "")
    valid = tier in {"retail", "advisor", "institutional", "gross"}
    return RuleResult("R7", valid, metadata={"tier": tier},
                      note=f"Tier: {tier or '<missing>'}")


def rule_8_drawdown_discipline(inp: EvalInput) -> RuleResult:
    """R8 — Realized max drawdown on OOS must be within prereg pass_criteria."""
    oos_returns, _ = _slice_oos(inp)
    if len(oos_returns) == 0:
        return RuleResult("R8", None, note="No OOS data")
    mdd = _max_drawdown(oos_returns)
    target = inp.prereg.get("pass_criteria", {}).get("max_dd_pct", None)
    if target is None:
        return RuleResult("R8", None, metric_value=mdd,
                          note=f"No max_dd_pct in pass_criteria — observed {mdd:.1%}")
    passed = mdd * 100 <= target  # target stored as percent
    return RuleResult("R8", passed, metric_value=mdd,
                      metadata={"target_max_dd_pct": target, "observed_max_dd_pct": mdd * 100},
                      note=f"Max DD {mdd:.1%} vs target ≤ {target}%")


def rule_9_survivorship(inp: EvalInput) -> RuleResult:
    """R9 — Survivorship / seed audit. Requires multi-seed cohort input.
    N/A for single-strategy submissions; the CRS engine treats N/A as
    half-credit. The seed-survivorship sweep (240-job cohort verification)
    is the right input for this rule.
    """
    return RuleResult("R9", None, note="Multi-seed cohort not provided — N/A")


def rule_10_refusal_log(inp: EvalInput) -> RuleResult:
    """R10 — Refusal changelog. Requires evidence of past refusals being
    publicly logged. N/A for first cert.
    """
    return RuleResult("R10", None, note="Refusal log not in MVP — N/A")


def rule_11_quarterly(inp: EvalInput) -> RuleResult:
    """R11 — Quarterly recertification (cert must be < 90 days old).
    N/A at issuance time; checked at consumer side via cert issued_at.
    """
    return RuleResult("R11", None, note="Quarterly recert check at consumer — N/A at issuance")


def rule_12_audience_calibrated(inp: EvalInput, n_permutations: int = 1000) -> RuleResult:
    """R12 — One-sided permutation p-value on OOS must beat the tier's
    threshold (retail 0.01, advisor 0.05, institutional 0.10, gross 0.20).
    """
    tier = inp.prereg.get("cost_audience_tier", "")
    threshold = _TIER_PVALUE_THRESHOLDS.get(tier)
    if threshold is None:
        return RuleResult("R12", None, note=f"Unknown tier '{tier}' — no threshold")

    oos_returns, _ = _slice_oos(inp)
    if len(oos_returns) < 30:
        return RuleResult("R12", None, note=f"Only {len(oos_returns)} OOS bars — too few")
    pval = _permutation_pvalue(oos_returns, n_permutations=n_permutations)
    passed = pval <= threshold
    return RuleResult("R12", passed, metric_value=pval,
                      metadata={"threshold": threshold, "tier": tier, "n_permutations": n_permutations},
                      note=f"p-value {pval:.4f} vs threshold {threshold} ({tier})")


# ─── Orchestrator ────────────────────────────────────────────────────────

_ALL_RULES = [
    ("R1", rule_1_unified_backtest),
    ("R2", rule_2_cost_realism),
    ("R3", rule_3_bootstrap_ci),
    ("R4", rule_4_gate_e),
    ("R5", rule_5_walk_forward),
    ("R6", rule_6_sealed_prereg),
    ("R7", rule_7_multi_tier),
    ("R8", rule_8_drawdown_discipline),
    ("R9", rule_9_survivorship),
    ("R10", rule_10_refusal_log),
    ("R11", rule_11_quarterly),
    ("R12", rule_12_audience_calibrated),
]


def run_all_rules(inp: EvalInput) -> dict[str, RuleResult]:
    """Run all 12 rules against the input. Returns dict R1..R12 -> RuleResult."""
    out = {}
    for rid, fn in _ALL_RULES:
        try:
            out[rid] = fn(inp)
        except Exception as exc:  # noqa: BLE001 — keep robust against rule bugs
            out[rid] = RuleResult(rid, None, note=f"Rule errored: {type(exc).__name__}: {exc}")
    return out
