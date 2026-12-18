"""Qhapaq Finance: small, auditable quantitative research primitives."""

from .config import ResearchConfig
lazy from .backtest import BacktestResult, run_backtest

__all__ = ["BacktestResult", "ResearchConfig", "run_backtest"]
__version__ = "0.2.0"
