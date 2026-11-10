"""Stage 3.3 hypothetical trade-plan checks. Never sends broker orders."""
from dataclasses import dataclass, asdict
from math import floor, isfinite

@dataclass(frozen=True)
class TradePlan:
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    equity: float
    risk_percent: float
    tick_size: float
    tick_value_per_lot: float
    min_lot: float = 0.01
    max_lot: float = 100.0
    lot_step: float = 0.01
    spread: float = 0.0
    max_spread: float | None = None
    atr: float | None = None
    min_stop_atr: float = 0.0
    max_stop_atr: float | None = None
    min_reward_risk: float = 2.0

@dataclass
class TradeValidation:
    approved: bool
    direction: str
    reward_risk: float
    risk_cash: float
    stop_distance: float
    target_distance: float
    suggested_lots: float
    reasons: tuple[str, ...]
    vetoes: tuple[str, ...]
    def to_dict(self): return asdict(self)

def validate_trade_plan(p: TradePlan) -> TradeValidation:
    veto=[]; reasons=[]; side=p.direction.upper()
    vals=[p.entry,p.stop_loss,p.take_profit,p.equity,p.risk_percent,p.tick_size,
          p.tick_value_per_lot,p.min_lot,p.max_lot,p.lot_step,p.spread,p.min_reward_risk]
    if not all(isfinite(x) for x in vals): veto.append("All numeric inputs must be finite.")
    if side not in {"BUY","SELL"}: veto.append("Direction must be BUY or SELL.")
    if p.equity<=0 or not 0<p.risk_percent<=5: veto.append("Equity must be positive; risk_percent must be in (0, 5].")
    if p.tick_size<=0 or p.tick_value_per_lot<=0: veto.append("Broker tick size and tick value must be positive.")
    if p.lot_step<=0 or p.min_lot<=0 or p.max_lot<p.min_lot: veto.append("Invalid broker lot constraints.")
    if p.spread<0: veto.append("Spread cannot be negative.")
    if p.max_spread is not None and p.spread>p.max_spread: veto.append("Spread exceeds configured maximum.")
    if veto: return TradeValidation(False,side,0,0,0,0,0,tuple(reasons),tuple(veto))
    geometry=(p.stop_loss<p.entry<p.take_profit) if side=="BUY" else (p.take_profit<p.entry<p.stop_loss)
    if not geometry: veto.append("Invalid price geometry: stop and target must be on the correct sides of entry.")
    if veto: return TradeValidation(False,side,0,0,0,0,0,tuple(reasons),tuple(veto))
    sd=abs(p.entry-p.stop_loss); td=abs(p.take_profit-p.entry); rr=td/sd
    if rr<p.min_reward_risk: veto.append(f"Reward-to-risk {rr:.2f} is below minimum {p.min_reward_risk:.2f}.")
    if p.atr is not None:
        if not isfinite(p.atr) or p.atr<=0: veto.append("ATR must be positive when supplied.")
        else:
            sa=sd/p.atr
            if sa<p.min_stop_atr: veto.append("Stop distance is below configured ATR minimum.")
            if p.max_stop_atr is not None and sa>p.max_stop_atr: veto.append("Stop distance exceeds configured ATR maximum.")
    cash=p.equity*p.risk_percent/100
    loss_per_lot=(sd/p.tick_size)*p.tick_value_per_lot
    raw=cash/loss_per_lot if loss_per_lot>0 else 0
    lots=round(floor((raw+1e-12)/p.lot_step)*p.lot_step,8)
    if lots<p.min_lot: veto.append("Calculated volume is below broker minimum; do not force minimum size."); lots=0
    elif lots>p.max_lot: veto.append("Calculated volume exceeds broker maximum."); lots=0
    if not veto: reasons=["Price geometry is valid.",f"Reward-to-risk is {rr:.2f}.",f"Suggested volume: {lots:g} lots, rounded down.","Estimate excludes commissions, swaps, slippage and gaps."]
    return TradeValidation(not veto,side,round(rr,4),round(cash,2),sd,td,lots,tuple(reasons),tuple(veto))
