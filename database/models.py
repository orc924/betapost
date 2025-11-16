import uuid
from datetime import datetime
from sqlalchemy import Column, String, Integer, Boolean, ForeignKey, DateTime, CheckConstraint, UniqueConstraint, Text
from sqlalchemy.dialects.postgresql import UUID, ARRAY, JSONB
from sqlalchemy.orm import relationship
from database.db import Base


class Account(Base):
    __tablename__ = "accounts"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    discord_guild_id = Column(Text, nullable=True, index=True)
    username = Column(Text, nullable=False, index=True)
    uploadpost_profile_name = Column(Text, nullable=True)
    kpi_limit = Column(Integer, nullable=False, default=10)
    instant_folder_id = Column(Text, nullable=True)
    scheduled_folder_id = Column(Text, nullable=True)
    posted_folder_id = Column(Text, nullable=True)
    platforms = Column(ARRAY(Text), nullable=False, default=list)
    caption_cta = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime.utcnow)
    
    __table_args__ = (
        UniqueConstraint("discord_guild_id", "username", name="unique_guild_username"),
    )
    
    scheduled_posts = relationship("ScheduledPost", back_populates="account", cascade="all, delete-orphan")
    posting_history = relationship("PostingHistory", back_populates="account", cascade="all, delete-orphan")
    rolling_metrics = relationship("RollingMetric", back_populates="account", cascade="all, delete-orphan")


class ScheduledPost(Base):
    __tablename__ = "scheduled_posts"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    drive_file_id = Column(Text, nullable=False, index=True)
    filename = Column(Text, nullable=False)
    scheduled_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime.utcnow)
    posted_at = Column(DateTime(timezone=True), nullable=True)
    processing_started_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(Text, nullable=False, default="pending")
    platforms = Column(ARRAY(Text), nullable=False, default=list)
    post_metadata = Column(JSONB, nullable=True, default=dict)
    
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'processing', 'posted', 'partial', 'failed', 'cancelled')",
            name="check_status_valid"
        ),
        UniqueConstraint("account_id", "drive_file_id", name="unique_account_file"),
    )
    
    account = relationship("Account", back_populates="scheduled_posts")
    posting_history = relationship("PostingHistory", back_populates="scheduled_post")


class PostingHistory(Base):
    __tablename__ = "posting_history"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    scheduled_post_id = Column(UUID(as_uuid=True), ForeignKey("scheduled_posts.id", ondelete="SET NULL"), nullable=True, index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    timestamp = Column(DateTime(timezone=True), nullable=False, default=datetime.utcnow)
    video_filename = Column(Text, nullable=False)
    drive_file_id = Column(Text, nullable=False)
    platforms = Column(ARRAY(Text), nullable=False, default=list)
    success = Column(Boolean, nullable=False, default=False)
    response = Column(JSONB, nullable=True, default=dict)
    
    account = relationship("Account", back_populates="posting_history")
    scheduled_post = relationship("ScheduledPost", back_populates="posting_history")


class RollingMetric(Base):
    __tablename__ = "rolling_metrics"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    platform = Column(Text, nullable=False)
    posted_at = Column(DateTime(timezone=True), nullable=False)
    
    __table_args__ = (
        UniqueConstraint("account_id", "platform", "posted_at", name="unique_account_platform_posted_at"),
    )
    
    account = relationship("Account", back_populates="rolling_metrics")


class PlatformUploadAttempt(Base):
    """
    Advanced tracking table for per-platform upload attempts.
    Enables smart retry logic and complete audit trail.
    """
    __tablename__ = "platform_upload_attempts"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    scheduled_post_id = Column(UUID(as_uuid=True), ForeignKey("scheduled_posts.id", ondelete="SET NULL"), nullable=True, index=True)
    drive_file_id = Column(Text, nullable=False, index=True)
    filename = Column(Text, nullable=False)
    upload_date = Column(DateTime(timezone=True), nullable=False, index=True)
    platform = Column(Text, nullable=False, index=True)
    attempt_number = Column(Integer, nullable=False, default=1)
    timestamp = Column(DateTime(timezone=True), nullable=False, default=datetime.utcnow)
    success = Column(Boolean, nullable=False, default=False)
    error_reason = Column(Text, nullable=True)
    post_url = Column(Text, nullable=True)
    post_id = Column(Text, nullable=True)
    response_data = Column(JSONB, nullable=True, default=dict)
    
    __table_args__ = (
        CheckConstraint(
            "platform IN ('tiktok', 'youtube', 'instagram', 'x', 'threads')",
            name="check_platform_valid"
        ),
    )
    
    account = relationship("Account")
    scheduled_post = relationship("ScheduledPost")
