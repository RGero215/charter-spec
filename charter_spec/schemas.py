"""JSON Schemas for the Reliability Charter v1.1 spec.

These schemas define the wire-format contracts between any Charter-compliant
producer (e.g. the SaaS engine or a customer's own pre-reg generator) and
any consumer (e.g. the verifier, LPs, auditors).

Versioning: the JSON Schema $id field includes the version number. Future
Charter v1.2 will publish v1.2 schemas with backward-compat where possible.
"""
from __future__ import annotations

# ─── Pre-Registration Schema ──────────────────────────────────────────────
# A pre-reg is a strategy declaration sealed BEFORE backtest. It encodes the
# mechanism, parameters, eligible instruments, cost assumption, evaluation
# metrics, and pass criteria — so the backtest can be checked against an
# unalterable specification.

PREREG_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://charter.lifestylealpha.ai/schemas/prereg-v1.1.json",
    "title": "Charter v1.1 Pre-Registration",
    "type": "object",
    "required": [
        "spec_version",
        "strategy_id",
        "manager_name",
        "mechanism_description",
        "frozen_parameters",
        "eligible_instruments",
        "cost_assumption_bps_per_leg_per_side",
        "cost_audience_tier",
        "data_sources",
        "evaluation_metrics",
        "pass_criteria",
        "submitted_at_iso8601",
    ],
    "properties": {
        "spec_version": {"const": "1.1"},
        "strategy_id": {"type": "string", "pattern": "^[a-zA-Z0-9_\\-]+$"},
        "manager_name": {"type": "string", "minLength": 1},
        "mechanism_description": {"type": "string", "minLength": 10},
        "frozen_parameters": {"type": "object"},
        "eligible_instruments": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 1,
        },
        "cost_assumption_bps_per_leg_per_side": {"type": "number", "minimum": 0},
        "cost_audience_tier": {
            "enum": ["retail", "advisor", "institutional", "gross"],
        },
        "data_sources": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 1,
        },
        "evaluation_metrics": {
            "type": "array",
            "items": {"enum": ["sharpe", "sortino", "calmar", "max_dd", "ann_ret", "annual_vol", "win_rate"]},
        },
        "pass_criteria": {
            "type": "object",
            "properties": {
                "sharpe_ci_lower": {"type": "number"},
                "max_dd_pct": {"type": "number"},
                "sortino": {"type": "number"},
                "calmar": {"type": "number"},
                "ann_ret_pct": {"type": "number"},
            },
        },
        "submitted_at_iso8601": {"type": "string", "format": "date-time"},
        "walk_forward_spec": {"type": "object"},
        "oos_split_date": {"type": "string", "format": "date"},
    },
}


# ─── Returns CSV Schema (column convention) ───────────────────────────────
# Returns data is a CSV with a fixed column convention. Schema describes
# the row shape (each entry is one trading day or one bar).

RETURNS_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://charter.lifestylealpha.ai/schemas/returns-v1.1.json",
    "title": "Charter v1.1 Returns Row",
    "type": "object",
    "required": ["date", "strategy_return"],
    "properties": {
        "date": {"type": "string", "format": "date"},
        "strategy_return": {"type": "number", "description": "Net return for the period (e.g. 0.0012 = 12 bps)"},
        "benchmark_return": {"type": "number", "description": "Optional benchmark return for Gate E"},
        "position_dollars": {"type": "number", "description": "Optional position size in USD"},
        "turnover": {"type": "number", "description": "Optional turnover as fraction of position"},
    },
}


# ─── Certificate Schema ───────────────────────────────────────────────────
# A cert is what the SaaS engine emits AFTER auditing a pre-reg + returns
# against the 12 Charter rules. It contains the CRS score, per-rule
# pass/fail, the SHA256 of the pre-reg, and (when available) the Bitcoin
# anchor proof.

CERT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://charter.lifestylealpha.ai/schemas/cert-v1.1.json",
    "title": "Charter v1.1 Compliance Certificate",
    "type": "object",
    "required": [
        "spec_version",
        "cert_id",
        "manager_name",
        "strategy_id",
        "prereg_sha256",
        "audience_tier",
        "crs",
        "rule_results",
        "issued_at_iso8601",
        "issuer",
    ],
    "properties": {
        "spec_version": {"const": "1.1"},
        "cert_id": {"type": "string", "pattern": "^[a-f0-9]{64}$", "description": "SHA256 hex"},
        "manager_name": {"type": "string"},
        "strategy_id": {"type": "string"},
        "prereg_sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
        "audience_tier": {"enum": ["retail", "advisor", "institutional", "gross"]},
        "crs": {"type": "number", "minimum": 0, "maximum": 100, "description": "Charter Reliability Score"},
        "rule_results": {
            "type": "object",
            "properties": {f"R{i}": {"enum": [True, False, None]} for i in range(1, 13)},
        },
        "issued_at_iso8601": {"type": "string", "format": "date-time"},
        "issuer": {"type": "string", "description": "URL of the Charter authority that issued the cert"},
        "ots_proof_path": {"type": "string", "description": "Relative path to .ots Bitcoin proof file"},
        "bitcoin_block_height": {"type": "integer", "description": "Bitcoin block containing the anchor (post-upgrade)"},
        "verification_url": {"type": "string", "format": "uri"},
    },
}


# ─── Manifest Schema (master public ledger) ───────────────────────────────
# The manifest is a list of all issued certs, browsable at
# audit.lifestylealpha.ai/manifest. Lists the SHA256, manager, tier, CRS,
# and Bitcoin anchor status for each.

MANIFEST_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://charter.lifestylealpha.ai/schemas/manifest-v1.1.json",
    "title": "Charter v1.1 Public Manifest",
    "type": "object",
    "required": ["spec_version", "generated_at_iso8601", "n_certs", "certs"],
    "properties": {
        "spec_version": {"const": "1.1"},
        "generated_at_iso8601": {"type": "string", "format": "date-time"},
        "n_certs": {"type": "integer"},
        "certs": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["cert_id", "manager_name", "strategy_id", "audience_tier", "crs", "issued_at"],
                "properties": {
                    "cert_id": {"type": "string"},
                    "manager_name": {"type": "string"},
                    "strategy_id": {"type": "string"},
                    "audience_tier": {"type": "string"},
                    "crs": {"type": "number"},
                    "issued_at": {"type": "string"},
                    "bitcoin_anchored": {"type": "boolean"},
                },
            },
        },
    },
}
