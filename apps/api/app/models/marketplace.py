"""
ASRT Pit Stop — India-Focused Canonical Product Comparison & Affiliate Marketplace Models.
Never invents live retailers, prices, or affiliate commissions.
"""

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utc_now


class Retailer(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "retailers"

    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    logo_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    website_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    contact_email: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    country_code: Mapped[str] = mapped_column(String(8), default="IN", nullable=False)
    affiliate_program_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    # prospect | pending | approved | paused
    affiliate_status: Mapped[str] = mapped_column(
        String(32), default="prospect", nullable=False, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    is_test_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    disclosure_text: Mapped[str] = mapped_column(String(320), default="", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    integrations: Mapped[list["RetailerIntegration"]] = relationship(
        back_populates="retailer", cascade="all, delete-orphan"
    )
    offers: Mapped[list["RetailerOffer"]] = relationship(
        back_populates="retailer", cascade="all, delete-orphan"
    )


class RetailerIntegration(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "retailer_integrations"

    retailer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("retailers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # manual | json_feed | csv_feed | xml_feed | authorized_api
    adapter_type: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    feed_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    # Fernet-encrypted JSON string of API keys/headers; NEVER returned in plaintext!
    encrypted_credentials: Mapped[str] = mapped_column(Text, default="", nullable=False)
    field_mapping_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict, nullable=False)
    # Optional approved affiliate URL template e.g. "{url}?ref=asrt" or network redirect
    affiliate_url_template: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    affiliate_params_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict, nullable=False)
    sync_interval_minutes: Mapped[int] = mapped_column(Integer, default=360, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Existing integrations stay manual until the owner explicitly enables remote refresh.
    auto_refresh: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # never | success | error
    last_sync_status: Mapped[str] = mapped_column(String(32), default="never", nullable=False)
    last_sync_error: Mapped[str] = mapped_column(Text, default="", nullable=False)

    retailer: Mapped[Retailer] = relationship(back_populates="integrations")


class ProductCategory(Base, TimestampMixin):
    """Overrides for built-in categories and owner-created product groups."""

    __tablename__ = "product_categories"

    key: Mapped[str] = mapped_column(String(48), primary_key=True)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    note: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class CanonicalProduct(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "canonical_products"

    slug: Mapped[str] = mapped_column(String(180), unique=True, nullable=False, index=True)
    brand: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(220), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    model: Mapped[str] = mapped_column(String(140), nullable=False, index=True)
    variant: Mapped[str] = mapped_column(String(140), default="Standard", nullable=False)
    # wheelbase | steering_wheel | pedals | cockpit | seat | shifter | handbrake | monitor | accessory | 3d_printed | bundle
    category: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    canonical_key: Mapped[str] = mapped_column(String(260), unique=True, nullable=False, index=True)
    canonical_identifier: Mapped[Optional[str]] = mapped_column(
        String(120), unique=True, nullable=True, index=True
    )
    specs_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    compatible_accessories_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    image_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    view_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_published: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    is_test_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    sponsored_label: Mapped[str] = mapped_column(String(120), default="", nullable=False)

    offers: Mapped[list["RetailerOffer"]] = relationship(
        back_populates="canonical_product", cascade="all, delete-orphan"
    )


class RetailerOffer(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "retailer_offers"
    __table_args__ = (
        UniqueConstraint("retailer_id", "external_product_id", name="uq_retailer_external_product"),
    )

    canonical_product_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("canonical_products.id", ondelete="SET NULL"), nullable=True, index=True
    )
    retailer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("retailers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    external_product_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    sku: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    gtin: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    model_code: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    retailer_title: Mapped[str] = mapped_column(String(260), nullable=False)
    brand_raw: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    variant_raw: Mapped[str] = mapped_column(String(140), default="", nullable=False)
    category_raw: Mapped[str] = mapped_column(String(64), default="accessory", nullable=False)

    price_inr: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    mrp_inr: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    # in_stock | low_stock | preorder | out_of_stock | check_retailer
    availability_status: Mapped[str] = mapped_column(
        String(32), default="check_retailer", nullable=False, index=True
    )
    shipping_info: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    retailer_product_url: Mapped[str] = mapped_column(String(512), nullable=False)
    affiliate_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    is_affiliate_approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    image_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    image_provenance: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    # authorized_api | partner_feed | csv_import | json_import | xml_import | manual_approved
    source_type: Mapped[str] = mapped_column(String(48), default="manual_approved", nullable=False)
    feed_unavailable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # pending_review | published | paused | broken | expired
    offer_status: Mapped[str] = mapped_column(
        String(32), default="pending_review", nullable=False, index=True
    )
    view_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False, index=True
    )
    is_test_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)

    canonical_product: Mapped[Optional[CanonicalProduct]] = relationship(back_populates="offers")
    retailer: Mapped[Retailer] = relationship(back_populates="offers")


class ProductMatchingReview(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Admin review queue for uncertain / ambiguous product matches (never blindly auto-merged)."""

    __tablename__ = "product_matching_reviews"

    offer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("retailer_offers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    suggested_canonical_product_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("canonical_products.id", ondelete="SET NULL"), nullable=True
    )
    confidence_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    match_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # pending | approved_merge | created_new | rejected
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False, index=True)
    reviewed_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class RetailerImportJob(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "retailer_import_jobs"

    retailer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("retailers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    adapter_type: Mapped[str] = mapped_column(String(32), nullable=False)
    # success | partial | error
    status: Mapped[str] = mapped_column(String(24), default="success", nullable=False, index=True)
    items_processed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    offers_created: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    offers_updated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    queued_for_review: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class AffiliateClickEvent(Base, UUIDPrimaryKeyMixin):
    """Privacy-conscious affiliate redirect click tracking (clicks are NEVER reported as confirmed revenue)."""

    __tablename__ = "affiliate_click_events"

    offer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("retailer_offers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    canonical_product_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("canonical_products.id", ondelete="SET NULL"), nullable=True, index=True
    )
    retailer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("retailers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    destination_url: Mapped[str] = mapped_column(String(512), nullable=False)
    is_affiliate: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    referrer_path: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    clicked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False, index=True
    )


class AffiliateCommissionReport(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Imported retailer/network conversion & commission reconciliation reports."""

    __tablename__ = "affiliate_commission_reports"

    retailer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("retailers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reported_conversions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    confirmed_sales: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reported_commission_inr: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    confirmed_paid_commission_inr: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    source_reference: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    imported_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
