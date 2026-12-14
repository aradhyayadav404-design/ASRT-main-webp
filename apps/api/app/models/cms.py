from datetime import datetime
from typing import Any, Optional

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class StudioRevision(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "studio_revisions"

    resource: Mapped[str] = mapped_column(String(100), index=True)
    stage: Mapped[str] = mapped_column(String(16))
    content: Mapped[dict[str, Any]] = mapped_column(JSON)
    author_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class MediaAsset(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "media_assets"

    # Optional durable copy for ephemeral web hosts. Never fetch the bytes in media lists.
    payload: Mapped[Optional[bytes]] = mapped_column(LargeBinary, deferred=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    width: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    height: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    storage_path: Mapped[str] = mapped_column(String(512), nullable=False)
    public_url: Mapped[str] = mapped_column(String(512), nullable=False)
    folder: Mapped[str] = mapped_column(String(120), default="general", nullable=False, index=True)
    alt_text: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    is_original_preserved: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_temporary_placeholder: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    parent_asset_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True
    )
    uploaded_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class BrandSettings(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "brand_settings"

    singleton_key: Mapped[str] = mapped_column(String(32), default="primary", unique=True, nullable=False)
    organization_name: Mapped[str] = mapped_column(String(120), default="ASRT", nullable=False)
    full_name: Mapped[str] = mapped_column(
        String(200), default="ASRT Motorsport & Sim Racing Community", nullable=False
    )
    tagline: Mapped[str] = mapped_column(
        String(255),
        default="Bringing Indian and international sim racers together.",
        nullable=False,
    )
    # Visual theme tokens (editable in Owner Control Centre)
    background_color: Mapped[str] = mapped_column(String(32), default="#07080A", nullable=False)
    surface_color: Mapped[str] = mapped_column(String(32), default="#101216", nullable=False)
    surface_elevated_color: Mapped[str] = mapped_column(String(32), default="#171A21", nullable=False)
    accent_color: Mapped[str] = mapped_column(String(32), default="#E10600", nullable=False)
    accent_hover_color: Mapped[str] = mapped_column(String(32), default="#FF1E17", nullable=False)
    text_color: Mapped[str] = mapped_column(String(32), default="#F5F7FA", nullable=False)
    muted_text_color: Mapped[str] = mapped_column(String(32), default="#9CA3AF", nullable=False)
    heading_font: Mapped[str] = mapped_column(String(100), default="Barlow Condensed", nullable=False)
    body_font: Mapped[str] = mapped_column(String(100), default="Plus Jakarta Sans", nullable=False)
    mono_font: Mapped[str] = mapped_column(String(100), default="JetBrains Mono", nullable=False)

    logo_media_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True
    )
    logo_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    favicon_media_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True
    )
    discord_invite_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    pit_shop_public_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    copyright_text: Mapped[str] = mapped_column(
        String(255),
        default="ASRT Platform. All logos, media & styling configurable via Owner Control Centre.",
        nullable=False,
    )
    social_links_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    public_contact_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class NavigationItem(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "navigation_items"

    # header | footer_primary | footer_community
    location: Mapped[str] = mapped_column(String(48), default="header", nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    href: Mapped[str] = mapped_column(String(255), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_visible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    open_in_new_tab: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class SitePage(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "site_pages"

    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    meta_description: Mapped[str] = mapped_column(String(320), default="", nullable=False)
    # draft | scheduled | published
    status: Mapped[str] = mapped_column(String(32), default="published", nullable=False)
    scheduled_publish_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    sections: Mapped[list["PageSection"]] = relationship(
        back_populates="page",
        cascade="all, delete-orphan",
        order_by="PageSection.sort_order",
    )
    versions: Mapped[list["PageVersion"]] = relationship(
        back_populates="page",
        cascade="all, delete-orphan",
        order_by="PageVersion.version_number.desc()",
    )


class PageSection(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "page_sections"

    page_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("site_pages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    section_key: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    section_type: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_visible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    content_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    style_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    animation_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    responsive_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    page: Mapped[SitePage] = relationship(back_populates="sections")


class PageVersion(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "page_versions"

    page_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("site_pages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    # draft | published | archived
    status: Mapped[str] = mapped_column(String(32), default="published", nullable=False)
    change_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    page: Mapped[SitePage] = relationship(back_populates="versions")
