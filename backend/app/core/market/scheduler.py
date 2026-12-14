import json
import logging
import os
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from app.db.session import SessionLocal
from app.core.market.candles import fetch_15m_candles, fetch_daily_candles, fetch_5m_candles, fetch_1h_candles
from app.core.market.zerodha_historic_fetcher import (
    fetch_and_store_daily_vix,
    initialize_vix_historic_data,
)
from app.core.exit.auto_exit import run_auto_exit
from app.core.market.expiry_exit import _expiry_day_exit_job

logger = logging.getLogger(__name__)

# ONE global scheduler
scheduler = BackgroundScheduler(timezone="Asia/Kolkata")

_DISCOVERY_DEFAULT_TIMEFRAMES = ("Day", "1 Hour")


def _discovery_state_path() -> Path:
    raw = os.getenv("STRATEGY_DISCOVERY_STATE_FILE", "").strip()
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[2] / "data" / "strategy_discovery_progress.json"


def _load_discovery_state() -> dict:
    path = _discovery_state_path()
    default_state = {"version": 1, "runs": 0, "strategy_batches": {}}
    if not path.exists():
        return default_state

    try:
        with path.open("r", encoding="utf-8") as handle:
            state = json.load(handle)
    except Exception as exc:
        logger.warning("Could not read strategy discovery state '%s': %s", path, exc)
        return default_state

    if not isinstance(state, dict):
        return default_state

    state.setdefault("version", 1)
    state.setdefault("runs", 0)
    state.setdefault("strategy_batches", {})
    return state


def _save_discovery_state(state: dict) -> None:
    path = _discovery_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2, default=str)


def _discovery_timeframes() -> list[str]:
    raw = os.getenv("STRATEGY_DISCOVERY_TIMEFRAMES", ", ".join(_DISCOVERY_DEFAULT_TIMEFRAMES)).strip()
    requested = [item.strip() for item in raw.split(",") if item.strip()]
    valid_timeframes = {"Day", "1 Hour", "15 Min", "5 Min", "1 Min"}

    resolved: list[str] = []
    for timeframe in requested:
        if timeframe in valid_timeframes and timeframe not in resolved:
            resolved.append(timeframe)

    return resolved or list(_DISCOVERY_DEFAULT_TIMEFRAMES)


def _interleave_discovery_candidates(candidates_by_timeframe: dict[str, list[dict]]) -> list[dict]:
    ordered_timeframes = [tf for tf, items in candidates_by_timeframe.items() if items]
    if not ordered_timeframes:
        return []

    combined: list[dict] = []
    max_len = max(len(candidates_by_timeframe[tf]) for tf in ordered_timeframes)
    for idx in range(max_len):
        for timeframe in ordered_timeframes:
            items = candidates_by_timeframe.get(timeframe) or []
            if idx >= len(items):
                continue
            combined.append(items[idx])
    return combined


def _slice_discovery_batch(items: list, *, start_offset: int = 0, batch_size: int = 50) -> dict:
    total = len(items)
    if total <= 0:
        return {
            "items": [],
            "total": 0,
            "start_offset": 0,
            "end_offset": 0,
            "next_offset": 0,
            "completed_cycle": True,
        }

    batch_size = max(1, int(batch_size or 1))
    start_offset = max(0, min(int(start_offset or 0), total - 1))
    end_offset = min(start_offset + batch_size, total)

    return {
        "items": list(items[start_offset:end_offset]),
        "total": total,
        "start_offset": start_offset,
        "end_offset": end_offset,
        "next_offset": 0 if end_offset >= total else end_offset,
        "completed_cycle": end_offset >= total,
    }


def _qualifies_for_auto_save(
    item: dict,
    *,
    min_score: float,
    min_annual_return: float,
    min_trades: int,
    max_drawdown: float,
) -> bool:
    summary = item.get("summary") or {}
    if item.get("error"):
        return False
    if float(item.get("score") or -1e9) < min_score:
        return False
    if float(summary.get("annual_return_pct") or 0.0) < min_annual_return:
        return False
    if int(summary.get("total_trades") or 0) < min_trades:
        return False
    if float(summary.get("max_drawdown_pct") or 0.0) > max_drawdown:
        return False
    return True


def _leaderboard_sort_key(row: dict) -> tuple:
    return (
        float(row.get("score") or -1e9),
        float(row.get("annual_return_pct") or 0.0),
        -float(row.get("max_drawdown_pct") or 0.0),
        float(row.get("sharpe_ratio") or 0.0),
        float(row.get("total_return_pct") or 0.0),
    )


def _leaderboard_entry_from_ranked_item(item: dict) -> dict | None:
    strategy = item.get("strategy") or {}
    summary = item.get("summary") or {}
    name = str(strategy.get("name") or "").strip()
    if not name or item.get("error"):
        return None
    if int(summary.get("total_trades") or 0) <= 0:
        return None

    return {
        "name": name,
        "timeframe": strategy.get("timeframe"),
        "universe": strategy.get("universe"),
        "score": float(item.get("score") or -1e9),
        "annual_return_pct": float(summary.get("annual_return_pct") or 0.0),
        "total_return_pct": float(summary.get("total_return_pct") or 0.0),
        "max_drawdown_pct": float(summary.get("max_drawdown_pct") or 0.0),
        "sharpe_ratio": float(summary.get("sharpe_ratio") or 0.0),
        "total_trades": int(summary.get("total_trades") or 0),
        "final_capital": item.get("final_capital"),
    }


def _merge_discovery_leaderboard(existing_rows: list[dict] | None, ranked_batch: list[dict] | None, *, top_n: int = 5) -> list[dict]:
    merged: dict[str, dict] = {}

    for row in existing_rows or []:
        name = str((row or {}).get("name") or "").strip()
        if name:
            merged[name] = dict(row)

    for item in ranked_batch or []:
        row = _leaderboard_entry_from_ranked_item(item)
        if not row:
            continue
        current = merged.get(row["name"])
        if current is None or _leaderboard_sort_key(row) > _leaderboard_sort_key(current):
            merged[row["name"]] = row

    return sorted(merged.values(), key=_leaderboard_sort_key, reverse=True)[: max(1, int(top_n or 5))]


def _update_twitter_sentiment():
    """Update Twitter sentiment data from tracked accounts."""
    logger.info("⏱️ Running Twitter sentiment update")
    
    db = SessionLocal()
    try:
        from app.services.twitter_service import get_twitter_service
        from app.db.models_twitter import TwitterSentiment, TwitterAlert
        from datetime import datetime, timedelta
        
        twitter_service = get_twitter_service()
        
        if not twitter_service.enabled:
            logger.debug("⏸️ Twitter API not configured - skipping sentiment update")
            return
        
        # Fetch recent tweets
        tweets = twitter_service.fetch_tweets_from_accounts(db, max_tweets=50)
        
        # Process each tweet
        processed_count = 0
        high_impact_count = 0
        alerts_created = 0
        
        for tweet_data in tweets:
            sentiment = twitter_service.process_tweet(db, tweet_data)
            if sentiment:
                processed_count += 1
                
                # Create alerts for high-impact tweets
                if sentiment.high_impact and not sentiment.alert_sent:
                    alert = TwitterAlert(
                        tweet_id=sentiment.tweet_id,
                        symbol=sentiment.primary_symbol or "MARKET",
                        alert_type="high_impact" if not sentiment.breaking_news else "breaking_news",
                        title=f"High Impact: {sentiment.primary_symbol} {sentiment.sentiment.upper()}",
                        message=sentiment.text,
                        severity="high" if sentiment.engagement_score > 70 else "medium",
                        username=sentiment.username,
                        account_credibility=tweet_data.get("credibility", 50.0),
                        sentiment=sentiment.sentiment,
                        engagement_score=sentiment.engagement_score,
                        sent=False
                    )
                    db.add(alert)
                    alerts_created += 1
                    high_impact_count += 1
                    
                    # Mark alert as sent
                    sentiment.alert_sent = True
                    db.commit()
        
        db.commit()
        
        logger.info(
            f"✅ Twitter sentiment updated: {processed_count} tweets processed, "
            f"{high_impact_count} high-impact, {alerts_created} alerts created"
        )
    except ImportError:
        logger.debug("⏸️ Twitter service not available - skipping update")
    except Exception as e:
        logger.exception(f"❌ Twitter sentiment update failed: {e}")
    finally:
        db.close()


def _update():
    logger.info("⏱️ Running 15m candle update")
    from app.core.market.provider import get_data_broker
    broker = get_data_broker()

    db = SessionLocal()
    try:
        fetch_15m_candles(db, "NIFTY")
        fetch_15m_candles(db, "BANKNIFTY")
        fetch_15m_candles(db, "FINNIFTY")
        nifty_it_symbols = ["TCS", "INFY", "WIPRO", "HCLTECH", "TECHM", "LTIM", "COFORGE", "PERSISTENT", "MPHASIS"]
        for sym in nifty_it_symbols:
            try:
                fetch_15m_candles(db, sym)
            except Exception as e:
                logger.warning("Skip IT candle %s [broker=%s]: %s", sym, broker, e)
        logger.info("✅ 15m candles updated (indices + NIFTY_IT) [broker=%s]", broker)
    except Exception as exc:
        logger.error(
            "❌ 15m candle update failed [broker=%s]: %s",
            broker, exc,
            exc_info=True,
        )
    finally:
        db.close()


def _update_daily_vix():
    """Update daily VIX data and calculate IV Rank."""
    logger.info("⏱️ Running daily VIX update")
    
    db = SessionLocal()
    try:
        success = fetch_and_store_daily_vix(db)
        if success:
            logger.info("✅ Daily VIX updated and IV Rank calculated")
        else:
            logger.warning("Daily VIX update partially failed")
    except Exception:
        logger.exception("❌ Daily VIX update failed")
    finally:
        db.close()


def _get_daily_symbols() -> list[str]:
    raw = os.getenv("STOCK_DAILY_SYMBOLS", "").strip()
    if raw:
        return [s.strip().upper() for s in raw.split(",") if s.strip()]

    # NIFTY 100 stocks (verified Zerodha NSE trading symbols)
    return [
        # Top 10 by weight
        "RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK",
        "BHARTIARTL", "SBIN", "ITC", "HINDUNILVR", "KOTAKBANK",
        # Banks & NBFC
        "AXISBANK", "INDUSINDBK", "BAJFINANCE", "BAJAJFINSV",
        "BANKBARODA", "PNB", "IDFCFIRSTB", "FEDERALBNK", "AUBANK",
        "CHOLAFIN", "SBICARD",
        # Insurance
        "SBILIFE", "HDFCLIFE", "ICICIPRULI",
        # IT
        "WIPRO", "HCLTECH", "TECHM", "LTM", "MPHASIS", "PERSISTENT",
        # Auto
        "MARUTI", "TMPV", "BAJAJ-AUTO", "HEROMOTOCO", "EICHERMOT", "M&M",
        # FMCG
        "NESTLEIND", "BRITANNIA", "MARICO", "DABUR", "GODREJCP",
        "TATACONSUM", "COLPAL",
        # Pharma
        "SUNPHARMA", "CIPLA", "DRREDDY", "DIVISLAB", "APOLLOHOSP",
        "LUPIN", "TORNTPHARM", "BIOCON",
        # Energy & Oil
        "NTPC", "POWERGRID", "ONGC", "BPCL", "IOC", "GAIL", "TATAPOWER",
        # Metals & Mining
        "JSWSTEEL", "TATASTEEL", "HINDALCO", "VEDL", "COALINDIA", "NMDC",
        # Cement
        "ULTRACEMCO", "SHREECEM", "AMBUJACEM", "ACC",
        # Infra & Engineering
        "LT", "ABB", "SIEMENS", "HAL", "BEL",
        # Consumer & Retail
        "TITAN", "ASIANPAINT", "PIDILITIND", "HAVELLS", "VOLTAS", "DMART", "TRENT",
        # Conglomerates & Others
        "ADANIENT", "ADANIPORTS", "GRASIM", "UPL",
        "NAUKRI", "ETERNAL", "IRCTC", "JIOFIN", "PAYTM",
        # Telecom & Media
        "IDEA",
        # NIFTY 200 — Banks & Finance
        "CANBK", "UNIONBANK", "INDIANB", "BANKINDIA", "MAHABANK",
        "MUTHOOTFIN", "BAJAJHLDNG", "LICHSGFIN", "RECLTD", "PFC",
        "HDFCAMC", "NIPPONLIFE", "ICICIGI",
        # NIFTY 200 — IT & Tech
        "LTIM", "COFORGE", "OFSS", "KPITTECH", "TATAELXSI",
        "HEXAWARE", "CYIENT",
        # NIFTY 200 — Auto & Auto Ancillary
        "MOTHERSON", "BOSCHLTD", "BHARATFORG", "BALKRISIND",
        "APOLLOTYRE", "CEATLTD", "EXIDEIND", "SUNDRMFAST",
        # NIFTY 200 — Pharma & Healthcare
        "AUROPHARMA", "ALKEM", "IPCALAB", "NATCOPHARM",
        "GLAXO", "PFIZER", "ABBOTINDIA", "MAXHEALTH", "FORTIS",
        # NIFTY 200 — FMCG & Consumer
        "EMAMILTD", "RADICO", "UNITDSPR", "VBL", "BIKAJI",
        # NIFTY 200 — Cement & Building Materials
        "RAMCOCEM", "JKCEMENT", "HEIDELBERG", "STARCEMENT",
        "SUPREMEIND", "ASTRAL", "PRINCEPIPE",
        # NIFTY 200 — Metals & Mining
        "SAIL", "JINDALSTEL", "WELCORP", "RATNAMANI",
        "NATIONALUM", "HINDCOPPER",
        # NIFTY 200 — Energy & Power
        "ADANIGREEN", "ADANIPOWER", "TORNTPOWER", "CESC",
        "SJVN", "NHPC", "IREDA",
        # NIFTY 200 — Infra & Capital Goods
        "CUMMINSIND", "THERMAX", "BHEL", "TIINDIA",
        "AIAENG", "GRINDWELL", "SCHAEFFLER",
        # NIFTY 200 — Consumer Durables & Retail
        "WHIRLPOOL", "BLUESTARCO", "CROMPTON", "VGUARD",
        "TATACOMM", "ETERNAL", "NYKAA", "POLICYBZR",
        # NIFTY 200 — Chemicals & Specialty
        "SRF", "AARTIIND", "DEEPAKNTR", "NAVINFLUOR",
        "ALKYLAMINE", "CLEAN", "TATACHEM", "GNFC",
        # NIFTY 200 — Real Estate & Misc
        "DLF", "GODREJPROP", "OBEROIRLTY", "PRESTIGE",
        "PHOENIXLTD", "BRIGADE",
    ]


def _update_daily_candles():
    """Update daily candles for swing trading."""
    from app.core.market.provider import get_data_broker
    from app.core.broker.registry import BrokerUnsupportedError
    broker = get_data_broker()
    days = int(os.getenv("DAILY_CANDLES_DAYS", "2000"))
    symbols = _get_daily_symbols()
    logger.info("⏱️ Running daily candle update | broker=%s | symbols=%d | days=%d", broker, len(symbols), days)

    db = SessionLocal()
    success = 0
    failed = 0
    try:
        for symbol in symbols:
            try:
                fetch_daily_candles(db, symbol, days=days)
                success += 1
            except BrokerUnsupportedError as e:
                logger.error("❌ Daily candles: broker '%s' does not support historical data — %s", broker, e)
                break  # No point continuing if broker doesn't support it
            except Exception as e:
                failed += 1
                logger.warning("Skip daily candle %s [broker=%s]: %s", symbol, broker, e)
        logger.info("✅ Daily candles updated [broker=%s]: %d ok, %d skipped", broker, success, failed)
    except Exception as exc:
        logger.error("❌ Daily candles update failed [broker=%s]: %s", broker, exc, exc_info=True)
    finally:
        db.close()


def _auto_exit_check():
    """Check TP/SL/Trailing stops and auto-exit positions."""
    db = SessionLocal()
    try:
        exited = run_auto_exit(db)
        if exited:
            logger.info(f"🚪 Auto-exited {len(exited)} position(s): {exited}")
    except Exception:
        logger.exception("❌ Auto-exit check failed")
    finally:
        db.close()


def _mtm_update_job():
    """Update MTM for all open paper positions (runs every 15s during market hours)."""
    db = SessionLocal()
    try:
        from app.core.execution.paper_mtm import update_paper_mtm
        update_paper_mtm(db)
    except Exception as e:
        logger.debug("MTM update skipped: %s", e)
    finally:
        db.close()


def _update_5m_candles():
    """Update 5-minute candles for intraday strategies."""
    from app.core.market.provider import get_data_broker
    from app.core.broker.registry import BrokerUnsupportedError
    broker = get_data_broker()
    logger.info("⏱️ Running 5m candle update [broker=%s]", broker)
    db = SessionLocal()
    try:
        symbols = _get_daily_symbols()[:30]
        for sym in ["NIFTY", "BANKNIFTY", "FINNIFTY"] + symbols:
            try:
                fetch_5m_candles(db, sym, days=30)
            except BrokerUnsupportedError as e:
                logger.error("❌ 5m candles: broker '%s' does not support historical data — %s", broker, e)
                break
            except Exception as e:
                logger.warning("Skip 5m %s [broker=%s]: %s", sym, broker, e)
        logger.info("✅ 5m candles updated [broker=%s]", broker)
    except Exception as exc:
        logger.error("❌ 5m candle update failed [broker=%s]: %s", broker, exc, exc_info=True)
    finally:
        db.close()


def _update_1h_candles():
    """Update 1-hour candles for swing/intraday strategies."""
    from app.core.market.provider import get_data_broker
    from app.core.broker.registry import BrokerUnsupportedError
    broker = get_data_broker()
    logger.info("⏱️ Running 1h candle update [broker=%s]", broker)
    db = SessionLocal()
    try:
        symbols = _get_daily_symbols()
        for sym in ["NIFTY", "BANKNIFTY", "FINNIFTY"] + symbols:
            try:
                fetch_1h_candles(db, sym, days=60)
            except BrokerUnsupportedError as e:
                logger.error("❌ 1h candles: broker '%s' does not support historical data — %s", broker, e)
                break
            except Exception as e:
                logger.warning("Skip 1h %s [broker=%s]: %s", sym, broker, e)
        logger.info("✅ 1h candles updated [broker=%s]", broker)
    except Exception as exc:
        logger.error("❌ 1h candle update failed [broker=%s]: %s", broker, exc, exc_info=True)
    finally:
        db.close()


def _train_ml_model():
    """Train stock ML model on NIFTY100 symbols with 500+ days of daily data (weekly job)."""
    logger.info("⏱️ Running ML model training with 500+ days of NIFTY100 data")
    
    db = SessionLocal()
    try:
        from app.core.ml.config import StockMLConfig
        from app.core.ml.stock_model import train_stock_model
        from app.db.models_candles import CandleDaily
        from sqlalchemy import func
        
        config = StockMLConfig()
        if not config.enabled:
            logger.info("⏩ ML training skipped (STOCK_ML_ENABLED=false)")
            return
        
        # Get NIFTY100 symbols (top 100 by data volume with 500+ days minimum)
        try:
            query = db.query(CandleDaily.symbol, func.count(CandleDaily.id).label('count')).group_by(
                CandleDaily.symbol
            ).having(func.count(CandleDaily.id) >= 500).order_by(
                func.count(CandleDaily.id).desc()
            ).limit(150)  # Get up to 150 symbols for better training
            
            symbols = [row[0] for row in query.all()]
            
            if not symbols:
                # Fallback: Get all symbols if 500 days not available yet
                symbols = [s[0] for s in db.query(CandleDaily.symbol).distinct().all()]
                if len(symbols) > 100:
                    symbols = symbols[:100]
        except Exception as e:
            logger.warning(f"Error getting NIFTY100 symbols: {e}")
            symbols = _get_daily_symbols()
        
        if not symbols:
            logger.warning("No symbols with 500+ days of data for ML training")
            return
        
        logger.info(f"📊 Training ML model on {len(symbols)} NIFTY100 symbols with 500+ days of daily candle data")
        
        # Train on daily timeframe (better for swing trading ML)
        metadata = train_stock_model(db, symbols, config)
        
        accuracy = metadata.get('accuracy', 'N/A')
        precision = metadata.get('precision', 'N/A')
        total_samples = metadata.get('total_samples', 0)
        logger.info(f"✅ ML model trained: Accuracy={accuracy}, Precision={precision}, Samples={total_samples}")
    except ImportError:
        logger.warning("ML modules not available, skipping training")
    except Exception:
        logger.exception("❌ ML model training failed")
    finally:
        db.close()


def start_candle_scheduler():
    # Scheduler is always started before this is called (by _start_always_on_scheduler).
    # Do NOT guard on scheduler.running — just add/replace the job.
    if not scheduler.running:
        scheduler.start()
        logger.info("Candle scheduler started (fresh start)")

    scheduler.add_job(
        func=_update,
        trigger="cron",
        day_of_week="mon-fri",
        hour="9-15",
        minute="*/5",
        id="candle_15m_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    logger.info("Candle scheduler registered (candle_15m_job)")

    # Defer initial run to avoid blocking startup (prevents 504)
    from datetime import datetime, timedelta
    scheduler.add_job(
        func=_update,
        trigger="date",
        run_date=datetime.now() + timedelta(seconds=10),
        id="candle_15m_initial_run",
        replace_existing=True,
    )


def start_vix_scheduler(delay_minutes: int = 2):
    """Start daily VIX update scheduler (runs at market close).
    
    Args:
        delay_minutes: Delay in minutes before running initial VIX update (default: 2 minutes)
    """
    if not scheduler.running:
        logger.warning("Cannot start VIX scheduler: main scheduler not running")
        return
    
    # Schedule daily VIX update at 3:45 PM IST (market close is 3:30 PM)
    scheduler.add_job(
        func=_update_daily_vix,
        trigger="cron",
        hour=15,
        minute=45,
        id="daily_vix_job",
        replace_existing=True,
        max_instances=1,
    )
    
    # Schedule initial run after delay to avoid blocking startup
    if delay_minutes > 0:
        from datetime import datetime, timedelta
        run_time = datetime.now() + timedelta(minutes=delay_minutes)
        scheduler.add_job(
            func=_update_daily_vix,
            trigger="date",
            run_date=run_time,
            id="vix_initial_run",
            replace_existing=True,
        )
        logger.info(f"VIX scheduler started (daily: 3:45 PM IST, initial run: {delay_minutes}m delay)")
    else:
        logger.info("VIX daily scheduler started (3:45 PM IST)")
        _update_daily_vix()


def start_daily_candles_scheduler(delay_minutes: int = 5):
    """Start daily candle update scheduler (runs after market close).
    
    Args:
        delay_minutes: Delay in minutes before running initial backfill (default: 5 minutes)
                      Set to 0 to run immediately on startup
    """
    if not scheduler.running:
        logger.warning("Cannot start daily candles scheduler: main scheduler not running")
        return

    scheduler.add_job(
        func=_update_daily_candles,
        trigger="cron",
        day_of_week="mon-fri",
        hour=15,
        minute=50,
        id="daily_candles_job",
        replace_existing=True,
        max_instances=1,
        misfire_grace_time=3600,
    )

    # Schedule initial backfill after delay to avoid blocking startup
    if delay_minutes > 0:
        from datetime import datetime, timedelta
        run_time = datetime.now() + timedelta(minutes=delay_minutes)
        scheduler.add_job(
            func=_update_daily_candles,
            trigger="date",
            run_date=run_time,
            id="daily_candles_initial_run",
            replace_existing=True,
            misfire_grace_time=3600,  # run even if up to 1h late (e.g. container restart)
        )
        logger.info(f"Daily candles scheduler started (daily: 3:50 PM IST, initial backfill: {delay_minutes}m delay)")
    else:
        logger.info("Daily candles scheduler started (3:50 PM IST)")
        _update_daily_candles()


def initialize_vix_data():
    """Initialize VIX historic data on startup."""
    logger.info("🔄 Initializing VIX historic data...")
    
    db = SessionLocal()
    try:
        success = initialize_vix_historic_data(db)
        if success:
            logger.info("✅ VIX historic data initialized")
            return True
        else:
            logger.warning("Could not initialize VIX data from Zerodha")
            logger.info("   → Try running fetch_vix_historic_from_zerodha manually")
            return False
    except Exception as e:
        logger.exception(f"❌ VIX initialization failed: {e}")
        return False
    finally:
        db.close()


def start_auto_exit_scheduler():
    """Start TP/SL/Trailing stop monitoring (runs every 10 seconds during market hours 9:15 AM - 3:30 PM)."""
    if not scheduler.running:
        logger.warning("Cannot start auto-exit scheduler: main scheduler not running")
        return
    
    # Run every 10 seconds during market hours (9:00 AM - 3:30 PM IST).
    # hour="9-15" only fires up to 15:59 but we need 15:30; the job itself
    # is a no-op outside 9:15-15:30 so extending to hour="9-15" is fine —
    # the extra 30 min (15:30-15:59) is harmless (positions already squared off).
    scheduler.add_job(
        func=_auto_exit_check,
        trigger="cron",
        day_of_week="mon-fri",
        hour="9-15",  # covers 9:00-15:59; market closes 15:30
        second="*/10",
        id="auto_exit_job",
        replace_existing=True,
        max_instances=1,
    )

    # MTM update: every 15 seconds during market hours.
    # Websocket periodic_mtm_updates also calls this but only when clients are connected.
    # This job ensures REST API positions stay fresh even with no WS clients.
    scheduler.add_job(
        func=_mtm_update_job,
        trigger="cron",
        day_of_week="mon-fri",
        hour="9-15",
        second="*/15",
        id="paper_mtm_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    
    logger.info("Auto-exit scheduler started (every 10 seconds, market hours only)")


def start_ml_training_scheduler():
    """Start weekly ML model training (runs every Sunday at 4 AM IST)."""
    if not scheduler.running:
        logger.warning("Cannot start ML training scheduler: main scheduler not running")
        return
    
    scheduler.add_job(
        func=_train_ml_model,
        trigger="cron",
        day_of_week="sun",  # Sunday
        hour=4,  # 4 AM IST
        minute=0,
        id="ml_training_job",
        replace_existing=True,
        max_instances=1,
    )
    
    logger.info("ML training scheduler started (Sundays at 4 AM IST)")


def start_intraday_candles_scheduler(delay_minutes: int = 3):
    """Start 5m and 1h candle update schedulers.
    - 5m candles: every 10 minutes during market hours (top 30 stocks + indices)
    - 1h candles: every hour during market hours (all NIFTY100 + indices)
    """
    if not scheduler.running:
        logger.warning("Cannot start intraday candles scheduler: main scheduler not running")
        return

    # 5-minute candles: fetch every 10 minutes during market hours
    scheduler.add_job(
        func=_update_5m_candles,
        trigger="cron",
        day_of_week="mon-fri",
        hour="9-15",
        minute="*/10",
        id="candle_5m_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )

    # 1-hour candles: fetch every hour during market hours
    scheduler.add_job(
        func=_update_1h_candles,
        trigger="cron",
        day_of_week="mon-fri",
        hour="9-15",
        minute=5,  # 5 minutes past each hour
        id="candle_1h_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )

    # Initial backfill after delay
    if delay_minutes > 0:
        from datetime import datetime, timedelta
        run_5m = datetime.now() + timedelta(minutes=delay_minutes)
        run_1h = datetime.now() + timedelta(minutes=delay_minutes + 1)
        scheduler.add_job(
            func=_update_5m_candles,
            trigger="date",
            run_date=run_5m,
            id="candle_5m_initial_run",
            replace_existing=True,
            misfire_grace_time=3600,
        )
        scheduler.add_job(
            func=_update_1h_candles,
            trigger="date",
            run_date=run_1h,
            id="candle_1h_initial_run",
            replace_existing=True,
            misfire_grace_time=3600,
        )

    logger.info("Intraday candles scheduler started (5m: every 10min, 1h: every hour)")


def stop_scheduler():
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")

# ── ADD THIS FUNCTION to scheduler.py ───────────────────────────────────────
def start_expiry_exit_scheduler():
    """
    Phase 2: Expiry-day force-exit job.

    Runs every minute during market hours (9:15 AM–3:20 PM IST, Mon–Fri).
    The job itself only acts when it's past the 3:15 PM cutoff AND open
    positions exist that expire today — so it's a no-op on non-expiry days.
    """
    if not scheduler.running:
        logger.warning("Cannot start expiry-exit scheduler: main scheduler not running")
        return

    scheduler.add_job(
        func=_expiry_day_exit_job,
        trigger="cron",
        day_of_week="mon-fri",
        hour="9-15",       # 9 AM to 3 PM
        minute="*",        # every minute
        id="expiry_exit_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )

    logger.info("Expiry-day exit scheduler started (every 1 min, 9:15–3:20 PM IST)")


def start_twitter_sentiment_scheduler():
    """
    Start Twitter sentiment monitoring (runs every 15 minutes during market hours).
    
    Fetches tweets from tracked accounts, analyzes sentiment, and creates alerts
    for high-impact tweets.
    """
    if not scheduler.running:
        logger.warning("Cannot start Twitter sentiment scheduler: main scheduler not running")
        return
    
    # Run every 15 minutes during market hours (9:15 AM - 3:30 PM IST)
    scheduler.add_job(
        func=_update_twitter_sentiment,
        trigger="cron",
        day_of_week="mon-fri",
        hour="9-15",  # 9 AM to 3 PM
        minute="*/15",  # Every 15 minutes
        id="twitter_sentiment_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    
    logger.info("Twitter sentiment scheduler started (every 15 min, market hours only)")


def _strategy_discovery_job():
    """Run batched multi-timeframe strategy discovery and persist the cursor between runs."""
    universe = os.getenv("STRATEGY_DISCOVERY_UNIVERSE", "NIFTY50").strip() or "NIFTY50"
    timeframes = _discovery_timeframes()
    # 0 or a negative value means unlimited. Batch size remains a bounded
    # processing window so one scheduled run cannot overwhelm the worker.
    max_candidates = int(os.getenv("STRATEGY_DISCOVERY_MAX_CANDIDATES", "0") or 0)
    batch_size = max(int(os.getenv("STRATEGY_DISCOVERY_BATCH_SIZE", "200") or 200), 1)
    top_n = max(int(os.getenv("STRATEGY_DISCOVERY_TOP_N", "5") or 5), 1)
    min_score = float(os.getenv("STRATEGY_DISCOVERY_MIN_SCORE", "30") or 30)
    min_annual_return = float(os.getenv("STRATEGY_DISCOVERY_MIN_ANNUAL_RETURN", "8") or 8)
    min_trades = max(int(os.getenv("STRATEGY_DISCOVERY_MIN_TRADES", "8") or 8), 1)
    max_drawdown = float(os.getenv("STRATEGY_DISCOVERY_MAX_DRAWDOWN", "25") or 25)
    progress = _load_discovery_state()
    state_key = f"{universe}|{'|'.join(timeframes)}"
    state_row = dict((progress.get("strategy_batches") or {}).get(state_key) or {})
    cursor = int(state_row.get("next_offset", 0) or 0)

    logger.info(
        "⏱️ Running batched strategy discovery | universe=%s | timeframes=%s | batch_size=%s | cursor=%s",
        universe,
        ", ".join(timeframes),
        batch_size,
        cursor,
    )

    db = SessionLocal()
    try:
        from app.api.routes.condition_scanner import BacktestRequest, _run_backtest_for_strategy_payload
        from app.core.condition_strategy_lab import generate_candidate_strategies, score_backtest_summary, select_diverse_top
        from app.core.utils.time import now_ist
        from app.db.models_condition_strategy import ConditionStrategy, ConditionStrategyBacktest

        candidates_by_timeframe = {
            timeframe: generate_candidate_strategies(
                timeframe=timeframe,
                universe=universe,
                max_candidates=max_candidates,
            )
            for timeframe in timeframes
        }
        candidate_pool = _interleave_discovery_candidates(candidates_by_timeframe)
        if max_candidates > 0:
            candidate_pool = candidate_pool[:max_candidates]
        batch = _slice_discovery_batch(candidate_pool, start_offset=cursor, batch_size=batch_size)
        batch_candidates = batch["items"]

        if not batch_candidates:
            logger.info("⏩ Strategy discovery skipped: no candidates available")
            return

        req = BacktestRequest(
            initial_capital=100000.0,
            position_size_pct=10.0,
            max_open_trades=5,
        )

        ranked: list[dict] = []
        for candidate in batch_candidates:
            try:
                result = _run_backtest_for_strategy_payload(candidate, req, db)
                summary = result.get("summary") or {}
                ranked.append(
                    {
                        "strategy": candidate,
                        "summary": summary,
                        "score": score_backtest_summary(summary),
                        "final_capital": result.get("final_capital"),
                        "error": result.get("error"),
                    }
                )
            except Exception as exc:
                ranked.append(
                    {
                        "strategy": candidate,
                        "summary": {},
                        "score": -1e9,
                        "final_capital": None,
                        "error": str(exc),
                    }
                )

        ranked.sort(
            key=lambda item: (
                item["score"],
                float((item.get("summary") or {}).get("annual_return_pct") or 0.0),
                -float((item.get("summary") or {}).get("max_drawdown_pct") or 0.0),
                float((item.get("summary") or {}).get("sharpe_ratio") or 0.0),
            ),
            reverse=True,
        )

        rolling_top_results = _merge_discovery_leaderboard(
            state_row.get("rolling_top_results") or [],
            ranked,
            top_n=max(top_n, 5),
        )

        qualified = [
            item
            for item in ranked
            if _qualifies_for_auto_save(
                item,
                min_score=min_score,
                min_annual_return=min_annual_return,
                min_trades=min_trades,
                max_drawdown=max_drawdown,
            )
        ]

        preview = select_diverse_top(
            qualified if qualified else ranked,
            top_n=top_n,
            max_per_family=1,
            fill_remaining=True,
        )
        to_save = select_diverse_top(
            qualified,
            top_n=top_n,
            max_per_family=1,
            fill_remaining=False,
        ) if qualified else []

        existing_names = {name for (name,) in db.query(ConditionStrategy.name).all()}
        saved: list[str] = []
        for rank, item in enumerate(to_save, start=1):
            strategy = item["strategy"]
            base_name = f"[Auto] {strategy['name']}"
            save_name = base_name
            suffix = 2
            while save_name in existing_names:
                save_name = f"{base_name} #{suffix}"
                suffix += 1

            summary = item.get("summary") or {}
            row = ConditionStrategy(
                name=save_name,
                description=(
                    f"Batched auto-discovery #{rank} | Timeframe={strategy.get('timeframe')} | "
                    f"Score={item['score']} | AnnualReturn={summary.get('annual_return_pct', 0):.1f}% | "
                    f"Sharpe={summary.get('sharpe_ratio', 0)}"
                ),
                strategy_type=strategy.get("strategy_type", "Equity Swing"),
                direction=strategy.get("direction", "BUY"),
                timeframe=strategy.get("timeframe", "Day"),
                universe=strategy.get("universe", universe),
                instruments=strategy.get("instruments", []),
                entry_conditions=strategy.get("entry_conditions", []),
                exit_config=strategy.get("exit_config", {}),
                is_active=True,
                auto_scan_enabled=False,
                auto_amount=10000.0,
            )
            db.add(row)
            db.flush()

            bt = ConditionStrategyBacktest(
                strategy_id=row.id,
                strategy_name=save_name,
                start_date="",
                end_date="",
                initial_capital=100000.0,
                final_capital=item.get("final_capital"),
                result={
                    "summary": summary,
                    "strategy": strategy,
                    "discovery_batch": {
                        "start": batch["start_offset"],
                        "end": batch["end_offset"],
                        "total": batch["total"],
                    },
                },
            )
            db.add(bt)
            db.flush()
            row.last_backtest_at = now_ist()
            row.last_backtest_id = bt.id
            existing_names.add(save_name)
            saved.append(save_name)

        db.commit()

        state_row.update(
            {
                "last_run_at": now_ist().isoformat(),
                "next_offset": batch["next_offset"],
                "pool_total": batch["total"],
                "last_batch_start": batch["start_offset"],
                "last_batch_end": batch["end_offset"],
                "last_batch_tested": len(batch_candidates),
                "qualified_count": len(qualified),
                "saved_count": len(saved),
                "saved_names": saved,
                "completed_cycle": bool(batch["completed_cycle"]),
                "cycle_count": int(state_row.get("cycle_count", 0) or 0) + (1 if batch["completed_cycle"] else 0),
                "top_results": [
                    {
                        "name": item.get("strategy", {}).get("name"),
                        "timeframe": item.get("strategy", {}).get("timeframe"),
                        "score": item.get("score"),
                        "annual_return_pct": (item.get("summary") or {}).get("annual_return_pct"),
                        "max_drawdown_pct": (item.get("summary") or {}).get("max_drawdown_pct"),
                    }
                    for item in preview[:top_n]
                ],
                "rolling_top_results": rolling_top_results[: max(top_n, 5)],
            }
        )
        progress.setdefault("strategy_batches", {})[state_key] = state_row
        progress["runs"] = int(progress.get("runs", 0) or 0) + 1
        _save_discovery_state(progress)

        logger.info(
            "✅ Strategy discovery batch complete | tested=%s | qualified=%s | saved=%s | range=%s-%s/%s | next_offset=%s",
            len(batch_candidates),
            len(qualified),
            len(saved),
            batch["start_offset"] + 1,
            batch["end_offset"],
            batch["total"],
            batch["next_offset"],
        )

        try:
            from app.services.notifications import NotificationService

            svc = NotificationService(db)
            lines = [
                "🔬 <b>Batched Strategy Discovery</b>",
                f"Universe: {universe}",
                f"Timeframes: {', '.join(timeframes)}",
                f"Range: {batch['start_offset'] + 1}-{batch['end_offset']} / {batch['total']}",
                f"Qualified: {len(qualified)} | Saved: {len(saved)}",
            ]
            if rolling_top_results:
                lines.append("")
                lines.append("🏆 Rolling Top 5")
                for idx, row in enumerate(rolling_top_results[:5], start=1):
                    lines.append(
                        f"{idx}. {row.get('name')} [{row.get('timeframe')}] | "
                        f"score={row.get('score')} | annual={row.get('annual_return_pct')}%"
                    )
            elif preview:
                lines.append("")
                for idx, item in enumerate(preview[:top_n], start=1):
                    summary = item.get("summary") or {}
                    strategy = item.get("strategy") or {}
                    lines.append(
                        f"{idx}. {strategy.get('name')} [{strategy.get('timeframe')}] | "
                        f"score={item.get('score')} | return={summary.get('annual_return_pct', 0)}%"
                    )
            svc._send_telegram("\n".join(lines))
        except Exception:
            pass

    except Exception:
        logger.exception("❌ Strategy discovery job failed")
    finally:
        db.close()


def _strategy_decay_job():
    """Daily strategy decay check at 4:30 PM IST."""
    logger.info("⏱️ Running strategy decay check")
    db = SessionLocal()
    try:
        from app.core.strategy_decay import run_decay_check_and_notify
        run_decay_check_and_notify(db)
    except Exception:
        logger.exception("❌ Strategy decay job failed")
    finally:
        db.close()


def start_strategy_decay_scheduler():
    """Run strategy decay check daily at 4:45 PM IST (after discovery at 4:30)."""
    if not scheduler.running:
        logger.warning("Cannot start strategy decay scheduler: main scheduler not running")
        return
    scheduler.add_job(
        func=_strategy_decay_job,
        trigger="cron",
        day_of_week="mon-fri",
        hour=16,
        minute=45,
        id="strategy_decay_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    logger.info("Strategy decay scheduler started (Mon-Fri at 4:45 PM IST)")


def start_strategy_discovery_scheduler():
    """Run batched strategy discovery daily at 4:30 PM IST (after candles + VIX are updated)."""
    if not scheduler.running:
        logger.warning("Cannot start strategy discovery scheduler: main scheduler not running")
        return

    scheduler.add_job(
        func=_strategy_discovery_job,
        trigger="cron",
        day_of_week="mon-fri",
        hour=16,
        minute=30,
        id="strategy_discovery_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    logger.info("Strategy discovery scheduler started (Mon-Fri at 4:30 PM IST)")


def start_neon_sync_scheduler():
    "No-op: Neon cloud sync removed (SQLite-only)."
    pass


def start_zerodha_auto_login_scheduler():
    """Zerodha auto-login removed — no-op kept for import compatibility."""
    pass


def start_watchlist_analysis_scheduler():
    """
    Schedule daily AI agent analysis for all watchlist symbols at 8:45 AM IST (Mon-Fri).
    Runs before market open (9:15 AM) so decisions are ready when trading starts.
    """
    if not scheduler.running:
        logger.warning("Cannot start watchlist analysis scheduler: main scheduler not running")
        return

    def _watchlist_analysis_job():
        try:
            from app.services.trading_agents import run_watchlist_analysis
            count = run_watchlist_analysis()
            logger.info("🤖 Watchlist AI analysis: started %d jobs", count)
        except Exception as e:
            logger.warning("Watchlist AI analysis job failed: %s", e)

    scheduler.add_job(
        func=_watchlist_analysis_job,
        trigger="cron",
        day_of_week="mon-fri",
        hour=8,
        minute=45,
        id="watchlist_ai_analysis_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    logger.info("Watchlist AI analysis scheduler started (Mon-Fri at 8:45 AM IST)")


def start_nifty100_reconciliation_scheduler():
    """Schedule daily AI analysis for the Nifty100 universe at 8:55 AM IST (Mon-Fri)."""
    if not scheduler.running:
        logger.warning("Cannot start Nifty100 reconciliation scheduler: main scheduler not running")
        return

    def _nifty100_job():
        try:
            from app.services.trading_agents import run_nifty100_reconciliation
            count = run_nifty100_reconciliation()
            logger.info("🤖 Nifty100 reconciliation: queued %d jobs", count)
        except Exception as e:
            logger.warning("Nifty100 reconciliation job failed: %s", e)

    scheduler.add_job(
        func=_nifty100_job,
        trigger="cron",
        day_of_week="mon-fri",
        hour=8,
        minute=55,
        id="nifty100_reconciliation_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    logger.info("Nifty100 reconciliation scheduler started (Mon-Fri at 8:55 AM IST)")


def start_holdings_reconciliation_scheduler():
    """Schedule daily AI analysis for Zerodha holdings at 9:05 AM IST (Mon-Fri)."""
    if not scheduler.running:
        logger.warning("Cannot start holdings reconciliation scheduler: main scheduler not running")
        return

    def _holdings_job():
        try:
            from app.services.trading_agents import run_holdings_reconciliation
            count = run_holdings_reconciliation()
            logger.info("🤖 Holdings reconciliation: queued %d jobs", count)
        except Exception as e:
            logger.warning("Holdings reconciliation job failed: %s", e)

    scheduler.add_job(
        func=_holdings_job,
        trigger="cron",
        day_of_week="mon-fri",
        hour=9,
        minute=5,
        id="holdings_reconciliation_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    logger.info("Holdings reconciliation scheduler started (Mon-Fri at 9:05 AM IST)")


def start_holdings_auto_exit_scheduler():
    """Start holdings auto-exit scheduler (every 1 min during market hours)."""
    if not scheduler.running:
        logger.warning("Cannot start holdings auto-exit scheduler: main scheduler not running")
        return

    from app.core.exit.holdings_auto_exit import start_holdings_exit_scheduler
    start_holdings_exit_scheduler(scheduler)
    logger.info("Holdings auto-exit scheduler registered")


# -- NSE High-Impact Filing Alerts -----------------------------------------

# Tracks already-notified filings so we don't re-alert on the same announcement.
# Key: "SYMBOL|headline[:80]"  Value: epoch timestamp when first seen.
_NOTIFIED_FILINGS: dict = {}
_FILING_DEDUP_TTL = 3600 * 6  # 6 hours
# Epoch of the last successful poll -- only filings newer than this are alerted.
# Initialised to (now - 10 min) so the very first run picks up recent filings
# but not the entire historical backlog.
import time as _time

def _load_last_poll_at() -> float:
    """Load persisted poll timestamp so restarts don't miss overnight filings."""
    try:
        p = Path(__file__).resolve().parents[2] / "data" / "nse_filing_last_poll.txt"
        if p.exists():
            val = float(p.read_text().strip())
            # Cap lookback at 18 hours (covers overnight + weekend gap)
            return max(val, _time.time() - 18 * 3600)
    except Exception:
        pass
    return _time.time() - 600  # fallback: 10 min

def _save_last_poll_at(ts: float) -> None:
    try:
        p = Path(__file__).resolve().parents[2] / "data" / "nse_filing_last_poll.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(str(ts))
    except Exception:
        pass

_LAST_FILING_POLL_AT: float = _load_last_poll_at()
_IS_FIRST_FILING_RUN: bool = True  # cap alerts on first run to avoid flood

import re as _re

# Categories that are always treated as HIGH impact regardless of keyword match
_HIGH_IMPACT_CATEGORIES = {
    "acquisition", "merger", "amalgamation", "takeover", "open offer",
    "buyback", "delisting", "rights issue", "qip", "fpo", "ipo",
    "board meeting", "dividend", "bonus", "stock split", "results",
    "quarterly results", "annual results", "financial results",
    "change in management", "ceo", "resignation",
    "regulatory", "sebi", "nclt", "insolvency", "fraud", "penalty",
    "litigation", "court order", "arrest",
    # Order wins / contracts
    "bagging", "receiving of orders", "order win", "order receipt",
    "letter of award", "letter of intent",
    "new order", "work order", "project award",
    "order received", "order bagged", "order secured",
    "award of contract", "contract awarded", "contract won",
}

# Word-boundary patterns for short keywords that cause substring false positives
_HIGH_WORD_PATTERNS = [
    _re.compile(r'\bfir\b'),        # FIR (not "confirmation", "first", "firm")
    _re.compile(r'\bloa\b'),        # LOA (not "float", "loan")
    _re.compile(r'\bloi\b'),        # LOI (not "exploit")
    _re.compile(r'\bmd\b'),         # MD (not "amended", "cmd")
    _re.compile(r'\bdirector\b'),   # director appointment/resignation
]


def _classify_filing_impact(headline: str, category: str) -> str:
    """Return HIGH / MEDIUM / LOW based on headline and category keywords."""
    text = (headline + " " + category).lower()

    # Substring-safe HIGH keywords
    for kw in _HIGH_IMPACT_CATEGORIES:
        if kw in text:
            return "HIGH"

    # Word-boundary HIGH patterns (short tokens that cause false positives as substrings)
    for pat in _HIGH_WORD_PATTERNS:
        if pat.search(text):
            return "HIGH"

    medium_kws = {
        "agreement", "mou", "joint venture", "subsidiary", "investment",
        "capacity", "expansion", "contract", "collaboration",
        "rating", "credit", "debt", "ncd", "debenture",
        "press release", "investor presentation",
        "strategic", "manufacturing",
        "arrangements", "partnership",
    }
    for kw in medium_kws:
        if kw in text:
            return "MEDIUM"
    return "LOW"


def _check_nse_high_impact_filings():
    """
    Poll NSE corporate announcements every 5 minutes.
    Sends Telegram + in-app notification for HIGH and MEDIUM impact filings.
    Deduplicates within a 6-hour window so the same filing is never sent twice.
    Only alerts on filings newer than the previous poll to prevent startup flood.
    """
    import time
    global _LAST_FILING_POLL_AT, _IS_FIRST_FILING_RUN

    logger.debug("Checking NSE high-impact filings")

    try:
        from app.api.routes.nse_data import _nse_get
        data = _nse_get(
            "/api/corporate-announcements",
            "/companies-listing/corporate-filings-announcements",
            params={"index": "equities"},
        )
    except Exception as e:
        logger.warning("NSE filing poll failed: %s", e)
        return

    if not data:
        logger.debug("NSE filing poll returned no data")
        return

    rows = data if isinstance(data, list) else (data.get("data") or [])

    now = time.time()
    expired = [k for k, v in _NOTIFIED_FILINGS.items() if now - v > _FILING_DEDUP_TTL]
    for k in expired:
        _NOTIFIED_FILINGS.pop(k, None)

    _new_poll_at = now

    def _parse_nse_ts(ts_str: str) -> float:
        if not ts_str:
            return 0.0
        from datetime import datetime as _dt
        for fmt in ("%d-%b-%Y %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d-%b-%Y"):
            try:
                # Parse as IST (UTC+5:30 = +19800s)
                return _dt.strptime(ts_str.strip(), fmt).timestamp() - 19800
            except ValueError:
                continue
        return 0.0

    db = SessionLocal()
    try:
        from app.services.notifications import NotificationService
        svc = NotificationService(db)

        notified = 0
        # First run cap: allow up to 10 alerts (overnight filings are genuinely new,
        # not a backlog — but still cap to avoid Telegram flood on very active nights)
        first_run_cap = 10 if _IS_FIRST_FILING_RUN else 999

        for row in rows[:80]:
            if notified >= first_run_cap:
                break

            symbol = (row.get("symbol") or "").strip().upper()
            if not symbol:
                continue

            headline = (
                row.get("desc") or row.get("attchmntText") or
                row.get("subject") or row.get("purpose") or ""
            ).strip()
            if not headline:
                continue

            category = (row.get("attchmntType") or row.get("category") or "Announcement").strip()
            company = (row.get("sm_name") or row.get("companyName") or symbol).strip()
            pdf_url = row.get("attchmntFile") or row.get("pdfUrl")
            published_at = row.get("sort_date") or row.get("date") or ""

            # Skip filings older than the last poll window (prevents startup flood)
            filing_ts = _parse_nse_ts(published_at)
            if filing_ts and filing_ts < _LAST_FILING_POLL_AT:
                continue

            impact = _classify_filing_impact(headline, category)
            if impact == "LOW":
                continue
            # First run: allow HIGH + MEDIUM (overnight filings are genuinely new)
            if _IS_FIRST_FILING_RUN and impact == "LOW":
                continue

            dedup_key = f"{symbol}|{headline[:80]}"
            if dedup_key in _NOTIFIED_FILINGS:
                continue

            _NOTIFIED_FILINGS[dedup_key] = now
            svc.notify_nse_filing(
                symbol=symbol,
                company=company,
                headline=headline,
                category=category,
                impact=impact,
                pdf_url=pdf_url,
                published_at=published_at,
            )
            notified += 1

            # Async PDF analysis in background thread (non-blocking)
            try:
                import threading
                from app.services.filing_pdf_analyzer import analyze_filing, store_filing_analysis

                def _analyse_and_store(sym, comp, hl, cat, imp, purl, pub, dk):
                    try:
                        result = analyze_filing(
                            symbol=sym, company=comp, headline=hl,
                            category=cat, impact=imp, pdf_url=purl,
                            published_at=pub, dedup_key=dk,
                        )
                        store_filing_analysis(result)
                    except Exception as _e:
                        logger.warning("Filing PDF analysis failed [%s]: %s", sym, _e)

                threading.Thread(
                    target=_analyse_and_store,
                    args=(symbol, company, headline, category, impact, pdf_url, published_at, dedup_key),
                    daemon=True,
                    name=f"filing-pdf-{symbol}",
                ).start()
            except Exception as _te:
                logger.warning("Could not start filing PDF analysis thread: %s", _te)

        if notified:
            logger.info("NSE filing alerts sent: %d", notified)
        else:
            logger.info("NSE filing check: no new HIGH/MEDIUM filings found")

        # Advance poll cursor so next run only sees genuinely new filings
        _LAST_FILING_POLL_AT = _new_poll_at
        _save_last_poll_at(_new_poll_at)
        _IS_FIRST_FILING_RUN = False

    except Exception:
        logger.exception("NSE filing notification job failed")
    finally:
        db.close()


def _nse_snapshot_job():
    """
    Proactively fetch and persist all NSE data types to DB every 30 minutes.
    Each fetch also updates the in-process TTL cache, so API responses are fast.
    """
    logger.info("⏱️ Running NSE snapshot job")
    from app.api.routes.nse_data import (
        _nse_get, _cache_set, _persist_nse_snapshot,
        _CACHE,
    )
    from datetime import datetime

    def _run(data_type, path, referer, params=None):
        try:
            data = _nse_get(path, referer, params)
            if data is not None:
                _persist_nse_snapshot(data_type, data)
                logger.debug("NSE snapshot saved: %s", data_type)
        except Exception as e:
            logger.warning("NSE snapshot job failed for %s: %s", data_type, e)

    _run("vix",               "/api/allIndices",                    "/market-data-pre-open/")
    _run("block_deals",       "/api/block-deal",                    "/market-data-pre-open/block-deal")
    # F&O ban — try all known paths
    for _ban_path in ("/api/fo-sec-ban", "/api/foBanList", "/api/fo-ban-list"):
        try:
            d = _nse_get(_ban_path, "/market-data-pre-open/fo-sec-ban")
            if d is not None:
                _persist_nse_snapshot("fo_ban", d)
                _persist_nse_snapshot("ban_history", d)
                break
        except Exception as _e:
            logger.warning("NSE snapshot fo_ban %s failed: %s", _ban_path, _e)
    _run("corporate_actions", "/api/corporates-corporateActions",   "/companies-listing/corporate-filings-corporate-actions", {"index": "equities"})
    _run("announcements",     "/api/corporate-announcements",       "/companies-listing/corporate-filings-announcements",     {"index": "equities"})
    _run("insider_trading",   "/api/corporate-announcements",       "/companies-listing/corporate-filings-announcements",     {"index": "sast"})
    _run("market_turnover",   "/api/market-turnover",               "/market-data-pre-open/")
    logger.info("✅ NSE snapshot job complete")


def start_nse_snapshot_scheduler():
    """Persist all NSE data to DB every 30 minutes (no time gate)."""
    if not scheduler.running:
        logger.warning("Cannot start NSE snapshot scheduler: main scheduler not running")
        return

    from apscheduler.triggers.interval import IntervalTrigger
    import threading

    scheduler.add_job(
        func=_nse_snapshot_job,
        trigger="cron",
        day_of_week="mon-fri",
        hour="9-15",
        minute="*/30",
        id="nse_snapshot_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=300,
    )
    threading.Thread(target=_nse_snapshot_job, name="nse-snapshot-initial", daemon=True).start()
    logger.info("NSE snapshot scheduler started (every 30 min, market hours Mon-Fri)")


def start_nse_filing_alerts_scheduler():
    """
    Poll NSE corporate announcements every 30 minutes (always, no time gate).
    Fires once immediately on startup, then every 30 min.
    """
    if not scheduler.running:
        logger.warning("Cannot start NSE filing alerts scheduler: main scheduler not running")
        return

    from apscheduler.triggers.interval import IntervalTrigger
    import threading

    # Every 2 min during market + post-market hours
    scheduler.add_job(
        func=_check_nse_high_impact_filings,
        trigger="cron",
        day_of_week="mon-fri",
        hour="9-16",
        minute="*/2",
        id="nse_filing_alerts_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=300,
    )

    # Pre-market catch-up at 8:30 AM — picks up ALL overnight filings
    # _LAST_FILING_POLL_AT is initialised to now-24h so this run sees everything
    # posted since yesterday's last poll, including late-night board meeting results,
    # SEBI orders, earnings releases, etc.
    scheduler.add_job(
        func=_check_nse_high_impact_filings,
        trigger="cron",
        day_of_week="mon-fri",
        hour=8,
        minute=30,
        id="nse_filing_premarket_job",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=1800,
    )

    threading.Thread(target=_check_nse_high_impact_filings, name="nse-filing-initial", daemon=True).start()
    logger.info("NSE filing alerts scheduler started (pre-market 8:30 AM + every 2 min 9 AM-4 PM, Mon-Fri)")