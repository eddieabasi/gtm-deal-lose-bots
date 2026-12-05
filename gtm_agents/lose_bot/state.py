"""Typed state for the Lose bot graph."""

from typing import TypedDict


class LoseBotState(TypedDict, total=False):
    run_id: str
    as_of: str
    window_days: int
    period_start: str
    period_end: str
    deals: list[dict]
    extractions: list[dict]
    clusters: dict
    digest_text: str
    slack_text: str
    slack_blocks: list[dict]
    signals_written: int
    writeback_enabled: bool
    writeback_proposal: dict
    writeback_status: str
    dry_run: bool
    emit_stdout: bool
    database_url: str
    extractor_name: str
    delivery_status: str
    errors: list[str]
