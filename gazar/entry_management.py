"""Stage 3.7: explainable entry context and hypothetical position management.

Research/planning only. This module never places, modifies, or closes broker orders.
All prices/ATR values must refer to the same symbol and completed-bar snapshot.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from math import isfinite


def _finite_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


@dataclass(frozen=True)
class EntryContext:
    direction: str
    current_price: float
    zone_low: float
    zone_high: float
    atr: float
    sweep_confirmed: bool = False
    reclaim_confirmed: bool = False
    structure_confirmed: bool = False
    displacement_confirmed: bool = False
    spread: float = 0.0
    max_spread: float | None = None
    zone_tolerance_atr: float = 0.25


@dataclass(frozen=True)
class EntryAssessment:
    direction: str
    zone_status: str
    score: int
    decision: str
    evidence: tuple[str, ...]
    cautions: tuple[str, ...]
    def to_dict(self): return asdict(self)


def assess_entry(c: EntryContext) -> EntryAssessment:
    if not isinstance(c.direction, str):
        raise ValueError("Direction must be BUY or SELL.")
    side = c.direction.upper()
    nums = (c.current_price, c.zone_low, c.zone_high, c.atr, c.spread, c.zone_tolerance_atr)
    if side not in {"BUY", "SELL"}: raise ValueError("Direction must be BUY or SELL.")
    if not all(_finite_number(x) for x in nums): raise ValueError("Entry inputs must be finite numbers.")
    if any(type(flag) is not bool for flag in (
            c.sweep_confirmed, c.reclaim_confirmed,
            c.structure_confirmed, c.displacement_confirmed)):
        raise ValueError("Entry confirmation flags must be booleans.")
    if c.atr <= 0 or c.zone_low > c.zone_high or c.spread < 0 or c.zone_tolerance_atr < 0:
        raise ValueError("ATR, zone geometry, spread, or tolerance is invalid.")
    if c.max_spread is not None and (not _finite_number(c.max_spread) or c.max_spread < 0):
        raise ValueError("Maximum spread must be finite and non-negative.")
    tolerance = c.atr * c.zone_tolerance_atr
    if c.zone_low <= c.current_price <= c.zone_high:
        zone = "INSIDE_ZONE"
    elif c.current_price < c.zone_low and c.zone_low - c.current_price <= tolerance:
        zone = "NEAR_ZONE_BELOW"
    elif c.current_price > c.zone_high and c.current_price - c.zone_high <= tolerance:
        zone = "NEAR_ZONE_ABOVE"
    else:
        zone = "AWAY_FROM_ZONE"
    evidence, cautions, score = [], [], 0
    for flag, points, label in (
        (c.sweep_confirmed, 20, "Liquidity sweep context confirmed."),
        (c.reclaim_confirmed, 20, "Reclaim back through the relevant level confirmed."),
        (c.structure_confirmed, 25, "Directional structure confirmation present."),
        (c.displacement_confirmed, 15, "Displacement evidence present."),
    ):
        if flag: score += points; evidence.append(label)
    if zone == "INSIDE_ZONE": score += 20; evidence.append("Price is inside the candidate entry zone.")
    elif zone.startswith("NEAR_ZONE"): score += 10; cautions.append("Price is near, but not inside, the candidate zone.")
    else: cautions.append("Price is outside the candidate entry zone.")
    if c.max_spread is not None and c.spread > c.max_spread:
        cautions.append("Spread exceeds configured maximum; entry is vetoed.")
    if not c.structure_confirmed: cautions.append("No directional structure confirmation; avoid treating the zone alone as a signal.")
    if not c.sweep_confirmed: cautions.append("No confirmed liquidity sweep; sweep-based confirmation is absent.")
    if c.max_spread is not None and c.spread > c.max_spread:
        decision = "VETO_SPREAD"
    elif zone == "AWAY_FROM_ZONE": decision = "WAIT_FOR_ZONE"
    elif score >= 75 and c.structure_confirmed and c.reclaim_confirmed and zone == "INSIDE_ZONE":
        decision = "ENTRY_CONTEXT_CONFIRMED"
    else: decision = "WAIT_FOR_CONFIRMATION"
    return EntryAssessment(side, zone, score, decision, tuple(evidence), tuple(cautions))


@dataclass(frozen=True)
class ManagementConfig:
    break_even_at_r: float = 1.0
    trailing_start_r: float = 1.5
    trailing_atr_multiple: float = 2.0
    target1_r: float = 1.0
    target2_r: float = 2.0


@dataclass(frozen=True)
class PositionSnapshot:
    direction: str
    entry: float
    initial_stop: float
    current_price: float
    atr: float
    highest_since_entry: float
    lowest_since_entry: float
    break_even_activated: bool = False
    trailing_activated: bool = False


@dataclass(frozen=True)
class ManagementAssessment:
    direction: str
    current_r: float
    target1: float
    target2: float
    break_even_activated: bool
    trailing_activated: bool
    proposed_stop: float
    action: str
    reasons: tuple[str, ...]
    def to_dict(self): return asdict(self)


def manage_position(p: PositionSnapshot, cfg: ManagementConfig | None = None) -> ManagementAssessment:
    cfg = cfg or ManagementConfig()
    if not isinstance(p.direction, str):
        raise ValueError("Direction must be BUY or SELL.")
    side = p.direction.upper()
    if side not in {"BUY", "SELL"}: raise ValueError("Direction must be BUY or SELL.")
    if type(p.break_even_activated) is not bool or type(p.trailing_activated) is not bool:
        raise ValueError("Position management state flags must be booleans.")
    vals = (p.entry, p.initial_stop, p.current_price, p.atr, p.highest_since_entry, p.lowest_since_entry,
            cfg.break_even_at_r, cfg.trailing_start_r, cfg.trailing_atr_multiple, cfg.target1_r, cfg.target2_r)
    if not all(_finite_number(x) for x in vals): raise ValueError("Position and management values must be finite numbers.")
    if p.atr <= 0 or cfg.break_even_at_r < 0 or cfg.trailing_start_r < 0 or cfg.trailing_atr_multiple <= 0 or cfg.target1_r <= 0 or cfg.target2_r <= cfg.target1_r:
        raise ValueError("Invalid ATR or management thresholds.")
    risk = p.entry - p.initial_stop if side == "BUY" else p.initial_stop - p.entry
    if risk <= 0: raise ValueError("Initial stop must be on the risk side of entry.")
    if side == "BUY":
        if p.highest_since_entry < max(p.entry, p.current_price) or p.lowest_since_entry > min(p.entry, p.current_price): raise ValueError("High/low tracking bounds are inconsistent.")
        r_now = (p.current_price - p.entry) / risk
        best_price = p.highest_since_entry
        target1, target2 = p.entry + risk*cfg.target1_r, p.entry + risk*cfg.target2_r
        be_hit = p.break_even_activated or best_price >= p.entry + risk*cfg.break_even_at_r
        trail_hit = p.trailing_activated or best_price >= p.entry + risk*cfg.trailing_start_r
        proposed = p.initial_stop
        if be_hit: proposed = max(proposed, p.entry)
        if trail_hit: proposed = max(proposed, best_price - p.atr*cfg.trailing_atr_multiple)
    else:
        if p.lowest_since_entry > min(p.entry, p.current_price) or p.highest_since_entry < max(p.entry, p.current_price): raise ValueError("High/low tracking bounds are inconsistent.")
        r_now = (p.entry - p.current_price) / risk
        best_price = p.lowest_since_entry
        target1, target2 = p.entry - risk*cfg.target1_r, p.entry - risk*cfg.target2_r
        be_hit = p.break_even_activated or best_price <= p.entry - risk*cfg.break_even_at_r
        trail_hit = p.trailing_activated or best_price <= p.entry - risk*cfg.trailing_start_r
        proposed = p.initial_stop
        if be_hit: proposed = min(proposed, p.entry)
        if trail_hit: proposed = min(proposed, best_price + p.atr*cfg.trailing_atr_multiple)
    reasons = [f"Current unrealised movement is {r_now:.2f}R.", "Targets are planning levels, not guaranteed fills."]
    if be_hit: reasons.append("Break-even threshold reached; proposed stop is no worse than entry.")
    if trail_hit: reasons.append("Trailing threshold reached using the best recorded price and current ATR.")
    breached = (p.current_price <= proposed) if side == "BUY" else (p.current_price >= proposed)
    action = ("STOP_LEVEL_BREACHED_REVIEW_EXIT" if breached else
              "UPDATE_STOP_PLAN" if proposed != p.initial_stop else "HOLD_AND_MONITOR")
    if breached: reasons.append("Current price is at or beyond the proposed protective stop; review exit status immediately.")
    return ManagementAssessment(side, round(r_now, 3), round(target1, 8), round(target2, 8), be_hit, trail_hit,
                                round(proposed, 8), action, tuple(reasons))
