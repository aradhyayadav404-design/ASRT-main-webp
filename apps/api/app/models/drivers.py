from datetime import datetime
from typing import Any, Optional

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class DriverProfile(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "driver_profiles"

    user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), unique=True, nullable=True
    )
    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    racing_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    real_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    show_real_name_publicly: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    bio: Mapped[str] = mapped_column(Text, default="", nullable=False)
    country_code: Mapped[str] = mapped_column(String(8), default="", nullable=False)
    show_country_publicly: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    car_number: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)

    # Onboarding & Self-Declared Racing Background
    # not_started | in_progress | completed
    onboarding_status: Mapped[str] = mapped_column(
        String(32), default="not_started", nullable=False, index=True
    )
    onboarding_step: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    experience_level: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    preferred_classes_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    social_links_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict, nullable=False)
    achievements_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)

    # Privacy, Display Consent & Admin Approval
    is_public: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    show_stats_publicly: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    profile_display_consent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    stats_display_consent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    consent_recorded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # pending | approved | changes_requested | rejected
    approval_status: Mapped[str] = mapped_column(
        String(32), default="pending", nullable=False, index=True
    )
    approval_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    approved_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Visibility & team membership
    is_featured: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    featured_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_sim_shepherd: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    sim_shepherd_role: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)

    # Verified Steam Identity & Official Public Profile Import (never fabricated)
    steam_id_64: Mapped[Optional[str]] = mapped_column(String(32), unique=True, nullable=True, index=True)
    steam_reconnect_hash: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True, index=True)
    steam_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    steam_profile_url: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    steam_display_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    steam_avatar_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    steam_profile_imported_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # steam_openid | steam_web_api | simulated_local_test | ""
    steam_import_source: Mapped[str] = mapped_column(String(64), default="", nullable=False)

    # Optional Discord Link
    discord_user_id: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True, index=True)
    discord_username: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    discord_avatar_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    discord_linked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    discord_server_member_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    discord_membership_issue: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    discord_server_verified_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    discord_notify_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    share_discord_with_members: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    share_steam_with_members: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Media — original photograph preserved; approved AI portrait shown only after explicit consent
    avatar_media_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True
    )
    avatar_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    approved_portrait_media_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True
    )
    approved_portrait_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)

    simulators: Mapped[list["DriverSimulatorProfile"]] = relationship(
        back_populates="driver",
        cascade="all, delete-orphan",
    )
    portrait_jobs: Mapped[list["DriverPortraitJob"]] = relationship(
        back_populates="driver",
        cascade="all, delete-orphan",
    )
    team_requests: Mapped[list["TeamMembershipRequest"]] = relationship(
        back_populates="driver",
        cascade="all, delete-orphan",
    )
    notifications: Mapped[list["DriverNotification"]] = relationship(
        back_populates="driver",
        cascade="all, delete-orphan",
    )


class DriverSimulatorProfile(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Explicitly separates verified simulator credentials/stats from self-declared entries."""

    __tablename__ = "driver_simulator_profiles"

    driver_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("driver_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # acc | lmu | iracing | ac | custom admin-supported simulator keys
    simulator: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    in_game_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    primary_class: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    # provider_verified | admin_verified | self_declared | unavailable
    verification_status: Mapped[str] = mapped_column(
        String(32), default="self_declared", nullable=False, index=True
    )
    verification_source: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    ownership_detected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    # Nullable integers: None = private / unavailable (NEVER fake 0 hours!)
    lifetime_minutes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    recent_2w_minutes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    last_played_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    current_playing: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    # Activity/community tags such as ["no_hesi"] strictly under Assetto Corsa ("ac")
    activity_tags_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    # never | synced | private_or_unavailable | error
    sync_status: Mapped[str] = mapped_column(String(32), default="never", nullable=False, index=True)
    last_sync_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    manually_reviewed_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    manually_reviewed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    stats_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    driver: Mapped[DriverProfile] = relationship(back_populates="simulators")


class DriverProviderSyncJob(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Audit & rate-limit history for external provider synchronisation (Steam library, iRacing, Discord)."""

    __tablename__ = "driver_provider_sync_jobs"

    driver_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("driver_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # steam_library | iracing | discord
    provider: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    # scheduled | driver_manual | login | admin
    triggered_by: Mapped[str] = mapped_column(String(32), default="driver_manual", nullable=False)
    # synced | private_or_unavailable | not_configured | error
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    games_detected: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class DriverPortraitJob(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Modular AI driver portrait pipeline with non-destructive original photo preservation and explicit driver approval."""

    __tablename__ = "driver_portrait_jobs"

    driver_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("driver_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_media_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("media_assets.id", ondelete="RESTRICT"), nullable=False
    )
    generated_media_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True
    )
    suit_design_key: Mapped[str] = mapped_column(String(80), default="asrt_standard_red", nullable=False)
    provider_name: Mapped[str] = mapped_column(String(80), default="disabled", nullable=False)
    # queued | processing | preview_ready | approved | rejected | failed
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False, index=True)
    driver_approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approved_by_driver_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    driver: Mapped[DriverProfile] = relationship(back_populates="portrait_jobs")


class TeamMembershipRequest(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Driver applications to join Sim Shepherds (reviewed by authorised admins with audit logging)."""

    __tablename__ = "team_membership_requests"

    driver_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("driver_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    team_name: Mapped[str] = mapped_column(String(120), default="Sim Shepherds", nullable=False)
    requested_simulators_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    preferred_role: Mapped[str] = mapped_column(String(80), default="Driver", nullable=False)
    motivation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # pending | approved | rejected | withdrawn
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False, index=True)
    reviewed_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    review_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    driver: Mapped[DriverProfile] = relationship(back_populates="team_requests")


class DriverNotification(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """In-platform notifications for drivers (onboarding, team approvals, racing, security)."""

    __tablename__ = "driver_notifications"

    driver_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("driver_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # system | onboarding | team | racing | security | admin
    category: Mapped[str] = mapped_column(String(32), default="system", nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    link_href: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    driver: Mapped[DriverProfile] = relationship(back_populates="notifications")
