"""SQLAlchemy models. Run create_all() on startup for the POC — swap for Alembic later."""
import uuid
from datetime import datetime
from sqlalchemy import String, Float, DateTime, ForeignKey, JSON, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


class Session(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    salesperson_name: Mapped[str] = mapped_column(String, nullable=True)
    product_id: Mapped[str] = mapped_column(String)  # pitch topic / product name entered by the user
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    raw_media_url: Mapped[str] = mapped_column(String, nullable=True)  # object store path, set at session end

    transcript_events: Mapped[list["TranscriptEvent"]] = relationship(back_populates="session")
    transcript_words: Mapped[list["TranscriptWord"]] = relationship(back_populates="session")
    facial_metrics: Mapped[list["FacialMetric"]] = relationship(back_populates="session")
    keyword_hits: Mapped[list["KeywordHit"]] = relationship(back_populates="session")
    accuracy_checks: Mapped[list["AccuracyCheck"]] = relationship(back_populates="session")
    context: Mapped["SessionContext"] = relationship(back_populates="session", uselist=False)


class SessionContext(Base):
    __tablename__ = "session_contexts"
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"), primary_key=True)
    salesperson_role: Mapped[str] = mapped_column(String, nullable=True)
    pitch_goal: Mapped[str] = mapped_column(String, nullable=True)

    session: Mapped["Session"] = relationship(back_populates="context")


class TranscriptEvent(Base):
    __tablename__ = "transcript_events"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"))
    text: Mapped[str] = mapped_column(String)
    is_final: Mapped[bool] = mapped_column(default=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=True)  # Deepgram's own confidence
    ts_offset_ms: Mapped[int] = mapped_column()  # ms from session start

    session: Mapped["Session"] = relationship(back_populates="transcript_events")


class TranscriptWord(Base):
    __tablename__ = "transcript_words"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"), index=True)
    word: Mapped[str] = mapped_column(String)
    start_ms: Mapped[int] = mapped_column()
    end_ms: Mapped[int] = mapped_column()
    confidence: Mapped[float] = mapped_column(Float, nullable=True)

    session: Mapped["Session"] = relationship(back_populates="transcript_words")


class FacialMetric(Base):
    __tablename__ = "facial_metrics"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"))
    ts_offset_ms: Mapped[int] = mapped_column()
    engagement_score: Mapped[float] = mapped_column(Float, nullable=True)
    expressiveness_score: Mapped[float] = mapped_column(Float, nullable=True)
    gaze_proxy_score: Mapped[float] = mapped_column(Float, nullable=True)
    raw: Mapped[dict] = mapped_column(JSON, nullable=True)  # full landmark-derived payload

    session: Mapped["Session"] = relationship(back_populates="facial_metrics")


class KeywordHit(Base):
    __tablename__ = "keyword_hits"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"))
    keyword: Mapped[str] = mapped_column(String)
    ts_offset_ms: Mapped[int] = mapped_column()
    context: Mapped[str] = mapped_column(String, nullable=True)  # surrounding transcript snippet

    session: Mapped["Session"] = relationship(back_populates="keyword_hits")


class AccuracyCheck(Base):
    __tablename__ = "accuracy_checks"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"))
    window_start_ms: Mapped[int] = mapped_column()
    window_end_ms: Mapped[int] = mapped_column()
    accuracy_score: Mapped[float] = mapped_column(Float, nullable=True)  # 0-100, from LLM judgment
    notes: Mapped[str] = mapped_column(String, nullable=True)  # LLM's reasoning / flagged claims

    session: Mapped["Session"] = relationship(back_populates="accuracy_checks")


engine = create_async_engine(settings.database_url, echo=False)
async_session_maker = async_sessionmaker(engine, expire_on_commit=False)


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
