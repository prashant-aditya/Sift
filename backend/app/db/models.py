"""SQLAlchemy models for persistent research sessions and cached source data."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import Uuid as SAUuid
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator[datetime]):
    """A timestamp that is always UTC with its offset, on every database.

    SQLite drops the offset, so its values came back without a time zone and
    the API sent them as ``2026-12-20T22:22:59``, which browsers read as
    local time (hours off outside UTC). Values are stored as UTC and always
    loaded as UTC-aware; naive values are taken to be UTC already.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(
        self, value: Optional[datetime], dialect: Dialect
    ) -> Optional[datetime]:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(
        self, value: Optional[datetime], dialect: Dialect
    ) -> Optional[datetime]:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


DEFAULT_SESSION_NAME = "Untitled session"
_SESSION_TITLE_MAX = 80


def session_title_from_query(query: str) -> str:
    """A session title from its first question: whitespace collapsed,
    cut at a word boundary to 80 characters."""
    text = " ".join(str(query or "").split())
    if not text:
        return DEFAULT_SESSION_NAME
    if len(text) <= _SESSION_TITLE_MAX:
        return text
    cut = text[: _SESSION_TITLE_MAX - 1]
    if " " in cut[40:]:
        cut = cut[: cut.rindex(" ")]
    return cut.rstrip(" ,;:-") + "\u2026"


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[SAUuid] = mapped_column(SAUuid(as_uuid=True), primary_key=True)
    external_id: Mapped[Optional[str]] = mapped_column(
        String(255), unique=True, index=True
    )
    # From the access token's email claim; shown to people a session is shared with.
    email: Mapped[Optional[str]] = mapped_column(String(320), nullable=True)

    sessions: Mapped[list["ResearchSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class ResearchSession(Base, TimestampMixin):
    __tablename__ = "research_sessions"

    id: Mapped[SAUuid] = mapped_column(SAUuid(as_uuid=True), primary_key=True)
    user_id: Mapped[Optional[SAUuid]] = mapped_column(
        SAUuid(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True
    )

    name: Mapped[str] = mapped_column(
        String(255), default=DEFAULT_SESSION_NAME, nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(32), default="active", index=True, nullable=False
    )
    archived_at: Mapped[Optional[datetime]] = mapped_column(
        UTCDateTime(), nullable=True
    )
    # Where a session came from, e.g. "scheduled" (Sprint 10) or "proactive".
    tags: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    schedule_id: Mapped[Optional[SAUuid]] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("research_schedules.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    turns: Mapped[list["ResearchTurn"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="ResearchTurn.created_at",
    )
    user: Mapped[Optional[User]] = relationship(back_populates="sessions")


class ResearchTurn(Base, TimestampMixin):
    __tablename__ = "research_turns"

    id: Mapped[SAUuid] = mapped_column(SAUuid(as_uuid=True), primary_key=True)
    session_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("research_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    query: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, default="", nullable=False)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    compressed_context: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    session: Mapped[ResearchSession] = relationship(back_populates="turns")

    __table_args__ = (
        Index("ix_research_turns_session_created", "session_id", "created_at"),
    )


class SourceCache(Base, TimestampMixin):
    __tablename__ = "source_cache"

    id: Mapped[SAUuid] = mapped_column(SAUuid(as_uuid=True), primary_key=True)

    query_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)

    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    __table_args__ = (
        Index("ux_source_cache_query_source", "query_hash", "source_name", unique=True),
    )


# ---------------------------------------------------------------------------
# Knowledge graph (Phase 3)
# ---------------------------------------------------------------------------


class KnowledgeEntity(Base, TimestampMixin):
    """A named thing in one user's knowledge graph (``name`` is normalized)."""

    __tablename__ = "knowledge_entities"

    id: Mapped[SAUuid] = mapped_column(SAUuid(as_uuid=True), primary_key=True)
    user_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    type: Mapped[str] = mapped_column(String(32), default="concept", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # JSON rather than Postgres ARRAY so SQLite works in development.
    aliases: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    mention_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    first_seen: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=_utcnow, nullable=False
    )
    last_seen: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=_utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("user_id", "name", name="ux_knowledge_entities_user_name"),
    )


class KnowledgeRelationship(Base, TimestampMixin):
    """A typed edge between two entities, recorded per research session."""

    __tablename__ = "knowledge_relationships"

    id: Mapped[SAUuid] = mapped_column(SAUuid(as_uuid=True), primary_key=True)
    user_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    source_entity_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("knowledge_entities.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    target_entity_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("knowledge_entities.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    context: Mapped[str] = mapped_column(Text, default="", nullable=False)
    session_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("research_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    confidence: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)


class KnowledgeEntitySession(Base):
    """Which research sessions mentioned an entity (for session graphs)."""

    __tablename__ = "knowledge_entity_sessions"

    entity_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("knowledge_entities.id", ondelete="CASCADE"),
        primary_key=True,
    )
    session_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("research_sessions.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=_utcnow, nullable=False
    )


# ---------------------------------------------------------------------------
# Sprint 10: scheduled research, notifications, collaboration
# ---------------------------------------------------------------------------

SCHEDULE_FREQUENCIES = ("daily", "weekly")
SHARE_ROLES = ("viewer", "editor")


class ResearchSchedule(Base, TimestampMixin):
    """A recurring research briefing: one research run per topic."""

    __tablename__ = "research_schedules"

    id: Mapped[SAUuid] = mapped_column(SAUuid(as_uuid=True), primary_key=True)
    user_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    # "{topic}" in the template is replaced by each topic; without it the
    # topic is appended.
    query_template: Mapped[str] = mapped_column(Text, nullable=False)
    topics: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    frequency: Mapped[str] = mapped_column(String(16), default="daily", nullable=False)
    sources: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    depth: Mapped[str] = mapped_column(String(16), default="standard", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_run: Mapped[Optional[datetime]] = mapped_column(UTCDateTime(), nullable=True)
    # {topic: [source urls]} from the previous run, to report what's new.
    last_results: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )


class Notification(Base, TimestampMixin):
    __tablename__ = "notifications"

    id: Mapped[SAUuid] = mapped_column(SAUuid(as_uuid=True), primary_key=True)
    user_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # knowledge_update | proactive_research | contradiction_found
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    session_id: Mapped[Optional[SAUuid]] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("research_sessions.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Proactive suggestions (Sprint 13) link here.
    suggestion_id: Mapped[Optional[SAUuid]] = mapped_column(
        SAUuid(as_uuid=True), nullable=True
    )
    suggestion_query: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    __table_args__ = (Index("ix_notifications_user_created", "user_id", "created_at"),)


class SessionCollaborator(Base, TimestampMixin):
    """Someone other than the owner with access to a session."""

    __tablename__ = "session_collaborators"

    session_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("research_sessions.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # viewer | editor


class SessionShareLink(Base, TimestampMixin):
    """A link that grants a role on a session to whoever opens it."""

    __tablename__ = "session_share_links"

    id: Mapped[SAUuid] = mapped_column(SAUuid(as_uuid=True), primary_key=True)
    session_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("research_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    token: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_by: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime(), nullable=True)


class AgentTrace(Base, TimestampMixin):
    """One agent's reasoning for one answer (CP-4.5.1): every step it took,
    why, what came back and how its confidence changed."""

    __tablename__ = "agent_traces"

    id: Mapped[SAUuid] = mapped_column(SAUuid(as_uuid=True), primary_key=True)
    session_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("research_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    turn_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("research_turns.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    # coordinator | academic | practitioner | factcheck
    agent_type: Mapped[str] = mapped_column(String(32), nullable=False)
    iterations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    total_iterations: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    final_confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    tools_used: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    # Routing decision (coordinator), findings and errors (specialists).
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class ResearchSuggestion(Base, TimestampMixin):
    """Research the proactive agent suggests from a user's knowledge graph
    (CP-4.6.1): a gap, stale knowledge, an unfinished comparison or a
    trending topic. ``dedupe_key`` stops the same idea from coming back after
    it was run or dismissed."""

    __tablename__ = "research_suggestions"

    id: Mapped[SAUuid] = mapped_column(SAUuid(as_uuid=True), primary_key=True)
    user_id: Mapped[SAUuid] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # knowledge_gap | stale_knowledge | incomplete_comparison | trending
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    reasoning: Mapped[str] = mapped_column(Text, default="", nullable=False)
    suggested_query: Mapped[str] = mapped_column(Text, nullable=False)
    # pending | executed | dismissed | expired
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(255), nullable=False)
    # Order within the analysis run that created it (0 = most useful).
    rank: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Entity names, and the story behind a trending suggestion.
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    # The session that running the suggestion created.
    session_id: Mapped[Optional[SAUuid]] = mapped_column(
        SAUuid(as_uuid=True),
        ForeignKey("research_sessions.id", ondelete="SET NULL"),
        nullable=True,
    )
    executed_at: Mapped[Optional[datetime]] = mapped_column(
        UTCDateTime(), nullable=True
    )

    __table_args__ = (
        UniqueConstraint(
            "user_id", "dedupe_key", name="ux_research_suggestions_user_key"
        ),
        Index("ix_research_suggestions_user_status", "user_id", "status"),
    )
