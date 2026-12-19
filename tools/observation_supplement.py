"""Seal and read the bounded market and SEC evidence addendum without changing Diamond."""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import asdict
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from qhapaq_finance.diamond.atomic_file import atomic_write
from qhapaq_finance.diamond.cache import DiamondCache
from qhapaq_finance.diamond.canonical_json import sha256_canonical_json
from qhapaq_finance.diamond.contracts import FundamentalRecord
from qhapaq_finance.diamond.providers.market import MarketQuote, SplitCoverage
from qhapaq_finance.diamond.providers.yahoo_splits import YahooSplitAdjustmentProvider
from qhapaq_finance.financial_canonicalization import RawFact
from qhapaq_finance.sec_filing_xbrl import (
    FilingArtifact,
    VerifiedFilingArtifacts,
    parse_filing_native_evidence,
)

SCHEMA = "diamond-observation-supplement-v1"
OUTSTANDING = "CommonStockSharesOutstanding"
ISSUED = "CommonStockSharesIssued"
TREASURY = "TreasuryStockCommonShares"


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _inventory(root: Path) -> dict[str, str]:
    paths = sorted(root.rglob("*"))
    if not root.is_dir() or any(p.is_symlink() for p in paths):
        raise ValueError("INVALID_SUPPLEMENT_INVENTORY")
    return {p.relative_to(root).as_posix(): _digest(p) for p in paths if p.is_file()}


def seal(root: Path, report: Path) -> str:
    root, report = root.resolve(), report.resolve()
    if root.is_relative_to(report.parent) or report.is_relative_to(root):
        raise ValueError("SUPPLEMENT_OVERLAPS_PARENT_REPORT")
    path = root / "supplement.json"
    if path.exists():
        raise ValueError("SUPPLEMENT_ALREADY_SEALED")
    body = {
        "schema": SCHEMA,
        "parent_report_sha256": _digest(report),
        "files": _inventory(root / "evidence"),
    }
    identity = sha256_canonical_json(body)
    atomic_write(
        path, (json.dumps({**body, "id": identity}, indent=2, sort_keys=True) + "\n").encode()
    )
    path.chmod(0o444)
    return identity


class ObservationSupplement:
    def __init__(self, root: Path, report: Path) -> None:
        document = json.loads((root / "supplement.json").read_text())
        self.identity = document.pop("id")
        self.root = root / "evidence"
        if (
            document.get("schema") != SCHEMA
            or document.get("parent_report_sha256") != _digest(report)
            or document.get("files") != _inventory(self.root)
            or sha256_canonical_json(document) != self.identity
        ):
            raise ValueError("SUPPLEMENT_SEAL_MISMATCH")
        self.cache = DiamondCache(self.root / "splits")
        self.splits = YahooSplitAdjustmentProvider(client=None, cache=self.cache)

    def interval(self, record: FundamentalRecord, quote: MarketQuote, start: date) -> SplitCoverage:
        """Verify a single listed common class and the exact frozen close against the chart."""
        cik = record.issuer_id.removeprefix("sec-cik:")
        submissions = json.loads((self.root / record.ticker / "submissions.json").read_text())
        url = self.splits._url(record.ticker, start, quote.observed_on)
        entry = self.cache.load(url)
        if entry is None:
            raise ValueError(f"SUPPLEMENT_INTERVAL_MISSING:{record.ticker}")
        payload: Any = entry.payload
        chart = payload["chart"]["result"][0]
        meta = chart["meta"]
        exchange = (
            "Nasdaq" if meta["fullExchangeName"].startswith("Nasdaq") else meta["fullExchangeName"]
        )
        points = {
            datetime.fromtimestamp(t, UTC).date(): close
            for t, close in zip(
                chart["timestamp"], chart["indicators"]["quote"][0]["close"], strict=True
            )
        }
        if (
            str(submissions["cik"]).zfill(10) != cik
            or submissions["tickers"] != [record.ticker]
            or submissions["exchanges"] != [exchange]
            or meta["symbol"] != record.ticker
            or meta["instrumentType"] != "EQUITY"
            or meta["currency"] != quote.currency
            or points.get(quote.observed_on) is None
            or abs(points[quote.observed_on] - quote.price) > 0.005
        ):
            raise ValueError(f"SUPPLEMENT_CLASS_OR_CLOSE_MISMATCH:{record.ticker}")
        return self.splits.coverage(record.ticker, start, quote.observed_on, record.data_as_of)

    def annual_facts(self, record: FundamentalRecord, end: date) -> tuple[RawFact, ...]:
        root = self.root / record.ticker
        # The original annual filing establishes the pre-event basis. Later comparatives
        # are considered only where both underlying share counts agree at exact precision.
        captures = json.loads((root / "captures.json").read_text())
        instances = root / "instances.json"
        rows = (
            json.loads(instances.read_text())
            if instances.is_file()
            else [
                row
                for row in captures
                if row["form"] == "10-K" and row["report_date"] == end.isoformat()
            ]
        )
        submissions = json.loads((root / "submissions.json").read_text())["filings"]["recent"]
        indexes = {accession: i for i, accession in enumerate(submissions["accessionNumber"])}
        facts: list[RawFact] = []
        close = datetime.combine(record.data_as_of, time(16), ZoneInfo("America/New_York"))
        for row in rows:
            n = indexes[row["accession"]]
            filed, day = date.fromisoformat(row["filed"]), date.fromisoformat(row["report_date"])
            accepted = datetime.fromisoformat(row["accepted"])
            if (
                any(
                    row[key] != submissions[column][n]
                    for key, column in (
                        ("form", "form"),
                        ("filed", "filingDate"),
                        ("report_date", "reportDate"),
                        ("accepted", "acceptanceDateTime"),
                    )
                )
                or filed > record.data_as_of
                or accepted.tzinfo is None
                or accepted > close
                or day < end
                or row["form"] not in {"10-K", "10-Q"}
                or Path(row["file"]).name != row["file"]
            ):
                raise ValueError(f"SUPPLEMENT_FILING_CONTEXT_MISMATCH:{record.ticker}")
            evidence = parse_filing_native_evidence(
                (
                    VerifiedFilingArtifacts(
                        row["accession"],
                        row["form"],
                        filed,
                        day,
                        day.year,
                        "FY" if row["form"] == "10-K" else f"Q{day.month // 3}",
                        record.issuer_id.removeprefix("sec-cik:"),
                        (FilingArtifact(root / row["file"], row["sha256"]),),
                    ),
                )
            )
            facts.extend(
                f
                for f in evidence.raw_facts
                if (
                    f.taxonomy == "us-gaap"
                    and f.concept in {OUTSTANDING, ISSUED, TREASURY}
                    and f.end == end
                    and f.start is None
                    and f.unit == "shares"
                    and f.consolidated
                    and not f.dimensions
                )
            )
        return tuple(facts)


def outstanding(facts: tuple[RawFact, ...]) -> tuple[float, tuple[RawFact, ...], str]:
    """Reconcile exact outstanding shares, or exact issued less treasury in one filing."""
    by_filing: dict[str, dict[str, RawFact]] = {}
    for fact in sorted(facts, key=lambda f: (f.filing_date, f.accession, f.fact_id)):
        if fact.xbrl_decimals not in {0, "INF"}:
            continue
        group = by_filing.setdefault(fact.accession, {})
        previous = group.setdefault(fact.concept, fact)
        if previous.value != fact.value:
            raise ValueError("CONFLICTING_SHARE_FACTS_IN_FILING")
    if not by_filing:
        raise ValueError("EXACT_OUTSTANDING_SHARE_EVIDENCE_MISSING")
    latest = list(by_filing.values())[-1]
    direct = latest.get(OUTSTANDING)
    if (
        direct
        and direct.value > 0
        and all(g.get(OUTSTANDING, direct).value == direct.value for g in by_filing.values())
    ):
        return direct.value, (direct,), "REPORTED_OUTSTANDING"
    issued, treasury = latest.get(ISSUED), latest.get(TREASURY)
    if issued is None or treasury is None or issued.end != treasury.end:
        raise ValueError("ISSUED_AND_TREASURY_EVIDENCE_INCOMPLETE")
    result = issued.value - treasury.value
    if (
        not 0 <= treasury.value < issued.value
        or not all(
            g.get(ISSUED, issued).value == issued.value
            and g.get(TREASURY, treasury).value == treasury.value
            and g.get(OUTSTANDING, issued).value in {result, issued.value}
            for g in by_filing.values()
        )
        or (direct is not None and direct.value != result)
    ):
        raise ValueError("OUTSTANDING_SHARES_DO_NOT_RECONCILE")
    inputs = (issued, treasury) if direct is None else (direct, issued, treasury)
    return result, inputs, "ISSUED_LESS_TREASURY"


def coverage_row(coverage: SplitCoverage) -> dict[str, object]:
    return {
        **asdict(coverage),
        "start_date": coverage.start_date.isoformat(),
        "end_date": coverage.end_date.isoformat(),
        "event_dates": [day.isoformat() for day in coverage.event_dates],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    print(seal(args.root, args.report))
