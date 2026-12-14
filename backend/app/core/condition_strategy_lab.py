from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from itertools import product
from typing import Any, Dict, List


_TIMEFRAME_PROFILES: Dict[str, Dict[str, Any]] = {
    "Day": {
        "sl_pct": 2.5,
        "tp_pct": 12.0,
        "tsl_pct": 2.0,
        "require_htf_confirm": False,
        "htf_timeframe": None,
        "atr_period": 14,
        "atr_multiplier": 2.0,
        "risk_per_trade_pct": 1.0,
        "apply_slippage": True,
        "slippage_pct": 0.05,
        "walk_forward_windows": 4,
        "walk_forward_train_pct": 70.0,
        "volume_breakout_floors": (800000, 1500000, 2500000),
    },
    "1 Hour": {
        "sl_pct": 2.2,
        "tp_pct": 5.8,
        "tsl_pct": 1.2,
        "require_htf_confirm": True,
        "htf_timeframe": "Day",
        "atr_period": 14,
        "atr_multiplier": 1.6,
        "risk_per_trade_pct": 0.8,
        "apply_slippage": True,
        "slippage_pct": 0.08,
        "walk_forward_windows": 4,
        "walk_forward_train_pct": 67.0,
        "volume_breakout_floors": (250000, 500000, 900000),
    },
    "15 Min": {
        "sl_pct": 1.2,
        "tp_pct": 3.2,
        "tsl_pct": 0.8,
        "require_htf_confirm": True,
        "htf_timeframe": "1 Hour",
        "atr_period": 14,
        "atr_multiplier": 1.35,
        "risk_per_trade_pct": 0.6,
        "apply_slippage": True,
        "slippage_pct": 0.12,
        "walk_forward_windows": 3,
        "walk_forward_train_pct": 65.0,
        "volume_breakout_floors": (75000, 150000, 300000),
    },
    "5 Min": {
        "sl_pct": 0.9,
        "tp_pct": 2.4,
        "tsl_pct": 0.6,
        "require_htf_confirm": True,
        "htf_timeframe": "15 Min",
        "atr_period": 14,
        "atr_multiplier": 1.2,
        "risk_per_trade_pct": 0.45,
        "apply_slippage": True,
        "slippage_pct": 0.15,
        "walk_forward_windows": 3,
        "walk_forward_train_pct": 65.0,
        "volume_breakout_floors": (30000, 60000, 120000),
    },
    "1 Min": {
        "sl_pct": 0.6,
        "tp_pct": 1.5,
        "tsl_pct": 0.4,
        "require_htf_confirm": True,
        "htf_timeframe": "5 Min",
        "atr_period": 14,
        "atr_multiplier": 1.0,
        "risk_per_trade_pct": 0.3,
        "apply_slippage": True,
        "slippage_pct": 0.2,
        "walk_forward_windows": 2,
        "walk_forward_train_pct": 60.0,
        "volume_breakout_floors": (15000, 30000, 60000),
    },
}


def _strategy_type_for_timeframe(timeframe: str) -> str:
    return "Equity Swing" if timeframe == "Day" else "Equity Intraday"


def _timeframe_profile(timeframe: str) -> Dict[str, Any]:
    return deepcopy(_TIMEFRAME_PROFILES.get(timeframe, _TIMEFRAME_PROFILES["1 Hour"]))


def _default_exit_config(timeframe: str, *, style: str = "trend") -> Dict[str, Any]:
    profile = _timeframe_profile(timeframe)
    style_multipliers = {
        "trend": (1.0, 1.0, 1.0),
        "mean_reversion": (0.82, 0.82, 0.75),
        "breakout": (1.1, 1.18, 1.05),
        "position": (1.25, 1.3, 1.1),
    }
    sl_mult, tp_mult, tsl_mult = style_multipliers.get(style, style_multipliers["trend"])

    return {
        "sl_pct": round(profile["sl_pct"] * sl_mult, 2),
        "tp_pct": round(profile["tp_pct"] * tp_mult, 2),
        "tsl_pct": round(profile["tsl_pct"] * tsl_mult, 2),
        "exit_mode": "percentage",
        "require_htf_confirm": bool(profile.get("require_htf_confirm")),
        "htf_timeframe": profile.get("htf_timeframe"),
        "use_atr_sizing": True,
        "atr_period": int(profile.get("atr_period", 14) or 14),
        "atr_multiplier": float(profile.get("atr_multiplier", 1.5) or 1.5),
        "risk_per_trade_pct": float(profile.get("risk_per_trade_pct", 1.0) or 1.0),
        "apply_slippage": bool(profile.get("apply_slippage", True)),
        "slippage_pct": float(profile.get("slippage_pct", 0.1) or 0.0),
        "walk_forward_enabled": True,
        "walk_forward_windows": int(profile.get("walk_forward_windows", 3) or 3),
        "walk_forward_train_pct": float(profile.get("walk_forward_train_pct", 67.0) or 67.0),
    }


def _volume_breakout_floors(timeframe: str) -> tuple[int, ...]:
    profile = _timeframe_profile(timeframe)
    floors = profile.get("volume_breakout_floors") or (800000, 1500000, 2500000)
    return tuple(int(x) for x in floors)


def _base_strategy(
    *,
    name: str,
    description: str,
    direction: str,
    timeframe: str,
    universe: str,
    entry_conditions: List[Dict[str, Any]],
    exit_config: Dict[str, Any],
) -> Dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "strategy_type": _strategy_type_for_timeframe(timeframe),
        "direction": direction,
        "timeframe": timeframe,
        "instruments": [],
        "universe": universe,
        "entry_conditions": deepcopy(entry_conditions),
        "exit_config": deepcopy(exit_config),
        "is_active": False,
        "auto_scan_enabled": False,
        "auto_amount": 10000.0,
    }


def generate_candidate_strategies(
    *,
    timeframe: str = "Day",
    universe: str = "NIFTY50",
    max_candidates: int = 0,
) -> List[Dict[str, Any]]:
    """Generate a stratified grid around Supertrend, TEMA, RSI, ADX, volume and exits."""
    # max_candidates <= 0 means unlimited. Keeping batch/execution limits
    # separate prevents an artificial 500-strategy discovery ceiling.

    timeframe = timeframe if timeframe in _TIMEFRAME_PROFILES else "1 Hour"
    supertrend_periods = (7, 10, 14)
    supertrend_multipliers = (2.0, 2.5, 3.0)
    tema_periods = (14, 21, 34) if timeframe == "Day" else (9, 14, 21)
    rsi_floors = (50, 55, 60)
    adx_floors = (18, 22, 25)
    volume_floors = _volume_breakout_floors(timeframe)
    exit_grids = {
        "Day": ((2.0, 3.0, 4.0), (5.0, 8.0, 10.0, 12.0)),
        "1 Hour": ((1.0, 1.5, 2.0), (2.0, 3.0, 4.0, 5.0, 6.0)),
        "15 Min": ((0.8, 1.0, 1.5), (1.5, 2.5, 3.5, 4.5)),
        "5 Min": ((0.5, 0.75, 1.0), (1.0, 1.5, 2.0, 2.5)),
        "1 Min": ((0.3, 0.5, 0.75), (0.6, 1.0, 1.5, 2.0)),
    }
    sl_values, tp_values = exit_grids[timeframe]
    combinations = [
        values
        for values in product(
            supertrend_periods,
            supertrend_multipliers,
            tema_periods,
            rsi_floors,
            adx_floors,
            volume_floors,
            sl_values,
            tp_values,
        )
        if values[-1] >= values[-2] * 1.5
    ]

    if max_candidates > 0 and len(combinations) > max_candidates:
        if max_candidates == 1:
            combinations = [combinations[0]]
        else:
            sample_indexes = {
                round(index * (len(combinations) - 1) / (max_candidates - 1))
                for index in range(max_candidates)
            }
            combinations = [
                values for index, values in enumerate(combinations)
                if index in sample_indexes
            ]

    base_exit = _default_exit_config(timeframe, style="trend")
    candidates: List[Dict[str, Any]] = []
    for st_period, st_multiplier, tema_period, rsi_floor, adx_floor, volume_floor, sl, tp in combinations:
        name = (
            f"LAB Supertrend TEMA Trend ST{st_period}x{st_multiplier:g} TEMA{tema_period} "
            f"RSI{rsi_floor} ADX{adx_floor} VOL{volume_floor} "
            f"SL{sl:g} TP{tp:g} {timeframe}"
        )
        exit_config = {
            **base_exit,
            "sl_pct": sl,
            "tp_pct": tp,
            "tsl_pct": 0.0,
        }
        candidates.append(
            _base_strategy(
                name=name,
                description=(
                    "Long trend strategy requiring bullish Supertrend, price above TEMA, "
                    "RSI and ADX strength, and minimum traded volume."
                ),
                direction="BUY",
                timeframe=timeframe,
                universe=universe,
                entry_conditions=[
                    {
                        "indicator": "SUPERTREND",
                        "params": {"period": st_period, "multiplier": st_multiplier},
                        "comparator": "higher_than",
                        "value": "0",
                    },
                    {
                        "indicator": "TEMA",
                        "params": {"period": tema_period},
                        "comparator": "lower_than",
                        "value": "Close(0)",
                    },
                    {
                        "indicator": "RSI",
                        "params": {"period": 14},
                        "comparator": "higher_than",
                        "value": str(rsi_floor),
                    },
                    {
                        "indicator": "ADX",
                        "params": {"period": 14},
                        "comparator": "higher_than",
                        "value": str(adx_floor),
                    },
                    {
                        "indicator": "VOLUME",
                        "params": {},
                        "comparator": "higher_than",
                        "value": str(volume_floor),
                    },
                ],
                exit_config=exit_config,
            )
        )

    return candidates


def score_backtest_summary(summary: Dict[str, Any]) -> float:
    """Score backtest summary — ROI-first ranking.
    Primary: annual_return and total_return.
    Secondary: drawdown control and trade quality.
    Penalties: tiny samples, catastrophic drawdown, zero-edge trades.
    """
    total_return = float(summary.get("total_return_pct") or 0.0)
    annual_return = float(summary.get("annual_return_pct") or 0.0)
    sharpe = float(summary.get("sharpe_ratio") or 0.0)
    profit_factor = float(summary.get("profit_factor") or 0.0)
    win_rate = float(summary.get("win_rate") or 0.0)
    max_drawdown = float(summary.get("max_drawdown_pct") or 0.0)
    total_trades = int(summary.get("total_trades") or 0)
    avg_win = float(summary.get("avg_win_pct") or 0.0)
    avg_loss = abs(float(summary.get("avg_loss_pct") or 0.0))
    symbols_traded = int(summary.get("symbols_traded") or 0)
    walk_forward_pass_rate = float(summary.get("walk_forward_pass_rate_pct") or 0.0)
    total_slippage_cost = float(summary.get("total_slippage_cost") or 0.0)

    if total_trades <= 0 or symbols_traded <= 0:
        return -1e9

    # Reject strategies with negative returns outright
    if annual_return <= 0 or total_return <= 0:
        return -1e9

    capped_pf = min(profit_factor, 10.0)

    # Return/drawdown ratio — rewards high return with controlled drawdown
    return_drawdown_ratio = annual_return / max(1.0, max_drawdown)

    # Expectancy per trade
    expectancy = 0.0
    if avg_loss > 0:
        expectancy = (win_rate / 100.0) * avg_win - (1.0 - win_rate / 100.0) * avg_loss

    # Bonuses
    trade_bonus = min(total_trades, 100) * 0.2          # more trades = more confidence
    breadth_bonus = min(symbols_traded, 15) * 1.0       # works across symbols
    walk_forward_bonus = walk_forward_pass_rate * 0.5   # out-of-sample robustness

    # Penalties
    small_sample_penalty = max(0, 20 - total_trades) * 3.0   # harsh on <20 trades
    high_drawdown_penalty = max(0.0, max_drawdown - 20.0) * 2.0  # penalise >20% DD
    slippage_penalty = min(total_slippage_cost / 200.0, 30.0)

    score = (
        # ROI is the primary driver
        annual_return * 5.0
        + total_return * 1.0
        + return_drawdown_ratio * 15.0   # best single metric for risk-adjusted ROI
        # Quality multipliers
        + sharpe * 8.0
        + capped_pf * 6.0
        + expectancy * 5.0
        + walk_forward_bonus
        + trade_bonus
        + breadth_bonus
        # Penalties
        - small_sample_penalty
        - high_drawdown_penalty
        - slippage_penalty
    )
    return round(score, 2)


def strategy_family(strategy: Dict[str, Any]) -> str:
    """Classify a generated condition strategy into a broad family bucket."""
    name = str(strategy.get("name") or "").upper()
    if "SUPERTREND TEMA" in name:
        timeframe = str(strategy.get("timeframe") or "").upper().replace(" ", "_")
        return f"SUPERTREND_TEMA_TREND_{timeframe}" if timeframe else "SUPERTREND_TEMA_TREND"
    if "EMA TREND" in name:
        return "EMA_TREND"
    if "SMA CROSS" in name:
        return "SMA_CROSS"
    if "SMA POSITION" in name:
        return "SMA_POSITION"
    if "WMA TREND" in name:
        return "WMA_TREND"
    if "DEMA TEMA" in name:
        return "DEMA_TEMA_TREND"
    if "RSI REBOUND" in name or "RSI FADE" in name:
        return "RSI_MEAN_REVERSION"
    if "RSI REGIME" in name:
        return "RSI_REGIME_MOMENTUM"
    if "MACD BREAKOUT" in name or "MACD BREAKDOWN" in name:
        return "MACD_MOMENTUM"
    if "STOCH MACD" in name:
        return "STOCH_MACD"
    if "STOCH PULLBACK" in name:
        return "STOCH_PULLBACK"
    if "BB MEANREV" in name:
        return "BB_MEAN_REVERSION"
    if "BB MOMENTUM" in name:
        return "BB_MOMENTUM"
    if "VOLUME BREAKOUT" in name:
        return "VOLUME_BREAKOUT"
    if "EMA" in name:
        return "EMA_MISC"
    if "RSI" in name:
        return "RSI_MISC"
    if "MACD" in name:
        return "MACD_MISC"
    return "OTHER"


def select_diverse_top(
    ranked_results: List[Dict[str, Any]],
    *,
    top_n: int,
    max_per_family: int = 3,
    fill_remaining: bool = True,
) -> List[Dict[str, Any]]:
    """Pick top-ranked strategies with family diversity constraints."""
    if top_n <= 0:
        return []

    if max_per_family <= 0:
        max_per_family = 1

    family_counts = defaultdict(int)
    family_buckets = defaultdict(list)
    selected: List[Dict[str, Any]] = []

    for item in ranked_results:
        family = strategy_family(item.get("strategy") or {})
        family_buckets[family].append(item)

    families_ordered = sorted(
        family_buckets.keys(),
        key=lambda fam: family_buckets[fam][0].get("score", -1e9),
        reverse=True,
    )

    cursors = {fam: 0 for fam in families_ordered}
    while len(selected) < top_n:
        picked_in_round = False
        for family in families_ordered:
            if family_counts[family] >= max_per_family:
                continue
            idx = cursors[family]
            if idx >= len(family_buckets[family]):
                continue
            selected.append(family_buckets[family][idx])
            cursors[family] += 1
            family_counts[family] += 1
            picked_in_round = True
            if len(selected) >= top_n:
                break
        if not picked_in_round:
            break

    if fill_remaining and len(selected) < top_n:
        selected_ids = {id(x) for x in selected}
        for item in ranked_results:
            if id(item) in selected_ids:
                continue
            selected.append(item)
            if len(selected) >= top_n:
                break

    return selected


def generate_exit_param_combinations(
    *,
    sl_values: List[float],
    tp_values: List[float],
    tsl_values: List[float],
    max_combos: int = 0,
    min_reward_risk: float = 1.3,
    max_tsl_to_tp_ratio: float = 0.8,
) -> List[Dict[str, float]]:
    """Generate valid exit parameter combinations for optimization sweeps."""
    combos: List[Dict[str, float]] = []
    seen = set()

    for sl in sl_values:
        for tp in tp_values:
            if tp <= sl:
                continue
            reward_risk = tp / sl if sl > 0 else 0
            if reward_risk < min_reward_risk:
                continue
            for tsl in tsl_values:
                if tsl < 0:
                    continue
                if tsl >= tp:
                    continue
                if tp > 0 and (tsl / tp) > max_tsl_to_tp_ratio:
                    continue
                key = (round(float(sl), 4), round(float(tp), 4), round(float(tsl), 4))
                if key in seen:
                    continue
                seen.add(key)
                combos.append(
                    {
                        "sl_pct": float(key[0]),
                        "tp_pct": float(key[1]),
                        "tsl_pct": float(key[2]),
                        "exit_mode": "percentage",
                    }
                )

    combos.sort(key=lambda c: (c["sl_pct"], c["tp_pct"], c["tsl_pct"]))
    if max_combos > 0:
        return combos[:max_combos]
    return combos


def expand_strategies_with_exit_variants(
    strategies: List[Dict[str, Any]],
    *,
    exit_combos: List[Dict[str, float]],
) -> List[Dict[str, Any]]:
    """Clone strategy list into multiple variants with different exit configs."""
    if not exit_combos:
        return [dict(s) for s in strategies]

    expanded: List[Dict[str, Any]] = []
    for strategy in strategies:
        base_name = str(strategy.get("name") or "LAB Strategy")
        for combo in exit_combos:
            variant = dict(strategy)
            variant["name"] = (
                f"{base_name} SL{combo['sl_pct']} TP{combo['tp_pct']} TSL{combo['tsl_pct']}"
            )
            variant["exit_config"] = dict(combo)
            variant["exit_optimization"] = {
                "base_name": base_name,
                "sl_pct": combo["sl_pct"],
                "tp_pct": combo["tp_pct"],
                "tsl_pct": combo["tsl_pct"],
            }
            expanded.append(variant)

    return expanded