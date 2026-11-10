"""GAZAR Stage 5.2: context-aware candlestick and price-action pattern engine.

Only closed bars are classified as CONFIRMED. Intrabar clues are explicitly PROVISIONAL.
Pattern shape alone never constitutes a trade signal.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass
from math import isfinite
from typing import Sequence

@dataclass(frozen=True)
class Candle:
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    closed: bool = True

@dataclass(frozen=True)
class PatternSignal:
    pattern: str
    direction: str
    timeframe: str
    timestamp: int
    state: str
    strength: float
    reasons: tuple[str, ...]
    context: str

    def to_dict(self):
        return asdict(self)

@dataclass(frozen=True)
class CandlestickSnapshot:
    symbol: str
    timeframe: str
    as_of: int
    patterns: tuple[PatternSignal, ...]
    warnings: tuple[str, ...]

    def to_dict(self):
        return {"symbol": self.symbol, "timeframe": self.timeframe, "as_of": self.as_of,
                "patterns": [p.to_dict() for p in self.patterns], "warnings": list(self.warnings)}

def _valid(b: Candle) -> bool:
    vals = (b.open,b.high,b.low,b.close,b.volume)
    return (all(isinstance(x,(int,float)) and isfinite(x) for x in vals)
            and b.low > 0 and b.volume >= 0
            and b.high >= max(b.open,b.close) and b.low <= min(b.open,b.close)
            and b.high >= b.low)

def _shape(b: Candle):
    span=max(b.high-b.low, 1e-12)
    body=abs(b.close-b.open)
    upper=b.high-max(b.open,b.close)
    lower=min(b.open,b.close)-b.low
    return {"range":span,"body":body,"body_ratio":body/span,
            "upper_ratio":upper/span,"lower_ratio":lower/span,
            "bull":b.close>b.open,"bear":b.close<b.open}

def _add(out, name, direction, tf, b, strength, why, context, closed):
    out.append(PatternSignal(name,direction,tf,b.time,
        "CONFIRMED" if closed else "PROVISIONAL",
        round(max(0,min(100,strength)),1),tuple(why),context))

class CandlestickEngine:
    def __init__(self, *, minimum_bars: int = 3):
        if minimum_bars < 3:
            raise ValueError("minimum_bars must be >= 3")
        self.minimum_bars=minimum_bars

    def analyze(self, symbol: str, timeframe: str, bars: Sequence[Candle],
                *, trend: str = "UNKNOWN", location: str = "UNKNOWN",
                atr: float | None = None, include_provisional: bool = False) -> CandlestickSnapshot:
        if not isinstance(symbol,str) or not symbol.strip():
            raise ValueError("symbol must be non-empty")
        if len(bars)<self.minimum_bars:
            raise ValueError(f"At least {self.minimum_bars} candles are required")
        rows=list(bars)
        for i,b in enumerate(rows):
            if not _valid(b):
                raise ValueError(f"Invalid OHLCV candle at index {i}")
            if i and b.time<=rows[i-1].time:
                raise ValueError("Candles must be strictly chronological")
        trend=str(trend).upper()
        location=str(location).upper()
        warnings=[]
        if atr is not None and (not isfinite(atr) or atr<=0):
            raise ValueError("atr must be positive and finite when supplied")
        last=rows[-1]
        if not last.closed and not include_provisional:
            rows=rows[:-1]
            warnings.append("LATEST_BAR_FORMING_IGNORED")
            if len(rows)<self.minimum_bars:
                return CandlestickSnapshot(symbol.upper(),timeframe,rows[-1].time,(),tuple(warnings))
            last=rows[-1]
        sh=[_shape(x) for x in rows]
        i=len(rows)-1; c=rows[i]; x=sh[i]
        out=[]
        context=f"trend={trend};location={location}"
        closed=bool(c.closed)
        # Single candle rejection and indecision patterns.
        if x["body_ratio"]<=0.10:
            _add(out,"DOJI","NEUTRAL",timeframe,c,45,["Very small real body relative to full range."],context,closed)
        if x["body_ratio"]<=0.35 and x["lower_ratio"]>=0.55 and x["upper_ratio"]<=0.18:
            name="HAMMER" if trend in {"DOWN","BEARISH","DOWNTREND"} else "HANGING_MAN"
            strength=68 if name=="HAMMER" and location in {"SUPPORT","DEMAND","DISCOUNT"} else 52
            _add(out,name,"BULLISH" if name=="HAMMER" else "BEARISH",timeframe,c,strength,
                 ["Long lower wick","Small real body near candle high"],
                 context,closed)
        if x["body_ratio"]<=0.35 and x["upper_ratio"]>=0.55 and x["lower_ratio"]<=0.18:
            name="SHOOTING_STAR" if trend in {"UP","BULLISH","UPTREND"} else "INVERTED_HAMMER"
            strength=68 if name=="SHOOTING_STAR" and location in {"RESISTANCE","SUPPLY","PREMIUM"} else 52
            _add(out,name,"BEARISH" if name=="SHOOTING_STAR" else "BULLISH",timeframe,c,strength,
                 ["Long upper wick","Small real body near candle low"],context,closed)
        if x["body_ratio"]>=0.88:
            _add(out,"MARUBOZU","BULLISH" if x["bull"] else "BEARISH",timeframe,c,65,
                 ["Large body with very small combined wicks"],context,closed)
        if x["body_ratio"]<=0.30 and (x["upper_ratio"]>=0.30 or x["lower_ratio"]>=0.30):
            _add(out,"LONG_WICK_REJECTION","BULLISH" if x["lower_ratio"]>x["upper_ratio"] else "BEARISH",
                 timeframe,c,58,["Wick dominates real body"],context,closed)
        # Two-candle patterns.
        if i>=1:
            p,ps=rows[i-1],sh[i-1]
            if ps["bear"] and x["bull"] and c.open<=p.close and c.close>=p.open:
                _add(out,"BULLISH_ENGULFING","BULLISH",timeframe,c,76,
                     ["Bullish body engulfs prior bearish body"],context,closed)
            if ps["bull"] and x["bear"] and c.open>=p.close and c.close<=p.open:
                _add(out,"BEARISH_ENGULFING","BEARISH",timeframe,c,76,
                     ["Bearish body engulfs prior bullish body"],context,closed)
            if ps["bear"] and x["bull"] and c.open<p.low and c.close>(p.open+p.close)/2 and c.close<p.open:
                _add(out,"PIERCING_LINE","BULLISH",timeframe,c,66,
                     ["Bullish close recovers above prior bearish midpoint"],context,closed)
            if ps["bull"] and x["bear"] and c.open>p.high and c.close<(p.open+p.close)/2 and c.close>p.open:
                _add(out,"DARK_CLOUD_COVER","BEARISH",timeframe,c,66,
                     ["Bearish close falls below prior bullish midpoint"],context,closed)
            if ps["bear"] and x["bull"] and c.open>=min(p.open,p.close) and c.close<=max(p.open,p.close):
                _add(out,"BULLISH_HARAMI","BULLISH",timeframe,c,54,
                     ["Small bullish body contained within prior bearish body"],context,closed)
            if ps["bull"] and x["bear"] and c.open>=min(p.open,p.close) and c.close<=max(p.open,p.close):
                _add(out,"BEARISH_HARAMI","BEARISH",timeframe,c,54,
                     ["Small bearish body contained within prior bullish body"],context,closed)
            tol=max((atr or x["range"])*0.05,1e-9)
            if abs(c.high-p.high)<=tol and x["bear"] and ps["bull"]:
                _add(out,"TWEEZER_TOP","BEARISH",timeframe,c,62,
                     ["Consecutive highs are approximately equal"],context,closed)
            if abs(c.low-p.low)<=tol and x["bull"] and ps["bear"]:
                _add(out,"TWEEZER_BOTTOM","BULLISH",timeframe,c,62,
                     ["Consecutive lows are approximately equal"],context,closed)
            if c.high<p.high and c.low>p.low:
                _add(out,"INSIDE_BAR","NEUTRAL",timeframe,c,50,
                     ["Current range is contained within previous range"],context,closed)
            if c.high>p.high and c.low<p.low:
                _add(out,"OUTSIDE_BAR","BULLISH" if x["bull"] else "BEARISH",timeframe,c,57,
                     ["Current range engulfs previous high and low"],context,closed)
        # Three-candle formations.
        if i>=2:
            a,b=rows[i-2],rows[i-1]; sa,sb=sh[i-2],sh[i-1]
            mid=(a.open+a.close)/2
            if sa["bear"] and sa["body_ratio"]>0.45 and sb["body_ratio"]<0.35 and x["bull"] and c.close>mid:
                _add(out,"MORNING_STAR","BULLISH",timeframe,c,78,
                     ["Large bearish candle, indecision candle, bullish recovery above first midpoint"],context,closed)
            if sa["bull"] and sa["body_ratio"]>0.45 and sb["body_ratio"]<0.35 and x["bear"] and c.close<mid:
                _add(out,"EVENING_STAR","BEARISH",timeframe,c,78,
                     ["Large bullish candle, indecision candle, bearish recovery below first midpoint"],context,closed)
            if all(z["bull"] for z in (sa,sb,x)) and a.close<b.close<c.close and all(z["body_ratio"]>0.45 for z in (sa,sb,x)):
                _add(out,"THREE_WHITE_SOLDIERS","BULLISH",timeframe,c,74,
                     ["Three consecutive bullish bodies with rising closes"],context,closed)
            if all(z["bear"] for z in (sa,sb,x)) and a.close>b.close>c.close and all(z["body_ratio"]>0.45 for z in (sa,sb,x)):
                _add(out,"THREE_BLACK_CROWS","BEARISH",timeframe,c,74,
                     ["Three consecutive bearish bodies with falling closes"],context,closed)
        # Optional ATR normalisation note, not a signal by itself.
        if atr:
            if x["range"] > 2.5*atr:
                warnings.append("EXTREME_RANGE_VS_ATR")
        # Do not duplicate a pattern label on the same candle.
        unique={}
        for p in out:
            unique[(p.pattern,p.direction)]=p
        return CandlestickSnapshot(symbol.strip().upper(),timeframe,last.time,
                                   tuple(sorted(unique.values(),key=lambda p:p.strength,reverse=True)),
                                   tuple(warnings))
