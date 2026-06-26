"""Sentiment data models - news, forum posts, research reports."""

from __future__ import annotations

from datetime import datetime
from sqlalchemy import String, Text, Integer, DateTime, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class NewsArticle(Base):
    """Financial news articles from various sources."""
    __tablename__ = "news_articles"
    __table_args__ = (
        UniqueConstraint("source", "source_id", name="uq_news_source_id"),
        Index("idx_news_publish_time", "publish_time"),
        Index("idx_news_source", "source"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)  # eastmoney/sina/ifeng/ths
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)  # 原始文章ID
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    content: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(String(512))
    author: Mapped[str | None] = mapped_column(String(128))
    publish_time: Mapped[datetime | None] = mapped_column(DateTime)
    category: Mapped[str | None] = mapped_column(String(64))  # 财经/个股/宏观/行业
    related_stocks: Mapped[str | None] = mapped_column(Text)  # JSON list of stock codes
    tags: Mapped[str | None] = mapped_column(Text)  # JSON list of tags
    view_count: Mapped[int | None] = mapped_column(Integer)
    comment_count: Mapped[int | None] = mapped_column(Integer)
    crawled_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class ForumPost(Base):
    """Forum posts from stock communities (股吧, 雪球 etc)."""
    __tablename__ = "forum_posts"
    __table_args__ = (
        UniqueConstraint("source", "source_id", name="uq_forum_source_id"),
        Index("idx_forum_publish_time", "publish_time"),
        Index("idx_forum_stock_code", "stock_code"),
        Index("idx_forum_source", "source"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)  # guba/xueqiu
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    stock_code: Mapped[str | None] = mapped_column(String(16))  # 关联股票代码
    title: Mapped[str | None] = mapped_column(String(512))
    content: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(String(512))
    author: Mapped[str | None] = mapped_column(String(128))
    author_id: Mapped[str | None] = mapped_column(String(64))
    publish_time: Mapped[datetime | None] = mapped_column(DateTime)
    view_count: Mapped[int | None] = mapped_column(Integer)
    comment_count: Mapped[int | None] = mapped_column(Integer)
    like_count: Mapped[int | None] = mapped_column(Integer)
    is_hot: Mapped[bool | None] = mapped_column(default=False)
    crawled_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class ResearchReport(Base):
    """Research reports summaries from brokerages."""
    __tablename__ = "research_reports"
    __table_args__ = (
        UniqueConstraint("source", "source_id", name="uq_report_source_id"),
        Index("idx_report_publish_time", "publish_time"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)  # ths/eastmoney
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(String(512))
    institution: Mapped[str | None] = mapped_column(String(128))  # 券商/机构名称
    analyst: Mapped[str | None] = mapped_column(String(128))
    rating: Mapped[str | None] = mapped_column(String(32))  # 买入/增持/中性/减持/卖出
    target_price: Mapped[str | None] = mapped_column(String(32))
    related_stocks: Mapped[str | None] = mapped_column(Text)  # JSON list
    industry: Mapped[str | None] = mapped_column(String(64))
    publish_time: Mapped[datetime | None] = mapped_column(DateTime)
    crawled_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class StockClassification(Base):
    """Stock classification table - major and minor categories."""
    __tablename__ = "stock_classification"
    __table_args__ = (
        UniqueConstraint("code", name="uq_classification_code"),
        Index("idx_class_major", "major_category"),
        Index("idx_class_minor", "minor_category"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    major_category: Mapped[str] = mapped_column(String(32), nullable=False)  # 大类: 计算机、消费、房地产...
    minor_category: Mapped[str] = mapped_column(String(32), nullable=False)  # 小类: 芯片、白酒、绿电...
    sw_industry: Mapped[str | None] = mapped_column(String(64))  # 申万行业分类
    concepts: Mapped[str | None] = mapped_column(Text)  # JSON list of concept plates
    classification_reason: Mapped[str | None] = mapped_column(Text)  # 分类依据
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
