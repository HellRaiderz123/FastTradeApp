"""
Wealth Dashboard API — unified net worth across all asset classes.
"""
import logging
from datetime import date, datetime, timedelta
from typing import Any, Optional
import httpx

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.db.models_wealth import MFFolio, WealthAsset, WealthSnapshot, WealthTransaction

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/wealth", tags=["Wealth"])

AMFI_NAV_URL = "https://www.amfiindia.com/spages/NAVAll.txt"
FOREX_URL = "https://api.exchangerate-api.com/v4/latest/USD"


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ── Pydantic schemas ──────────────────────────────────────────────────────────

class AssetCreate(BaseModel):
    asset_type: str
    name: str
    institution: Optional[str] = None
    invested_amount: float = 0.0
    current_value: float = 0.0
    currency: str = "INR"
    interest_rate: Optional[float] = None
    maturity_date: Optional[date] = None
    units: Optional[float] = None
    notes: Optional[str] = None


class AssetUpdate(BaseModel):
    name: Optional[str] = None
    institution: Optional[str] = None
    invested_amount: Optional[float] = None
    current_value: Optional[float] = None
    interest_rate: Optional[float] = None
    maturity_date: Optional[date] = None
    units: Optional[float] = None
    notes: Optional[str] = None


class WealthTxnCreate(BaseModel):
    asset_id: Optional[int] = None
    asset_type: str
    asset_name: str
    txn_date: date
    txn_type: str
    amount: float
    units: Optional[float] = None
    nav_or_price: Optional[float] = None
    notes: Optional[str] = None


# ── Helpers ───────────────────────────────────────────────────────────────────

def _fetch_amfi_nav() -> tuple[dict[str, float], dict[str, float]]:
    """Returns (code_map, name_map) for NAV lookup by AMFI code or scheme name."""
    try:
        resp = httpx.get(AMFI_NAV_URL, timeout=15, follow_redirects=True)
        code_map: dict[str, float] = {}
        name_map: dict[str, float] = {}
        for line in resp.text.splitlines():
            parts = line.split(";")
            if len(parts) >= 5:
                code = parts[0].strip()
                name = parts[3].strip().lower() if len(parts) > 3 else ""
                try:
                    nav = float(parts[4].strip())
                    if code:
                        code_map[code] = nav
                    if name:
                        name_map[name] = nav
                except ValueError:
                    pass
        return code_map, name_map
    except Exception as e:
        logger.warning("AMFI NAV fetch failed: %s", e)
        return {}, {}


def _fetch_usd_inr() -> float:
    try:
        resp = httpx.get(FOREX_URL, timeout=10)
        rates = resp.json().get("rates", {})
        return float(rates.get("INR", 84.0))
    except Exception:
        return 84.0


def _auto_equity_value(db: Session) -> tuple[float, float]:
    current = invested = 0.0
    try:
        from app.core.broker.indmoney.client import get_indmoney_client
        client = get_indmoney_client()
        payload = client.get_holdings()
        holdings = payload if isinstance(payload, list) else (
            payload.get("holdings") or payload.get("data") or []
        )
        for h in holdings:
            qty = float(h.get("quantity") or h.get("qty") or 0)
            ltp = float(h.get("last_price") or h.get("ltp") or 0)
            avg = float(h.get("average_price") or h.get("avg_price") or 0)
            current += qty * ltp
            invested += qty * avg
    except Exception as e:
        logger.debug("INDMoney holdings fetch skipped: %s", e)
    return current, invested


def _build_summary(db: Session) -> dict[str, Any]:
    assets = db.query(WealthAsset).filter_by(is_active=True).all()
    folios = db.query(MFFolio).all()

    eq_current, eq_invested = _auto_equity_value(db)

    breakdown: dict[str, dict] = {
        "EQUITY":      {"current": eq_current, "invested": eq_invested, "label": "Indian Equity"},
        "MF":          {"current": 0.0, "invested": 0.0, "label": "Mutual Funds"},
        "PPF":         {"current": 0.0, "invested": 0.0, "label": "PPF"},
        "EPF":         {"current": 0.0, "invested": 0.0, "label": "EPF"},
        "FD":          {"current": 0.0, "invested": 0.0, "label": "Fixed Deposits"},
        "NPS":         {"current": 0.0, "invested": 0.0, "label": "NPS"},
        "US_STOCKS":   {"current": 0.0, "invested": 0.0, "label": "US Stocks"},
        "GOLD":        {"current": 0.0, "invested": 0.0, "label": "Gold"},
        "REAL_ESTATE": {"current": 0.0, "invested": 0.0, "label": "Real Estate"},
        "CRYPTO":      {"current": 0.0, "invested": 0.0, "label": "Crypto"},
        "OTHER":       {"current": 0.0, "invested": 0.0, "label": "Other"},
    }

    for f in folios:
        breakdown["MF"]["current"] += f.current_value
        breakdown["MF"]["invested"] += f.invested_amount

    for a in assets:
        key = a.asset_type if a.asset_type in breakdown else "OTHER"
        current_val = a.current_value
        if a.interest_rate and a.invested_amount and a.asset_type in ("PPF", "FD", "EPF"):
            years = (date.today() - a.created_at.date()).days / 365.0
            current_val = max(current_val, a.invested_amount * ((1 + a.interest_rate / 100) ** years))
        breakdown[key]["current"] += current_val
        breakdown[key]["invested"] += a.invested_amount

    trading_pnl = 0.0
    try:
        from app.db.queries import get_total_pnl
        trading_pnl = get_total_pnl(db) or 0.0
    except Exception:
        pass

    total_current = sum(v["current"] for v in breakdown.values())
    total_invested = sum(v["invested"] for v in breakdown.values())
    total_gain = total_current - total_invested
    total_gain_pct = (total_gain / total_invested * 100) if total_invested > 0 else 0.0

    active_breakdown = {
        k: v for k, v in breakdown.items()
        if v["current"] > 0 or v["invested"] > 0
    }

    return {
        "total_current_value": round(total_current, 2),
        "total_invested": round(total_invested, 2),
        "total_gain": round(total_gain, 2),
        "total_gain_pct": round(total_gain_pct, 2),
        "trading_pnl": round(trading_pnl, 2),
        "breakdown": active_breakdown,
        "as_of": date.today().isoformat(),
    }


# ── Routes ────────────────────────────────────────────────────────────────────

@router.get("/summary")
def get_wealth_summary(db: Session = Depends(get_db)):
    return _build_summary(db)


@router.get("/assets")
def list_assets(db: Session = Depends(get_db)):
    assets = db.query(WealthAsset).filter_by(is_active=True).order_by(WealthAsset.asset_type).all()
    return [
        {
            "id": a.id,
            "asset_type": a.asset_type,
            "name": a.name,
            "institution": a.institution,
            "invested_amount": a.invested_amount,
            "current_value": a.current_value,
            "gain": round(a.current_value - a.invested_amount, 2),
            "gain_pct": round((a.current_value - a.invested_amount) / a.invested_amount * 100, 2) if a.invested_amount else 0,
            "currency": a.currency,
            "interest_rate": a.interest_rate,
            "maturity_date": a.maturity_date.isoformat() if a.maturity_date else None,
            "units": a.units,
            "notes": a.notes,
            "is_auto": a.is_auto,
            "last_updated": a.last_updated.isoformat() if a.last_updated else None,
        }
        for a in assets
    ]


@router.post("/assets")
def create_asset(payload: AssetCreate, db: Session = Depends(get_db)):
    asset = WealthAsset(**payload.model_dump())
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return {"id": asset.id, "status": "created"}


@router.put("/assets/{asset_id}")
def update_asset(asset_id: int, payload: AssetUpdate, db: Session = Depends(get_db)):
    asset = db.query(WealthAsset).filter_by(id=asset_id).first()
    if not asset:
        raise HTTPException(404, "Asset not found")
    for k, v in payload.model_dump(exclude_none=True).items():
        setattr(asset, k, v)
    asset.last_updated = datetime.utcnow()
    db.commit()
    return {"status": "updated"}


@router.delete("/assets/{asset_id}")
def delete_asset(asset_id: int, db: Session = Depends(get_db)):
    asset = db.query(WealthAsset).filter_by(id=asset_id).first()
    if not asset:
        raise HTTPException(404, "Asset not found")
    asset.is_active = False
    db.commit()
    return {"status": "deleted"}


@router.get("/mf/folios")
def list_mf_folios(db: Session = Depends(get_db)):
    folios = db.query(MFFolio).order_by(MFFolio.current_value.desc()).all()
    return [
        {
            "id": f.id,
            "folio_number": f.folio_number,
            "scheme_name": f.scheme_name,
            "amc": f.amc,
            "category": f.category,
            "units": f.units,
            "avg_nav": f.avg_nav,
            "current_nav": f.current_nav,
            "invested_amount": f.invested_amount,
            "current_value": f.current_value,
            "gain": round(f.current_value - f.invested_amount, 2),
            "gain_pct": round((f.current_value - f.invested_amount) / f.invested_amount * 100, 2) if f.invested_amount else 0,
            "xirr": f.xirr,
            "nav_date": f.nav_date.isoformat() if f.nav_date else None,
            "last_updated": f.last_updated.isoformat() if f.last_updated else None,
        }
        for f in folios
    ]


@router.post("/mf/refresh-nav")
def refresh_mf_nav(db: Session = Depends(get_db)):
    code_map, name_map = _fetch_amfi_nav()
    if not code_map and not name_map:
        raise HTTPException(502, "AMFI NAV feed unavailable")
    folios = db.query(MFFolio).all()
    updated = 0
    for f in folios:
        nav = None
        if f.amfi_code and f.amfi_code in code_map:
            nav = code_map[f.amfi_code]
        elif f.scheme_name:
            key = f.scheme_name.lower()
            if key in name_map:
                nav = name_map[key]
            else:
                words = [w for w in key.split() if len(w) > 3]
                for nk, nv in name_map.items():
                    if words and all(w in nk for w in words[:3]):
                        nav = nv
                        break
        if nav is not None and f.units > 0:
            f.current_nav = nav
            f.current_value = round(f.units * nav, 2)
            f.nav_date = date.today()
            f.last_updated = datetime.utcnow()
            updated += 1
    db.commit()
    return {"updated": updated, "total_folios": len(folios)}


@router.post("/mf/folio")
def add_mf_folio_manual(
    folio_number: str,
    scheme_name: str,
    amfi_code: str,
    amc: str,
    units: float,
    avg_nav: float,
    invested_amount: float,
    category: str = "Equity",
    db: Session = Depends(get_db),
):
    code_map, name_map = _fetch_amfi_nav()
    current_nav = code_map.get(amfi_code, name_map.get(scheme_name.lower(), avg_nav))
    current_value = round(units * current_nav, 2)

    existing = db.query(MFFolio).filter_by(folio_number=folio_number, amfi_code=amfi_code).first()
    if existing:
        existing.units = units
        existing.avg_nav = avg_nav
        existing.current_nav = current_nav
        existing.current_value = current_value
        existing.invested_amount = invested_amount
        existing.last_updated = datetime.utcnow()
        db.commit()
        return {"status": "updated", "current_value": current_value}

    folio = MFFolio(
        folio_number=folio_number, scheme_name=scheme_name, amfi_code=amfi_code,
        amc=amc, units=units, avg_nav=avg_nav, current_nav=current_nav,
        invested_amount=invested_amount, current_value=current_value,
        category=category, nav_date=date.today(),
    )
    db.add(folio)
    db.commit()
    return {"status": "created", "current_value": current_value}


@router.post("/mf/upload-cas")
async def upload_cas_pdf(
    file: UploadFile = File(...),
    password: str = "",
    db: Session = Depends(get_db),
):
    """Parse a CAMS/KFintech CAS PDF and upsert all MF folios + transactions."""
    try:
        import casparser
    except ImportError:
        raise HTTPException(500, "casparser not installed")

    import tempfile, os

    contents = await file.read()
    if not contents:
        raise HTTPException(400, "Empty file")

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp.write(contents)
        tmp_path = tmp.name

    try:
        data = casparser.read_cas_pdf(tmp_path, password or "", output="dict")
    except Exception as e:
        err_str = str(e)
        # pypdfium2 can fail on correct passwords if encoding differs.
        # Retry with stripped string and common variants before giving up.
        if "password" in err_str.lower() or "incorrect" in err_str.lower():
            retried = False
            for pwd_variant in [
                (password or "").strip(),
                (password or "").strip().upper(),
                (password or "").strip().lower(),
            ]:
                try:
                    data = casparser.read_cas_pdf(tmp_path, pwd_variant, output="dict")
                    retried = True
                    break
                except Exception:
                    continue
            if not retried:
                raise HTTPException(422, "Incorrect PDF password. CAS PDFs are usually protected with your PAN number (e.g. ABCDE1234F).")
        else:
            raise HTTPException(422, f"Could not parse PDF: {err_str}")
    finally:
        os.unlink(tmp_path)

    # casparser returns a Pydantic model when output="dict" fails to coerce
    # (e.g. NSDL demat CAS returns NSDLCASData). Convert to dict safely.
    if hasattr(data, "model_dump"):
        data = data.model_dump(by_alias=True)
    elif not isinstance(data, dict):
        data = dict(data)

    code_map, name_map = _fetch_amfi_nav()
    folios_upserted = 0
    txns_added = 0

    # NSDL demat CAS has accounts[].mutual_funds[], not folios[].schemes[]
    # Normalize both formats into a common folios list
    raw_folios = data.get("folios") or []
    if not raw_folios and data.get("accounts"):
        for acc in data.get("accounts", []):
            for mf in acc.get("mutual_funds", []):
                raw_folios.append({
                    "folio": mf.get("folio") or "",
                    "amc": "",
                    "schemes": [{
                        "scheme": mf.get("name") or "",
                        "amfi": mf.get("amfi") or "",
                        "close": float(mf.get("balance") or 0),
                        "type": mf.get("type") or "Equity",
                        "valuation": {
                            "nav": float(mf.get("nav") or 0),
                            "cost": float(mf.get("total_cost") or 0),
                            "value": float(mf.get("value") or 0),
                        },
                        "transactions": [],
                    }],
                })

    for folio in raw_folios:
        folio_number = str(folio.get("folio", "")).strip()
        amc = str(folio.get("amc", "")).strip()

        for scheme in folio.get("schemes", []):
            scheme_name = str(scheme.get("scheme", "")).strip()
            amfi_code = str(scheme.get("amfi") or "").strip()
            units = float(scheme.get("close") or 0)

            valuation = scheme.get("valuation") or {}
            current_nav_val = float(valuation.get("nav") or 0)
            invested = float(valuation.get("cost") or 0)
            current_value_val = float(valuation.get("value") or round(units * current_nav_val, 2))

            if amfi_code and amfi_code in code_map:
                current_nav_val = code_map[amfi_code]
                current_value_val = round(units * current_nav_val, 2)
            elif not current_nav_val:
                skey = scheme_name.lower()
                if skey in name_map:
                    current_nav_val = name_map[skey]
                    current_value_val = round(units * current_nav_val, 2)

            avg_nav_val = round(invested / units, 4) if units > 0 and invested > 0 else current_nav_val
            category = str(scheme.get("type") or "Equity")

            existing = db.query(MFFolio).filter_by(
                folio_number=folio_number, amfi_code=amfi_code
            ).first()
            if existing:
                existing.units = units
                existing.avg_nav = avg_nav_val
                existing.current_nav = current_nav_val
                existing.current_value = current_value_val
                existing.invested_amount = invested
                existing.scheme_name = scheme_name
                existing.last_updated = datetime.utcnow()
            else:
                db.add(MFFolio(
                    folio_number=folio_number, scheme_name=scheme_name,
                    amfi_code=amfi_code, amc=amc, units=units,
                    avg_nav=avg_nav_val, current_nav=current_nav_val,
                    invested_amount=invested, current_value=current_value_val,
                    category=category, nav_date=date.today(),
                ))
            folios_upserted += 1

            for txn in scheme.get("transactions", []):
                txn_date_raw = txn.get("date")
                try:
                    txn_date_val = (
                        txn_date_raw if isinstance(txn_date_raw, date)
                        else date.fromisoformat(str(txn_date_raw))
                    )
                except (ValueError, TypeError):
                    txn_date_val = date.today()

                amount = abs(float(txn.get("amount") or 0))
                txn_units = float(txn.get("units") or 0)
                nav_price = float(txn.get("nav") or 0)
                desc = str(txn.get("description") or "")
                txn_type_raw = str(txn.get("type") or "")

                _tl = txn_type_raw.upper()
                _dl = desc.lower()
                if _tl in ("REDEMPTION", "SWITCH_OUT", "SWITCH_OUT_MERGER", "GIFT_OUT") or txn_units < 0:
                    txn_type = "SELL"
                elif _tl == "PURCHASE_SIP" or "sip" in _dl or "systematic" in _dl:
                    txn_type = "SIP"
                elif _tl in ("SWITCH_IN", "SWITCH_IN_MERGER", "GIFT_IN"):
                    txn_type = "BUY"
                elif _tl in ("DIVIDEND_REINVEST",):
                    txn_type = "BUY"
                elif _tl in ("DIVIDEND_PAYOUT", "STT_TAX", "STAMP_DUTY_TAX", "TDS_TAX"):
                    continue  # skip non-investment transactions
                else:
                    txn_type = "BUY"

                if amount > 0 and not db.query(WealthTransaction).filter_by(
                    asset_name=scheme_name, txn_date=txn_date_val,
                    amount=amount, txn_type=txn_type,
                ).first():
                    db.add(WealthTransaction(
                        asset_type="MF", asset_name=scheme_name,
                        txn_date=txn_date_val, txn_type=txn_type,
                        amount=amount, units=abs(txn_units),
                        nav_or_price=nav_price,
                        notes=desc[:200] if desc else None,
                    ))
                    txns_added += 1

    db.commit()
    investor = data.get("investor_info") or {}
    period = data.get("statement_period") or {}
    return {
        "status": "ok",
        "folios_upserted": folios_upserted,
        "transactions_added": txns_added,
        "investor": investor.get("name", "") if isinstance(investor, dict) else "",
        "period": f"{period.get('from', '')} – {period.get('to', '')}" if isinstance(period, dict) else "",
    }


@router.get("/snapshot/history")
def get_snapshot_history(days: int = 180, db: Session = Depends(get_db)):
    since = date.today() - timedelta(days=days)
    snaps = db.query(WealthSnapshot).filter(
        WealthSnapshot.snapshot_date >= since
    ).order_by(WealthSnapshot.snapshot_date).all()
    return [
        {
            "date": s.snapshot_date.isoformat(),
            "total_value": s.total_value,
            "invested_amount": s.invested_amount,
            "breakdown": s.breakdown,
        }
        for s in snaps
    ]


@router.post("/snapshot/take")
def take_snapshot(db: Session = Depends(get_db)):
    summary = _build_summary(db)
    today = date.today()
    snap = db.query(WealthSnapshot).filter_by(snapshot_date=today).first()
    breakdown_simple = {k: round(v["current"], 2) for k, v in summary["breakdown"].items()}
    if snap:
        snap.total_value = summary["total_current_value"]
        snap.invested_amount = summary["total_invested"]
        snap.breakdown = breakdown_simple
    else:
        snap = WealthSnapshot(
            snapshot_date=today,
            total_value=summary["total_current_value"],
            invested_amount=summary["total_invested"],
            breakdown=breakdown_simple,
        )
        db.add(snap)
    db.commit()
    return {"status": "ok", "total_value": summary["total_current_value"]}


@router.get("/transactions")
def list_wealth_transactions(limit: int = 50, db: Session = Depends(get_db)):
    txns = db.query(WealthTransaction).order_by(
        WealthTransaction.txn_date.desc()
    ).limit(limit).all()
    return [
        {
            "id": t.id,
            "asset_type": t.asset_type,
            "asset_name": t.asset_name,
            "txn_date": t.txn_date.isoformat(),
            "txn_type": t.txn_type,
            "amount": t.amount,
            "units": t.units,
            "nav_or_price": t.nav_or_price,
            "notes": t.notes,
        }
        for t in txns
    ]


@router.post("/transactions")
def add_wealth_transaction(payload: WealthTxnCreate, db: Session = Depends(get_db)):
    txn = WealthTransaction(**payload.model_dump())
    db.add(txn)
    if payload.asset_id and payload.txn_type in ("DEPOSIT", "BUY", "SIP"):
        asset = db.query(WealthAsset).filter_by(id=payload.asset_id).first()
        if asset:
            asset.invested_amount += payload.amount
            asset.current_value += payload.amount
            asset.last_updated = datetime.utcnow()
    db.commit()
    return {"status": "created"}


@router.get("/sip/summary")
def get_sip_summary(db: Session = Depends(get_db)):
    """Aggregate SIP transactions per scheme — monthly amount, count, last date."""
    from sqlalchemy import func
    txns = (
        db.query(WealthTransaction)
        .filter(WealthTransaction.txn_type == "SIP")
        .order_by(WealthTransaction.txn_date.desc())
        .all()
    )
    schemes: dict[str, dict] = {}
    for t in txns:
        key = t.asset_name
        if key not in schemes:
            schemes[key] = {
                "scheme_name": t.asset_name,
                "total_invested": 0.0,
                "sip_count": 0,
                "last_sip_date": None,
                "first_sip_date": None,
                "monthly_amount": 0.0,
                "installments": [],
            }
        s = schemes[key]
        s["total_invested"] += t.amount
        s["sip_count"] += 1
        d = t.txn_date.isoformat()
        if s["last_sip_date"] is None or d > s["last_sip_date"]:
            s["last_sip_date"] = d
        if s["first_sip_date"] is None or d < s["first_sip_date"]:
            s["first_sip_date"] = d
        s["installments"].append({"date": d, "amount": t.amount})

    result = []
    for s in schemes.values():
        # Estimate monthly SIP amount from last 3 installments median
        recent = sorted(s["installments"], key=lambda x: x["date"], reverse=True)[:3]
        s["monthly_amount"] = round(sum(r["amount"] for r in recent) / len(recent), 2) if recent else 0
        del s["installments"]
        s["total_invested"] = round(s["total_invested"], 2)
        result.append(s)

    result.sort(key=lambda x: x["total_invested"], reverse=True)
    total_monthly = round(sum(s["monthly_amount"] for s in result), 2)
    total_invested = round(sum(s["total_invested"] for s in result), 2)
    return {"schemes": result, "total_monthly_sip": total_monthly, "total_sip_invested": total_invested}


@router.post("/sip/manual")
def add_sip_manual(
    payload: WealthTxnCreate,
    db: Session = Depends(get_db),
):
    """Manually log a SIP installment."""
    txn = WealthTransaction(
        asset_type="MF",
        asset_name=payload.asset_name,
        txn_date=payload.txn_date,
        txn_type="SIP",
        amount=payload.amount,
        units=payload.units,
        nav_or_price=payload.nav_or_price,
        notes=payload.notes,
    )
    db.add(txn)
    db.commit()
    return {"status": "created", "id": txn.id}


@router.get("/ai/insights")
def get_ai_insights(db: Session = Depends(get_db)):
    from app.services.llm_service import call_llm
    from app.db.models_finance import SavingsGoal

    summary = _build_summary(db)
    goals = db.query(SavingsGoal).filter(SavingsGoal.target_amount > 0).all()

    today = date.today()
    goals_text = "\n".join(
        f"- {g.name}: target Rs{g.target_amount:,.0f}, current Rs{g.current_amount:,.0f}, "
        f"gap Rs{g.target_amount - g.current_amount:,.0f}, deadline {g.deadline}, "
        f"{max(0, (g.deadline - today).days // 30)} months left"
        for g in goals
    ) or "No goals set"

    sip_info = get_sip_summary(db)
    sip_text = (
        f"Monthly SIP: Rs{sip_info['total_monthly_sip']:,.0f} across {len(sip_info['schemes'])} schemes"
        if sip_info["schemes"] else "No SIP data"
    )

    breakdown_text = "\n".join(
        f"- {v['label']}: invested Rs{v['invested']:,.0f}, current Rs{v['current']:,.0f}, "
        f"gain Rs{v['current'] - v['invested']:,.0f} "
        f"({((v['current'] - v['invested']) / v['invested'] * 100) if v['invested'] else 0:.1f}%), "
        f"alloc {(v['current'] / summary['total_current_value'] * 100) if summary['total_current_value'] else 0:.1f}%"
        for v in summary["breakdown"].values()
    )

    prompt = (
        f"You are a personal wealth advisor for an Indian investor. Today is {today}.\n\n"
        f"Portfolio: Net Worth Rs{summary['total_current_value']:,.0f} | "
        f"Invested Rs{summary['total_invested']:,.0f} | "
        f"Gain Rs{summary['total_gain']:,.0f} ({summary['total_gain_pct']:.1f}%) | {sip_text}\n\n"
        f"Assets:\n{breakdown_text}\n\n"
        f"Goals:\n{goals_text}\n\n"
        "RULES - every insight MUST include a specific Rs amount or percentage. "
        "For goal insights: compute exact monthly SIP needed at 12% CAGR to close the gap. "
        "Never say 'significantly' or 'consider' without a number.\n\n"
        'Return exactly 5 insights as JSON: '
        '{"insights":[{"type":"allocation|goal|tax|rebalance|risk|opportunity",'
        '"title":"max 5 words","message":"specific sentence with Rs/% numbers",'
        '"priority":"high|medium|low"}],'
        '"health_score":0-100,"health_label":"Excellent|Good|Fair|Needs Attention"}'
    )

    result = call_llm(
        prompt=prompt,
        system_prompt="You are a certified financial planner for Indian markets. Always respond with valid JSON only.",
        max_tokens=1000,
        temperature=0.1,
        caller="wealth_ai_insights",
    )

    if not result:
        return {
            "insights": [{"type": "info", "title": "AI Unavailable", "message": "AI insights temporarily unavailable.", "priority": "low"}],
            "health_score": None,
            "health_label": None,
        }

    from app.services.llm_service import extract_json
    parsed = extract_json(result)
    return parsed or {"insights": [], "health_score": None, "health_label": None}
