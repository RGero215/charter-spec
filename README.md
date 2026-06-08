# charter-spec

**Open-source reference verifier for the Reliability Charter v1.1** — a 12-rule cryptographic audit standard for pre-deployment validation of quantitative trading strategies.

[![tests](https://img.shields.io/badge/tests-23%2F23%20passing-green.svg)](tests/)
[![spec](https://img.shields.io/badge/spec-v1.1-blue.svg)](charter_spec/schemas.py)
[![license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

## What this is

A **trust-without-disclosure** verification tool for trading-strategy backtests. Managers run it locally; only a small rule artifact (rule pass/fail booleans + summary statistics + cryptographic commitment to the pre-registered strategy) ever needs to leave the machine.

This is the FICO model applied to backtests: the signals are public (anyone can run the 12 rules and see whether they pass), the *scoring formula* is proprietary (the Charter Reliability Score is computed by a Charter authority such as [audit.lifestylealpha.ai](https://audit.lifestylealpha.ai)).

## The 12 Reliability Charter rules

| ID  | Rule | What it checks |
|-----|------|----------------|
| R1  | Unified backtest | Single coherent returns series, no concatenated chunks |
| R2  | Cost realism | Realized turnover-implied cost ≤ pre-registered cost |
| R3  | Bootstrap CI | Block-bootstrap Sharpe lower bound on the OOS window |
| R4  | Gate E | Alpha-vs-beta decomposition — residual Sharpe after benchmark regression |
| R5  | Backwards-OOS walk-forward | Multi-fold OOS consistency (random ≈ 50%, target ≥ 50%) |
| R6  | Sealed pre-registration | SHA256 of the strategy declaration sealed before backtest |
| R7  | Multi-tier reporting | Audience tier ∈ {retail, advisor, institutional, gross} |
| R8  | Drawdown discipline | Realized max DD within pre-registered limit |
| R9  | Survivorship / seed audit | Multi-seed cohort verification (≥ 70% consistency) |
| R10 | Refusal logging | Public changelog of refused strategies |
| R11 | Quarterly recertification | Cert < 90 days old |
| R12 | Audience-calibrated thresholds | OOS p-value vs tier-specific FDR threshold |

## Install

```bash
pip install charter-spec
```

## Use

```bash
# Run the 12 rules locally on your strategy's pre-registration + returns CSV
charter audit prereg.json --returns returns.csv --train-end 2024-09-30

# Verify a Charter certificate someone shared with you
charter verify cert.json --prereg prereg.json

# Verify a standalone OpenTimestamps Bitcoin anchor
charter verify-ots prereg.json

# Inspect a JSON Schema
charter schema prereg
```

Example output:

```
Charter rule artifact — STRATEGY_001
  Manager: Acme Quant
  Tier:    advisor

  Rule outcomes:
    R1   [PASS]  500 valid observations
    R2   [PASS]  Cost 1.5 bps applied to avg turnover 8.4%
    R3   [PASS]  OOS Sharpe 1.42 (95% CI [0.31, 2.55]); target ≥ 0.0
    R4   [PASS]  Alpha-Sharpe 1.18 (raw 1.42, β=0.16)
    R5   [PASS]  WF consistency 75% (3/4 folds positive)
    R6   [PASS]  Pre-reg sealed: 9a7f3c…
    R7   [PASS]  Tier: advisor
    R8   [PASS]  Max DD 8.2% vs target ≤ 15.0%
    R9   [ N/A]  Multi-seed cohort not provided — N/A
    R10  [ N/A]  Refusal log not in MVP — N/A
    R11  [ N/A]  Quarterly recert check at consumer — N/A at issuance
    R12  [PASS]  p-value 0.018 vs threshold 0.05 (advisor)

  Totals: 8 pass · 0 fail · 4 N/A
  (Submit this artifact to a Charter authority for CRS scoring.)
```

## What this package does

- Runs all 12 Reliability Charter rules locally
- Validates that a cert JSON conforms to the Charter v1.1 spec
- Verifies that a cert's SHA256 matches the pre-registration file content
- Verifies that the OpenTimestamps proof anchors to a real Bitcoin block

## What this package does NOT do

- Compute the Charter Reliability Score (the CRS scoring formula is proprietary)
- Issue new certificates (a Charter authority signs and publishes those)
- Touch your strategy code, weights, signals, or positions — by design, the only thing this package needs is your returns time series + your pre-registration

## Trust model

This package is the **open-source primitive** in a FICO-style split:

| Lives here (open) | Lives at a Charter authority (closed) |
|---|---|
| The 12 rule definitions | The CRS weighting formula |
| Reference rule implementations | Bitcoin anchoring of certs |
| The wire-format schemas | The signed-cert registry |
| The pre-reg → SHA256 commitment | The public manifest |

Any third party (manager, LP, regulator, auditor, journalist) can re-run the 12 rules on the same inputs and verify the rule outcomes. The score that gets stamped on the cert is the only piece that requires the authority.

## The pre-reg → cert workflow

```
Manager environment (private)                     Charter authority (public)
═══════════════════════════════════════           ════════════════════════════
  1. Write prereg.json BEFORE backtest
  2. Compute SHA256(prereg.json)
  3. (Optional) ots stamp prereg.json
                                  │
  4. Run backtest on the eligible │
     instruments + dates declared │
     in the prereg                │
                                  ↓
  5. charter audit prereg.json \\
        --returns r.csv \\
        --train-end 2024-09-30 \\
        --output artifact.json
                                  │
  6. POST /cert/register ─────────┼──────→  Validates self-hash
     { artifact, agree_terms }    │         Applies CRS formula (closed)
                                  │         Signs cert
                                  │         Anchors cert SHA256 to Bitcoin
                                  │                  │
                                  ↓                  ↓
                          Manager receives    Public manifest lists
                          signed cert         the cert
```

Note: in NO step does the strategy code or model weights leave the manager's environment.

## Schema

Pre-reg, returns CSV, certificate, and manifest schemas are in [`charter_spec/schemas.py`](charter_spec/schemas.py). Generate the JSON Schema for any of them:

```bash
charter schema prereg
charter schema cert
charter schema returns
charter schema manifest
```

## Tests

```bash
pip install -e .[dev]
pytest tests/ -v
```

23 tests cover:
- All 12 rule implementations (statistical correctness + edge cases)
- End-to-end CLI smoke from synthetic data
- Critical privacy invariant: rule artifact contains zero raw returns
- Pre-reg SHA256 hash matching
- OpenTimestamps proof validation
- Schema conformance

## License

MIT — see [LICENSE](LICENSE).

## Reference Charter authority

The reference implementation of a Charter authority (signing + Bitcoin anchoring + public manifest) is operated by Lifestyle Alpha at [audit.lifestylealpha.ai](https://audit.lifestylealpha.ai).

Anyone can stand up an independent Charter authority by implementing the cert-signing + manifest registry on top of this open spec. Multiple authorities can coexist (LPs choose which they trust, the way credit-bureau LPs choose Equifax vs Experian vs TransUnion).

## Methodology references

The 12-rule framework integrates published methodology from:

- Bailey, Borwein, López de Prado, Zhu — *Probability of Backtest Overfitting via Combinatorially Symmetric Cross-Validation* (SSRN 2326253)
- Bailey, López de Prado — *The Deflated Sharpe Ratio* (SSRN 2460551)
- Harvey, Liu, Zhu — *…and the Cross-Section of Expected Returns* (SSRN 2249314)
- CFA Institute — *Global Investment Performance Standards (GIPS)* — Charter v1.1 inherits the multi-tier composite reporting convention

## Contributing

Issues and pull requests welcome at [github.com/RGero215/charter-spec](https://github.com/RGero215/charter-spec).

The Charter v1.1 spec itself is versioned — schema-incompatible changes require a v1.2 bump. Backwards-compatible additions can ship in 1.1.x point releases.
