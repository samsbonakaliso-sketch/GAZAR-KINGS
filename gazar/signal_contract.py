"""Strict, versioned Python -> MT5 signal-file contract."""
from dataclasses import dataclass, asdict
import csv
from pathlib import Path

@dataclass
class Signal:
    version: int
    timestamp_utc: int
    symbol: str
    action: str              # BUY, SELL, HOLD
    confidence: float        # heuristic score in [0, 1], not a win probability
    reference_price: float
    stop_loss: float
    take_profit: float
    phase: str
    reason: str

    def validate(self):
        if self.version != 1:
            raise ValueError("Unsupported signal contract version")
        if self.action not in {"BUY", "SELL", "HOLD"}:
            raise ValueError("Invalid action")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("Confidence must be between 0 and 1")
        if not self.symbol or any(c in self.symbol for c in ",\\r\\n"):
            raise ValueError("Invalid symbol")
        if self.action == "BUY" and not (self.stop_loss < self.reference_price < self.take_profit):
            raise ValueError("BUY requires SL < reference < TP")
        if self.action == "SELL" and not (self.take_profit < self.reference_price < self.stop_loss):
            raise ValueError("SELL requires TP < reference < SL")

def write_signal(signal: Signal, path: str | Path):
    signal.validate()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Atomic replacement prevents MT5 reading a half-written file.
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["version","timestamp_utc","symbol","action","confidence",
                         "reference_price","stop_loss","take_profit","phase","reason"])
        writer.writerow([signal.version, signal.timestamp_utc, signal.symbol, signal.action,
                         signal.confidence, signal.reference_price, signal.stop_loss,
                         signal.take_profit, signal.phase, signal.reason.replace(",", ";")])
    temp.replace(path)
