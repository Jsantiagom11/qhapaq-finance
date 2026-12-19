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

## Development status — 2026-12-18

**Research-only / DEMO_ONLY.** Diamond has been exercised on the S&P 500 with SEC and market
evidence captured for the December 17, 2026 market cutoff. It can isolate issuer-level accounting
rejections, keep a reproducible partial ranking, and use separately sealed evidence for offline
observation research. Valuation retains its existing evidence requirements.

```text
SEC fundamentals + market data
        -> Diamond discovery and peer-relative ranking
        -> immutable snapshot + CandidateSet
        -> Opportunities (research dossiers)
        -> Executive (bounded company analysis)
        -> conditional valuation, only with admissible evidence
```

### What works today

| Capability | Implemented surface | Evidence and boundary |
| --- | --- | --- |
| Fundamental discovery | Diamond, `screen`, `inspect`, `funnel` | Financial features, peer percentiles, archetypes, ranking and exclusion diagnostics. Historical real-universe acceptance exists. |
| Reproducible opportunity reports | `opportunities`, `opportunity`, CandidateSet, snapshot manifests | Seal and replay cached inputs with explicit coverage. A partial seal remains `INCOMPLETE` and its CandidateSet is restricted to research. |
| Observation evidence pilot | `tools/acquire_observation_evidence.py`, `tools/observation_supplement.py`, `tools/build_observation_pilot.py` | Resume SEC and split acquisition from cache, seal the supplement independently, and replay filing-level provenance and available metrics offline. |
| Company analysis | `analyze`, `shortlist`, `research` | Bounded evidence-aware analysis and explicit blocked states; frozen QCOM report and Executive integration fixtures are validated. |
| SEC and accounting | `sec plan-filings`, canonical acquisition/gates, filing fallback, Knowledge Time | Filing provenance, canonical pretax/debt/working-capital handling, temporal eligibility reference and historical replay. Knowledge Time remains DEMO_ONLY. |
| Conditional valuation | `reverse-dcf`, valuation and Executive goal-seek functions | Calculation and scenario contracts exist. A complete admissible valuation is not demonstrated for the archived shortlist. |
| Existing research tools | `tearsheet`, momentum baseline, `universe`, `dashboard` | ECB reproducibility demonstration, methodological momentum backtest, registry and bounded offline company reports. |

### Verified S&P 500 research cutoff · 2026-12-17

| Universe | Officially rankable | Excluded after evaluation | Blocked before evaluation |
| ---: | ---: | ---: | ---: |
| 503 | 76 | 284 | 143 |

Diamond's first five were **UBER, RMD, CNC, DECK and DXCM**. The sealed report reconciles all
503 securities and preserves each issuer rejection with its SEC provenance. CARR's prior-session
quote is recorded separately from its accounting rejection.

Across 92 priority securities selected from the blocked group, the complementary evidence pilot
recovered 75 usable market capitalizations and 75 normalized FCF yields, including seven negative
yields. Twenty-one had all eleven debt-independent factors and 20 also met the methodology and
fundamentals recency requirements.

The offline equal-weight experiment formed a 25-security complete sample, including 20 previously
blocked issuers. **BKNG, AVGO, ADI, NFLX and RTX** led the experiment. Four securities had a position
in both rankings. Their relative order had Spearman **0.80**. The experimental Top 10 held its
composition in **24 of 25** leave-one-issuer-out runs after accounting for the removed issuer.

The experiment is a complementary research view for this cutoff. It uses one global peer group,
favors issuers with complete comparable share evidence, and shares no Top 10 members with official
Diamond. Twenty-five complete cases and four common positions provide limited evidence about
generality. The official scoring, CandidateSet and valuation gates retain their existing behavior.
The historical cutoff carries limited point-in-time assurance.

[Reproduction commands, snapshot and supplement identities](docs/engineering/december-2026-observation-replay.md)

### Archived Economic Intelligence MVP

The locally sealed S&P 500 replay has a cutoff of **2026-11-27**. It is a historical
research-routing demonstration, not a current-market scan or an investment recommendation.

| Universe securities | Rankable | Selected | Valuation-ready |
| ---: | ---: | ---: | ---: |
| 503 | 139 | 10 | 0/10 |

The five leading research candidates in that particular archived run were:

| Rank | Ticker | Diamond score | Research path |
| ---: | --- | ---: | --- |
| 1 | UBER | 85.91 | INFLECTION |
| 2 | MO | 83.79 | QUALITY_VALUE |
| 3 | BKNG | 82.19 | INFLECTION |
| 4 | CRH | 79.92 | INFLECTION |
| 5 | RMD | 78.93 | INFLECTION |

All five focused dossiers returned `INVESTIGABLE`. They expose determinant factors, peer-relative
weaknesses, structured observations and research questions. Archived observations have issuer-level
SEC provenance; exact per-metric filing accession and publication date are not retained in those
canonical observations. A separate local documentary replay reconciled 353 SEC observations; the
354th was a market-cap observation. **This is not filing-native or STRICT_V1 point-in-time certification.**

The archived MVP and acquisition receipts require their original local frozen data; generated reports
and acquisition caches are kept outside the repository. The December run demonstrates historical
discovery with captured provider evidence. Complete valuation coverage, observed portfolio ingestion
and portfolio optimization remain unproven or unimplemented. The canonical direction remains in
[the product specification](docs/PRODUCT_SPEC.md).

### Engineering verification

- CPython **3.15.3** and uv **0.14.0**; one pinned runtime in CI.
- The local branch acceptance suite has 1,234 passing tests. The checks cover formatting, lint,
  mypy, the lockfile, publication guard and deterministic QCOM render.
- Offline verification reproduced the November and December Opportunities JSON and Markdown
  byte-for-byte. The documented experiment reproduced its results JSON and ranking CSV byte-for-byte.

Local benchmark medians before and after the modernization, using the same Python 3.15.3 runtime,
dependencies and data (not production measurements):

| Workload | Before | After |
| --- | ---: | ---: |
| CLI help, cold process | 850 ms | 50 ms |
| CLI help, maximum RSS | 121 MiB | 19 MiB |
| Diamond, local fixture | 45.2 ms | 21.4 ms |
| Executive, frozen fixture | 58.5 ms | 35.7 ms |
| QCOM, offline report | 36.0 ms | 23.0 ms |

## Quick start

Use uv 0.14.0 or a compatible newer version. The project pins its Python version without changing
the operating system interpreter.

```bash
uv python install --no-bin
uv sync --frozen --all-extras
uv run --locked python --version
uv run --locked qhapaq --help
uv run --locked pytest
```

Screen and inspect the committed **synthetic** Diamond fixture offline to explore the interface:

```bash
uv run --locked qhapaq screen --input tests/fixtures/diamond/minimal-universe.json
```

Run the Diamond funnel against an existing exact-cutoff cache (replace the placeholder with your
actual frozen cache path):

```bash
uv run --locked qhapaq funnel --universe sp500 --depth 10 --as-of 2026-11-27 \
  --offline --cache-root /path/to/exact-cutoff-cache
```

Seal that cache and generate a research report:

```bash
uv run --locked qhapaq opportunities --as-of 2026-11-27 --universe sp500 \
  --cache-root /path/to/exact-cutoff-cache --output output/opportunities-2026-11-27 \
  --top 10
uv run --locked qhapaq opportunity UBER \
  --report output/opportunities-2026-11-27/opportunities.json
```

The historical opportunity command is strictly offline and fails explicitly if the required
exact-cutoff evidence cannot be verified. Its output includes JSON, Markdown, checksum and snapshot.
The example ticker refers to the archived research-routing demonstration only.

For bounded company analysis using the configured evidence and market interfaces:

```bash
uv run --locked qhapaq analyze QCOM
uv run --locked qhapaq shortlist --universe sp500 --depth 5 --format text
```

These commands may require additional evidence or provider access and may return BLOCKED.
They do not guarantee a completed valuation.

## Other reproducibility workflows

Run the existing momentum baseline with mutable provider data:

```bash
uv run --locked qhapaq --tickers SPY QQQ IWM EFA --start 2015-01-01 --cost-bps 10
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

| Path | Role |
| --- | --- |
| [`diamond/`](src/qhapaq_finance/diamond/) | Fundamentals, providers, scoring, ranking, immutable snapshots |
| [`candidate_set.py`](src/qhapaq_finance/candidate_set.py) | Sealed candidate identity and selection |
| [`opportunities.py`](src/qhapaq_finance/opportunities.py) | Research report and focused dossiers |
| [`executive/`](src/qhapaq_finance/executive/) | Shortlist, identity handoff, goal seeking and diagnostics |
| [`analysis.py`](src/qhapaq_finance/analysis.py) | Evidence-aware analysis orchestration |
| [`accounting.py`](src/qhapaq_finance/accounting.py), [`valuation.py`](src/qhapaq_finance/valuation.py) | Financial calculations and valuation contracts |
| [`knowledge_time.py`](src/qhapaq_finance/knowledge_time.py) | Reference temporal eligibility decisions |
| [`docs/PRODUCT_SPEC.md`](docs/PRODUCT_SPEC.md) | Canonical direction and evidence contract |
| [`tests/`](tests/) | Deterministic contracts, regression fixtures and integration tests |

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
