"""Market data models."""

from __future__ import annotations

from datetime import date, datetime
from sqlalchemy import String, Float, BigInteger, Boolean, Date, DateTime, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Stock(Base):
    """Stock basic information."""
    __tablename__ = "stocks"

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    market: Mapped[str | None] = mapped_column(String(8))
    industry: Mapped[str | None] = mapped_column(String(64))
    listed_date: Mapped[date | None] = mapped_column(Date)
    is_st: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime)


class DailyBar(Base):
    """Daily OHLCV bars."""
    __tablename__ = "daily_bars"
    __table_args__ = (
        UniqueConstraint("code", "trade_date", name="uq_daily_code_date"),
        Index("idx_daily_date_code", "trade_date", "code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    open: Mapped[float | None] = mapped_column(Float)
    high: Mapped[float | None] = mapped_column(Float)
    low: Mapped[float | None] = mapped_column(Float)
    close: Mapped[float | None] = mapped_column(Float)
    volume: Mapped[int | None] = mapped_column(BigInteger)
    amount: Mapped[float | None] = mapped_column(Float)
    pct_chg: Mapped[float | None] = mapped_column(Float)
    turnover: Mapped[float | None] = mapped_column(Float)
    amplitude: Mapped[float | None] = mapped_column(Float)


class DailyBasic(Base):
    """Daily valuation metrics."""
    __tablename__ = "daily_basic"
    __table_args__ = (
        UniqueConstraint("code", "trade_date", name="uq_basic_code_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    pe_ttm: Mapped[float | None] = mapped_column(Float)
    pb: Mapped[float | None] = mapped_column(Float)
    ps_ttm: Mapped[float | None] = mapped_column(Float)
    total_mv: Mapped[float | None] = mapped_column(Float)  # total market value (万元)
    circ_mv: Mapped[float | None] = mapped_column(Float)   # circulating market value
    turnover_rate: Mapped[float | None] = mapped_column(Float)
    volume_ratio: Mapped[float | None] = mapped_column(Float)
    dv_ratio: Mapped[float | None] = mapped_column(Float)  # dividend yield


class MoneyFlow(Base):
    """Daily money flow data."""
    __tablename__ = "money_flow"
    __table_args__ = (
        UniqueConstraint("code", "trade_date", name="uq_mf_code_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    buy_sm_amount: Mapped[float | None] = mapped_column(Float)
    sell_sm_amount: Mapped[float | None] = mapped_column(Float)
    buy_md_amount: Mapped[float | None] = mapped_column(Float)
    sell_md_amount: Mapped[float | None] = mapped_column(Float)
    buy_lg_amount: Mapped[float | None] = mapped_column(Float)
    sell_lg_amount: Mapped[float | None] = mapped_column(Float)
    buy_elg_amount: Mapped[float | None] = mapped_column(Float)
    sell_elg_amount: Mapped[float | None] = mapped_column(Float)
    net_mf_amount: Mapped[float | None] = mapped_column(Float)


class FinaIndicator(Base):
    """Financial indicators (quarterly)."""
    __tablename__ = "fina_indicator"
    __table_args__ = (
        UniqueConstraint("code", "end_date", name="uq_fina_code_end"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    ann_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    eps: Mapped[float | None] = mapped_column(Float)
    roe: Mapped[float | None] = mapped_column(Float)
    roe_yearly: Mapped[float | None] = mapped_column(Float)
    grossprofit_margin: Mapped[float | None] = mapped_column(Float)
    netprofit_margin: Mapped[float | None] = mapped_column(Float)
    debt_to_assets: Mapped[float | None] = mapped_column(Float)
    revenue: Mapped[float | None] = mapped_column(Float)
    net_profit: Mapped[float | None] = mapped_column(Float)
    profit_yoy: Mapped[float | None] = mapped_column(Float)
    revenue_yoy: Mapped[float | None] = mapped_column(Float)


class IndexDaily(Base):
    """Index daily bars."""
    __tablename__ = "index_daily"
    __table_args__ = (
        UniqueConstraint("code", "trade_date", name="uq_index_code_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    open: Mapped[float | None] = mapped_column(Float)
    high: Mapped[float | None] = mapped_column(Float)
    low: Mapped[float | None] = mapped_column(Float)
    close: Mapped[float | None] = mapped_column(Float)
    volume: Mapped[int | None] = mapped_column(BigInteger)
    amount: Mapped[float | None] = mapped_column(Float)


class NorthFlow(Base):
    """Northbound capital flow."""
    __tablename__ = "north_flow"
    __table_args__ = (
        UniqueConstraint("trade_date", name="uq_north_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    sh_net: Mapped[float | None] = mapped_column(Float)  # 沪股通净流入
    sz_net: Mapped[float | None] = mapped_column(Float)  # 深股通净流入
    total_net: Mapped[float | None] = mapped_column(Float)  # 合计
