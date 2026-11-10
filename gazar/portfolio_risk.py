"""Stage 3.8 portfolio-level risk checks. Research only; never sends broker orders."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from math import isfinite
from typing import Mapping


@dataclass(frozen=True)
class OpenPosition:
    symbol: str
    direction: str
    entry: float
    stop_loss: float
    volume_lots: float
    tick_size: float
    tick_value_per_lot: float


@dataclass(frozen=True)
class PortfolioRiskConfig:
    max_open_positions: int = 5
    max_total_open_risk_percent: float = 2.0
    max_symbol_risk_percent: float = 1.0
    max_daily_drawdown_percent: float = 3.0
    max_weekly_drawdown_percent: float = 6.0
    max_candidate_risk_percent: float = 1.0
    correlation_threshold: float = 0.80


@dataclass(frozen=True)
class PortfolioRiskSnapshot:
    approved: bool
    open_positions: int
    open_risk_cash: float
    open_risk_percent: float
    candidate_risk_cash: float
    projected_risk_percent: float
    daily_drawdown_percent: float
    weekly_drawdown_percent: float
    symbol_risk_percent: float
    correlated_groups: tuple[tuple[str, ...], ...]
    reasons: tuple[str, ...]
    vetoes: tuple[str, ...]

    def to_dict(self):
        return asdict(self)


class PortfolioRiskEngine:
    def __init__(self, config: PortfolioRiskConfig | None = None):
        self.cfg = config or PortfolioRiskConfig()
        c = self.cfg
        limits = (c.max_total_open_risk_percent, c.max_symbol_risk_percent,
                  c.max_daily_drawdown_percent, c.max_weekly_drawdown_percent,
                  c.max_candidate_risk_percent)
        if (isinstance(c.max_open_positions, bool)
                or not isinstance(c.max_open_positions, int)
                or c.max_open_positions < 1
                or any(isinstance(x, bool) or not isinstance(x, (int, float))
                       or not isfinite(x) or x <= 0 or x > 100 for x in limits)):
            raise ValueError("Risk limits must be positive finite percentages and max positions >= 1.")
        if (isinstance(c.correlation_threshold, bool)
                or not isinstance(c.correlation_threshold, (int, float))
                or not isfinite(c.correlation_threshold)
                or not 0 <= c.correlation_threshold <= 1):
            raise ValueError("Correlation threshold must be within 0..1.")

    @staticmethod
    def _finite_number(value) -> bool:
        return (not isinstance(value, bool)
                and isinstance(value, (int, float))
                and isfinite(value))

    @staticmethod
    def _position_risk(p: OpenPosition) -> float:
        vals = (p.entry, p.stop_loss, p.volume_lots, p.tick_size, p.tick_value_per_lot)
        if (not isinstance(p.symbol, str) or not p.symbol.strip()
                or not isinstance(p.direction, str)
                or p.direction.upper() not in {"BUY", "SELL"}):
            raise ValueError("Each position needs a symbol and BUY/SELL direction.")
        if (not all(PortfolioRiskEngine._finite_number(x) for x in vals)
                or p.volume_lots <= 0 or p.tick_size <= 0 or p.tick_value_per_lot <= 0):
            raise ValueError("Position prices, volume and tick specifications must be finite and positive where required.")
        if ((p.direction.upper() == "BUY" and p.stop_loss >= p.entry)
                or (p.direction.upper() == "SELL" and p.stop_loss <= p.entry)):
            raise ValueError("Open position stop-loss must be beyond entry on the loss side for its direction.")
        distance = p.entry - p.stop_loss if p.direction.upper() == "BUY" else p.stop_loss - p.entry
        return (distance / p.tick_size) * p.tick_value_per_lot * p.volume_lots

    def assess(self, *, equity: float, day_start_equity: float, week_start_equity: float,
               positions: tuple[OpenPosition, ...] | list[OpenPosition],
               candidate_symbol: str, candidate_risk_cash: float,
               correlations: Mapping[tuple[str, str], float] | None = None) -> PortfolioRiskSnapshot:
        vals = (equity, day_start_equity, week_start_equity, candidate_risk_cash)
        if (not all(self._finite_number(x) for x in vals)
                or min(equity, day_start_equity, week_start_equity) <= 0
                or candidate_risk_cash < 0):
            raise ValueError("Equity references must be positive and candidate risk cash non-negative and finite.")
        if not isinstance(candidate_symbol, str) or not candidate_symbol.strip():
            raise ValueError("Candidate symbol is required.")
        positions = tuple(positions)
        risks = [(p, self._position_risk(p)) for p in positions]
        open_cash = sum(r for _, r in risks)
        open_pct = open_cash / equity * 100
        candidate_pct = candidate_risk_cash / equity * 100
        projected_pct = open_pct + candidate_pct
        symbol_cash = sum(r for p, r in risks if p.symbol.upper() == candidate_symbol.upper()) + candidate_risk_cash
        symbol_pct = symbol_cash / equity * 100
        daily_dd = max(0.0, (day_start_equity - equity) / day_start_equity * 100)
        weekly_dd = max(0.0, (week_start_equity - equity) / week_start_equity * 100)
        veto, reasons = [], []
        if len(positions) + 1 > self.cfg.max_open_positions:
            veto.append("Maximum open-position limit would be exceeded.")
        if projected_pct > self.cfg.max_total_open_risk_percent:
            veto.append("Projected total open risk exceeds portfolio limit.")
        if symbol_pct > self.cfg.max_symbol_risk_percent:
            veto.append("Projected risk for this symbol exceeds its limit.")
        if candidate_pct > self.cfg.max_candidate_risk_percent:
            veto.append("Candidate trade risk exceeds the per-trade limit.")
        if daily_dd >= self.cfg.max_daily_drawdown_percent:
            veto.append("Daily drawdown protection is active.")
        if weekly_dd >= self.cfg.max_weekly_drawdown_percent:
            veto.append("Weekly drawdown protection is active.")
        groups = self._correlated_groups(positions, correlations or {})
        if groups:
            reasons.append("Highly correlated open symbols detected; combined risk remains counted in total exposure.")
        if not veto:
            reasons.append("Candidate passes configured portfolio-level risk limits.")
        reasons.append("Risk estimates use stop distance and supplied tick values; gaps, slippage, fees and currency conversion may change realised loss.")
        return PortfolioRiskSnapshot(not veto, len(positions), round(open_cash, 2), round(open_pct, 4),
            round(candidate_risk_cash, 2), round(projected_pct, 4), round(daily_dd, 4),
            round(weekly_dd, 4), round(symbol_pct, 4), groups, tuple(reasons), tuple(veto))

    def _correlated_groups(self, positions, correlations):
        symbols = sorted({p.symbol.upper() for p in positions})
        adjacency = {s: set() for s in symbols}
        for pair, corr in correlations.items():
            if (not isinstance(pair, tuple) or len(pair) != 2
                    or any(not isinstance(symbol, str) or not symbol.strip()
                           for symbol in pair)
                    or not self._finite_number(corr) or not -1 <= corr <= 1):
                raise ValueError("Correlation entries must be symbol pairs with finite values in -1..1.")
            a, b = (str(pair[0]).upper(), str(pair[1]).upper())
            if a in adjacency and b in adjacency and a != b and abs(corr) >= self.cfg.correlation_threshold:
                adjacency[a].add(b); adjacency[b].add(a)
        groups, seen = [], set()
        for symbol in symbols:
            if symbol in seen or not adjacency[symbol]:
                continue
            stack, group = [symbol], []
            while stack:
                cur = stack.pop()
                if cur in seen: continue
                seen.add(cur); group.append(cur); stack.extend(adjacency[cur] - seen)
            if len(group) > 1: groups.append(tuple(sorted(group)))
        return tuple(groups)
