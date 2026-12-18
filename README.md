# Qhapaq Finance

Qhapaq Finance is research software for evidence-based company research and portfolio decisions.
Its intended report moves from general context to specific support:

```text
Portfolio summary -> economic/statistical exposures -> asset contribution
                  -> company thesis -> underlying evidence
```

The product direction and evidence contract are defined in the
[canonical product specification](docs/PRODUCT_SPEC.md).

> Research software only. Nothing in this repository is investment advice, a recommendation, or
> evidence of future performance. The software does not execute orders.

## What works today

- A methodological cross-sectional momentum backtest ranks assets by trailing return, applies a
  one-day signal lag, accounts for proportional turnover costs, and compares results with an
  equal-weight universe benchmark. Deterministic synthetic fixtures test the method; they are not
  an empirical demonstration.
- A checksum-validating offline loader reads the committed, byte-frozen ECB daily EUR reference-rate
  snapshot.
- An ECB FX tear-sheet renderer produces a deterministic PNG with source hashes, effective date,
  analysis window, descriptive calculations, and a research-only warning. It is a reproducibility
  demonstration, not implemented equity research and not a mean-variance or MPT optimizer.

The repository now implements one bounded QCOM company evidence record and
thesis/counterthesis workflow. It does not implement observed portfolio ingestion,
economic-dependency aggregation, decision comparisons, or portfolio optimization.

## Current usage

Qhapaq uses CPython 3.15.3. Use uv 0.14.0 to install the managed interpreter
and synchronize the locked dependencies.

```bash
uv python install --no-bin
uv sync --frozen --extra data --extra dev
uv run pytest
```

Run the existing momentum baseline with mutable provider data:

```bash
uv run qhapaq --tickers SPY QQQ IWM EFA --start 2015-01-01 --cost-bps 10
```

Provider results can change with corrections and the chosen end date. This command does not create
a vintage, reproducible research record.

Render the reproducibility demonstration entirely from the committed ECB snapshot:

```bash
uv run qhapaq tearsheet \
  --data data/frozen/ecb/exr_daily_eur_reference_rates_2015-01-01_2026-08-31.csv \
  --manifest data/frozen/ecb/exr_daily_eur_reference_rates_2015-01-01_2026-08-31.manifest.json \
  --output /tmp/qhapaq-ecb-tearsheet.png \
  --as-of 2026-08-31
```

Render the verified QCOM company-research report from frozen local evidence:

```bash
uv run qhapaq research \
  --record data/research/qcom/research.json \
  --manifest data/research/qcom/manifest.json \
  --output artifacts/research/qcom/research.html \
  --as-of 2026-09-01
```

This command is strictly offline and validates every source checksum. The immutable QCOM evidence
bundle under `data/evidence/qcom/`, research record, evidence manifests, and bounded universe are
repository-safe inputs. Acquisition scratch files under `data/raw/` and generated reports remain
ignored.

Plan historical SEC filing fallback from captured SEC submissions and company facts:

```bash
uv run qhapaq sec plan-filings 0001543151 --as-of 2026-09-22 \
  --submissions /path/to/submissions.json --companyfacts /path/to/companyfacts.json
```

The offline JSON reports the canonical accounting gate, any original filings selected for fallback,
and the SHA-256 of both inputs. Eligibility uses the filing date and the supplied recent submissions.

## Methodological baseline

At each scheduled rebalance, the baseline ranks assets by trailing return, holds up to the strongest
`top_n` assets with positive momentum, and applies the new weights one trading day later. Gross and
net results are reported; net results subtract a configurable proportional cost from one-way
turnover. Features use trailing observations, walk-forward folds are chronological and
non-overlapping, and an equal-weight universe is the comparison benchmark.

These controls do not resolve survivorship bias, point-in-time constituent membership, delistings,
corporate-action quality, data snooping, market impact, taxes, borrow constraints, or statistical
uncertainty. `sharpe_zero_rf` is descriptive and is not a significance test.

## Repository map

```text
docs/PRODUCT_SPEC.md          canonical product and evidence contract
docs/governance/             workflow, state, decisions, actions, and evidence index
docs/reports/daily/          execution-evidence reports
data/frozen/ecb/             verified ECB snapshot and provenance manifest
src/qhapaq_finance/          momentum baseline, data validation, and ECB renderer
tests/                       deterministic method and evidence-boundary tests
```

## Research universe foundation

`data/domain/issuers.json` is the canonical registry for issuers, securities,
evidence identities, and locally validated research artifacts. An issuer owns
fundamentals and evidence identity; a security owns its ticker and share-class
metadata. `data/universes/` contains versioned universe snapshots. The initial
`sp500-top10` snapshot is explicitly operator-supplied as of 2026-08-31; it does
not assert weights, prices, market capitalizations, or source URLs.

This separation matters for Alphabet: `GOOGL` and `GOOG` are distinct securities
that resolve to one Alphabet issuer and one future issuer-level evidence identity.
Universe membership is not research coverage. Qhapaq derives evidence,
deterministic-research, and agent-research readiness from the registry and local
validated artifacts; a known security without evidence fails explicitly rather
than receiving a placeholder result. Existing VRTX and CSCO inputs are still
labelled illustrative fixtures, not evidence-backed research.

Inspect the supplied universe and the serial, issuer-deduplicated agent plan:

```bash
uv run qhapaq universe sp500-top10
uv run qhapaq universe sp500-top10 --agent-plan
```

The agent layer remains deterministic-finance first, generative interpretation
second. Evidence Scout and Evidence Auditor are acquisition/gating boundaries;
Research Analyst and Thesis Challenger can only use validated evidence references;
the Cross-sectional Reviewer is reserved for comparison of completed canonical
artifacts. No agent output is authoritative for numerical finance.

For a one-off local run, `bin/qhapaq-local-agent investigate SECURITY` starts the
disabled-by-default Ollama daemon, verifies it, delegates provider preflight and
model lifecycle to Qhapaq, and stops the daemon through an exit trap. The wrapper
does not enable the service, pull models, change WSL/GPU settings, or contain
security-domain knowledge. OllamaProvider remains responsible for `keep_alive=0`
model unload; deterministic commands never initialize a provider.

## Visual QA (WebKit / iPad Pro)

Visual QA is development tooling only. It renders the same offline standalone dashboard,
serves it briefly on localhost (to avoid `file://` WebKit storage differences), and captures
full-page WebKit screenshots. Playwright is an optional dependency and is not needed for
`qhapaq research`, `qhapaq compare`, `qhapaq dashboard`, or `qhapaq investigate`.

WSL2 one-time setup:

```bash
uv sync --frozen --extra visual
uv run playwright install webkit
# If Playwright reports missing Linux libraries, review and run explicitly:
uv run playwright install-deps webkit
```

Run the audit (no browser download or system-package installation occurs here):

```bash
uv run python -m qhapaq_finance.visual_audit QCOM --device ipad-pro-13
```

Artifacts are written to `output/visual-audit/qcom/<UTC-run-id>/`: the rendered dashboard,
eight portrait/landscape primary screenshots, two narrow responsive stress screenshots,
`manifest.json`, and self-contained `report.html` (screenshots are embedded as data URLs);
it does not require internet access. Touch-target and clipping observations are warnings, while
browser/render failures, missing required page state, screenshot failures, and horizontal page
overflow fail the command.
