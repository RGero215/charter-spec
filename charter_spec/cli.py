"""CLI for charter-spec.

Commands:
  charter audit       Run 12 rules locally on (prereg, returns CSV) → rule artifact JSON.
                      THIS IS THE PRIMARY COMMAND for managers who want to certify
                      a strategy without exposing code.  The output artifact can
                      then be submitted to a Charter authority (e.g. audit.lifestyle
                      alpha.ai) for CRS scoring + Bitcoin anchoring.
  charter verify      Verify an existing Charter certificate's schema, hashes, and OTS.
  charter verify-ots  Verify a standalone OpenTimestamps Bitcoin anchor proof.
  charter schema      Print one of the JSON Schemas.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from charter_spec import (
    __version__,
    verify_cert,
    verify_ots_proof,
    CertVerificationResult,
    PREREG_SCHEMA, CERT_SCHEMA, MANIFEST_SCHEMA, RETURNS_SCHEMA,
)
from charter_spec.local_verifier import build_rule_artifact, summarize_artifact


def cmd_verify(args) -> int:
    cert_path = Path(args.cert)
    prereg_path = Path(args.prereg) if args.prereg else None

    if not cert_path.exists():
        print(f"ERROR: cert file not found: {cert_path}", file=sys.stderr)
        return 2

    result = verify_cert(cert_path, prereg_path)

    print(f"Charter v1.1 cert verification — {cert_path}")
    print(f"  Schema valid:            {'YES' if result.schema_valid else 'NO'}")
    print(f"  Pre-reg SHA256 matches:  {'YES' if result.prereg_hash_matches else 'NO'}")
    if result.ots_proof_valid is not None:
        print(f"  OpenTimestamps valid:    {'YES' if result.ots_proof_valid else 'NO'}")
    if result.bitcoin_anchored is not None:
        print(f"  Bitcoin anchored:        {'YES' if result.bitcoin_anchored else 'NO (calendar only)'}")
    if result.bitcoin_block:
        print(f"  Bitcoin block:           {result.bitcoin_block}")
    if result.cert:
        print(f"  Cert ID:                 {result.cert.get('cert_id', '?')[:16]}...")
        print(f"  Manager:                 {result.cert.get('manager_name', '?')}")
        print(f"  Strategy:                {result.cert.get('strategy_id', '?')}")
        print(f"  Audience tier:           {result.cert.get('audience_tier', '?')}")
        print(f"  CRS:                     {result.cert.get('crs', '?')} / 100")

    for w in result.warnings:
        print(f"  WARN: {w}")
    for e in result.errors:
        print(f"  ERROR: {e}")

    print()
    print(f"  Overall: {'VALID ✓' if result.cert_valid else 'INVALID ✗'}")
    return 0 if result.cert_valid else 1


def cmd_verify_ots(args) -> int:
    file_path = Path(args.file)
    if not file_path.exists():
        print(f"ERROR: file not found: {file_path}", file=sys.stderr)
        return 2
    ok, block, ts = verify_ots_proof(file_path)
    print(f"OpenTimestamps verification — {file_path}")
    print(f"  Proof valid:    {'YES' if ok else 'NO'}")
    if block:
        print(f"  Bitcoin block:  {block}")
    if ts:
        print(f"  Timestamp:      {ts}")
    return 0 if ok else 1


def cmd_schema(args) -> int:
    schemas = {"prereg": PREREG_SCHEMA, "cert": CERT_SCHEMA, "manifest": MANIFEST_SCHEMA, "returns": RETURNS_SCHEMA}
    s = schemas.get(args.name)
    if s is None:
        print(f"Unknown schema: {args.name}. Available: prereg, cert, manifest, returns", file=sys.stderr)
        return 2
    print(json.dumps(s, indent=2))
    return 0


def cmd_audit(args) -> int:
    """Run all 12 Charter rules locally on a (prereg, returns CSV) pair.

    Outputs the rule artifact JSON to stdout (or to --output if given). The
    artifact contains rule pass/fail + summary statistics + the prereg SHA256;
    it does NOT contain strategy code, positions, or signals.

    Exit codes:
      0   All rules either passed or were N/A (cert-eligible).
      1   At least one rule failed (cert request would be REFUSED).
      2   Input invalid (missing files, schema violation, etc.).
    """
    prereg_path = Path(args.prereg)
    returns_path = Path(args.returns)
    if not prereg_path.exists():
        print(f"ERROR: prereg file not found: {prereg_path}", file=sys.stderr)
        return 2
    if not returns_path.exists():
        print(f"ERROR: returns CSV not found: {returns_path}", file=sys.stderr)
        return 2

    try:
        artifact = build_rule_artifact(
            prereg_path=prereg_path,
            returns_path=returns_path,
            train_end=args.train_end,
            bars_per_year=args.bars_per_year,
        )
    except Exception as exc:
        print(f"ERROR: audit failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if args.json or args.output:
        text = json.dumps(artifact, indent=2)
        if args.output:
            Path(args.output).write_text(text)
            print(f"Rule artifact written to {args.output}", file=sys.stderr)
        else:
            print(text)
    if not args.json:
        # Always render the human summary to stderr so it doesn't pollute
        # piped JSON on stdout
        print(summarize_artifact(artifact), file=sys.stderr)

    # Cert-eligible only if no rule explicitly failed
    n_failed = sum(1 for r in artifact["rule_results"].values() if r.get("passed") is False)
    return 1 if n_failed > 0 else 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="charter",
        description="Charter v1.1 — open-source reference verifier",
    )
    p.add_argument("--version", action="version", version=f"charter-spec {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_audit = sub.add_parser("audit", help=(
        "Run 12 Charter rules locally on (prereg, returns CSV). "
        "Outputs rule artifact JSON for submission to a Charter authority. "
        "Your strategy code never leaves this machine."
    ))
    p_audit.add_argument("prereg", help="Path to pre-registration JSON file")
    p_audit.add_argument("--returns", required=True, help="Path to returns CSV (date, strategy_return, [benchmark_return], [turnover])")
    p_audit.add_argument("--train-end", default=None, help="ISO date — returns after this are OOS. Defaults to prereg.oos_split_date.")
    p_audit.add_argument("--bars-per-year", type=int, default=252, help="Annualization factor (252 for daily, 19656 for 5-min)")
    p_audit.add_argument("--output", "-o", help="Write artifact JSON to this file instead of stdout")
    p_audit.add_argument("--json", action="store_true", help="Print only JSON to stdout (no human summary)")
    p_audit.set_defaults(func=cmd_audit)

    p_verify = sub.add_parser("verify", help="Verify a Charter certificate")
    p_verify.add_argument("cert", help="Path to cert.json file")
    p_verify.add_argument("--prereg", help="Path to pre-reg file (optional, enables full verification)")
    p_verify.set_defaults(func=cmd_verify)

    p_ots = sub.add_parser("verify-ots", help="Verify an OpenTimestamps Bitcoin anchor proof")
    p_ots.add_argument("file", help="Path to file with adjacent .ots proof")
    p_ots.set_defaults(func=cmd_verify_ots)

    p_schema = sub.add_parser("schema", help="Print a JSON Schema")
    p_schema.add_argument("name", choices=["prereg", "cert", "manifest", "returns"])
    p_schema.set_defaults(func=cmd_schema)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
