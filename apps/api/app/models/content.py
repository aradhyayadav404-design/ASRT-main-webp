from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class NewsArticle(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "news_articles"

    slug: Mapped[str] = mapped_column(String(160), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(220), nullable=False)
    excerpt: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    body_markdown: Mapped[str] = mapped_column(Text, default="", nullable=False)
    category: Mapped[str] = mapped_column(String(64), default="Announcement", nullable=False, index=True)
    cover_media_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True
    )
    cover_image_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    video_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    is_featured: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    featured_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # draft | scheduled | published | archived
    status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False, index=True)
    scheduled_publish_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    author_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class NewsletterSubscriber(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Explicit opt-in email subscription (NEVER used for website authentication).
    Supports double opt-in verification, independent category preferences
    (ASRT.co Pit Shop vs ASRT / Discord & Events), and one-click unsubscribe.
    """

    __tablename__ = "newsletter_subscribers"

    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    consent_given: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    consent_timestamp: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    verification_token: Mapped[Optional[str]] = mapped_column(String(128), unique=True, nullable=True)
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    subscribed_pit_shop: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    subscribed_community_events: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    source_path: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    linked_driver_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("driver_profiles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    unsubscribe_token: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    unsubscribed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ContactEnquiry(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "contact_enquiries"

    # general | partnership | collaboration | team
    enquiry_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    sender_name: Mapped[str] = mapped_column(String(120), nullable=False)
    sender_email: Mapped[str] = mapped_column(String(255), nullable=False)
    organization: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    discord_handle: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    # new | reviewed | replied | archived
    status: Mapped[str] = mapped_column(String(32), default="new", nullable=False, index=True)


class PitStopDeal(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """ASRT Pit Stop — Indian sim-racing hardware listings from authorised or approved manual sources only."""

    __tablename__ = "pit_stop_deals"

    slug: Mapped[str] = mapped_column(String(160), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    # steering_wheel | wheelbase | pedals | cockpit | seat | shifter | handbrake | monitor | accessory
    category: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    brand: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    retailer_name: Mapped[str] = mapped_column(String(140), nullable=False)
    price_inr: Mapped[int] = mapped_column(Integer, nullable=False)
    mrp_inr: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # in_stock | low_stock | preorder | out_of_stock | check_retailer
    availability_status: Mapped[str] = mapped_column(String(32), default="check_retailer", nullable=False)
    product_url: Mapped[str] = mapped_column(String(512), nullable=False)
    image_media_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True
    )
    image_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    # manual_approved | partner_feed | affiliate_feed | retailer_api
    source_type: Mapped[str] = mapped_column(String(48), default="manual_approved", nullable=False)
    source_reference: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    last_checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_featured: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    is_published: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
