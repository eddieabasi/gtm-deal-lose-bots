"""Risk-signal store.

SQLite keeps the embedding as JSON and ranks in Python. Postgres adds a pgvector
column and ranks with cosine distance. Both paths store the same rows.
"""

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import BigInteger, String, Text, create_engine, func, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.pool import StaticPool

from gtm_agents.embeddings import EmbeddingsProvider, cosine

logger = logging.getLogger(__name__)
_BIGINT_MAX = 2**63 - 1


class Base(DeclarativeBase):
    pass


class RiskSignalRow(Base):
    __tablename__ = "risk_signals"

    id: Mapped[str] = mapped_column(String(512), primary_key=True)
    deal_id: Mapped[str] = mapped_column(String(512), index=True)
    account: Mapped[str] = mapped_column(String(512))
    segment: Mapped[str] = mapped_column(String(64), index=True)
    industry: Mapped[str] = mapped_column(String(64), default="")
    competitor: Mapped[str | None] = mapped_column(String(128), nullable=True)
    stage: Mapped[str | None] = mapped_column(String(64), nullable=True)
    primary_reason: Mapped[str] = mapped_column(String(64), index=True)
    secondary_reasons: Mapped[str] = mapped_column(Text, default="[]")
    summary: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[str] = mapped_column(Text, default="[]")
    risk_signals: Mapped[str] = mapped_column(Text, default="[]")
    amount: Mapped[int] = mapped_column(BigInteger, default=0)
    close_date: Mapped[str] = mapped_column(String(32), default="")
    embedding_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[str] = mapped_column(String(40))


def sqlite_url(path: Path) -> str:
    """SQLAlchemy URL for an absolute sqlite file."""
    return "sqlite:///" + path.resolve().as_posix()


def create_extension_sql() -> str:
    return "CREATE EXTENSION IF NOT EXISTS vector"


def add_embedding_column_sql(dimensions: int) -> str:
    if not isinstance(dimensions, int) or not 8 <= dimensions <= 4096:
        raise ValueError("dimensions must be an int from 8 to 4096.")
    return f"ALTER TABLE risk_signals ADD COLUMN IF NOT EXISTS embedding vector({dimensions})"


def nearest_sql() -> str:
    return (
        "SELECT id FROM risk_signals WHERE embedding IS NOT NULL "
        "ORDER BY embedding <=> CAST(:query AS vector) LIMIT :limit"
    )


def _engine(url: str):
    if url.startswith("sqlite") and ":memory:" in url:
        return create_engine(
            url,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    if url.startswith("sqlite"):
        _ensure_sqlite_parent(url)
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url, pool_pre_ping=True)


def _ensure_sqlite_parent(url: str) -> None:
    # sqlite:///./data/gtm.db or sqlite:////tmp/gtm.db
    raw = url.split("sqlite:///", 1)[-1]
    if raw.startswith(":memory:"):
        return
    path = Path(raw)
    if path.parent and str(path.parent) not in {"", "."}:
        path.parent.mkdir(parents=True, exist_ok=True)


class RiskSignalStore:
    """Upsert loss reasons and retrieve the nearest ones for a live deal."""

    def __init__(self, database_url: str, embeddings: EmbeddingsProvider) -> None:
        self.database_url = database_url
        self.embeddings = embeddings
        self.engine = _engine(database_url)
        Base.metadata.create_all(self.engine)
        if self.engine.dialect.name == "postgresql":
            self._bootstrap_pgvector()

    def _bootstrap_pgvector(self) -> None:
        # Importing the SQLAlchemy type keeps the pgvector dependency real.
        from pgvector.sqlalchemy import Vector

        _ = Vector(self.embeddings.dimensions)
        with self.engine.begin() as connection:
            connection.execute(text(create_extension_sql()))
            connection.execute(text(add_embedding_column_sql(self.embeddings.dimensions)))

    def upsert(self, signals: list[dict]) -> int:
        if not signals:
            return 0
        texts = [_embed_text(signal) for signal in signals]
        vectors = self.embeddings.embed_documents(texts)
        now = datetime.now(UTC).isoformat()
        with Session(self.engine) as session:
            for signal, vector in zip(signals, vectors, strict=True):
                signal_id = _fit(signal["id"], 512)
                existing = session.get(RiskSignalRow, signal_id)
                created_at = existing.created_at if existing is not None else now
                row = RiskSignalRow(
                    id=signal_id,
                    deal_id=_fit(signal["deal_id"], 512),
                    account=_fit(signal.get("account") or "", 512),
                    segment=_fit(signal.get("segment") or "", 64),
                    industry=_fit(signal.get("industry") or "", 64),
                    competitor=_fit(signal.get("competitor"), 128) or None,
                    stage=_fit(signal.get("stage"), 64) or None,
                    primary_reason=_fit(signal["primary_reason"], 64),
                    secondary_reasons=json.dumps(signal.get("secondary_reasons") or []),
                    summary=signal.get("summary") or "",
                    evidence=json.dumps(signal.get("evidence") or []),
                    risk_signals=json.dumps(signal.get("risk_signals") or []),
                    amount=_bounded_amount(signal.get("amount")),
                    close_date=_fit(signal.get("close_date") or "", 32),
                    embedding_json=json.dumps(vector),
                    created_at=created_at,
                )
                session.merge(row)
            session.commit()
        if self.engine.dialect.name == "postgresql":
            self._write_vectors(signals, vectors)
        return len(signals)

    def close(self) -> None:
        try:
            self.engine.dispose()
        except Exception:
            logger.warning("risk-signal store dispose failed", exc_info=True)
        closer = getattr(self.embeddings, "close", None)
        if closer is None:
            return
        try:
            closer()
        except Exception:
            logger.warning("embeddings client close failed", exc_info=True)

    def _write_vectors(self, signals: list[dict], vectors: list[list[float]]) -> None:
        statement = text(
            "UPDATE risk_signals SET embedding = CAST(:embedding AS vector) WHERE id = :id"
        )
        with self.engine.begin() as connection:
            for signal, vector in zip(signals, vectors, strict=True):
                connection.execute(
                    statement,
                    {"id": signal["id"], "embedding": json.dumps(vector)},
                )

    def count(self) -> int:
        with Session(self.engine) as session:
            total = session.scalar(select(func.count()).select_from(RiskSignalRow))
            return int(total or 0)

    def query(
        self,
        *,
        text_query: str,
        segment: str | None = None,
        competitor: str | None = None,
        stage: str | None = None,
        limit: int = 5,
    ) -> list[dict]:
        """Rank stored loss reasons. Segment and competitor boost the score."""
        if self.engine.dialect.name == "postgresql":
            try:
                ranked = self._query_pgvector(
                    text_query=text_query,
                    segment=segment,
                    competitor=competitor,
                    stage=stage,
                    limit=limit,
                )
            except Exception:
                ranked = []
            if ranked:
                return ranked
        return self._query_python(
            text_query=text_query,
            segment=segment,
            competitor=competitor,
            stage=stage,
            limit=limit,
        )

    def _rows(self) -> list[SimpleNamespace]:
        with Session(self.engine) as session:
            loaded = []
            statement = select(RiskSignalRow).order_by(RiskSignalRow.created_at.desc()).limit(5000)
            for row in session.scalars(statement).all():
                loaded.append(
                    SimpleNamespace(
                        id=row.id,
                        deal_id=row.deal_id,
                        account=row.account,
                        segment=row.segment,
                        industry=row.industry,
                        competitor=row.competitor,
                        stage=row.stage,
                        primary_reason=row.primary_reason,
                        summary=row.summary,
                        evidence=row.evidence,
                        risk_signals=row.risk_signals,
                        amount=row.amount,
                        close_date=row.close_date,
                        embedding_json=row.embedding_json,
                    )
                )
            return loaded

    def _query_python(
        self,
        *,
        text_query: str,
        segment: str | None,
        competitor: str | None,
        stage: str | None,
        limit: int,
    ) -> list[dict]:
        query_vector = self.embeddings.embed_query(text_query)
        ranked: list[tuple[float, dict]] = []
        for row in self._rows():
            vector = _loads(row.embedding_json, [])
            if not isinstance(vector, list):
                vector = []
            score = cosine(query_vector, vector)
            score += _bonuses(row, segment=segment, competitor=competitor, stage=stage)
            ranked.append((score, _public_row(row, score)))
        ranked.sort(key=lambda item: (-item[0], item[1]["id"]))
        return [item for _, item in ranked[:limit]]

    def _query_pgvector(
        self,
        *,
        text_query: str,
        segment: str | None,
        competitor: str | None,
        stage: str | None,
        limit: int,
    ) -> list[dict]:
        # Pull a wider candidate set from pgvector, then apply the same bonuses
        # the sqlite path uses so the two backends agree on ties.
        query_vector = self.embeddings.embed_query(text_query)
        statement = text(nearest_sql())
        with self.engine.begin() as connection:
            found = connection.execute(
                statement,
                {"query": json.dumps(query_vector), "limit": max(limit * 5, limit)},
            ).all()
        ids = [row[0] for row in found]
        if not ids:
            return []
        by_id = {row.id: row for row in self._rows()}
        ranked: list[tuple[float, dict]] = []
        for identifier in ids:
            row = by_id.get(identifier)
            if row is None:
                continue
            vector = _loads(row.embedding_json, [])
            if not isinstance(vector, list):
                vector = []
            score = cosine(query_vector, vector)
            score += _bonuses(row, segment=segment, competitor=competitor, stage=stage)
            ranked.append((score, _public_row(row, score)))
        ranked.sort(key=lambda item: (-item[0], item[1]["id"]))
        return [item for _, item in ranked[:limit]]


def _bonuses(
    row,
    *,
    segment: str | None,
    competitor: str | None,
    stage: str | None,
) -> float:
    score = 0.0
    if segment and row.segment == segment:
        score += 0.15
    if competitor and row.competitor and row.competitor.lower() == competitor.lower():
        score += 0.15
    if stage and row.stage == stage:
        score += 0.05
    return score


def _public_row(row, score: float) -> dict:
    return {
        "id": row.id,
        "deal_id": row.deal_id,
        "account": row.account,
        "segment": row.segment,
        "industry": row.industry,
        "competitor": row.competitor,
        "stage": row.stage,
        "primary_reason": row.primary_reason,
        "summary": row.summary,
        "evidence": _loads(row.evidence, []),
        "risk_signals": _loads(row.risk_signals, []),
        "amount": row.amount,
        "close_date": row.close_date,
        "similarity": round(score, 4),
    }


def _bounded_amount(value: object) -> int:
    try:
        number = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(-_BIGINT_MAX, min(_BIGINT_MAX, number))


def _fit(value: object, limit: int) -> str:
    text_value = "" if value is None else str(value)
    return text_value[:limit]


def _loads(value: object, default: object) -> object:
    if not isinstance(value, str) or not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def _embed_text(signal: dict) -> str:
    parts = [
        signal.get("summary") or "",
        " ".join(signal.get("evidence") or []),
        " ".join(signal.get("risk_signals") or []),
        signal.get("primary_reason") or "",
        signal.get("competitor") or "",
        signal.get("segment") or "",
        signal.get("stage") or "",
    ]
    return " ".join(part for part in parts if part)
