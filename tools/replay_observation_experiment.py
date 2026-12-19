"""Research-only comparison using sealed inputs and Diamond's percentile policy."""

import csv
import json
import math
import sys
from collections import Counter
from dataclasses import asdict
from datetime import date
from itertools import combinations
from pathlib import Path
from statistics import mean, median

from qhapaq_finance.diamond.canonical_json import sha256_canonical_json
from qhapaq_finance.diamond.contracts import FundamentalPeriodType, FundamentalRecord
from qhapaq_finance.diamond.dataset_identity import dataset_identity
from qhapaq_finance.diamond.engine import FEATURE_DEFINITIONS, _feature_values, evaluate_universe
from qhapaq_finance.diamond.metrics import derive_financial_features
from qhapaq_finance.diamond.percentiles import DEFAULT_PERCENTILE_POLICY, compute_percentiles
from qhapaq_finance.diamond.providers.production import build_funnel_provider
from qhapaq_finance.diamond.providers.sec import _methodology
from qhapaq_finance.diamond.validation import MAX_FUNDAMENTAL_AGE_DAYS, validate_record
from qhapaq_finance.opportunities_cli import _load_report

DEBT = {"roic_proxy", "net_debt_to_operating_income", "net_cash_indicator", "ebit_ev_yield"}
DEFINITIONS = tuple(x for x in FEATURE_DEFINITIONS if x.name not in DEBT)
FACTORS = tuple(x.name for x in DEFINITIONS)
assert len(FACTORS) == 11


def score(records, values):
    percentiles = compute_percentiles(records, values, DEFINITIONS)
    ranking, failures = [], {}
    for record in records:
        t = record.ticker
        ps = percentiles[t]
        if any(ps[n].percentile is None for n in FACTORS):
            failures[t] = sorted({reason for n in FACTORS for reason in ps[n].diagnostics})
            continue
        ranking.append(
            {
                "ticker": t,
                "score": math.fsum(ps[n].percentile for n in FACTORS) / 11,
                "percentiles": {n: ps[n].percentile for n in FACTORS},
                "peer_scope": ps[FACTORS[0]].peer_scope,
                "peer_count": ps[FACTORS[0]].peer_count,
            }
        )
    return sorted(ranking, key=lambda r: (-r["score"], r["ticker"])), failures


def correlations(official, experimental):
    exp_set, official_set = set(experimental), set(official)
    a = [t for t in official if t in exp_set]
    b = [t for t in experimental if t in official_set]
    n = len(a)
    if n < 2:
        return {"n": n, "spearman": None, "kendall": None}
    p = {t: i for i, t in enumerate(b)}
    discordant = sum(p[x] > p[y] for x, y in combinations(a, 2))
    return {
        "n": n,
        "spearman": 1 - 6 * sum((i - p[t]) ** 2 for i, t in enumerate(a)) / (n * (n * n - 1)),
        "kendall": 1 - 2 * discordant / (n * (n - 1) / 2),
    }


def sensitivity(records, values, main_rank):
    main = {r["ticker"]: r for r in main_rank}
    raw_top = list(main)[:10]
    per_issuer, shifts = [], {name: [] for name in FACTORS}
    stability = Counter()
    for removed in records:
        omit = removed.ticker
        reduced, failed = score(
            tuple(r for r in records if r.issuer_id != removed.issuer_id), values
        )
        ordered = [r["ticker"] for r in reduced]
        top = ordered[:10]
        reference = [t for t in main if t != omit]
        top_ref = reference[:10]
        pos = {t: i for i, t in enumerate(reference, 1)}
        for item in reduced:
            t = item["ticker"]
            if t in main:
                for n in FACTORS:
                    shifts[n].append(abs(item["percentiles"][n] - main[t]["percentiles"][n]))
            if t in top:
                stability[t] += 1
        delta = [
            (
                abs(item["percentiles"][n] - main[item["ticker"]]["percentiles"][n]),
                item["ticker"],
                n,
            )
            for item in reduced
            if item["ticker"] in main
            for n in FACTORS
        ]
        movements = [(abs(index - pos[t]), t) for index, t in enumerate(ordered, 1) if t in pos]
        per_issuer.append(
            {
                "omitted_issuer": removed.issuer_id,
                "omitted_ticker": omit,
                "scores": len(ordered),
                "excluded_by_peer_policy": failed,
                "top10": top,
                "top10_overlap_raw": len(set(top) & set(raw_top)),
                "top10_overlap_adjusted": len(set(top) & set(top_ref)),
                "adjusted_entrants": [t for t in top if t not in top_ref],
                "adjusted_exits": [t for t in top_ref if t not in top],
                "rank_move_max": max(movements, default=None),
                "percentile_delta_max": max(delta, default=None),
                "relative_order_correlation": correlations(reference, ordered),
            }
        )
    return {
        "scenarios": per_issuer,
        "top10_membership": {
            t: {"appearances": stability[t], "scenarios_eligible_for_count": len(records) - 1}
            for t in main
        },
        "percentile_abs_deltas": {
            n: {"n": len(x), "median": median(x), "mean": mean(x), "max": max(x)}
            for n, x in shifts.items()
            if x
        },
    }


def official_economics(record, quote):
    features = derive_financial_features(record)
    annual = {}
    for o in record.observations:
        if o.metric_id in {
            "revenue",
            "operating_income",
            "operating_cash_flow",
            "capital_expenditures",
        }:
            annual.setdefault(o.period_end.isoformat(), {"fiscal_slot": o.fiscal_slot.value})[
                o.metric_id
            ] = o.value
    return {
        "market": {"quote": asdict(quote) if quote else None},
        "metrics": asdict(features.metrics),
        "periods": annual,
        "financial_diagnostics": list(features.diagnostics),
    }


def main(root, report_path):
    def read(p):
        return json.loads(p.read_text())

    report = _load_report(report_path)
    cutoff = date.fromisoformat(report["cutoff"])
    provider = build_funnel_provider(
        report_path.parent / "snapshot/cache", refresh=False, offline=True
    )
    universe = provider.universe("sp500", cutoff)
    symbols = {s.ticker: s for s in universe}
    rejected = {
        sid
        for item in report["admission_audit"]["issuer_rejections"]
        for sid in item["security_ids"]
    }
    market = provider._market_provider
    assert market is not None
    quotes = market.quotes(tuple(symbols), cutoff)
    admitted_records = []
    issuer_cache = {}
    for security in universe:
        if security.security_id in rejected:
            continue
        if security.issuer_id not in issuer_cache:
            issuer_cache[security.issuer_id] = provider._issuer_snapshot(
                security.issuer_id,
                cik=security.issuer_id.removeprefix("sec-cik:"),
                as_of=cutoff,
                history_years=5,
            )
        canonical = issuer_cache[security.issuer_id]
        assert canonical is not None
        admitted_records.append(
            provider._build_record(
                security,
                company=provider._universe_provider.metadata(security.ticker),
                snapshot=canonical,
                quote=quotes.get(security.ticker),
                as_of=cutoff,
            )
        )
    original = tuple(admitted_records)
    assert dataset_identity(original) == report["dataset_identity"]
    official_results = evaluate_universe(original)
    official_order = sorted(
        (r for r in official_results if r.archetypes.research_priority is not None),
        key=lambda r: (-r.archetypes.research_priority, r.ticker),
    )
    assert (
        sha256_canonical_json([r.source_security.security_id for r in official_order])
        == report["snapshot"]["ranked_order_sha256"]
    )
    official_pos = {r.ticker: i for i, r in enumerate(official_order, 1)}
    official_by = {r.ticker: r for r in official_results}
    rows = {}
    for r in original:
        rows[r.ticker] = (r, _feature_values(derive_financial_features(r)), "original", None)
    overlap = []
    duplicate_other = []
    for folder in ("priority92", "control-seven"):
        assert (root / folder / "cobertura.csv").is_file()
        for path in sorted((root / folder).glob("*.json")):
            f = read(path)
            t = f["ticker"]
            security = symbols[t]
            assert f["snapshot_id"] == report["snapshot"]["snapshot_id"]
            assert (
                f["dataset_identity"] == report["dataset_identity"] and f["valuation"] == "BLOCKED"
            )
            assert f["security_id"] == security.security_id and f["issuer_id"] == security.issuer_id
            assert f["security_id"] in rejected and f["metrics"]["total_debt"] is None
            vals = {n: f["metric_dependencies"][n]["value"] for n in FACTORS}
            if t in rows:
                prior = rows[t][3]
                assert prior is not None
                assert all(vals[n] == rows[t][1][n] for n in FACTORS)
                assert (
                    f["metrics"] == prior["metrics"]
                    and f["market"]["quote"] == prior["market"]["quote"]
                )
                overlap.append(t)
                continue
            co = provider._universe_provider.metadata(t)
            r = FundamentalRecord(
                ticker=t,
                security_id=security.security_id,
                issuer_id=security.issuer_id,
                company_name=co.company_name,
                currency="USD",
                peer_group_id=co.sector,
                sector=co.sector,
                industry_group=co.industry_group,
                methodology=_methodology(co),
                fiscal_year_end=None,
                data_as_of=cutoff,
                fundamental_period_type=FundamentalPeriodType.TTM,
                fundamental_period_end=date.fromisoformat(f["ttm_period_end"]),
                market_age_trading_days=f["market"]["quote"]["trading_day_age"],
                provider="sec-first",
                provider_identity=f["source"]["revision_sha256"],
                observations=(),
            )
            rows[t] = (r, vals, "recovered", f)
    assert provider.provider_requests == provider.cache_misses == 0
    exclusions = {}
    admitted = []
    for t in sorted(symbols):
        if t not in rows:
            exclusions[t] = {"reasons": ["NO_SEALED_SUPPLEMENT"], "missing": []}
            continue
        r, v, source, fixture = rows[t]
        missing = [n for n in FACTORS if v[n] is None or not math.isfinite(v[n])]
        reasons = list(validate_record(r))
        if r.market_age_trading_days is None or r.market_age_trading_days > 3:
            reasons.append("MARKET_DATA_STALE")
        share_days = None
        if fixture is not None:
            share_days = fixture["market"].get("share_basis", {}).get("age_calendar_days")
        else:
            share = next(
                (o for o in r.observations if o.metric_id == "shares_outstanding_latest"), None
            )
            quote = quotes.get(t)
            if share is not None and quote is not None and quote.market_cap is None:
                share_days = (quote.observed_on - share.period_end).days
        if share_days is not None and share_days > MAX_FUNDAMENTAL_AGE_DAYS:
            reasons.append("SHARE_OBSERVATION_STALE")
        if missing:
            reasons.append("INCOMPLETE_ELEVEN_FACTORS")
        if reasons:
            exclusions[t] = {
                "reasons": reasons,
                "missing": missing,
                "dependency_reasons": {
                    n: fixture["metric_dependencies"][n]["reason_if_unavailable"] for n in missing
                }
                if fixture is not None
                else {},
            }
        else:
            admitted.append(r)

    unique = {}
    for r in sorted(admitted, key=lambda r: r.security_id):
        if r.issuer_id in unique:
            duplicate_other.append(
                {"kept": unique[r.issuer_id].ticker, "excluded": r.ticker, "issuer_id": r.issuer_id}
            )
            exclusions[r.ticker] = {"reasons": ["DUPLICATE_ISSUER_CLASS"], "missing": []}
        else:
            unique[r.issuer_id] = r
    pool = tuple(unique.values())
    raw_values = {r.ticker: rows[r.ticker][1] for r in pool}
    ranked, failures = score(pool, raw_values)
    assert len(pool) == len(ranked) + len(failures)
    for t, reason in failures.items():
        exclusions[t] = {"reasons": reason, "missing": []}
    assert len(exclusions) + len(ranked) == len(universe)
    exp_pos = {r["ticker"]: i for i, r in enumerate(ranked, 1)}
    analysis = []
    for item in ranked:
        t = item["ticker"]
        record, raw, source, fixture = rows[t]
        percentiles = item["percentiles"]
        determinants = sorted(FACTORS, key=lambda n: (-percentiles[n], n))
        item.update(
            {
                "rank": exp_pos[t],
                "official_rank": official_pos.get(t),
                "official_priority": official_by[t].archetypes.research_priority
                if t in official_by
                else None,
                "source": source,
                "sector": record.sector,
                "issuer_id": record.issuer_id,
                "security_id": record.security_id,
                "company": record.company_name,
                "ttm_end": record.fundamental_period_end.isoformat(),
                "values": {n: raw[n] for n in FACTORS},
                "determinants": [
                    {"factor": n, "contribution": percentiles[n] / 11} for n in determinants[:3]
                ],
                "lowest_factors": determinants[-2:],
                "economics": fixture or official_economics(record, quotes.get(t)),
            }
        )
        if t in official_by:
            old = official_by[t].percentiles
            analysis.append(
                {
                    "ticker": t,
                    "official_rank": official_pos.get(t),
                    "experimental_rank": exp_pos[t],
                    "delta_percentiles": {
                        n: percentiles[n] - old[n] if old[n] is not None else None for n in FACTORS
                    },
                }
            )

    sector = {}
    for s in universe:
        k = provider._universe_provider.metadata(s.ticker).sector
        row = sector.setdefault(k, Counter())
        t = s.ticker
        row.update(
            {
                "universe": 1,
                "official": int(t in official_pos),
                "experimental": int(t in exp_pos),
                "common_ranked": int(t in official_pos and t in exp_pos),
                "recovered_ranked": int(t in exp_pos and rows[t][2] == "recovered"),
                "incomplete_factors": int(
                    "INCOMPLETE_ELEVEN_FACTORS" in exclusions.get(t, {}).get("reasons", ())
                ),
            }
        )
    result = {
        "snapshot_id": report["snapshot"]["snapshot_id"],
        "dataset_identity": report["dataset_identity"],
        "policy": asdict(DEFAULT_PERCENTILE_POLICY),
        "weights": dict.fromkeys(FACTORS, 1 / 11),
        "cohorts": {
            "universe": len(universe),
            "official_ranked": len(official_order),
            "official_admitted": len(original),
            "supplement_unique": len(rows) - len(original),
            "supplement_overlap": overlap,
            "eligible_complete_before_dedup": len(admitted),
            "deduplicated_classes": duplicate_other,
            "eligible_complete": len(pool),
            "experimental_ranked": len(ranked),
            "experiment_recovered": sum(x["source"] == "recovered" for x in ranked),
            "original_unranked_now_ranked": sum(
                x["source"] == "original" and x["official_rank"] is None for x in ranked
            ),
            "peer_policy_blocked": len(failures),
        },
        "official_top10": list(official_pos)[:10],
        "experimental_top10": list(exp_pos)[:10],
        "common": correlations(list(official_pos), list(exp_pos)),
        "original_original_percentile_deltas": analysis,
        "exclusion_counts": sum((Counter(x["reasons"]) for x in exclusions.values()), Counter()),
        "missing_factors": sum((Counter(x["missing"]) for x in exclusions.values()), Counter()),
        "sector": sector,
        "ranking": ranked,
        "exclusions": exclusions,
        "leave_one_out": sensitivity(pool, raw_values, ranked),
    }
    (root / "resultados.json").write_text(
        json.dumps(result, indent=2, sort_keys=True, allow_nan=False, default=str) + "\n"
    )
    with (root / "ranking.csv").open("w", newline="") as stream:
        w = csv.writer(stream)
        w.writerow(
            [
                "experimental_rank",
                "ticker",
                "score",
                "official_rank",
                "source",
                "sector",
                "peer_count",
            ]
        )
        for item in ranked:
            w.writerow(
                [
                    item[k]
                    for k in (
                        "rank",
                        "ticker",
                        "score",
                        "official_rank",
                        "source",
                        "sector",
                        "peer_count",
                    )
                ]
            )
    print(json.dumps(result["cohorts"], sort_keys=True))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
