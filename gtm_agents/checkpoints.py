"""Checkpointers for a paused CRM write.

The default is in-memory and dies with the process. A sqlite path keeps the
LangGraph thread so a later resume, including a Slack button, can finish it.
"""

import sqlite3
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver


class Checkpoint:
    """Holds a saver and, for sqlite, the connection that keeps it alive."""

    def __init__(self, path: str | None) -> None:
        self.path = path or None
        self._connection: sqlite3.Connection | None = None
        if not self.path:
            self.saver = InMemorySaver()
            return
        file = Path(self.path)
        file.parent.mkdir(parents=True, exist_ok=True)
        from langgraph.checkpoint.sqlite import SqliteSaver

        self._connection = sqlite3.connect(file, check_same_thread=False)
        self.saver = SqliteSaver(self._connection)
        self.saver.setup()

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None
