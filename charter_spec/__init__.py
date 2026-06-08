"""charter_spec — Open-source reference verifier for the Reliability Charter v1.1.

This package provides:
  - JSON Schemas for pre-registration, returns CSV, certificate, and manifest
  - **Local rule runner** (12 Charter rules, runs anywhere — your code never
    leaves your machine) — the primary trust-without-disclosure mechanism
  - Reference verifier for existing certificates (schema + hash + OTS check)
  - OpenTimestamps integration for Bitcoin-anchored proof verification
  - CLI: `charter audit prereg.json --returns r.csv`  (run rules locally)
         `charter verify cert.json`                    (validate downstream cert)
         `charter verify-ots file`                     (validate Bitcoin anchor)
         `charter schema {prereg,cert,manifest,returns}`

What this package DOES:
  - Runs all 12 Reliability Charter rules locally on (prereg, returns) input
  - Validates that a cert JSON conforms to the Charter v1.1 spec
  - Verifies that the cert's SHA256 matches the pre-reg file content
  - Verifies that the OpenTimestamps proof anchors to a real Bitcoin block

What this package DOES NOT do:
  - Compute the **CRS/DDI/MRS scores** (those weightings are proprietary in
    charter-engine — like FICO, the signal is public, the formula is closed)
  - Issue new certificates (a Charter authority such as audit.lifestylealpha.ai
    is required for that, since the cert binds to the closed scoring formula
    plus Bitcoin anchoring)
  - Touch your strategy code, weights, signals, or positions — by design, the
    only thing this package needs is your returns time series + your pre-reg.

This package's purpose is **TRUST WITHOUT DISCLOSURE** — managers run the
rules locally, ship only the rule-artifact JSON to a Charter authority for
scoring, and any third party (LP, regulator, manager) can independently
verify the final cert.
"""

__version__ = "1.1.0"

from charter_spec.verifier import (
    verify_cert,
    verify_prereg_hash,
    verify_ots_proof,
    sha256_file,
    CertVerificationResult,
)
from charter_spec.schemas import (
    PREREG_SCHEMA,
    RETURNS_SCHEMA,
    CERT_SCHEMA,
    MANIFEST_SCHEMA,
)
from charter_spec.rules import (
    EvalInput,
    RuleResult,
    run_all_rules,
    annualized_sharpe,
)
from charter_spec.local_verifier import (
    build_rule_artifact,
    summarize_artifact,
    load_returns_csv,
)

__all__ = [
    "__version__",
    "verify_cert",
    "verify_prereg_hash",
    "verify_ots_proof",
    "sha256_file",
    "CertVerificationResult",
    "PREREG_SCHEMA",
    "RETURNS_SCHEMA",
    "CERT_SCHEMA",
    "MANIFEST_SCHEMA",
    "EvalInput",
    "RuleResult",
    "run_all_rules",
    "annualized_sharpe",
    "build_rule_artifact",
    "summarize_artifact",
    "load_returns_csv",
]
