"""Resume a bounded observation supplement from the offline pilot's baseline fichas."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import Any
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from qhapaq_finance.diamond.atomic_file import atomic_write
from qhapaq_finance.diamond.cache import DiamondCache
from qhapaq_finance.diamond.providers.market import MarketProviderError
from qhapaq_finance.diamond.providers.yahoo import YahooClient, YahooResponse
from qhapaq_finance.diamond.providers.yahoo import _stdlib_get as yahoo_get
from qhapaq_finance.diamond.providers.yahoo_splits import YahooSplitAdjustmentProvider
from qhapaq_finance.sec_client import SecClient, SecHttpError, SecResponse
from qhapaq_finance.sec_client import _stdlib_get as sec_get
from qhapaq_finance.sec_config import SecConfig
from qhapaq_finance.sec_filing_xbrl import (
    FilingArtifact,
    FilingNativeXbrlError,
    VerifiedFilingArtifacts,
    parse_filing_native_evidence,
)
from tools.observation_supplement import latest_annual_period


def _write_json(path: Path, data: object) -> None:
    atomic_write(path, (json.dumps(data, indent=2, sort_keys=True) + "\n").encode())


def _native_rows(
    client: SecClient, root: Path, cik: str, end: date, cutoff: date, submissions: dict[str, Any]
) -> list[dict[str, str]]:
    recent = submissions["filings"]["recent"]
    close = datetime.combine(cutoff, time(16), ZoneInfo("America/New_York"))
    for i, form in enumerate(recent["form"]):
        if form != "10-K" or recent["reportDate"][i] != end.isoformat():
            continue
        filed = date.fromisoformat(recent["filingDate"][i])
        accepted = recent["acceptanceDateTime"][i]
        accepted_at = datetime.fromisoformat(accepted)
        if filed > cutoff or accepted_at.tzinfo is None or accepted_at > close:
            continue
        accession, primary = recent["accessionNumber"][i], recent["primaryDocument"][i]
        base = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}"
        name = primary.rsplit(".", 1)[0] + "_htm.xml"
        index = root / f"{accession}-index.json"
        if not index.exists():
            try:
                atomic_write(index, client.get(base + "/index.json").decoded_content)
            except SecHttpError as exc:
                if exc.status_code != 404:
                    raise
        names = (
            {f["name"] for f in json.loads(index.read_text())["directory"]["item"]}
            if index.exists()
            else set()
        )
        for filename in (name, primary) if name in names else (primary,):
            path = root / f"{accession}-{filename}"
            url = f"{base}/{filename}"
            if not path.exists():
                try:
                    atomic_write(path, client.get(url).decoded_content)
                except SecHttpError as exc:
                    if exc.status_code == 404:
                        continue
                    raise
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            filing = VerifiedFilingArtifacts(
                accession, form, filed, end, end.year, "FY", cik, (FilingArtifact(path, digest),)
            )
            try:
                parse_filing_native_evidence((filing,))
            except FilingNativeXbrlError:
                continue
            return [
                {
                    "accession": accession,
                    "form": form,
                    "report_date": end.isoformat(),
                    "filed": filed.isoformat(),
                    "accepted": accepted,
                    "url": url,
                    "file": path.name,
                    "sha256": digest,
                }
            ]
        return []
    return []


def acquire(
    baseline: Path, root: Path, tickers: list[str], *, prior: Path | None, workers: int
) -> dict[str, object]:
    if (root / "supplement.json").exists():
        raise ValueError("SUPPLEMENT_ALREADY_SEALED")
    root = root.resolve()
    if root.is_relative_to(baseline.resolve()) or baseline.resolve().is_relative_to(
        root / "evidence"
    ):
        raise ValueError("ACQUISITION_OVERLAPS_BASELINE")
    requests: Counter[str] = Counter()
    lock = Lock()

    def sec_transport(
        url: str, headers: Mapping[str, str], connect_timeout: float, read_timeout: float
    ) -> SecResponse:
        with lock:
            requests["SEC"] += 1
        return sec_get(url, headers, connect_timeout, read_timeout)

    def yahoo_transport(
        url: str, headers: Mapping[str, str], connect_timeout: float, read_timeout: float
    ) -> YahooResponse:
        with lock:
            requests["Yahoo"] += 1
        return yahoo_get(url, headers, connect_timeout, read_timeout)

    sec = SecClient(SecConfig.from_env(), transport=sec_transport)
    yahoo = YahooClient(transport=yahoo_transport)
    evidence = root / "evidence"
    split_root = evidence / "splits"
    rows = [json.loads((baseline / f"{ticker}.json").read_text()) for ticker in tickers]
    if any(row["ticker"] != ticker for ticker, row in zip(tickers, rows, strict=True)):
        raise ValueError("ACQUISITION_BASELINE_IDENTITY_MISMATCH")
    cohort = evidence / "cohort.json"
    if cohort.exists() and json.loads(cohort.read_text()) != tickers:
        raise ValueError("ACQUISITION_RESUME_COHORT_MISMATCH")
    if not cohort.exists():
        _write_json(cohort, tickers)
    started = perf_counter()

    def issuer(row: dict[str, Any]) -> dict[str, object]:
        ticker = row["ticker"]
        cutoff = date.fromisoformat(row["cutoff"])
        cik = row["issuer_id"].removeprefix("sec-cik:")
        if (
            not ticker.isascii()
            or not ticker.replace(".", "").isalnum()
            or not cik.isdigit()
            or len(cik) != 10
        ):
            raise ValueError("ACQUISITION_INVALID_ISSUER_IDENTITY")
        destination = evidence / ticker
        if prior:
            for source in sorted((prior / "evidence" / ticker).glob("*")):
                target = destination / source.name
                if not target.exists():
                    atomic_write(target, source.read_bytes())
        errors = {}
        subpath = destination / "submissions.json"
        sec_url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        try:
            if not subpath.exists():
                atomic_write(subpath, sec.get(sec_url).decoded_content)
            submissions = json.loads(subpath.read_text())
            if str(submissions["cik"]).zfill(10) != cik:
                raise ValueError("SEC_SUBMISSIONS_CIK_MISMATCH")
        except (OSError, SecHttpError) as exc:
            submissions = None
            errors["submissions"] = str(exc)

        quote = date.fromisoformat(row["market"]["quote"]["observed_on"])
        start = date.fromisoformat(row["market"]["splits"]["start"])
        annual = row["shares"]["shares_outstanding_fy1_end:FY1"]
        fy = (
            date.fromisoformat(annual["required_period_end"])
            if annual["required_period_end"]
            else None
        )
        if submissions is None or latest_annual_period(submissions, cutoff) != fy:
            fy = None
        cache = DiamondCache(split_root)
        splits = YahooSplitAdjustmentProvider(client=yahoo, cache=cache)
        prior_cache = DiamondCache(prior / "evidence/splits") if prior else None
        intervals: dict[str, object] = {}
        for period_start in sorted({start, *([fy] if fy is not None else [])}):
            url = splits._url(ticker, period_start, quote)
            existing = cache.load(url)
            if existing is None and prior_cache is not None:
                cached = prior_cache.load(url)
                if (
                    cached is not None
                    and cached.data_as_of == cutoff
                    and cached.provider == splits.PROVIDER
                ):
                    existing = cache.store(
                        url, provider=cached.provider, data_as_of=cutoff, payload=cached.payload
                    )
            try:
                coverage = splits.coverage(ticker, period_start, quote, cutoff)
                intervals[period_start.isoformat()] = {
                    "events": [d.isoformat() for d in coverage.event_dates],
                    "sha256": coverage.source_identity,
                    "cached": existing is not None,
                }
            except MarketProviderError as exc:
                # Acquisition failure does not remove previously cached bodies.
                errors[f"splits:{period_start}"] = str(exc)

        if fy is not None and annual["status"] != "ADMITTED" and submissions is not None:
            if not any(
                (destination / f"{name}.json").exists() for name in ("instances", "captures")
            ):
                try:
                    native = _native_rows(sec, destination, cik, fy, cutoff, submissions)
                    if native:
                        _write_json(destination / "instances.json", native)
                    else:
                        errors["annual"] = "NO_PARSEABLE_ANNUAL_FILING_AT_CUTOFF"
                except (OSError, SecHttpError) as exc:
                    errors["annual"] = str(exc)
        return {"ticker": ticker, "intervals": intervals, "errors": errors}

    results = []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for result in executor.map(issuer, rows):
            results.append(result)
            print(json.dumps(result, sort_keys=True), flush=True)
    return {"requests": dict(requests), "seconds": perf_counter() - started, "issuers": results}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--universe-file", type=Path, required=True)
    parser.add_argument("--prior", type=Path)
    parser.add_argument("--dotenv", type=Path)
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 7))
    args = parser.parse_args()
    if args.dotenv:
        load_dotenv(args.dotenv)
    tickers = json.loads(args.universe_file.read_text())
    if not isinstance(tickers, list) or not tickers or len(set(tickers)) != len(tickers):
        parser.error("universe-file must contain distinct baseline tickers")
    result = acquire(args.baseline, args.root, tickers, prior=args.prior, workers=args.workers)
    print(json.dumps({"summary": result}, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
