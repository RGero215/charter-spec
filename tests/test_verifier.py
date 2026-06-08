"""Tests for charter-spec verifier."""
import hashlib
import json
from pathlib import Path
import pytest

from charter_spec import (
    CertVerificationResult,
    PREREG_SCHEMA, CERT_SCHEMA,
    verify_cert, verify_prereg_hash, sha256_file,
)


def test_sha256_file(tmp_path):
    f = tmp_path / "test.md"
    f.write_text("hello world")
    expected = hashlib.sha256(b"hello world").hexdigest()
    assert sha256_file(f) == expected


def test_verify_prereg_hash_matches(tmp_path):
    f = tmp_path / "prereg.md"
    f.write_text("some prereg content")
    expected = hashlib.sha256(b"some prereg content").hexdigest()
    assert verify_prereg_hash(f, expected) is True


def test_verify_prereg_hash_mismatches(tmp_path):
    f = tmp_path / "prereg.md"
    f.write_text("content A")
    wrong = hashlib.sha256(b"content B").hexdigest()
    assert verify_prereg_hash(f, wrong) is False


def test_verify_prereg_hash_missing_file(tmp_path):
    assert verify_prereg_hash(tmp_path / "doesnt-exist.md", "any") is False


def _make_valid_cert(prereg_sha256: str) -> dict:
    return {
        "spec_version": "1.1",
        "cert_id": "a" * 64,
        "manager_name": "Test Manager LLC",
        "strategy_id": "test_strategy_v1",
        "prereg_sha256": prereg_sha256,
        "audience_tier": "institutional",
        "crs": 87.5,
        "rule_results": {f"R{i}": True for i in range(1, 13)},
        "issued_at_iso8601": "2026-06-07T20:00:00Z",
        "issuer": "https://audit.lifestylealpha.ai",
    }


def test_verify_cert_full_flow(tmp_path):
    # Create a pre-reg file
    prereg_content = "strategy spec: dummy"
    prereg_path = tmp_path / "test_prereg.md"
    prereg_path.write_text(prereg_content)
    prereg_sha = hashlib.sha256(prereg_content.encode()).hexdigest()

    # Create a cert that references it
    cert_path = tmp_path / "cert.json"
    cert_path.write_text(json.dumps(_make_valid_cert(prereg_sha)))

    result = verify_cert(cert_path, prereg_path)
    assert result.schema_valid is True
    assert result.prereg_hash_matches is True
    # No .ots file present → inconclusive (None), NOT failure.
    # Cert is still valid because OTS anchoring is a strength signal, not a hard requirement.
    assert result.ots_proof_valid is None
    assert result.cert_valid is True  # schema + hash pass; OTS missing is a warning only


def test_verify_cert_schema_invalid(tmp_path):
    cert_path = tmp_path / "bad_cert.json"
    cert_path.write_text(json.dumps({"spec_version": "1.1"}))  # missing required fields

    result = verify_cert(cert_path)
    assert result.schema_valid is False
    assert result.cert_valid is False
    assert len(result.errors) > 0


def test_verify_cert_mismatched_prereg(tmp_path):
    prereg_path = tmp_path / "prereg.md"
    prereg_path.write_text("real content")
    # Cert claims a different SHA256
    cert_path = tmp_path / "cert.json"
    cert_path.write_text(json.dumps(_make_valid_cert("0" * 64)))

    result = verify_cert(cert_path, prereg_path)
    assert result.schema_valid is True
    assert result.prereg_hash_matches is False
    assert result.cert_valid is False


def test_cert_schema_rejects_invalid_crs():
    """CRS must be 0-100."""
    from jsonschema import validate, ValidationError
    cert = _make_valid_cert("0" * 64)
    cert["crs"] = 150
    with pytest.raises(ValidationError):
        validate(instance=cert, schema=CERT_SCHEMA)


def test_cert_schema_rejects_bad_audience_tier():
    from jsonschema import validate, ValidationError
    cert = _make_valid_cert("0" * 64)
    cert["audience_tier"] = "invalid_tier"
    with pytest.raises(ValidationError):
        validate(instance=cert, schema=CERT_SCHEMA)
