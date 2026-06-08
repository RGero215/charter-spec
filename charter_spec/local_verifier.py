"""Local verifier — orchestrates the 12 rules into a submittable artifact.

This is what `charter audit` runs. The manager keeps strategy code on their
side; only the rule-result artifact (rule pass/fail + summary statistics +
pre-reg hash) leaves the machine. The artifact is what a Charter authority
(e.g. audit.lifestylealpha.ai) needs to score CRS and issue a cert — they
never see strategy code.

Output JSON shape (the "rule artifact"):

{
  "spec_version": "1.1",
  "artifact_kind": "rule_artifact",
  "computed_at_iso8601": "2026-06-07T17:50:00Z",
  "verifier_version": "charter-spec-1.1.0",
  "prereg_sha256": "abc...",
  "rule_results": {
    "R1": {"passed": true, "metric_value": 1024, "metadata": {...}, "note": "..."},
    ...
  },
  "summary_stats": {
    "n_observations": 1024,
    "n_oos_observations": 256,
    "point_sharpe": 1.42,
    "bootstrap_ci_lo": 0.31,
    "bootstrap_ci_hi": 2.55,
    "permutation_pvalue": 0.018,
    "max_dd": 0.073,
    "gate_e_alpha_sharpe": 1.10,
    "wf_consistency": 0.75
  },
  "artifact_sha256": "..."   // self-hash of everything above except this field
}
"""
from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np

from charter_spec import __version__
from charter_spec.rules import EvalInput, RuleResult, run_all_rules


def load_returns_csv(path: Path) -> tuple[np.ndarray, np.ndarray, Optional[np.ndarray], Optional[np.ndarray]]:
    """Read returns CSV per the RETURNS_SCHEMA convention.

    Required columns: date, strategy_return.
    Optional columns: benchmark_return, turnover.

    Returns: (dates, strategy_returns, benchmark_returns_or_None, turnover_or_None)
    """
    rows = []
    with path.open() as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(row)
    if not rows:
        raise ValueError(f"Returns CSV is empty: {path}")

    dates = np.array([np.datetime64(r["date"]) for r in rows])
    strat = np.array([float(r["strategy_return"]) for r in rows])
    has_bench = "benchmark_return" in rows[0] and rows[0]["benchmark_return"] != ""
    bench = (np.array([float(r.get("benchmark_return") or 0.0) for r in rows])
             if has_bench else None)
    has_turnover = "turnover" in rows[0] and rows[0]["turnover"] != ""
    turn = (np.array([float(r.get("turnover") or 0.0) for r in rows])
            if has_turnover else None)
    return dates, strat, bench, turn


def _rule_result_to_dict(rr: RuleResult) -> dict:
    """Serialize a RuleResult to a JSON-safe dict (no numpy scalars)."""
    def _safe(v):
        if isinstance(v, (np.floating, np.integer)):
            return float(v)
        if isinstance(v, np.ndarray):
            return [float(x) for x in v]
        if isinstance(v, dict):
            return {k: _safe(vv) for k, vv in v.items()}
        if isinstance(v, (list, tuple)):
            return [_safe(vv) for vv in v]
        return v

    return {
        "rule_id": rr.rule_id,
        "passed": rr.passed,
        "metric_value": _safe(rr.metric_value),
        "metadata": _safe(rr.metadata),
        "note": rr.note,
    }


def _summary_stats_from_results(rule_results: dict[str, RuleResult],
                                eval_input: EvalInput) -> dict:
    """Extract headline numbers from the rule outputs for the artifact summary."""
    stats = {
        "n_observations": int(len(eval_input.returns)),
    }
    if eval_input.train_end and eval_input.dates is not None:
        n_oos = int(np.sum(eval_input.dates > np.datetime64(eval_input.train_end)))
        stats["n_oos_observations"] = n_oos

    r3 = rule_results.get("R3")
    if r3 and r3.metadata:
        stats["point_sharpe"] = r3.metadata.get("point_sharpe")
        stats["bootstrap_ci_lo"] = r3.metadata.get("ci_lo")
        stats["bootstrap_ci_hi"] = r3.metadata.get("ci_hi")

    r4 = rule_results.get("R4")
    if r4 and r4.metadata:
        stats["gate_e_alpha_sharpe"] = r4.metadata.get("alpha_sharpe")
        stats["gate_e_beta"] = r4.metadata.get("beta")

    r5 = rule_results.get("R5")
    if r5 and r5.metric_value is not None:
        stats["wf_consistency"] = r5.metric_value

    r8 = rule_results.get("R8")
    if r8 and r8.metric_value is not None:
        stats["max_dd"] = r8.metric_value

    r12 = rule_results.get("R12")
    if r12 and r12.metric_value is not None:
        stats["permutation_pvalue"] = r12.metric_value
    return stats


def build_rule_artifact(
    prereg_path: Path,
    returns_path: Path,
    train_end: Optional[str] = None,
    bars_per_year: int = 252,
) -> dict:
    """Run all 12 rules locally and assemble the rule artifact.

    The returned dict is the verifier output — submit it to a Charter
    authority to receive a scored cert, or publish it directly if your
    audience accepts unscored evidence.
    """
    prereg = json.loads(prereg_path.read_text())
    prereg_sha256 = hashlib.sha256(prereg_path.read_bytes()).hexdigest()

    dates, returns, benchmark, turnover = load_returns_csv(returns_path)

    inp = EvalInput(
        prereg=prereg,
        prereg_path=prereg_path,
        returns=returns,
        dates=dates,
        benchmark=benchmark,
        turnover=turnover,
        train_end=train_end or prereg.get("oos_split_date"),
        bars_per_year=bars_per_year,
    )

    results = run_all_rules(inp)
    summary = _summary_stats_from_results(results, inp)

    artifact = {
        "spec_version": "1.1",
        "artifact_kind": "rule_artifact",
        "computed_at_iso8601": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verifier_version": f"charter-spec-{__version__}",
        "manager_name": prereg.get("manager_name", ""),
        "strategy_id": prereg.get("strategy_id", ""),
        "audience_tier": prereg.get("cost_audience_tier", ""),
        "prereg_sha256": prereg_sha256,
        "train_end": train_end or prereg.get("oos_split_date"),
        "rule_results": {rid: _rule_result_to_dict(rr) for rid, rr in results.items()},
        "summary_stats": summary,
    }

    # Self-hash everything above (in canonical form) and stamp the artifact.
    # This is the artifact's tamper-evident commit — any modification of the
    # artifact changes its sha256, breaking signatures downstream.
    canonical = json.dumps(artifact, sort_keys=True, separators=(",", ":")).encode()
    artifact["artifact_sha256"] = hashlib.sha256(canonical).hexdigest()
    return artifact


def summarize_artifact(artifact: dict) -> str:
    """Human-readable summary of a rule artifact for CLI display."""
    lines = []
    lines.append(f"Charter rule artifact — {artifact.get('strategy_id', '?')}")
    lines.append(f"  Manager:        {artifact.get('manager_name', '?')}")
    lines.append(f"  Tier:           {artifact.get('audience_tier', '?')}")
    lines.append(f"  Pre-reg SHA256: {artifact.get('prereg_sha256', '')[:16]}…")
    lines.append(f"  Computed at:    {artifact.get('computed_at_iso8601', '')}")
    lines.append(f"  Train end:      {artifact.get('train_end', '?')}")
    lines.append("")
    lines.append("  Rule outcomes:")
    for rid, rr in artifact.get("rule_results", {}).items():
        status = rr.get("passed")
        glyph = {True: "PASS", False: "FAIL", None: " N/A"}.get(status, "?")
        note = rr.get("note", "")
        lines.append(f"    {rid:<4} [{glyph}]  {note}")
    n_pass = sum(1 for r in artifact["rule_results"].values() if r.get("passed") is True)
    n_fail = sum(1 for r in artifact["rule_results"].values() if r.get("passed") is False)
    n_na = sum(1 for r in artifact["rule_results"].values() if r.get("passed") is None)
    lines.append("")
    lines.append(f"  Totals:   {n_pass} pass · {n_fail} fail · {n_na} N/A")
    lines.append("")
    stats = artifact.get("summary_stats", {})
    if "point_sharpe" in stats:
        lines.append(f"  OOS Sharpe:        {stats.get('point_sharpe', 0):.2f} "
                     f"(95% CI [{stats.get('bootstrap_ci_lo', 0):.2f}, "
                     f"{stats.get('bootstrap_ci_hi', 0):.2f}])")
    if "gate_e_alpha_sharpe" in stats:
        lines.append(f"  Gate-E α-Sharpe:   {stats.get('gate_e_alpha_sharpe', 0):.2f}")
    if "wf_consistency" in stats:
        lines.append(f"  WF consistency:    {stats.get('wf_consistency', 0):.0%}")
    if "permutation_pvalue" in stats:
        lines.append(f"  p-value:           {stats.get('permutation_pvalue', 1):.4f}")
    if "max_dd" in stats:
        lines.append(f"  Max DD:            {stats.get('max_dd', 0):.1%}")
    lines.append("")
    lines.append(f"  Artifact SHA256: {artifact.get('artifact_sha256', '')[:16]}…")
    lines.append("  (Submit this artifact to a Charter authority for CRS scoring.)")
    return "\n".join(lines)
