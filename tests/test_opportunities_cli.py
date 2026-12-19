from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from qhapaq_finance import cli
from qhapaq_finance.diamond.contracts import (
    FundamentalRecord,
    IssuerRejection,
    MarketQuoteIssue,
    SecurityRef,
)
from qhapaq_finance.diamond.providers.sec_evidence import SecEvidenceManifest
from qhapaq_finance.diamond.snapshot import DiamondSnapshotError, load_complete_snapshot
from qhapaq_finance.opportunities_cli import run_opportunities, run_opportunity

try:
    from tests.diamond_helpers import AS_OF, rich_record
except ModuleNotFoundError:
    from diamond_helpers import AS_OF, rich_record


def _records() -> tuple[FundamentalRecord, ...]:
    output: list[FundamentalRecord] = []
    for index in range(20):
        ticker = f"T{index:02d}"
        cik = f"{index + 1:010d}"
        output.append(
            replace(
                rich_record(
                    ticker,
                    scale=1.0 + index * 0.03,
                    growth=0.04 + index * 0.003,
                    op_margin=0.15 + index * 0.004,
                    fcf_margin=0.10 + index * 0.003,
                    dilution=-0.005 + index * 0.0004,
                    recent_share_change=-0.01 + index * 0.001,
                ),
                issuer_id=f"sec-cik:{cik}",
                security_id=f"sec-cik:{cik}:{ticker}",
            )
        )
    return tuple(output)


def _manifests() -> tuple[SecEvidenceManifest, ...]:
    return tuple(
        SecEvidenceManifest(
            schema_version="diamond-sec-evidence-v1",
            cik=f"{index + 1:010d}",
            request_identity=(
                f"https://data.sec.gov/api/xbrl/companyfacts/CIK{index + 1:010d}.json"
            ),
            retrieved_at=datetime(2026, 9, 22, tzinfo=UTC),
            data_as_of=AS_OF,
            payload_sha256=f"{index + 1:064x}",
            evidence_revision_sha256=f"{index + 101:064x}",
            latest_in_scope_filing_date=date(2026, 8, 1),
            latest_in_scope_accession=f"0000000001-26-{index + 1:06d}",
            etag=None,
            last_modified=None,
            blob_name=f"{index + 1:064x}.json",
        )
        for index in range(20)
    )


class _OfflineProvider:
    provider_requests = 0
    cache_hits = 41
    cache_misses = 0

    def __init__(self, cache_root: Path) -> None:
        self._records = _records()
        self._securities = tuple(
            SecurityRef(record.ticker, record.security_id, record.issuer_id)
            for record in self._records
        )
        self.read_paths = (cache_root / "evidence.json",)
        self.resolved_manifests = _manifests()

    def universe(self, universe_id: str, as_of: date) -> tuple[SecurityRef, ...]:
        assert universe_id == "sp500"
        assert as_of == AS_OF
        assert self.read_paths[0].is_file()
        return self._securities

    def fundamentals(
        self,
        securities: tuple[SecurityRef, ...],
        as_of: date,
        history_years: int = 5,
    ) -> tuple[FundamentalRecord, ...]:
        assert securities == self._securities
        assert as_of == AS_OF
        assert history_years == 5
        return self._records


def _install_factory(monkeypatch: pytest.MonkeyPatch, source_root: Path):
    roots: list[Path] = []

    def factory(
        cache_root: Path, *, refresh: bool, offline: bool = False, isolate_issuers: bool = False
    ):
        assert refresh is False
        assert offline is True
        root = cache_root.resolve()
        roots.append(root)
        return _OfflineProvider(root)

    source_root.mkdir(parents=True)
    (source_root / "evidence.json").write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(
        "qhapaq_finance.opportunities_cli._production_funnel_provider",
        factory,
    )
    return roots


def test_first_run_seals_replays_and_writes_reports_without_analysis_or_network(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    output = tmp_path / "output"
    roots = _install_factory(monkeypatch, source)

    def forbidden(*args, **kwargs):
        raise AssertionError("opportunities must not invoke the analysis orchestrator")

    monkeypatch.setattr(
        "qhapaq_finance.analysis.AnalysisOrchestrator.analyze",
        forbidden,
    )
    run_opportunities(
        [
            "--as-of",
            AS_OF.isoformat(),
            "--cache-root",
            str(source),
            "--output",
            str(output),
            "--top",
            "10",
        ]
    )

    assert roots == [source.resolve(), (output / "snapshot" / "cache").resolve()]
    assert (output / "snapshot" / "manifest.json").is_file()
    assert (output / "opportunities.json").is_file()
    assert (output / "opportunities.json.sha256").is_file()
    assert (output / "opportunities.md").is_file()
    report = json.loads((output / "opportunities.json").read_text(encoding="utf-8"))
    assert report["summary"]["selected_count"] == 10
    assert report["summary"]["provider_requests"] == 0
    assert report["summary"]["cache_misses"] == 0
    assert report["snapshot"]["status"] == "COMPLETE"


def test_existing_complete_snapshot_replays_without_source_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    output = tmp_path / "output"
    roots = _install_factory(monkeypatch, source)
    arguments = [
        "--as-of",
        AS_OF.isoformat(),
        "--cache-root",
        str(source),
        "--output",
        str(output),
    ]
    run_opportunities(arguments)
    first_json = (output / "opportunities.json").read_bytes()
    first_markdown = (output / "opportunities.md").read_bytes()
    roots.clear()

    run_opportunities(arguments)

    assert roots == [(output / "snapshot" / "cache").resolve()]
    assert (output / "opportunities.json").read_bytes() == first_json
    assert (output / "opportunities.md").read_bytes() == first_markdown


@pytest.mark.parametrize("output_kind", ("same", "descendant", "ancestor"))
def test_output_must_not_overlap_source_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    output_kind: str,
) -> None:
    parent = tmp_path / "parent"
    source = parent / "source"
    _install_factory(monkeypatch, source)
    output = {
        "same": source,
        "descendant": source / "report",
        "ancestor": parent,
    }[output_kind]

    with pytest.raises(SystemExit):
        run_opportunities(
            [
                "--as-of",
                AS_OF.isoformat(),
                "--cache-root",
                str(source),
                "--output",
                str(output),
            ]
        )

    assert not (output / "snapshot" / "manifest.json").exists()


def test_focused_command_reads_artifact_only_and_main_dispatches(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "source"
    output = tmp_path / "output"
    _install_factory(monkeypatch, source)
    cli.main(
        [
            "opportunities",
            "--as-of",
            AS_OF.isoformat(),
            "--cache-root",
            str(source),
            "--output",
            str(output),
        ]
    )
    capsys.readouterr()
    report = json.loads((output / "opportunities.json").read_text(encoding="utf-8"))
    ticker = report["opportunities"][0]["ticker"]

    cli.main(["opportunity", ticker, "--report", str(output / "opportunities.json")])
    focused = capsys.readouterr().out

    assert f"# {ticker}" in focused
    assert "Why selected" in focused
    assert "Evidence provenance" in focused
    assert "Evidence observations" in focused
    assert "Epistemic status" in focused
    assert "Verified facts" in focused
    assert "Derived metrics" in focused
    assert "Inference" in focused
    assert "Assumptions" in focused
    assert "Insufficient data" in focused
    assert "not an investment recommendation" in focused


def test_focused_command_rejects_unknown_ticker(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    output = tmp_path / "output"
    _install_factory(monkeypatch, source)
    run_opportunities(
        [
            "--as-of",
            AS_OF.isoformat(),
            "--cache-root",
            str(source),
            "--output",
            str(output),
        ]
    )

    with pytest.raises(SystemExit):
        run_opportunity(["MISSING", "--report", str(output / "opportunities.json")])


def test_focused_command_rejects_tampered_report_bytes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    output = tmp_path / "output"
    _install_factory(monkeypatch, source)
    run_opportunities(
        [
            "--as-of",
            AS_OF.isoformat(),
            "--cache-root",
            str(source),
            "--output",
            str(output),
        ]
    )
    report = output / "opportunities.json"
    report.write_bytes(report.read_bytes() + b" ")

    with pytest.raises(SystemExit):
        run_opportunity(["T18", "--report", str(report)])


def test_focused_command_rejects_rehashed_candidate_set_tampering(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    output = tmp_path / "output"
    _install_factory(monkeypatch, source)
    run_opportunities(
        [
            "--as-of",
            AS_OF.isoformat(),
            "--cache-root",
            str(source),
            "--output",
            str(output),
        ]
    )
    report = output / "opportunities.json"
    payload = json.loads(report.read_text(encoding="utf-8"))
    payload["candidate_set"]["candidate_set_id"] = "0" * 64
    encoded = (
        json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
    ).encode()
    report.write_bytes(encoded)
    (output / "opportunities.json.sha256").write_text(
        f"{hashlib.sha256(encoded).hexdigest()}  opportunities.json\n",
        encoding="utf-8",
    )

    with pytest.raises(SystemExit):
        run_opportunity(["T18", "--report", str(report)])


def test_focused_command_rejects_tampered_snapshot_without_traceback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    output = tmp_path / "output"
    _install_factory(monkeypatch, source)
    run_opportunities(
        [
            "--as-of",
            AS_OF.isoformat(),
            "--cache-root",
            str(source),
            "--output",
            str(output),
        ]
    )
    selected = output / "snapshot" / "cache" / "evidence.json"
    selected.chmod(0o644)
    selected.write_text('{"tampered":true}\n', encoding="utf-8")

    with pytest.raises(SystemExit):
        run_opportunity(["T18", "--report", str(output / "opportunities.json")])


def test_partial_seal_reconciles_and_replays_without_production_admission(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "source"
    output = tmp_path / "output"
    source.mkdir()
    (source / "evidence.json").write_text("{}\n")

    def factory(cache_root: Path, *, refresh: bool, offline: bool, isolate_issuers: bool):
        assert offline and isolate_issuers and not refresh
        provider = _OfflineProvider(cache_root)
        rejected = provider._securities[0]
        provider._records = provider._records[1:]
        manifest = provider.resolved_manifests[0]
        provider.issuer_rejections = (
            IssuerRejection(
                issuer_id=rejected.issuer_id,
                security_ids=(rejected.security_id,),
                diagnostic="SEC_INSTANT_FACT_AMBIGUOUS",
                metric="total_debt",
                period_end="2024-12-31",
                source_url=manifest.request_identity,
                payload_sha256=manifest.payload_sha256,
                evidence_revision_sha256=manifest.evidence_revision_sha256,
                latest_in_scope_accession=manifest.latest_in_scope_accession,
            ),
        )
        provider.market_quote_issues = (
            MarketQuoteIssue(
                security_id=provider._securities[1].security_id,
                diagnostic="MARKET_QUOTE_BEFORE_CUTOFF",
                observed_on="2026-09-21",
                source_identity="market-payload",
            ),
        )
        return provider

    monkeypatch.setattr("qhapaq_finance.opportunities_cli._production_funnel_provider", factory)
    arguments = [
        "--as-of",
        AS_OF.isoformat(),
        "--cache-root",
        str(source),
        "--output",
        str(output),
        "--top",
        "5",
    ]
    run_opportunities(arguments)
    assert "status=INCOMPLETE" in capsys.readouterr().out
    report = output / "opportunities.json"
    original = report.read_bytes()
    payload = json.loads(original)
    summary = payload["summary"]
    assert summary["universe_count"] == 20
    assert summary["canonical_count"] == 19
    assert summary["blocked_count"] == 1
    assert summary["eligible_count"] + summary["excluded_count"] + summary["blocked_count"] == 20
    assert summary["selected_count"] == 5
    assert payload["candidate_set"]["snapshot"]["status"] == "INCOMPLETE"
    assert payload["admission_audit"]["issuer_rejections"][0]["metric"] == "total_debt"
    assert payload["admission_audit"]["market_quote_issues"][0]["observed_on"] == "2026-09-21"
    with pytest.raises(DiamondSnapshotError, match="SNAPSHOT_INCOMPLETE"):
        load_complete_snapshot(output / "snapshot")

    run_opportunities(arguments)
    assert report.read_bytes() == original
    ticker = payload["opportunities"][0]["ticker"]
    capsys.readouterr()
    run_opportunity([ticker, "--report", str(report), "--json"])
    focused = json.loads(capsys.readouterr().out)
    assert focused["ticker"] == ticker
    assert focused["snapshot_status"] == "INCOMPLETE"

    payload["admission_audit"]["issuer_rejections"][0]["diagnostic"] = "CHANGED"
    tampered_report = json.dumps(payload).encode()
    report.write_bytes(tampered_report)
    (output / "opportunities.json.sha256").write_text(
        f"{hashlib.sha256(tampered_report).hexdigest()}  {report.name}\n"
    )
    with pytest.raises(SystemExit, match="2"):
        run_opportunity([ticker, "--report", str(report), "--json"])
    assert "OPPORTUNITY_REPORT_SNAPSHOT_MISMATCH" in capsys.readouterr().err
