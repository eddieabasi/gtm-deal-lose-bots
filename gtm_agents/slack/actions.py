"""Slack button handlers for a paused CRM write.

The buttons carry the LangGraph thread id. Resume uses the same checkpointer
the run was started with. This module does not open a socket.
"""

from gtm_agents.checkpoints import Checkpoint
from gtm_agents.config import Settings, get_settings
from gtm_agents.crm.memory import MemoryCRM
from gtm_agents.domain import Deal
from gtm_agents.lose_bot.graph import build_lose_graph
from gtm_agents.lose_bot.service import deals_from_thread, resume_lose_bot

APPROVE_ACTION = "crm_writeback_approve"
REJECT_ACTION = "crm_writeback_reject"


def apply_writeback_action(action_id: str, thread_id: str, *, resume) -> dict:
    """Map a button to approve or reject. `resume` performs the graph resume."""
    if action_id == APPROVE_ACTION:
        approved = True
    elif action_id == REJECT_ACTION:
        approved = False
    else:
        raise ValueError(f"Unknown write-back action {action_id}.")
    if not thread_id:
        raise ValueError("Write-back button is missing a thread id.")
    return resume(thread_id, approved)


def resume_paused_write(
    thread_id: str,
    approved: bool,
    *,
    deals: list[Deal],
    settings: Settings | None = None,
    checkpoint_path: str | None = None,
    crm=None,
) -> dict:
    """Resume a paused write on the sqlite checkpoint. The caller owns `crm` if passed."""
    settings = settings or get_settings()
    path = checkpoint_path if checkpoint_path is not None else settings.checkpoint_path
    if not path:
        raise ValueError("CHECKPOINT_PATH is required to resume a write in a new process.")
    holder = Checkpoint(path)
    try:
        graph = build_lose_graph(checkpointer=holder.saver)
        adapter = crm
        if adapter is None:
            loaded = deals or deals_from_thread(graph, thread_id)
            adapter = MemoryCRM(loaded, writes_enabled=settings.crm_writeback_enabled)
        return resume_lose_bot(
            graph=graph,
            thread_id=thread_id,
            approved=approved,
            crm=adapter,
        )
    finally:
        holder.close()


def register_writeback_actions(app, resume) -> None:
    """Register the two buttons on a Bolt app. `resume(thread_id, approved)` does the work."""

    @app.action(APPROVE_ACTION)
    def approve(ack, action):
        ack()
        apply_writeback_action(APPROVE_ACTION, action.get("value") or "", resume=resume)

    @app.action(REJECT_ACTION)
    def reject(ack, action):
        ack()
        apply_writeback_action(REJECT_ACTION, action.get("value") or "", resume=resume)
