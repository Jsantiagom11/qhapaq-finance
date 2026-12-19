"""Write research-only observation fichas from the sealed December Opportunities report."""

from __future__ import annotations

import argparse
import csv
import io
import json
from collections.abc import Sequence
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path
from typing import Any, cast

from qhapaq_finance.diamond.atomic_file import atomic_write
from qhapaq_finance.diamond.contracts import FiscalSlot, FundamentalRecord, SecurityRef, UnitKind
from qhapaq_finance.diamond.engine import _feature_values
from qhapaq_finance.diamond.metrics import derive_financial_features, observation
from qhapaq_finance.diamond.providers.market import MarketQuote, derive_safe_market_cap
from qhapaq_finance.diamond.providers.production import build_funnel_provider
from qhapaq_finance.diamond.providers.sec import SecFirstProvider, _business_day_age
from qhapaq_finance.diamond.providers.sec_canonical import (
    _DURATION_CONCEPTS,
    _annual_ends,
    canonicalize_issuer_with_provenance,
)
from qhapaq_finance.diamond.providers.yahoo_splits import YahooSplitProviderError
from qhapaq_finance.financial_canonicalization import PeriodKind, RawFact
from qhapaq_finance.financial_promotion import FinancialPromotionError
from qhapaq_finance.opportunities import _FEATURE_EVIDENCE_METRICS, _evidence_row
from qhapaq_finance.opportunities_cli import _load_report
from tools.observation_supplement import ObservationSupplement, coverage_row, outstanding

TICKERS = ("MMM", "BKNG", "CRH", "CARR", "ADI", "RTX", "MOS")
CUTOFF = date(2026, 12, 17)


def _status(state: str, reason: str, **details: object) -> dict[str, Any]:
    return {"status": state, "reason": reason, **details}


def _share_evidence(
    record: FundamentalRecord, facts: tuple[RawFact, ...]
) -> dict[str, dict[str, Any]]:
    common = [
        fact
        for fact in facts
        if fact.taxonomy == "dei" and fact.concept == "EntityCommonStockSharesOutstanding"
    ]
    diluted = [
        fact for fact in facts if fact.concept == "WeightedAverageNumberOfDilutedSharesOutstanding"
    ]
    endpoints = _annual_ends(facts)
    checks = (
        (
            "diluted_shares",
            FiscalSlot.TTM,
            record.fundamental_period_end,
            diluted,
            PeriodKind.DURATION,
        ),
        ("shares_outstanding_latest", FiscalSlot.LATEST, None, common, PeriodKind.INSTANT),
        (
            "shares_outstanding_fy1_end",
            FiscalSlot.FY1,
            endpoints[0] if endpoints else None,
            common,
            PeriodKind.INSTANT,
        ),
        (
            "diluted_shares",
            FiscalSlot.FY1,
            endpoints[0] if endpoints else None,
            diluted,
            PeriodKind.DURATION,
        ),
        (
            "diluted_shares",
            FiscalSlot.FY4,
            endpoints[3] if len(endpoints) > 3 else None,
            diluted,
            PeriodKind.DURATION,
        ),
    )
    rows = {}
    for metric, slot, end, candidates, kind in checks:
        selected = observation(record, metric, slot)
        at_endpoint = [fact for fact in candidates if end is None or fact.end == end]
        usable_context = [
            fact for fact in at_endpoint if fact.unit == "shares" and fact.period_kind is kind
        ]
        if selected is not None:
            status = (
                _status("ADMITTED", "SEC_OBSERVATION_SELECTED", value=selected.value)
                if selected.value > 0
                else _status(
                    "POLICY_REJECTED", "NON_POSITIVE_SHARE_DENOMINATOR", value=selected.value
                )
            )
        elif not at_endpoint:
            status = _status("NOT_PRESENT_IN_SOURCE", "NO_SHARE_FACT_FOR_REQUIRED_PERIOD")
        else:
            status = _status("POLICY_REJECTED", "NO_SHARE_FACT_PASSED_SEC_SELECTION")
        rows[f"{metric}:{slot.value}"] = {
            **status,
            "required_period_end": end.isoformat() if end else None,
            "source_fact_count_at_endpoint": len(at_endpoint),
            "matching_unit_and_kind": len(usable_context),
            "latest_source_period": max(
                (fact.end.isoformat() for fact in candidates), default=None
            ),
        }
    return rows


def _market_evidence(
    provider: SecFirstProvider,
    record: FundamentalRecord,
    quote: MarketQuote,
    supplement: ObservationSupplement | None = None,
) -> tuple[dict[str, Any], MarketQuote | None]:
    shares = observation(record, "shares_outstanding_latest", FiscalSlot.LATEST)
    age = _business_day_age(quote.observed_on, record.data_as_of)
    splits = None
    split_status = _status("NOT_REQUIRED", "NO_SPLIT_INTERVAL_NEEDED")
    if (
        quote.market_cap is None
        and shares
        and shares.value > 0
        and shares.period_end < quote.observed_on
    ):
        split_provider = provider._split_provider
        assert split_provider is not None
        interval = {"start": shares.period_end.isoformat(), "end": quote.observed_on.isoformat()}
        try:
            splits = (
                supplement.interval(record, quote, shares.period_end)
                if supplement is not None
                else split_provider.coverage(
                    record.ticker, shares.period_end, quote.observed_on, record.data_as_of
                )
            )
        except YahooSplitProviderError as exc:
            if str(exc) != "YAHOO_SPLIT_CACHE_MISS_REQUIRES_NETWORK":
                raise
            split_status = _status("NOT_RECOVERED", str(exc), **interval)
        else:
            assert splits is not None
            split_status = _status(
                "ADMITTED",
                "EXACT_INTERVAL_CHECKSUM_VERIFIED",
                source_identity=splits.source_identity,
                cumulative_factor=splits.cumulative_factor,
                **(
                    {"event_dates": [day.isoformat() for day in splits.event_dates]}
                    if supplement
                    else {}
                ),
                **interval,
            )
    decision = derive_safe_market_cap(
        quote=quote,
        shares=shares.value if shares and shares.value > 0 else None,
        shares_observed_on=shares.period_end if shares else None,
        split_coverage=splits,
    )
    if quote.currency != record.currency:
        cap = _status("POLICY_REJECTED", "MARKET_CURRENCY_MISMATCH")
    elif age is None or age > 3:
        cap = _status("POLICY_REJECTED", "MARKET_DATA_STALE")
    elif supplement is not None and splits is not None and splits.event_dates:
        cap = _status("POLICY_REJECTED", "NON_IDENTITY_PRICE_BASIS_REQUIRES_RECONCILIATION")
    elif decision.market_cap is not None:
        cap = _status("ADMITTED", "SAFE_MARKET_CAP", value=decision.market_cap)
    elif split_status["status"] == "NOT_RECOVERED":
        cap = _status("NOT_RECOVERED", "MARKET_CAP_SPLIT_UNVERIFIED")
    elif shares is None:
        cap = _status("NOT_PRESENT_IN_SOURCE", "NO_ADMISSIBLE_SHARE_DENOMINATOR")
    else:
        cap = _status("POLICY_REJECTED", decision.diagnostic or "INVALID_SHARE_DENOMINATOR")
    return {
        "quote": {
            "price": quote.price,
            "currency": quote.currency,
            "observed_on": quote.observed_on.isoformat(),
            "source_provider": quote.source_provider,
            "source_identity": quote.source_identity,
            "trading_day_age": age,
            "exact_cutoff": age == 0,
        },
        "direct_market_cap": (
            _status("ADMITTED", "PROVIDER_MARKET_CAP", value=quote.market_cap)
            if quote.market_cap is not None
            else _status("NOT_PRESENT_IN_SOURCE", "QUOTE_HAS_NO_MARKET_CAP")
        ),
        "splits": split_status,
        "market_cap": cap,
    }, (replace(quote, market_cap=cap["value"]) if cap["status"] == "ADMITTED" else None)


def _ficha(
    provider: SecFirstProvider,
    security: SecurityRef,
    rejected: dict[str, Any],
    quote: MarketQuote,
    supplement: ObservationSupplement | None = None,
) -> dict[str, Any]:
    cik = security.issuer_id.removeprefix("sec-cik:")
    manifest = provider.evidence_store.resolve(cik, CUTOFF).manifest
    if (
        rejected["issuer_id"] != security.issuer_id
        or rejected["payload_sha256"] != manifest.payload_sha256
        or rejected["evidence_revision_sha256"] != manifest.evidence_revision_sha256
        or rejected["metric"] != "total_debt"
        or rejected["diagnostic"] != "SEC_INSTANT_FACT_AMBIGUOUS"
    ):
        raise ValueError(f"OBSERVATION_PILOT_EVIDENCE_MISMATCH:{security.ticker}")
    facts = provider.evidence_store.load_facts(manifest)
    rejections: list[dict[str, Any]] = []

    def reject(slot: FiscalSlot, end: date, exc: FinancialPromotionError) -> None:
        rejections.append(
            {
                "metric_id": "total_debt",
                "fiscal_slot": slot.value,
                "period_end": end.isoformat(),
                **_status("POLICY_REJECTED", str(exc), diagnostic=exc.kind.value),
            }
        )

    traced = canonicalize_issuer_with_provenance(
        issuer_id=security.issuer_id,
        cik=cik,
        as_of=CUTOFF,
        history_years=5,
        evidence_revision_sha256=manifest.evidence_revision_sha256,
        facts=facts,
        on_rejected_debt=reject,
    )
    if traced is None or not rejections or rejections[0]["period_end"] != rejected["period_end"]:
        raise ValueError(f"OBSERVATION_PILOT_REJECTION_MISMATCH:{security.ticker}")
    metadata = provider._universe_provider.metadata(security.ticker)
    selected = provider._build_record(
        security, company=metadata, snapshot=traced.snapshot, quote=None, as_of=CUTOFF
    )
    shares = _share_evidence(selected, facts)
    invalid_shares = {
        o for o in traced.snapshot.observations if o.unit_kind is UnitKind.SHARES and o.value <= 0
    }
    snapshot = replace(
        traced.snapshot,
        observations=tuple(
            o
            for o in traced.snapshot.observations
            if o.metric_id != "total_debt" and o not in invalid_shares
        ),
    )
    record = replace(selected, observations=snapshot.observations)
    market, admitted_quote = _market_evidence(provider, record, quote, supplement)
    if admitted_quote is not None:
        record = provider._build_record(
            security, company=metadata, snapshot=snapshot, quote=admitted_quote, as_of=CUTOFF
        )

    evidence = []
    for trace in traced.provenance:
        filings = sorted(
            {(fact.accession, fact.filing_date.isoformat()) for fact in trace.source_facts}
        )
        evidence.append(
            {
                **_evidence_row(trace.observation),
                "publication_date": max(d for _, d in filings),
                "publication_date_status": "LATEST_SELECTED_INPUT_FILING_DATE",
                "source_filings": [{"accession": a, "filed": d} for a, d in filings],
                "source_fact_ids": sorted(fact.fact_id for fact in trace.source_facts),
                "derivation_kind": trace.derivation_kind,
                "formula": trace.formula,
                "transformations": trace.transformations,
                "admission_status": (
                    "POLICY_REJECTED" if trace.observation in invalid_shares else "ADMITTED"
                ),
                "research_metric_input": trace.observation in snapshot.observations,
            }
        )
    if supplement is not None:
        annual_key = "shares_outstanding_fy1_end:FY1"
        end = date.fromisoformat(shares[annual_key]["required_period_end"])
        basis = supplement.interval(record, quote, end)
        recent = observation(record, "shares_outstanding_latest", FiscalSlot.LATEST)
        market["fy1_price_basis"] = coverage_row(basis)
        if (
            recent is None
            or admitted_quote is None
            or end in basis.event_dates
            or any(day >= recent.period_end for day in basis.event_dates)
        ):
            raise ValueError(f"SUPPLEMENT_UNRESOLVED_SHARE_BASIS:{record.ticker}")
        previous = observation(record, "shares_outstanding_fy1_end", FiscalSlot.FY1)
        if previous is None:
            raw, annual_inputs, method = outstanding(supplement.annual_facts(record, end))
            comparable = raw * basis.cumulative_factor
            annual = replace(
                recent,
                metric_id="shares_outstanding_fy1_end",
                fiscal_slot=FiscalSlot.FY1,
                period_end=end,
                value=comparable,
                source_identity=annual_inputs[0].source_identity,
            )
            record = replace(record, observations=(*record.observations, annual))
            shares[annual_key] = _status(
                "ADMITTED",
                method,
                value=comparable,
                reported_pre_adjustment_value=raw,
                required_period_end=end.isoformat(),
                split_factor=basis.cumulative_factor,
            )
            evidence.append(
                {
                    **_evidence_row(annual),
                    "admission_status": "ADMITTED",
                    "research_metric_input": True,
                    "source_filings": [
                        {"accession": a, "filed": d}
                        for a, d in sorted(
                            {(x.accession, x.filing_date.isoformat()) for x in annual_inputs}
                        )
                    ],
                    "source_facts": [
                        {
                            "concept": x.concept,
                            "value": x.value,
                            "fact_id": x.fact_id,
                            "source_identity": x.source_identity,
                        }
                        for x in annual_inputs
                    ],
                    "derivation_kind": method,
                    "split_evidence_identity": basis.source_identity,
                    "reported_pre_adjustment_value": raw,
                }
            )
        elif basis.event_dates:
            raise ValueError(f"SUPPLEMENT_FY1_ALREADY_REPORTED_BASIS_UNVERIFIED:{record.ticker}")

    cap_observation = observation(record, "market_cap", FiscalSlot.LATEST)
    if cap_observation:
        evidence.append(_evidence_row(cap_observation))

    features = _feature_values(derive_financial_features(record))
    metrics = asdict(derive_financial_features(record).metrics)
    dependencies = {}
    for name, inputs in _FEATURE_EVIDENCE_METRICS.items():
        missing = sorted(set(inputs) - {o.metric_id for o in record.observations})
        reason = (
            "DEBT_WITHHELD_FOR_RESEARCH"
            if "total_debt" in inputs
            else market["market_cap"]["reason"]
            if "market_cap" in inputs and metrics["market_cap"] is None
            else "SHARE_SERIES_UNAVAILABLE_OR_INCOMPATIBLE"
            if name in {"recent_share_change", "share_dilution_3y"}
            else "INSUFFICIENT_COMPATIBLE_PERIODS_OR_DENOMINATOR"
        )
        dependencies[name] = {
            "value": features[name],
            "inputs": inputs,
            "reason_if_unavailable": reason if features[name] is None else None,
            "missing_input_families": missing,
        }
    ttm_gaps = {}
    for name in ("revenue", "operating_income", "operating_cash_flow", "capital_expenditures"):
        if observation(record, name, FiscalSlot.TTM) is None:
            count = sum((fact.concept, fact.unit) in _DURATION_CONCEPTS[name] for fact in facts)
            ttm_gaps[name] = _status(
                "POLICY_REJECTED" if count else "NOT_PRESENT_IN_SOURCE",
                "NO_COMPATIBLE_TTM_PERIOD" if count else "NO_AUTHORIZED_SOURCE_FACTS",
                in_scope_concept_facts=count,
            )

    return {
        "ticker": record.ticker,
        "company_name": record.company_name,
        "security_id": record.security_id,
        "issuer_id": record.issuer_id,
        "cutoff": CUTOFF.isoformat(),
        "ttm_period_end": record.fundamental_period_end.isoformat(),
        "scope": "OFFLINE_RESEARCH_ONLY",
        "valuation": "BLOCKED",
        **({"supplement_id": supplement.identity} if supplement is not None else {}),
        "source": {
            "provider": "SEC Company Facts",
            "url": manifest.request_identity,
            "payload_sha256": manifest.payload_sha256,
            "revision_sha256": manifest.evidence_revision_sha256,
        },
        "original_issuer_rejection": rejected,
        "observation_rejections": rejections,
        "observations": evidence,
        "shares": shares,
        "market": market,
        "ttm_gaps": ttm_gaps,
        "metrics": metrics,
        "metric_dependencies": dependencies,
        "before": {"admitted_observations": 0, "calculable_independent_factors": 0},
        "after": {
            "admitted_observations": len(evidence) - len(invalid_shares),
            "research_input_observations": len(record.observations),
            "calculable_independent_factors": sum(
                features[name] is not None and "total_debt" not in inputs
                for name, inputs in _FEATURE_EVIDENCE_METRICS.items()
            ),
        },
    }


def _markdown(f: dict[str, Any]) -> str:
    def amount(key: str) -> str:
        value = f["metrics"][key]
        if value is None:
            return "—"
        return (
            f"{value:.2%}"
            if "margin" in key or "yield" in key
            else f"USD {value / 1e9:.2f} mil millones"
        )

    def status(group: dict[str, Any]) -> str:
        return f"{group['status']} · {group['reason']}"

    quote = f["market"]["quote"]
    lines = [
        f"# {f['ticker']} · {f['company_name']}",
        "",
        f"Corte {f['cutoff']} · TTM al {f['ttm_period_end']} · "
        "Investigación offline · Valoración bloqueada",
        "",
        f"Identidad {f['security_id']} · {f['issuer_id']}",
        "",
        f"Cierre {quote['currency']} {quote['price']:.2f} del {quote['observed_on']} "
        f"({quote['trading_day_age']} días hábiles de antigüedad).",
        "",
        "## Métricas económicas",
        "",
        "| Métrica | TTM o último dato aplicable |",
        "|---|---:|",
    ]
    for title, key in (
        ("Ingresos", "revenue_ttm"),
        ("Margen EBIT", "operating_margin_ttm"),
        ("Flujo operativo", "operating_cash_flow_ttm"),
        ("Capex", "capex_ttm"),
        ("FCF proxy", "fcf_ttm"),
        ("Capitalización", "market_cap"),
        ("Yield FCF normalizado", "normalized_fcf_yield"),
    ):
        lines.append(f"| {title} | {amount(key)} |")
    lines.extend(["", "## Acciones y mercado", ""])
    lines.extend(f"- {name} · {status(row)}" for name, row in f["shares"].items())
    for name in ("direct_market_cap", "splits", "market_cap"):
        row = f["market"][name]
        interval = f" ({row['start']} a {row['end']})" if "start" in row else ""
        lines.append(f"- {name} · {status(row)}{interval}")
    if "supplement_id" in f:
        basis = f["market"]["fy1_price_basis"]
        lines.extend(
            [
                f"- Factor de ajuste desde FY1: {basis['cumulative_factor']:.6g}. "
                f"Eventos: {', '.join(basis['event_dates']) or 'ninguno'}.",
                f"- Expediente complementario: `{f['supplement_id']}`.",
            ]
        )
    lines.extend(["", "## Dependencias y ausencias", ""])
    lines.extend(
        f"- Deuda {row['fiscal_slot']} al {row['period_end']} · {status(row)}"
        for row in f["observation_rejections"]
    )
    lines.extend(f"- {name} TTM · {status(row)}" for name, row in f["ttm_gaps"].items())
    lines.extend(
        [
            "",
            "| Factor | Valor o motivo de ausencia | Insumos |",
            "|---|---|---|",
        ]
    )
    for name, row in f["metric_dependencies"].items():
        value = f"{row['value']:.6g}" if row["value"] is not None else row["reason_if_unavailable"]
        lines.append(f"| {name} | {value} | {', '.join(row['inputs'])} |")

    lines.extend(
        [
            "",
            "## Observaciones y procedencia",
            "",
            f"Company Facts SHA-256: `{f['source']['payload_sha256']}`. "
            "Las observaciones de deuda seleccionadas en otros períodos se muestran como evidencia "
            "documental y se excluyen de todos los cálculos del piloto.",
            "",
            "| Observación | Período | Valor y unidad | Filing y fecha | Admisión | En cálculos |",
            "|---|---|---:|---|---|---|",
        ]
    )
    for row in f["observations"]:
        filings = (
            ", ".join(
                f"{item['accession']} ({item['filed']})" for item in row.get("source_filings", ())
            )
            or row["source_identity"]
        )
        lines.append(
            f"| {row['metric_id']} · {row['fiscal_slot']} | {row['period_end']} | "
            f"{row['value']:,.6g} {row['unit_kind']} | {filings} | "
            f"{row.get('admission_status', 'ADMITTED')} | "
            f"{'Sí' if row.get('research_metric_input', True) else 'No'} |"
        )
    return "\n".join(lines) + "\n"


def write_pilot(
    report_path: Path, output: Path, supplement_root: Path | None = None
) -> list[dict[str, Any]]:
    report_path, output = report_path.resolve(), output.resolve()
    if output.is_relative_to(report_path.parent) or report_path.is_relative_to(output):
        raise ValueError("OBSERVATION_PILOT_OUTPUT_OVERLAPS_SEALED_REPORT")
    supplement = None
    if supplement_root is not None:
        supplement_root = supplement_root.resolve()
        if output.is_relative_to(supplement_root / "evidence"):
            raise ValueError("OBSERVATION_PILOT_OUTPUT_OVERLAPS_SUPPLEMENT")
        supplement = ObservationSupplement(supplement_root, report_path)
    report = cast(dict[str, Any], _load_report(report_path))
    if report.get("cutoff") != CUTOFF.isoformat() or report.get("universe_id") != "sp500":
        raise ValueError("OBSERVATION_PILOT_WRONG_CUTOFF_OR_UNIVERSE")
    rejects = {
        security_id: row
        for row in report["admission_audit"]["issuer_rejections"]
        for security_id in row["security_ids"]
    }
    provider = build_funnel_provider(
        report_path.parent / "snapshot/cache", refresh=False, offline=True
    )
    universe = {s.ticker: s for s in provider.universe("sp500", CUTOFF)}
    market_provider = provider._market_provider
    assert market_provider is not None
    quotes = market_provider.quotes(tuple(universe), CUTOFF)
    fichas = [
        _ficha(
            provider,
            universe[ticker],
            rejects[universe[ticker].security_id],
            quotes[ticker],
            supplement,
        )
        for ticker in TICKERS
    ]
    if provider.provider_requests:
        raise ValueError("OBSERVATION_PILOT_NETWORK_REQUEST")
    for ficha in fichas:
        ficha["snapshot_id"] = report["snapshot"]["snapshot_id"]
        ficha["dataset_identity"] = report["dataset_identity"]
        ticker = ficha["ticker"]
        atomic_write(output / f"{ticker}.md", _markdown(ficha).encode())
        atomic_write(
            output / f"{ticker}.json",
            (
                json.dumps(ficha, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)
                + "\n"
            ).encode(),
        )
    matrix = io.StringIO()
    writer = csv.writer(matrix, lineterminator="\n")
    writer.writerow(
        [
            "ticker",
            "before_observations",
            "after_observations",
            "research_input_observations",
            "before_independent_factors",
            "after_independent_factors_of_11",
            "latest_shares",
            "fy1_end_shares",
            "splits",
            "direct_market_cap",
            "derivable_market_cap",
            "quote_age",
            "valuation",
        ]
    )
    for f in fichas:
        writer.writerow(
            [
                f["ticker"],
                f["before"]["admitted_observations"],
                f["after"]["admitted_observations"],
                f["after"]["research_input_observations"],
                f["before"]["calculable_independent_factors"],
                f["after"]["calculable_independent_factors"],
                f["shares"]["shares_outstanding_latest:LATEST"]["status"],
                f["shares"]["shares_outstanding_fy1_end:FY1"]["status"],
                *(
                    f["market"][name]["status"]
                    for name in ("splits", "direct_market_cap", "market_cap")
                ),
                f["market"]["quote"]["trading_day_age"],
                f["valuation"],
            ]
        )
    atomic_write(output / "cobertura.csv", matrix.getvalue().encode())
    return fichas


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--supplement", type=Path)
    args = parser.parse_args(argv)
    fichas = write_pilot(args.report, args.output, args.supplement)
    print(f"fichas={len(fichas)} output={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
