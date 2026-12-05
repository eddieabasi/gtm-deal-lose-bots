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
    assert crm.updates[0][1]["loss_reason_primary"]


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


def test_deal_bot_stub_reads_loss_signals(isolated_env):
    deals = generate_deals()
    run_lose_bot(deals, as_of="2026-12-05", database_url=isolated_env, emit_stdout=False)
    open_deal = next(deal for deal in deals if deal.id == "deal_open_price")
    result = run_deal_bot(open_deal, database_url=isolated_env)
    assert result["status"] == "stub"
    assert result["risk_score"] is None
    assert result["stalled"] is None
    assert result["next_best_action"] is None
    assert result["meddicc_gaps"] == []
    assert result["missing_stakeholders"] == []
    assert result["implemented"]["retrieve_risk_signals"] is True
    assert result["implemented"]["score_deal_risk"] is False
    assert IMPLEMENTED["next_best_action"] is False
    reasons = [row["primary_reason"] for row in result["retrieved_signals"]]
    assert "price" in reasons
    assert any("week-2: score_deal_risk" in line for line in result["stub_log"])


def test_pgvector_sql_is_explicit():
    assert "CREATE EXTENSION" in create_extension_sql()
    assert add_embedding_column_sql(64) == (
        "ALTER TABLE risk_signals ADD COLUMN IF NOT EXISTS embedding vector(64)"
    )
    assert "<=>" in nearest_sql()
    from pgvector.sqlalchemy import Vector

    assert Vector(64) is not None
