"""Stage 4.3: competing, explainable market-path hypotheses (research only).

Uses only bars supplied up to the assessment timestamp. Scores are evidence points,
not probabilities. Historical outcome evaluation is deliberately separate.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from math import isfinite
from typing import Iterable
from .market_engine import Bar, true_ranges

@dataclass(frozen=True)
class PathScenario:
    name: str
    direction: str
    score: float
    rank: str
    thesis: str
    supporting_evidence: tuple[str, ...]
    invalidation_level: float | None
    watch_for: str

@dataclass(frozen=True)
class PredictiveScenarioSnapshot:
    symbol: str
    as_of: int
    close: float
    atr: float
    scenarios: tuple[PathScenario, ...]
    leading_scenario: str
    decision: str
    summary: str
    def to_dict(self): return asdict(self)

class PredictiveScenarioEngine:
    """Ranks plausible next-path hypotheses without claiming to predict the future."""
    def __init__(self, lookback: int = 20, minimum_bars: int = 15):
        if lookback < 5 or minimum_bars < 5 or minimum_bars > lookback:
            raise ValueError('Require lookback >= minimum_bars >= 5.')
        self.lookback, self.minimum_bars = lookback, minimum_bars

    def analyze(self, symbol: str, bars: Iterable[Bar]) -> PredictiveScenarioSnapshot:
        data = list(bars)
        if len(data) < self.minimum_bars:
            raise ValueError(f'At least {self.minimum_bars} bars are required.')
        if not str(symbol).strip(): raise ValueError('symbol is required.')
        for i, b in enumerate(data):
            vals = (b.open,b.high,b.low,b.close,b.volume)
            if not all(isfinite(float(x)) for x in vals): raise ValueError('Bars must contain finite values.')
            if b.high < max(b.open,b.close,b.low) or b.low > min(b.open,b.close): raise ValueError('Invalid candle geometry.')
            if b.volume < 0: raise ValueError('Volume cannot be negative.')
            if i and b.time <= data[i-1].time: raise ValueError('Bars must be strictly chronological.')
        data = data[-self.lookback:]
        last, prior = data[-1], data[:-1]
        atr_values = true_ranges(data)
        atr = sum(atr_values[-min(14,len(atr_values)):]) / min(14,len(atr_values))
        if atr <= 0: atr = max(last.high-last.low, 1e-12)
        prior_high, prior_low = max(b.high for b in prior), min(b.low for b in prior)
        prior_ranges = [b.high-b.low for b in prior]
        baseline = sum(prior_ranges[-min(10,len(prior_ranges)):]) / min(10,len(prior_ranges))
        body = abs(last.close-last.open)
        bullish = last.close > last.open
        bearish = last.close < last.open
        upper_wick = last.high-max(last.open,last.close)
        lower_wick = min(last.open,last.close)-last.low
        contraction = baseline < atr * 0.8
        expansion = (last.high-last.low) > max(atr*1.35, baseline*1.5)
        scenarios=[]
        def add(name, direction, score, thesis, evidence, invalidation, watch):
            score=round(max(0,min(100,score)),1)
            scenarios.append(PathScenario(name,direction,score,'HIGH' if score>=75 else 'MEDIUM' if score>=55 else 'LOW',thesis,tuple(evidence),invalidation,watch))
        # Continuation: directional close and meaningful body relative to volatility.
        trend_direction='BUY' if bullish else 'SELL' if bearish else 'NEUTRAL'
        cont_score=30 + min(30, body/atr*25) + (15 if last.close>prior_high else 15 if last.close<prior_low else 0) + (10 if expansion else 0)
        add('TREND_CONTINUATION',trend_direction,cont_score,'A directional continuation is plausible if price holds beyond the latest impulse.',
            (['Directional candle body is meaningful relative to ATR'] if body/atr>=0.5 else []) + (['Close broke the preceding range'] if last.close>prior_high or last.close<prior_low else []) + (['Range expansion is present'] if expansion else []),
            last.low if trend_direction=='BUY' else last.high if trend_direction=='SELL' else None,'Watch whether price holds the impulse origin and sustains follow-through.')
        # Reversal: rejection wick at prior extreme with close back inside.
        bull_reject=last.low<prior_low and last.close>prior_low and lower_wick>body
        bear_reject=last.high>prior_high and last.close<prior_high and upper_wick>body
        add('POTENTIAL_REVERSAL','BUY' if bull_reject else 'SELL' if bear_reject else 'NEUTRAL',
            35+(30 if bull_reject or bear_reject else 0)+(10 if body/atr>0.4 else 0),
            'A reversal hypothesis requires rejection to be followed by confirmation.',
            ['Price swept a prior extreme and closed back inside'] if bull_reject or bear_reject else ['No clear rejection of the preceding range extreme'],
            last.low if bull_reject else last.high if bear_reject else None,'Look for a subsequent structure shift; a wick alone is not confirmation.')
        # Failed breakout: pierced level but closed back inside.
        failed_up=last.high>prior_high and last.close<=prior_high
        failed_down=last.low<prior_low and last.close>=prior_low
        add('BREAKOUT_FAILURE','SELL' if failed_up else 'BUY' if failed_down else 'NEUTRAL',
            35+(35 if failed_up or failed_down else 0)+(10 if expansion else 0),
            'A breakout attempt may have failed if the candle closes back within the prior range.',
            ['Upper breakout rejected; close returned below prior high'] if failed_up else ['Lower breakout rejected; close returned above prior low'] if failed_down else ['No failed range breakout detected'],
            last.high if failed_up else last.low if failed_down else None,'Require follow-through away from the failed breakout level.')
        # Liquidity trap is deliberately a cautious label for sweep + reclaim, not order-flow fact.
        trap= bull_reject or bear_reject
        add('LIQUIDITY_TRAP_CONTEXT','BUY' if bull_reject else 'SELL' if bear_reject else 'NEUTRAL',
            30+(25 if trap else 0)+(10 if expansion else 0),
            'A liquidity-trap-like context is possible when price sweeps and reclaims a recent extreme.',
            ['Sweep-and-reclaim pattern observed; liquidity interpretation is heuristic'] if trap else ['No sweep-and-reclaim pattern observed'],
            last.low if bull_reject else last.high if bear_reject else None,'Wait for confirmation; this pattern can fail and does not prove participant intent.')
        # Compression to expansion transition.
        transition=contraction and expansion
        add('CONTRACTION_TO_EXPANSION','BUY' if bullish else 'SELL' if bearish else 'NEUTRAL',
            35+(35 if transition else 0)+(10 if body/atr>=0.5 else 0),
            'A volatility expansion may be emerging after a compressed range.',
            (['Prior ranges were compressed relative to current ATR'] if contraction else []) + (['Latest candle expanded beyond its baseline'] if expansion else []) or ['No clear compression-to-expansion transition detected'],
            last.low if bullish else last.high if bearish else None,'Monitor whether expansion persists or quickly mean-reverts.')
        scenarios.sort(key=lambda x:(x.score,x.name),reverse=True)
        leading=scenarios[0]
        separation=leading.score-scenarios[1].score
        if leading.score<55: decision='NO_CLEAR_SCENARIO'
        elif separation<8: decision='COMPETING_PATHS'
        else: decision='LEADING_HYPOTHESIS'
        summary=(f'{leading.name} currently ranks highest by heuristic evidence; this is not a forecast probability or trade instruction.' if decision=='LEADING_HYPOTHESIS' else 'Several paths remain plausible; wait for more evidence.' if decision=='COMPETING_PATHS' else 'No scenario has sufficient supporting evidence.')
        return PredictiveScenarioSnapshot(str(symbol).strip(),data[-1].time,last.close,round(atr,8),tuple(scenarios),leading.name,decision,summary)


def evaluate_forward_outcome(snapshot: PredictiveScenarioSnapshot, future_bars: Iterable[Bar], horizon: int = 5) -> dict:
    """Optional ex-post diagnostic. Future bars must be passed separately after snapshot creation."""
    if horizon < 1: raise ValueError('horizon must be positive.')
    future=list(future_bars)[:horizon]
    if not future: raise ValueError('At least one future bar is required.')
    if any(b.time <= snapshot.as_of for b in future) or any(future[i].time>=future[i+1].time for i in range(len(future)-1)):
        raise ValueError('Future bars must be chronological and strictly after snapshot.as_of.')
    lead=next(s for s in snapshot.scenarios if s.name==snapshot.leading_scenario)
    end=future[-1].close
    signed=(end-snapshot.close) if lead.direction=='BUY' else (snapshot.close-end) if lead.direction=='SELL' else 0.0
    return {'scenario':lead.name,'direction':lead.direction,'bars_evaluated':len(future),'close_change':round(end-snapshot.close,8),'directional_outcome':'FAVOURABLE' if signed>0 else 'UNFAVOURABLE' if signed<0 else 'FLAT','note':'Ex-post descriptive outcome only; not a calibrated performance statistic.'}
