import uuid
from datetime import datetime
from sqlalchemy import Column, String, Integer, Boolean, ForeignKey, DateTime, CheckConstraint, UniqueConstraint, Text
from sqlalchemy.dialects.postgresql import UUID, ARRAY, JSONB
from sqlalchemy.orm import relationship
from database.db import Base


class Account(Base):
    __tablename__ = "accounts"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    username = Column(Text, unique=True, nullable=False, index=True)
    kpi_limit = Column(Integer, nullable=False, default=10)
    instant_folder_id = Column(Text, nullable=True)
    scheduled_folder_id = Column(Text, nullable=True)
    posted_folder_id = Column(Text, nullable=True)
    platforms = Column(ARRAY(Text), nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime.utcnow)
    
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
            "status IN ('pending', 'processing', 'posted', 'failed', 'cancelled')",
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
