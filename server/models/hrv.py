# server/models/hrv.py

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from modules.db import Base


class Participant(Base):
    __tablename__ = "participants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    participant_code: Mapped[str] = mapped_column(String, unique=True, index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    hrv_readings: Mapped[list["HRVReading"]] = relationship(
        "HRVReading",
        back_populates="participant",
    )
    conversations: Mapped[list["Conversation"]] = relationship(
        "Conversation",
        back_populates="participant",
        cascade="all, delete-orphan",
    )


class HRVReading(Base):
    __tablename__ = "hrv_readings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    participant_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("participants.id"),
        nullable=False,
    )

    recorded_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    rmssd: Mapped[float | None] = mapped_column(Float, nullable=True)
    coverage: Mapped[float | None] = mapped_column(Float, nullable=True)
    low_frequency: Mapped[float | None] = mapped_column(Float, nullable=True)
    high_frequency: Mapped[float | None] = mapped_column(Float, nullable=True)

    source: Mapped[str] = mapped_column(String, default="csv_upload")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    participant: Mapped["Participant"] = relationship(
        "Participant",
        back_populates="hrv_readings",
    )


class Conversation(Base):
    """Multi-turn chat thread owned by one participant (Phase 4)."""

    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    participant_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("participants.id"),
        nullable=False,
        index=True,
    )
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    participant: Mapped["Participant"] = relationship(
        "Participant",
        back_populates="conversations",
    )
    messages: Mapped[list["ConversationMessage"]] = relationship(
        "ConversationMessage",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="ConversationMessage.id",
    )


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    conversation_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("conversations.id"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # user | assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # JSON-encoded list[str] when role=assistant; unused for user.
    tools_used_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    conversation: Mapped["Conversation"] = relationship(
        "Conversation",
        back_populates="messages",
    )

    def tools_used(self) -> list[str]:
        if not self.tools_used_json:
            return []
        import json

        try:
            raw: Any = json.loads(self.tools_used_json)
        except json.JSONDecodeError:
            return []
        if not isinstance(raw, list):
            return []
        return [str(x) for x in raw]