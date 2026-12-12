from datetime import datetime, timezone
from typing import Any, Literal, Optional

from sqlalchemy import JSON, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, and_, or_
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


RacingEventEligibility = Literal["driver", "verified_member", "sim_shepherd"]
SEATED_ENTRY_STATUSES = ("registered", "confirmed")


def racing_time_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    # SQLite drops timezone information from datetime columns. New event times are stored in UTC.
    return value.replace(tzinfo=timezone.utc) if value.utcoffset() is None else value.astimezone(timezone.utc)


class RacingEvent(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "racing_events"

    slug: Mapped[str] = mapped_column(String(140), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    championship_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    # acc | lmu | iracing | multi
    simulator: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    track_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    car_class: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    # draft | scheduled | upcoming | registration_open | live | completed | cancelled
    status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False, index=True)
    eligibility: Mapped[RacingEventEligibility] = mapped_column(
        String(32),
        CheckConstraint(
            "eligibility IN ('driver', 'verified_member', 'sim_shepherd')",
            name="ck_racing_events_eligibility",
        ),
        server_default="driver",
        nullable=False,
    )

    starts_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    registration_opens_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    registration_closes_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    max_entries: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    briefing_markdown: Mapped[str] = mapped_column(Text, default="", nullable=False)
    schedule_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    banner_media_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True
    )
    is_featured: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)

    entries: Mapped[list["EventEntry"]] = relationship(back_populates="event", cascade="all, delete-orphan")
    results: Mapped[list["RaceResult"]] = relationship(back_populates="event", cascade="all, delete-orphan")

    def effective_status_at(self, now: datetime) -> str:
        if self.status != "scheduled":
            return self.status

        opens_at = racing_time_utc(self.registration_opens_at)
        closes_at = racing_time_utc(self.registration_closes_at)
        starts_at = racing_time_utc(self.starts_at)
        ends_at = racing_time_utc(self.ends_at)
        if ends_at is not None and now >= ends_at:
            return "completed"
        if starts_at is not None and now >= starts_at:
            return "live"
        if opens_at is not None and closes_at is not None and opens_at <= now < closes_at:
            return "registration_open"
        return "upcoming"

    @classmethod
    def active_at(cls, now: datetime):
        return or_(
            cls.status.in_(["upcoming", "registration_open", "live"]),
            and_(cls.status == "scheduled", cls.ends_at > now),
        )

    @classmethod
    def completed_by(cls, now: datetime):
        return or_(cls.status == "completed", and_(cls.status == "scheduled", cls.ends_at <= now))


class EventEntry(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "event_entries"

    event_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("racing_events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    driver_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("driver_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    car_number: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    car_model: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    team_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    # registered | confirmed | waitlist | withdrawn
    status: Mapped[str] = mapped_column(String(32), default="registered", nullable=False)

    event: Mapped[RacingEvent] = relationship(back_populates="entries")


class RaceResult(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "race_results"

    event_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("racing_events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    driver_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("driver_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    laps_completed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    best_lap_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    total_time_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    points_awarded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # finished | dnf | dsq | dns
    status_flag: Mapped[str] = mapped_column(String(16), default="finished", nullable=False)
    verified_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    event: Mapped[RacingEvent] = relationship(back_populates="results")


class ChampionshipStanding(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "championship_standings"

    championship_name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    simulator: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    season_label: Mapped[str] = mapped_column(String(64), nullable=False)
    driver_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("driver_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    points: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    races_started: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    wins: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    podiums: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
