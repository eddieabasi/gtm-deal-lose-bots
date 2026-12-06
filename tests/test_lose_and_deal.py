import json

from langgraph.checkpoint.memory import InMemorySaver

from gtm_agents.config import get_settings
from gtm_agents.crm.memory import MemoryCRM
from gtm_agents.deal_bot.graph import IMPLEMENTED, build_deal_graph
from gtm_agents.deal_bot.service import run_deal_bot
from gtm_agents.domain import LossExtraction
from gtm_agents.embeddings import build_embeddings
from gtm_agents.lose_bot.extract import LlmExtractor
from gtm_agents.lose_bot.graph import build_lose_graph
from gtm_agents.lose_bot.graph import graph as lose_graph
from gtm_agents.lose_bot.service import resume_lose_bot, run_lose_bot
from gtm_agents.memory.store import (
    RiskSignalStore,
    add_embedding_column_sql,
    create_extension_sql,
    nearest_sql,
)
from gtm_agents.slack.blocks import validate_blocks
from gtm_agents.synthetic.generator import generate_deals


def test_graphs_import_without_an_api_key():
    assert lose_graph is not None
    assert build_deal_graph() is not None


def test_lose_bot_dry_run_prints_digest_and_stores_signals(capsys, isolated_env):
    deals = generate_deals()
    result = run_lose_bot(
        deals,
        as_of="2026-12-05",
        dry_run=True,
        emit_stdout=True,
        database_url=isolated_env,
    )
    printed = capsys.readouterr().out
    assert "Weekly win-loss digest" in printed
    assert "--- slack block kit ---" in printed
    assert '"type": "header"' in printed
    validate_blocks(result["slack"]["blocks"])
    rendered = json.dumps(result["slack"]["blocks"])
    assert "mid market" in rendered
    assert "midmarket" not in rendered
    assert "1 losses" not in result["digest_text"]
    assert result["delivery_status"] == "dry_run"
    assert result["writeback_status"] == "disabled"
    assert result["interrupts"] == []
    assert result["signals_written"] == result["clusters"]["lost"]
    assert result["clusters"]["won"] == 11
    assert result["clusters"]["lost"] == 17
    store = RiskSignalStore(isolated_env, build_embeddings(get_settings()))
    assert store.count() == 17
    # Re-running the week replaces rows instead of duplicating them.
    run_lose_bot(deals, as_of="2026-12-05", database_url=isolated_env, emit_stdout=False)
    assert store.count() == 17


def test_writeback_stays_off_even_if_the_caller_asks(isolated_env):
    deals = generate_deals()
    crm = MemoryCRM(deals, writes_enabled=True)
    result = run_lose_bot(
        deals,
        as_of="2026-12-05",
        writeback_enabled=True,
        crm=crm,
        database_url=isolated_env,
        emit_stdout=False,
    )
    assert result["writeback_status"] == "disabled"
    assert result["interrupts"] == []
    assert crm.updates == []


def test_writeback_interrupts_until_a_human_approves(monkeypatch, isolated_env):
    monkeypatch.setenv("CRM_WRITEBACK_ENABLED", "true")
    deals = generate_deals()
    crm = MemoryCRM(deals, writes_enabled=True)
    checkpointer = InMemorySaver()
    compiled = build_lose_graph(checkpointer=checkpointer)
    paused = run_lose_bot(
        deals,
        as_of="2026-12-05",
        writeback_enabled=True,
        crm=crm,
        graph=compiled,
        database_url=isolated_env,
        emit_stdout=False,
    )
    assert paused["writeback_status"] == "pending_approval"
    assert paused["interrupts"]
    assert paused["interrupts"][0]["value"]["action"] == "crm_writeback"
    assert crm.updates == []

    rejected_crm = MemoryCRM(deals, writes_enabled=True)
    rejected = run_lose_bot(
        deals,
        as_of="2026-12-05",
        writeback_enabled=True,
        crm=rejected_crm,
        graph=compiled,
        database_url=isolated_env,
        emit_stdout=False,
    )
    resume_lose_bot(
        graph=compiled,
        thread_id=rejected["thread_id"],
        approved=False,
        crm=rejected_crm,
    )
    assert rejected_crm.updates == []

    written = resume_lose_bot(
        graph=compiled,
        thread_id=paused["thread_id"],
        approved=True,
        crm=crm,
    )
    assert written["writeback_status"] == "written"
    assert len(crm.updates) == 17
    written_props = crm.updates[0][1]
    assert written_props["loss_reason_primary"]
    assert written_props["closed_lost_reason"] == written_props["loss_summary"]


def test_llm_extractor_is_mocked_and_hides_labels():
    deal = next(item for item in generate_deals() if item.label_primary_reason == "price")
    sentinel = deal.model_copy(update={"label_primary_reason": "no_decision"})

    class FakeChat:
        def __init__(self):
            self.schemas = []
            self.messages = []

        def with_structured_output(self, schema, **kwargs):
            self.schemas.append(schema)
            parent = self

            class Runner:
                def invoke(self, messages, **invoke_kwargs):
                    parent.messages.append(messages)
                    return LossExtraction(
                        outcome="lost",
                        primary_reason="price",
                        competitor="Aperture",
                        confidence=0.7,
                        summary="mocked",
                        evidence=["too expensive"],
                        risk_signals=["price objection"],
                    )

            return Runner()

    chat = FakeChat()
    extraction = LlmExtractor(chat).extract(sentinel)
    assert chat.schemas == [LossExtraction]
    assert extraction.primary_reason == "price"
    assert extraction.segment == sentinel.segment
    rendered = chat.messages[0][1].content
    assert "label_primary_reason" not in rendered
    assert "label_competitor" not in rendered


def test_chat_model_uses_the_configured_id(monkeypatch):
    captured = {}

    class FakeXAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setenv("XAI_API_KEY", "test-key")
    monkeypatch.setenv("XAI_MODEL", "grok-4.3")
    monkeypatch.setenv("XAI_REASONING_EFFORT", "low")
    monkeypatch.setattr("gtm_agents.llm.ChatXAI", FakeXAI)
    from gtm_agents.llm import build_chat_model

    build_chat_model(get_settings())
    assert captured["model"] == "grok-4.3"
    assert captured["api_key"] == "test-key"
    assert captured["extra_body"] == {"reasoning_effort": "low"}


def test_deal_bot_reports_a_store_outage(monkeypatch, isolated_env):
    import gtm_agents.deal_bot.graph as deal_graph_module

    class Boom:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("down")

    monkeypatch.setattr(deal_graph_module, "RiskSignalStore", Boom)
    deal = next(item for item in generate_deals() if item.id == "deal_open_price")
    result = run_deal_bot(deal, database_url=isolated_env)
    assert result["retrieved_signals"] == []
    assert result["status"] == "reviewed"
    assert result["risk_score"] == 0.0
    assert result["errors"] == ["risk-signal store unavailable"]
    assert "champion" in (result["next_best_action"] or "").lower()


def test_deal_bot_stub_reads_loss_signals(isolated_env):
    deals = generate_deals()
    run_lose_bot(deals, as_of="2026-12-05", database_url=isolated_env, emit_stdout=False)
    open_deal = next(deal for deal in deals if deal.id == "deal_open_price")
    result = run_deal_bot(open_deal, database_url=isolated_env)
    assert result["status"] == "reviewed"
    assert result["stalled"] is False
    assert 0.0 < result["risk_score"] <= 1.0
    assert any(driver.startswith("price on ") for driver in result["risk_drivers"])
    assert "probability" in result["slack"]["text"]
    assert "commercial comparison" in result["next_best_action"]
    gap_names = {row["element"] for row in result["meddicc_gaps"]}
    assert "champion" in gap_names
    assert "competition" not in gap_names
    assert "champion" in result["missing_stakeholders"]
    assert "economic_buyer" not in result["missing_stakeholders"]
    assert result["implemented"]["score_deal_risk"] is True
    assert IMPLEMENTED["next_best_action"] is True
    reasons = [row["primary_reason"] for row in result["retrieved_signals"]]
    assert "price" in reasons
    assert result["stub_log"] == []
    from gtm_agents.slack.blocks import validate_blocks

    validate_blocks(result["slack"]["blocks"])


def test_close_timestamps_on_the_last_day_stay_in_the_window(isolated_env):
    base = next(deal for deal in generate_deals() if deal.outcome == "lost")
    inside = base.model_copy(update={"id": "edge", "close_date": "2026-12-05T23:59:59.000Z"})
    outside = base.model_copy(update={"id": "next-day", "close_date": "2026-12-06T00:00:00Z"})
    blank = base.model_copy(update={"id": "blank", "close_date": "not-a-date"})
    result = run_lose_bot(
        [inside, outside, blank],
        as_of="2026-12-05",
        window_days=1,
        database_url=isolated_env,
        emit_stdout=False,
    )
    assert result["clusters"]["lost"] == 1
    assert result["period"] == {"start": "2026-12-05", "end": "2026-12-05"}


def test_a_bad_window_still_composes_a_digest(isolated_env):
    result = run_lose_bot(
        generate_deals()[:1],
        as_of="yesterday",
        database_url=isolated_env,
        emit_stdout=False,
    )
    assert result["clusters"]["closed"] == 0
    assert result["digest_text"]
    assert any("as_of" in error for error in result["errors"])


def test_one_invalid_deal_does_not_drop_the_week():
    from gtm_agents.lose_bot.graph import extract_reasons

    good = next(deal for deal in generate_deals() if deal.outcome == "lost")
    out = extract_reasons(
        {"deals": [good.model_dump(mode="json"), {"id": "bad"}, "nope"], "errors": []},
        {},
    )
    assert len(out["extractions"]) == 1
    assert any("skipped invalid deal bad" in error for error in out["errors"])
    assert any("not an object" in error for error in out["errors"])


def test_store_outage_still_composes_the_digest(monkeypatch, isolated_env):
    import gtm_agents.lose_bot.graph as lose_graph_module

    class Boom:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("sqlite:////secret.db is down")

    monkeypatch.setattr(lose_graph_module, "RiskSignalStore", Boom)
    result = run_lose_bot(
        generate_deals(),
        as_of="2026-12-05",
        database_url=isolated_env,
        emit_stdout=False,
    )
    assert result["signals_written"] == 0
    assert "Weekly win-loss digest" in result["digest_text"]
    assert result["errors"] == ["risk-signal store failed (RuntimeError)"]


def test_disabled_adapter_does_not_pause_for_approval(monkeypatch, isolated_env):
    monkeypatch.setenv("CRM_WRITEBACK_ENABLED", "true")
    deals = generate_deals()
    crm = MemoryCRM(deals, writes_enabled=False)
    result = run_lose_bot(
        deals,
        as_of="2026-12-05",
        writeback_enabled=True,
        crm=crm,
        database_url=isolated_env,
        emit_stdout=False,
    )
    assert result["writeback_status"] == "error"
    assert result["interrupts"] == []
    assert crm.updates == []
    assert any("writes disabled" in error for error in result["errors"])


def test_a_failed_deal_write_does_not_abort_the_rest(monkeypatch, isolated_env):
    monkeypatch.setenv("CRM_WRITEBACK_ENABLED", "true")
    deals = generate_deals()

    class Flaky(MemoryCRM):
        def update_deal_properties(self, deal_id, properties):
            if self.updates:
                raise RuntimeError("portal down")
            super().update_deal_properties(deal_id, properties)

    crm = Flaky(deals, writes_enabled=True)
    compiled = build_lose_graph(checkpointer=InMemorySaver())
    paused = run_lose_bot(
        deals,
        as_of="2026-12-05",
        writeback_enabled=True,
        crm=crm,
        graph=compiled,
        database_url=isolated_env,
        emit_stdout=False,
    )
    written = resume_lose_bot(
        graph=compiled,
        thread_id=paused["thread_id"],
        approved=True,
        crm=crm,
    )
    assert written["writeback_status"] == "partial"
    assert len(crm.updates) == 1
    assert any("write failed (RuntimeError)" in error for error in written["errors"])
    assert all("portal" not in error for error in written["errors"])


def test_server_dry_run_cannot_be_overridden(monkeypatch):
    captured = {}

    def fake_deliver(payload, settings, *, emit_stdout, dry_run, digest_text):
        captured["dry_run"] = dry_run
        return {"ok": True, "dry_run": dry_run, "channel": None, "ts": None}

    import gtm_agents.lose_bot.graph as lose_graph_module

    monkeypatch.setattr(lose_graph_module, "deliver_message", fake_deliver)
    from gtm_agents.lose_bot.cluster import cluster_extractions
    from gtm_agents.lose_bot.graph import deliver
    from gtm_agents.slack.blocks import build_digest

    readable, fallback, blocks = build_digest(
        cluster_extractions([]),
        period_start="2026-12-05",
        period_end="2026-12-05",
        run_id="run",
    )
    deliver(
        {
            "dry_run": False,
            "slack_blocks": blocks,
            "slack_text": fallback,
            "digest_text": readable,
            "run_id": "run",
            "extractor_name": "heuristic",
            "signals_written": 0,
            "writeback_enabled": False,
            "emit_stdout": False,
        }
    )
    assert captured["dry_run"] is True


def test_rerun_keeps_created_at_and_bad_embeddings_still_rank(isolated_env):
    from sqlalchemy.orm import Session

    from gtm_agents.memory.store import RiskSignalRow

    store = RiskSignalStore(isolated_env, build_embeddings(get_settings()))
    signal = {
        "id": "deal_edge:price",
        "deal_id": "deal_edge",
        "account": "Cinderwheel Robotics",
        "segment": "mid_market",
        "industry": "manufacturing",
        "competitor": "Aperture",
        "stage": "negotiation",
        "primary_reason": "price",
        "summary": "too expensive",
        "evidence": ["too expensive"],
        "risk_signals": ["price objection"],
        "amount": 2**80,
        "close_date": "2026-12-05T23:59:59.000Z",
    }
    store.upsert([signal])
    with Session(store.engine) as session:
        created = session.get(RiskSignalRow, signal["id"]).created_at
        stored_amount = session.get(RiskSignalRow, signal["id"]).amount
    store.upsert([{**signal, "summary": "still too expensive"}])
    with Session(store.engine) as session:
        row = session.get(RiskSignalRow, signal["id"])
        assert row.created_at == created
        assert row.summary == "still too expensive"
        assert stored_amount == 2**63 - 1
        row.embedding_json = "{not-json"
        session.commit()
    found = store.query(text_query="too expensive", segment="mid_market", limit=5)
    assert found[0]["id"] == signal["id"]
    assert found[0]["similarity"] > 0
    store.close()


def test_a_quiet_open_deal_is_stalled(isolated_env):
    deals = generate_deals()
    dark = next(deal for deal in deals if deal.id == "deal_open_dark")
    result = run_deal_bot(dark, as_of="2026-12-05", database_url=isolated_env)
    assert result["stalled"] is True
    assert "21 days" in (result["stall_reason"] or "")
    assert result["next_best_action"].startswith("Re-engage")


def test_writeback_approval_blocks_and_a_restart(monkeypatch, isolated_env, tmp_path):
    from slack_sdk.models.blocks import Block

    from gtm_agents.checkpoints import Checkpoint
    from gtm_agents.slack.actions import apply_writeback_action, resume_paused_write
    from gtm_agents.slack.blocks import build_writeback_approval

    monkeypatch.setenv("CRM_WRITEBACK_ENABLED", "true")
    deals = generate_deals()
    path = tmp_path / "checkpoints.sqlite"
    holder = Checkpoint(str(path))
    crm = MemoryCRM(deals, writes_enabled=True)
    paused = run_lose_bot(
        deals,
        as_of="2026-12-05",
        writeback_enabled=True,
        crm=crm,
        graph=build_lose_graph(checkpointer=holder.saver),
        database_url=isolated_env,
        emit_stdout=False,
    )
    holder.close()
    assert paused["writeback_status"] == "pending_approval"
    text, blocks = build_writeback_approval(paused["thread_id"], paused["interrupts"][0]["value"])
    Block.parse_all(blocks)
    assert any(block["type"] == "actions" for block in blocks)
    assert "Approve" in text

    seen = {}

    def resume(thread_id, approved):
        seen["thread_id"] = thread_id
        seen["approved"] = approved
        return {"ok": True}

    apply_writeback_action("crm_writeback_approve", paused["thread_id"], resume=resume)
    assert seen == {"thread_id": paused["thread_id"], "approved": True}

    written = resume_paused_write(
        paused["thread_id"],
        True,
        deals=[],
        checkpoint_path=str(path),
    )
    assert written["writeback_status"] == "written"
    assert written["thread_id"] == paused["thread_id"]


def test_pgvector_sql_is_explicit():
    assert "CREATE EXTENSION" in create_extension_sql()
    assert add_embedding_column_sql(64) == (
        "ALTER TABLE risk_signals ADD COLUMN IF NOT EXISTS embedding vector(64)"
    )
    assert "<=>" in nearest_sql()
    from pgvector.sqlalchemy import Vector

    assert Vector(64) is not None
