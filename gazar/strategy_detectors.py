"""GAZAR Stage 5.3 conservative OHLC strategy-evidence detectors.

Research-only: closed bars only; outputs evidence, never orders or trade instructions.
Pattern recognition is deliberately conservative and must be validated out-of-sample.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass
from math import isfinite
from typing import Sequence

@dataclass(frozen=True)
class Pivot:
    index: int
    price: float
    kind: str

@dataclass(frozen=True)
class DetectorResult:
    evidence: dict[str, bool]
    state: str
    direction: str
    reasons: tuple[str, ...]
    pivots: tuple[dict, ...]
    warnings: tuple[str, ...]
    def to_dict(self): return asdict(self)


def _rows(bars):
    out=[]
    for i,b in enumerate(bars):
        get=lambda k: getattr(b,k) if hasattr(b,k) else b[k]
        o,h,l,c=(float(get(k)) for k in ('open','high','low','close'))
        closed=bool(get('closed')) if (hasattr(b,'closed') or isinstance(b,dict) and 'closed' in b) else True
        if not all(isfinite(x) for x in (o,h,l,c)) or l<=0 or h<max(o,c) or l>min(o,c) or h<l:
            raise ValueError(f'Invalid OHLC bar at index {i}')
        out.append((o,h,l,c,closed))
    # Ignore the current forming candle, never infer confirmed evidence from it.
    return out[:-1] if out and not out[-1][4] else out


def confirmed_pivots(bars: Sequence, *, left: int=3, right: int=3) -> tuple[Pivot,...]:
    if left<1 or right<1: raise ValueError('left and right must be >= 1')
    r=_rows(bars); out=[]
    for i in range(left,len(r)-right):
        hi=r[i][1]; lo=r[i][2]
        before=r[i-left:i]; after=r[i+1:i+right+1]
        if all(hi>x[1] for x in before+after): out.append(Pivot(i,hi,'HIGH'))
        if all(lo<x[2] for x in before+after): out.append(Pivot(i,lo,'LOW'))
    return tuple(sorted(out,key=lambda p:p.index))


def _chart_pattern_evidence(rows, pivots, *, rim_tolerance=0.05,
                            head_prominence=0.03):
    """Conservative pivot-shape checks; breakout evidence uses only the last closed bar."""
    result = {
        "cup_and_handle": False,
        "neckline_break": False,
        "volume_or_close_confirmation": False,
        "head_shoulders": False,
        "neckline": False,
        "breakout_confirmation": False,
        "confirmation": False,
    }
    reasons = []
    direction = "NONE"
    if len(rows) < 30 or len(rows) < 2:
        return result, direction, reasons

    highs = [p for p in pivots if p.kind == "HIGH"]
    lows = [p for p in pivots if p.kind == "LOW"]
    close, previous_close = rows[-1][3], rows[-2][3]

    # Cup with handle: two similar confirmed rims, a material intervening bowl,
    # and a confirmed shallower pullback after the right rim.
    cup_neckline = None
    for left_i in range(len(highs) - 2, -1, -1):
        left = highs[left_i]
        for right_i in range(len(highs) - 1, left_i, -1):
            right = highs[right_i]
            if right.index - left.index < 8:
                continue
            rim = (left.price + right.price) / 2.0
            if abs(left.price - right.price) / rim > rim_tolerance:
                continue
            bowl_lows = [p for p in lows if left.index < p.index < right.index]
            handle_lows = [p for p in lows if p.index > right.index]
            if not bowl_lows or not handle_lows:
                continue
            bottom = min(bowl_lows, key=lambda p: p.price)
            handle = handle_lows[-1]
            depth = rim - bottom.price
            handle_depth = right.price - handle.price
            if depth <= 0 or not 0.05 <= depth / rim <= 0.40:
                continue
            if not 0 < handle_depth <= depth * 0.50:
                continue
            result["cup_and_handle"] = True
            cup_neckline = max(left.price, right.price)
            break
        if result["cup_and_handle"]:
            break
    if cup_neckline is not None:
        if previous_close <= cup_neckline < close:
            result["neckline_break"] = True
            result["volume_or_close_confirmation"] = True
            result["breakout_confirmation"] = True
            result["confirmation"] = True
            direction = "BUY"
            reasons.append("CUP_HANDLE_CLOSED_BREAK_ABOVE_RIM")

    # Head and shoulders: confirmed high/low sequence with matched shoulders and
    # a distinctly taller head; the evidence advances only on neckline breakdown.
    for i in range(len(pivots) - 5, max(-1, len(pivots) - 25), -1):
        seq = pivots[i:i + 5]
        if tuple(p.kind for p in seq) != ("HIGH", "LOW", "HIGH", "LOW", "HIGH"):
            continue
        left_shoulder, left_trough, head, right_trough, right_shoulder = seq
        if right_shoulder.index - left_shoulder.index < 8:
            continue
        shoulder_mean = (left_shoulder.price + right_shoulder.price) / 2.0
        if shoulder_mean <= 0:
            continue
        if abs(left_shoulder.price - right_shoulder.price) / shoulder_mean > rim_tolerance:
            continue
        if head.price < shoulder_mean * (1.0 + head_prominence):
            continue
        result["head_shoulders"] = True
        neckline = (left_trough.price + right_trough.price) / 2.0
        if previous_close >= neckline > close:
            result["neckline"] = True
            result["confirmation"] = True
            direction = "SELL"
            reasons.append("HEAD_SHOULDERS_CLOSED_NECKLINE_BREAK")
        break
    return result, direction, reasons


def _liquidity_run_evidence(rows, pivots, *, pivot_right: int,
                           confirmation_lookback: int = 5):
    """Require a confirmed swing sweep/reclaim followed by same-side displacement."""
    if len(rows) < 16:
        return False, "NONE", []
    confirmation_index = len(rows) - 1
    o, h, low, close = rows[confirmation_index][:4]
    body = abs(close - o)

    # Use only completed bars before the confirmation candle for its ATR baseline.
    ranges = []
    for index in range(max(1, confirmation_index - 14), confirmation_index):
        prev_close = rows[index - 1][3]
        bar_high, bar_low = rows[index][1], rows[index][2]
        ranges.append(max(bar_high - bar_low,
                          abs(bar_high - prev_close),
                          abs(bar_low - prev_close)))
    if not ranges:
        return False, "NONE", []
    atr = sum(ranges) / len(ranges)
    if atr <= 0 or body < 1.25 * atr:
        return False, "NONE", []
    displacement = "BULLISH" if close > o else "BEARISH" if close < o else "NONE"
    if displacement == "NONE":
        return False, "NONE", []

    first_sweep_index = max(0, confirmation_index - confirmation_lookback)
    for pivot in pivots:
        first_confirmed_after_pivot = pivot.index + pivot_right + 1
        start = max(first_sweep_index, first_confirmed_after_pivot)
        for index in range(start, confirmation_index):
            _, sweep_high, sweep_low, sweep_close, _ = rows[index]
            if (displacement == "BULLISH" and pivot.kind == "LOW"
                    and sweep_low < pivot.price and sweep_close > pivot.price):
                return True, "BUY", ["CONFIRMED_LOW_SWEPT_RECLAIMED_THEN_BULLISH_DISPLACEMENT"]
            if (displacement == "BEARISH" and pivot.kind == "HIGH"
                    and sweep_high > pivot.price and sweep_close < pivot.price):
                return True, "SELL", ["CONFIRMED_HIGH_SWEPT_RECLAIMED_THEN_BEARISH_DISPLACEMENT"]
    return False, "NONE", []


def _breakout_candle_displacement(rows, index: int, direction: str,
                                 *, period: int = 14) -> bool:
    ranges = []
    for cursor in range(max(1, index - period), index):
        previous_close = rows[cursor - 1][3]
        high, low = rows[cursor][1], rows[cursor][2]
        ranges.append(max(high - low, abs(high - previous_close),
                          abs(low - previous_close)))
    if not ranges:
        return False
    open_price, _, _, close, _ = rows[index]
    direction_aligned = (
        direction == "BUY" and close > open_price
    ) or (direction == "SELL" and close < open_price)
    return (direction_aligned
            and abs(close - open_price) >= 1.25 * (sum(ranges) / len(ranges)))


def _latest_confirmed_breakout(rows, pivots, *, pivot_right: int,
                               lookback: int = 5):
    """Find a recent close break of the latest pivot known at the break time."""
    latest_index = len(rows) - 1
    first_index = max(1, latest_index - lookback)
    events = []
    for index in range(first_index, latest_index + 1):
        previous_close, close = rows[index - 1][3], rows[index][3]
        available_highs = [
            pivot for pivot in pivots
            if pivot.kind == "HIGH" and pivot.index + pivot_right < index
        ]
        available_lows = [
            pivot for pivot in pivots
            if pivot.kind == "LOW" and pivot.index + pivot_right < index
        ]
        if available_highs:
            level = max(available_highs, key=lambda pivot: pivot.index).price
            if previous_close <= level < close:
                events.append((index, "BUY", level))
        if available_lows:
            level = max(available_lows, key=lambda pivot: pivot.index).price
            if previous_close >= level > close:
                events.append((index, "SELL", level))

    latest = latest_index
    for index, direction, level in reversed(events):
        subsequent_closes = [rows[i][3] for i in range(index + 1, latest + 1)]
        if direction == "BUY" and any(close <= level for close in subsequent_closes):
            continue
        if direction == "SELL" and any(close >= level for close in subsequent_closes):
            continue
        return {
            "index": index,
            "direction": direction,
            "level": level,
            "displacement": _breakout_candle_displacement(rows, index, direction),
        }
    return None


def detect_strategy_evidence(bars: Sequence, *, pivot_left:int=3, pivot_right:int=3,
                             tolerance:float=0.003) -> DetectorResult:
    """Detect a small, explicit set of confirmed structures from one timeframe.

    The output intentionally does not claim that all 22 strategies are detected.
    """
    if not 0 < tolerance < 0.05: raise ValueError('tolerance must be between 0 and 0.05')
    r=_rows(bars)
    if len(r)<max(20,pivot_left+pivot_right+5):
        return DetectorResult({},'INSUFFICIENT_DATA','NONE',(),(),('INSUFFICIENT_CLOSED_BARS',))
    piv=confirmed_pivots(bars,left=pivot_left,right=pivot_right)
    highs=[p for p in piv if p.kind=='HIGH']; lows=[p for p in piv if p.kind=='LOW']
    last=r[-1]; close=last[3]; prev=r[-2][3]
    confirmed_highs = [p for p in highs if p.index < len(r)-pivot_right]
    confirmed_lows = [p for p in lows if p.index < len(r)-pivot_right]
    # Breaks use the latest confirmed structural level, not the all-history extreme.
    recent_high = confirmed_highs[-1].price if confirmed_highs else None
    recent_low = confirmed_lows[-1].price if confirmed_lows else None
    evidence={k:False for k in ('pullback','bullish_pullback','bearish_pullback',
        'continuation_confirmation','liquidity_run','breakout','close_acceptance',
        'breakout_displacement',
        'retest','hold_confirmation','false_breakout','reclaim','cup_and_handle','neckline_break',
        'bullish_false_breakout','bearish_false_breakout','bullish_reclaim','bearish_reclaim',
        'head_shoulders','neckline','resistance_level','breakout_acceptance',
        'bullish_breakout_acceptance','pattern_confirmation',
        'volume_or_close_confirmation','breakout_confirmation','confirmation')}
    reasons=[]; direction='NONE'
    # Preserve a recent confirmed breakout while waiting for the later retest bar.
    breakout_event = _latest_confirmed_breakout(
        r, piv, pivot_right=pivot_right, lookback=5,
    )
    if breakout_event is not None:
        level = breakout_event["level"]
        direction = breakout_event["direction"]
        evidence["breakout"] = True
        evidence["close_acceptance"] = True
        evidence["breakout_acceptance"] = True
        evidence["breakout_displacement"] = breakout_event["displacement"]
        if direction == "BUY":
            evidence["bullish_breakout_acceptance"] = True
            evidence["resistance_level"] = True
            if breakout_event["index"] == len(r) - 1:
                reasons.append("CLOSED_BAR_BREAK_ABOVE_CONFIRMED_SWING_HIGH")
            elif last[2] <= level * (1 + tolerance) and last[2] >= level * (1 - tolerance):
                evidence["retest"] = evidence["hold_confirmation"] = True
                reasons.append("RECENT_BREAK_RETESTED_AND_CLOSED_ABOVE_SWING_HIGH")
        else:
            if breakout_event["index"] == len(r) - 1:
                reasons.append("CLOSED_BAR_BREAK_BELOW_CONFIRMED_SWING_LOW")
            elif last[1] >= level * (1 - tolerance) and last[1] <= level * (1 + tolerance):
                evidence["retest"] = evidence["hold_confirmation"] = True
                reasons.append("RECENT_BREAK_RETESTED_AND_CLOSED_BELOW_SWING_LOW")
    # Failed break/reclaim only when a prior close breached a pivot and latest closed candle reclaims it.
    if recent_high and prev>recent_high and close<recent_high:
        evidence['false_breakout']=evidence['reclaim']=True
        evidence['bearish_false_breakout']=evidence['bearish_reclaim']=True
        direction='SELL'; reasons.append('FAILED_UPSIDE_BREAK_RECLAIMED_BELOW_LEVEL')
    if recent_low and prev<recent_low and close>recent_low:
        evidence['false_breakout']=evidence['reclaim']=True
        evidence['bullish_false_breakout']=evidence['bullish_reclaim']=True
        direction='BUY'; reasons.append('FAILED_DOWNSIDE_BREAK_RECLAIMED_ABOVE_LEVEL')
    liquidity_run, liquidity_direction, liquidity_reasons = _liquidity_run_evidence(
        r, piv, pivot_right=pivot_right
    )
    evidence['liquidity_run'] = liquidity_run
    if liquidity_run:
        direction = liquidity_direction
        reasons.extend(liquidity_reasons)
    # Pullback evidence requires a directional sequence of confirmed swing points and retracement.
    if len(highs)>=2 and len(lows)>=2:
        up=highs[-1].price>highs[-2].price and lows[-1].price>lows[-2].price
        down=highs[-1].price<highs[-2].price and lows[-1].price<lows[-2].price
        recent_range=max(x[1] for x in r[-10:])-min(x[2] for x in r[-10:])
        if up and close<highs[-1].price and close>lows[-1].price and recent_range>0:
            evidence['pullback']=evidence['bullish_pullback']=True
            direction='BUY'; reasons.append('HIGHER_SWINGS_WITH_RETRACEMENT_INTACT')
        if down and close>lows[-1].price and close<highs[-1].price and recent_range>0:
            evidence['pullback']=evidence['bearish_pullback']=True
            direction='SELL'; reasons.append('LOWER_SWINGS_WITH_RETRACEMENT_INTACT')
    # Candidate resistance is only reported from confirmed highs; no automatic acceptance claim.
    if len(highs)>=2 and abs(highs[-1].price-highs[-2].price)/max(highs[-1].price,highs[-2].price) <= tolerance:
        evidence['resistance_level']=True; reasons.append('TWO_CONFIRMED_SWING_HIGHS_WITHIN_TOLERANCE')
    pattern_evidence, pattern_direction, pattern_reasons = _chart_pattern_evidence(
        r, piv, rim_tolerance=0.05
    )
    evidence.update(pattern_evidence)
    if pattern_direction != "NONE":
        direction = pattern_direction
    reasons.extend(pattern_reasons)
    return DetectorResult(evidence,'CONFIRMED_EVIDENCE' if any(evidence.values()) else 'NO_CONFIRMED_EVIDENCE',
        direction,tuple(reasons),tuple(asdict(p) for p in piv),())
