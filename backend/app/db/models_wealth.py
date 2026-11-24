"""
Wealth tracking models — net worth across all asset classes.
"""
from sqlalchemy import Column, Integer, String, Float, Date, Boolean, DateTime, Text, JSON
from datetime import datetime
from app.db.models import Base


class WealthAsset(Base):
    """One row per asset (equity account, PPF, FD, gold, real estate, etc.)"""
    __tablename__ = "wealth_assets"

    id = Column(Integer, primary_key=True, index=True)
    asset_type = Column(String, nullable=False)   # EQUITY|MF|PPF|EPF|FD|NPS|US_STOCKS|GOLD|REAL_ESTATE|CRYPTO|OTHER
    name = Column(String, nullable=False)          # "SBI PPF", "HDFC FD", "INDstocks Equity"
    institution = Column(String, nullable=True)    # "SBI", "HDFC", "INDMoney"
    invested_amount = Column(Float, default=0.0)   # total amount put in
    current_value = Column(Float, default=0.0)     # latest known value
    currency = Column(String, default="INR")
    interest_rate = Column(Float, nullable=True)   # for PPF/FD — annual rate %
    maturity_date = Column(Date, nullable=True)    # for FD
    units = Column(Float, nullable=True)           # for gold (grams), NPS (units)
    notes = Column(Text, nullable=True)
    is_auto = Column(Boolean, default=False)       # True = fetched automatically
    is_active = Column(Boolean, default=True)
    last_updated = Column(DateTime, default=datetime.utcnow)
    created_at = Column(DateTime, default=datetime.utcnow)


class MFFolio(Base):
    """One row per MF folio from MFCentral CAS."""
    __tablename__ = "mf_folios"

    id = Column(Integer, primary_key=True, index=True)
    folio_number = Column(String, nullable=False, index=True)
    scheme_name = Column(String, nullable=False)
    amfi_code = Column(String, nullable=True, index=True)  # AMFI scheme code for NAV lookup
    amc = Column(String, nullable=True)                    # AMC name e.g. "HDFC AMC"
    units = Column(Float, default=0.0)
    avg_nav = Column(Float, default=0.0)                   # average purchase NAV
    current_nav = Column(Float, default=0.0)
    invested_amount = Column(Float, default=0.0)
    current_value = Column(Float, default=0.0)
    xirr = Column(Float, nullable=True)                    # annualised return %
    category = Column(String, nullable=True)               # Equity/Debt/Hybrid
    nav_date = Column(Date, nullable=True)
    last_updated = Column(DateTime, default=datetime.utcnow)
    created_at = Column(DateTime, default=datetime.utcnow)


class WealthSnapshot(Base):
    """Daily net worth snapshot for history chart."""
    __tablename__ = "wealth_snapshots"

    id = Column(Integer, primary_key=True, index=True)
    snapshot_date = Column(Date, nullable=False, unique=True, index=True)
    total_value = Column(Float, default=0.0)
    invested_amount = Column(Float, default=0.0)
    breakdown = Column(JSON, nullable=True)  # {equity: x, mf: y, ppf: z, ...}
    created_at = Column(DateTime, default=datetime.utcnow)


class WealthTransaction(Base):
    """Every investment event — SIP, FD deposit, PPF contribution, etc."""
    __tablename__ = "wealth_transactions"

    id = Column(Integer, primary_key=True, index=True)
    asset_id = Column(Integer, nullable=True)
    asset_type = Column(String, nullable=False)
    asset_name = Column(String, nullable=False)
    txn_date = Column(Date, nullable=False)
    txn_type = Column(String, nullable=False)   # BUY|SELL|SIP|DEPOSIT|WITHDRAWAL|INTEREST
    amount = Column(Float, nullable=False)
    units = Column(Float, nullable=True)
    nav_or_price = Column(Float, nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
