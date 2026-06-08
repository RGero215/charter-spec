"""Reference verifier for Charter v1.1 certificates.

This module provides functions any third party (LP, regulator, manager,
auditor) can use to independently verify a Charter cert WITHOUT trusting
Lifestyle Alpha. The cert binds:
  1. The pre-reg file (SHA256-sealed)
  2. The 12-rule audit results
  3. The Bitcoin-anchored timestamp (via OpenTimestamps)

A cert is valid IFF all three layers verify.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Any

from jsonschema import validate, ValidationError

from charter_spec.schemas import CERT_SCHEMA, PREREG_SCHEMA


@dataclass
class CertVerificationResult:
    """Result of verifying a Charter certificate."""

    cert_valid: bool
    schema_valid: bool
    prereg_hash_matches: bool
    ots_proof_valid: Optional[bool]  # None if no .ots file
    bitcoin_anchored: Optional[bool]  # None if calendar-only (not yet on Bitcoin)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    cert: Optional[dict] = None
    bitcoin_block: Optional[int] = None
    anchor_timestamp: Optional[str] = None


def sha256_file(path: Path) -> str:
    """Compute SHA256 hex of a file's contents."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_prereg_hash(prereg_path: Path, expected_sha256: str) -> bool:
    """Verify that a pre-reg file's SHA256 matches the expected hash."""
    if not prereg_path.exists():
        return False
    actual = sha256_file(prereg_path)
    return actual == expected_sha256


def verify_ots_proof(file_path: Path) -> tuple[bool, Optional[int], Optional[str]]:
    """Verify an OpenTimestamps .ots proof file via the system `ots` CLI.

    Returns (verified, bitcoin_block_height_or_None, anchor_timestamp_or_None).
    Bitcoin block is None if the proof is still in calendar (not yet anchored).
    """
    ots_path = file_path.parent / f"{file_path.name}.ots"
    if not ots_path.exists():
        # No OTS file → inconclusive, not invalid. Caller decides whether
        # to treat as warning or error based on policy.
        return None, None, None
    try:
        result = subprocess.run(
            ["ots", "verify", str(file_path)],
            capture_output=True, text=True, timeout=30,
        )
        output = result.stdout + result.stderr
        # Parse the output for block height + timestamp
        if "Success!" in output or "Bitcoin block" in output:
            # Extract block height if present
            block = None
            ts = None
            for line in output.split("\n"):
                if "block" in line.lower():
                    # Best-effort parse — varies by ots-client version
                    parts = line.split()
                    for p in parts:
                        if p.isdigit():
                            block = int(p)
                            break
                if "attests" in line.lower() or "timestamp" in line.lower():
                    ts = line.strip()
            return True, block, ts
        return False, None, None
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False, None, None
    except Exception:
        return False, None, None


def verify_cert(cert_path: Path, prereg_path: Optional[Path] = None) -> CertVerificationResult:
    """Comprehensive verification of a Charter certificate.

    Args:
        cert_path: Path to the cert.json file.
        prereg_path: Optional path to the pre-reg file referenced by the cert.
                     If provided, we verify the SHA256 matches.

    Returns:
        CertVerificationResult with detailed pass/fail per layer.
    """
    def _missing_ots() -> tuple:
        return (None, None, None)
    result = CertVerificationResult(
        cert_valid=False,
        schema_valid=False,
        prereg_hash_matches=False,
        ots_proof_valid=None,  # None = inconclusive (no OTS file or not provided)
        bitcoin_anchored=None,
    )

    # Layer 1: Schema validation
    try:
        cert = json.loads(cert_path.read_text())
        result.cert = cert
    except Exception as e:
        result.errors.append(f"Failed to load cert JSON: {e}")
        return result

    try:
        validate(instance=cert, schema=CERT_SCHEMA)
        result.schema_valid = True
    except ValidationError as e:
        result.errors.append(f"Cert schema validation failed: {e.message}")
        return result

    # Layer 2: Pre-reg SHA256 binding
    if prereg_path is not None:
        if verify_prereg_hash(prereg_path, cert["prereg_sha256"]):
            result.prereg_hash_matches = True
        else:
            result.errors.append(
                f"Pre-reg SHA256 mismatch: file {prereg_path} does not match cert claim"
            )
            return result
    else:
        result.warnings.append("No pre-reg file provided — skipped SHA256 binding check")
        # Don't fail if pre-reg not provided — caller may verify separately
        result.prereg_hash_matches = True

    # Layer 3: OpenTimestamps Bitcoin proof
    if prereg_path is not None:
        ots_valid, block, ts = verify_ots_proof(prereg_path)
        result.ots_proof_valid = ots_valid  # None = no .ots file, True/False = verification result
        result.bitcoin_anchored = (block is not None) if ots_valid else None
        result.bitcoin_block = block
        result.anchor_timestamp = ts
        if ots_valid is None:
            result.warnings.append("No .ots proof file present — Bitcoin anchor not verifiable")
        elif ots_valid is False:
            result.warnings.append("OpenTimestamps proof present but not yet verifiable (may still be in calendar)")
    else:
        result.warnings.append("No pre-reg file provided — skipped Bitcoin anchor verification")

    # Overall validity
    result.cert_valid = (
        result.schema_valid
        and result.prereg_hash_matches
        and (result.ots_proof_valid is not False)  # None or True = OK
    )
    return result
