from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from qhapaq_finance.financial_canonicalization import PeriodKind, RawFact
from tools.observation_supplement import (
    ISSUED,
    OUTSTANDING,
    TREASURY,
    ObservationSupplement,
    latest_annual_period,
    outstanding,
    seal,
)


def _fact(concept: str, value: int, filing: int = 1, precision: int = 0) -> RawFact:
    return RawFact(
        fact_id=f"{filing}:{concept}",
        taxonomy="us-gaap",
        concept=concept,
        value=float(value),
        unit="shares",
        period_kind=PeriodKind.INSTANT,
        start=None,
        end=date(2025, 12, 31),
        fiscal_year=2025,
        fiscal_period="FY",
        filing_form="10-K",
        accession=f"0000000000-26-00000{filing}",
        filing_date=date(2026, filing + 1, 1),
        source_identity="local",
        xbrl_value=Decimal(value),
        xbrl_decimals=precision,
    )


def test_reconciles_corrected_direct_outstanding_against_exact_treasury() -> None:
    initial = (_fact(OUTSTANDING, 100), _fact(ISSUED, 100), _fact(TREASURY, 10))
    corrected = (_fact(OUTSTANDING, 90, 2), _fact(ISSUED, 100, 2), _fact(TREASURY, 10, 2))
    assert outstanding(initial + corrected) == (90, corrected, "ISSUED_LESS_TREASURY")
    with pytest.raises(ValueError, match="OUTSTANDING_SHARES_DO_NOT_RECONCILE"):
        outstanding(initial + (_fact(OUTSTANDING, 89, 2), *corrected[1:]))


def test_issued_less_treasury_needs_exact_numbers_in_the_same_filing() -> None:
    issued, treasury = _fact(ISSUED, 100), _fact(TREASURY, 10)
    assert outstanding((issued, treasury)) == (90, (issued, treasury), "ISSUED_LESS_TREASURY")
    for missing in (_fact(TREASURY, 10, 2), _fact(TREASURY, 10, precision=-3)):
        with pytest.raises(ValueError, match="ISSUED_AND_TREASURY_EVIDENCE_INCOMPLETE"):
            outstanding((issued, missing))


def test_supplement_seal_binds_parent_and_exact_inventory(tmp_path: Path) -> None:
    parent = tmp_path / "parent"
    parent.mkdir()
    report = parent / "opportunities.json"
    report.write_text("parent")
    root = tmp_path / "supplement"
    evidence = root / "evidence"
    evidence.mkdir(parents=True)
    source = evidence / "payload"
    source.write_text("original")
    with pytest.raises(ValueError, match="SUPPLEMENT_OVERLAPS_PARENT_REPORT"):
        seal(parent, report)
    identity = seal(root, report)
    assert ObservationSupplement(root, report).identity == identity
    with pytest.raises(ValueError, match="SUPPLEMENT_ALREADY_SEALED"):
        seal(root, report)
    report.write_text("different")
    with pytest.raises(ValueError, match="SUPPLEMENT_SEAL_MISMATCH"):
        ObservationSupplement(root, report)
    report.write_text("parent")
    source.write_text("changed")
    with pytest.raises(ValueError, match="SUPPLEMENT_SEAL_MISMATCH"):
        ObservationSupplement(root, report)


def test_latest_annual_reference_uses_only_filings_public_by_close() -> None:
    submissions = {
        "filings": {
            "recent": {
                "form": ["10-Q", "10-K", "10-K", "20-F"],
                "reportDate": ["2026-11-30", "2026-10-31", "2026-09-30", "2025-12-31"],
                "filingDate": ["2026-12-16", "2026-12-17", "2026-12-17", "2026-02-02"],
                "acceptanceDateTime": [
                    "2026-12-16T20:00:00Z",
                    "2026-12-17T21:01:00Z",
                    "2026-12-17T20:59:00Z",
                    "2026-02-02T20:30:00Z",
                ],
            }
        }
    }
    assert latest_annual_period(submissions, date(2026, 12, 17)) == date(2026, 9, 30)
