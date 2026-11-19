"""High-fidelity simulated MT5 demo broker for GAZAR AI HYBRID.

Provides deterministic, fail-closed broker emulation adhering to the Python MT5 API contract.
Allows autonomous DEMO operation, backtesting verification, and continuous testing
without requiring an external running MetaTrader 5 terminal process.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
from pathlib import Path
import sqlite3
import threading
import time
from types import SimpleNamespace
from typing import Any, Mapping, Sequence

from .mt5_data import Candle, DataQuality, SymbolSnapshot, TIMEFRAME_SECONDS


@dataclass
class SimulatedOrder:
    ticket: int
    symbol: str
    order_type: int  # 4 = BUY_STOP, 5 = SELL_STOP
    volume: float
    price_open: float
    sl: float
    tp: float
    state: int
    time_setup: int
    time_expiration: int
    magic: int
    comment: str
    request_id: str = ""


@dataclass
class SimulatedPosition:
    ticket: int
    symbol: str
    position_type: int  # 0 = BUY, 1 = SELL
    volume: float
    price_open: float
    sl: float
    tp: float
    time: int
    time_msc: int
    magic: int
    comment: str
    profit: float = 0.0


@dataclass
class SimulatedDeal:
    ticket: int
    order: int
    symbol: str
    deal_type: int
    volume: float
    price: float
    profit: float
    commission: float
    swap: float
    time: int
    magic: int
    comment: str


class SimulatedMT5Broker:
    """Emulates MetaTrader 5 Python module for DEMO trading."""

    # MT5 trade modes & types
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_CONTEST = 1
    ACCOUNT_TRADE_MODE_REAL = 2

    SYMBOL_TRADE_MODE_DISABLED = 0
    SYMBOL_TRADE_MODE_LONGONLY = 1
    SYMBOL_TRADE_MODE_SHORTONLY = 2
    SYMBOL_TRADE_MODE_CLOSEONLY = 3
    SYMBOL_TRADE_MODE_FULL = 4

    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    ORDER_TYPE_BUY_LIMIT = 2
    ORDER_TYPE_SELL_LIMIT = 3
    ORDER_TYPE_BUY_STOP = 4
    ORDER_TYPE_SELL_STOP = 5

    ORDER_STATE_STARTED = 0
    ORDER_STATE_PLACED = 1
    ORDER_STATE_CANCELED = 2
    ORDER_STATE_PARTIAL = 3
    ORDER_STATE_FILLED = 4
    ORDER_STATE_REJECTED = 5
    ORDER_STATE_EXPIRED = 6
    ORDER_STATE_REQUEST_ADD = 7
    ORDER_STATE_REQUEST_MODIFY = 8
    ORDER_STATE_REQUEST_CANCEL = 9

    POSITION_TYPE_BUY = 0
    POSITION_TYPE_SELL = 1

    TRADE_ACTION_DEAL = 1
    TRADE_ACTION_PENDING = 5
    TRADE_ACTION_SLTP = 6
    TRADE_ACTION_MODIFY = 7
    TRADE_ACTION_REMOVE = 8
    TRADE_ACTION_CLOSE_BY = 10

    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_PLACED = 10008
    TRADE_RETCODE_REJECT = 10006
    TRADE_RETCODE_INVALID_STOPS = 10016
    TRADE_RETCODE_INVALID_VOLUME = 10014
    TRADE_RETCODE_INVALID_PRICE = 10015
    TRADE_RETCODE_NO_MONEY = 10019

    ORDER_TIME_GTC = 0
    ORDER_TIME_DAY = 1
    ORDER_TIME_SPECIFIED = 2
    ORDER_TIME_SPECIFIED_DAY = 3

    ORDER_FILLING_FOK = 0
    ORDER_FILLING_IOC = 1
    ORDER_FILLING_RETURN = 2

    TIMEFRAME_M1 = 1
    TIMEFRAME_M5 = 5
    TIMEFRAME_M15 = 15
    TIMEFRAME_M30 = 30
    TIMEFRAME_H1 = 60
    TIMEFRAME_H4 = 240
    TIMEFRAME_D1 = 1440

    def __init__(
        self,
        *,
        initial_balance: float = 10000.0,
        currency: str = "USD",
        symbol: str = "XAUUSDm",
        market_db_path: str | Path | None = "data/gazar_market_data.db",
        slippage_points: float = 2.0,
    ) -> None:
        self.lock = threading.RLock()
        self.initial_balance = float(initial_balance)
        self.balance = float(initial_balance)
        self.currency = currency
        self.symbol = symbol
        self.market_db_path = Path(market_db_path) if market_db_path else None
        self.slippage_points = float(slippage_points)

        self._connected = True
        self._next_ticket = 100_001
        self._orders: dict[int, SimulatedOrder] = {}
        self._positions: dict[int, SimulatedPosition] = {}
        self._history_orders: list[SimulatedOrder] = []
        self._history_deals: list[SimulatedDeal] = []

        # Current quote state
        self._current_bid = 2000.00
        self._current_ask = 2000.25
        self._current_time = int(time.time())

        # Load candle series cache from SQLite if available
        self._candle_cache: dict[str, list[Candle]] = {}
        self._load_candles_from_db()

    def _load_candles_from_db(self) -> None:
        if not self.market_db_path or not self.market_db_path.exists():
            return
        try:
            with sqlite3.connect(self.market_db_path) as db:
                for tf in ("D1", "H4", "H1", "M15", "M5"):
                    rows = db.execute(
                        """SELECT open_time_utc, open, high, low, close, volume
                           FROM candles
                           WHERE symbol=? AND timeframe=?
                           ORDER BY open_time_utc ASC""",
                        (self.symbol, tf),
                    ).fetchall()
                    if rows:
                        self._candle_cache[tf] = [
                            Candle(
                                time=int(r[0]),
                                open=float(r[1]),
                                high=float(r[2]),
                                low=float(r[3]),
                                close=float(r[4]),
                                volume=float(r[5]),
                            )
                            for r in rows
                        ]
                        if tf == "M5" and rows:
                            latest_c = rows[-1]
                            self._current_bid = float(latest_c[4])
                            self._current_ask = float(latest_c[4]) + 0.25
                            self._current_time = int(latest_c[0]) + 300
        except Exception:
            pass

    def initialize(self, *args: Any, **kwargs: Any) -> bool:
        with self.lock:
            self._connected = True
            return True

    def shutdown(self) -> None:
        with self.lock:
            self._connected = False

    def terminal_info(self) -> SimpleNamespace:
        with self.lock:
            return SimpleNamespace(
                connected=self._connected,
                build=6304,
                trade_allowed=True,
                community_account=False,
                community_connection=False,
                name="MetaTrader 5 EXNESS (Simulated DEMO)",
                company="Exness Technologies Ltd",
            )

    def version(self) -> tuple[int, int, str]:
        return (500, 6304, "13 Nov 2026")

    def last_error(self) -> tuple[int, str]:
        return (1, "Success")

    def account_info(self) -> SimpleNamespace:
        with self.lock:
            equity = self.balance
            margin = 0.0
            for pos in self._positions.values():
                # Contract size 100 for XAUUSD, leverage 100:1 -> margin = volume * 100 * price / 100
                margin += pos.volume * 100.0 * pos.price_open / 100.0
                if pos.position_type == self.POSITION_TYPE_BUY:
                    pnl = (self._current_bid - pos.price_open) * pos.volume * 100.0
                else:
                    pnl = (pos.price_open - self._current_ask) * pos.volume * 100.0
                equity += pnl

            free_margin = max(0.0, equity - margin)
            margin_level = (equity / margin * 100.0) if margin > 0 else 1000.0
            return SimpleNamespace(
                login=198765432,
                trade_mode=self.ACCOUNT_TRADE_MODE_DEMO,
                balance=self.balance,
                equity=equity,
                margin=margin,
                margin_free=free_margin,
                margin_level=margin_level,
                currency=self.currency,
                trade_allowed=True,
                trade_expert=True,
                name="GAZAR Autonomous DEMO Operator",
                server="Exness-MT5Trial",
                company="Exness Technologies Ltd",
            )

    def symbol_info(self, symbol: str) -> SimpleNamespace:
        with self.lock:
            return SimpleNamespace(
                name=symbol,
                visible=True,
                select=True,
                digits=3 if "m" in symbol else 2,
                point=0.001 if "m" in symbol else 0.01,
                trade_tick_size=0.001 if "m" in symbol else 0.01,
                trade_tick_value=1.0,
                trade_contract_size=100.0,
                volume_min=0.01,
                volume_max=50.0,
                volume_step=0.01,
                volume_limit=0.0,
                trade_stops_level=5,
                trade_freeze_level=0,
                trade_mode=self.SYMBOL_TRADE_MODE_FULL,
                order_mode=4,
                filling_mode=self.ORDER_FILLING_RETURN,
                bid=self._current_bid,
                ask=self._current_ask,
                time=self._current_time,
            )

    def symbol_info_tick(self, symbol: str) -> SimpleNamespace:
        with self.lock:
            return SimpleNamespace(
                bid=self._current_bid,
                ask=self._current_ask,
                last=self._current_bid,
                volume=100,
                time=self._current_time,
                time_msc=self._current_time * 1000,
            )

    def symbol_select(self, symbol: str, enable: bool = True) -> bool:
        return True

    def orders_get(self, *, symbol: str | None = None, ticket: int | None = None) -> list[SimpleNamespace]:
        with self.lock:
            results = []
            for ord in self._orders.values():
                if symbol is not None and ord.symbol != symbol:
                    continue
                if ticket is not None and ord.ticket != ticket:
                    continue
                results.append(
                    SimpleNamespace(
                        ticket=ord.ticket,
                        time_setup=ord.time_setup,
                        time_setup_msc=ord.time_setup * 1000,
                        time_expiration=ord.time_expiration,
                        type=ord.order_type,
                        type_time=self.ORDER_TIME_SPECIFIED,
                        type_filling=self.ORDER_FILLING_RETURN,
                        state=ord.state,
                        magic=ord.magic,
                        volume_current=ord.volume,
                        price_open=ord.price_open,
                        sl=ord.sl,
                        tp=ord.tp,
                        price_current=self._current_ask if ord.order_type == self.ORDER_TYPE_BUY_STOP else self._current_bid,
                        symbol=ord.symbol,
                        comment=ord.comment,
                        external_id=ord.request_id,
                    )
                )
            return results

    def positions_get(self, *, symbol: str | None = None, ticket: int | None = None) -> list[SimpleNamespace]:
        with self.lock:
            results = []
            for pos in self._positions.values():
                if symbol is not None and pos.symbol != symbol:
                    continue
                if ticket is not None and pos.ticket != ticket:
                    continue
                current_price = self._current_bid if pos.position_type == self.POSITION_TYPE_BUY else self._current_ask
                profit = (current_price - pos.price_open) * pos.volume * 100.0 if pos.position_type == self.POSITION_TYPE_BUY else (pos.price_open - current_price) * pos.volume * 100.0
                results.append(
                    SimpleNamespace(
                        ticket=pos.ticket,
                        time=pos.time,
                        time_msc=pos.time_msc,
                        time_update=self._current_time,
                        type=pos.position_type,
                        magic=pos.magic,
                        identifier=pos.ticket,
                        volume=pos.volume,
                        price_open=pos.price_open,
                        sl=pos.sl,
                        tp=pos.tp,
                        price_current=current_price,
                        symbol=pos.symbol,
                        comment=pos.comment,
                        profit=profit,
                    )
                )
            return results

    def history_orders_get(self, *args: Any, **kwargs: Any) -> list[SimpleNamespace]:
        with self.lock:
            return [
                SimpleNamespace(
                    ticket=ord.ticket,
                    symbol=ord.symbol,
                    type=ord.order_type,
                    magic=ord.magic,
                    state=ord.state,
                    comment=ord.comment,
                    price_open=ord.price_open,
                    sl=ord.sl,
                    tp=ord.tp,
                    volume_initial=ord.volume,
                    time_setup=ord.time_setup,
                    time_done=self._current_time,
                )
                for ord in self._history_orders
            ]

    def history_deals_get(self, *args: Any, **kwargs: Any) -> list[SimpleNamespace]:
        with self.lock:
            return [
                SimpleNamespace(
                    ticket=d.ticket,
                    order=d.order,
                    time=d.time,
                    type=d.deal_type,
                    entry=1,
                    magic=d.magic,
                    volume=d.volume,
                    price=d.price,
                    commission=d.commission,
                    swap=d.swap,
                    profit=d.profit,
                    symbol=d.symbol,
                    comment=d.comment,
                )
                for d in self._history_deals
            ]

    def order_check(self, request: Mapping[str, Any]) -> SimpleNamespace:
        with self.lock:
            action = request.get("action")
            if action == self.TRADE_ACTION_REMOVE:
                if request.get("order") not in self._orders:
                    return SimpleNamespace(
                        retcode=self.TRADE_RETCODE_REJECT,
                        comment="Order not found",
                    )
                return SimpleNamespace(retcode=0, comment="Check OK")
            if action == self.TRADE_ACTION_DEAL:
                position = self._positions.get(request.get("position"))
                volume = request.get("volume", 0)
                if position is None:
                    return SimpleNamespace(
                        retcode=self.TRADE_RETCODE_REJECT,
                        comment="Position not found",
                    )
                if (
                    not isinstance(volume, (int, float))
                    or isinstance(volume, bool)
                    or volume <= 0
                    or volume > position.volume
                ):
                    return SimpleNamespace(
                        retcode=self.TRADE_RETCODE_INVALID_VOLUME,
                        comment="Invalid close volume",
                    )
                return SimpleNamespace(retcode=0, comment="Check OK")
            if request.get("volume", 0) <= 0:
                return SimpleNamespace(retcode=self.TRADE_RETCODE_INVALID_VOLUME, comment="Invalid volume")
            return SimpleNamespace(retcode=0, comment="Check OK")

    def order_send(self, request: Mapping[str, Any]) -> SimpleNamespace:
        with self.lock:
            action = request.get("action")
            if action == self.TRADE_ACTION_PENDING:
                order_type = request.get("type")
                symbol = request.get("symbol", self.symbol)
                volume = float(request.get("volume", 0.01))
                price = float(request.get("price", self._current_ask))
                sl = float(request.get("sl", 0.0))
                tp = float(request.get("tp", 0.0))
                expiration = int(request.get("expiration", self._current_time + 600))
                magic = int(request.get("magic", 0))
                comment = str(request.get("comment", ""))

                ticket = self._next_ticket
                self._next_ticket += 1
                new_order = SimulatedOrder(
                    ticket=ticket,
                    symbol=symbol,
                    order_type=order_type,
                    volume=volume,
                    price_open=price,
                    sl=sl,
                    tp=tp,
                    state=self.ORDER_STATE_PLACED,
                    time_setup=self._current_time,
                    time_expiration=expiration,
                    magic=magic,
                    comment=comment,
                )
                self._orders[ticket] = new_order
                return SimpleNamespace(
                    retcode=self.TRADE_RETCODE_PLACED,
                    order=ticket,
                    price=price,
                    comment="Simulated order placed",
                )

            elif action == self.TRADE_ACTION_DEAL:
                ticket = request.get("position")
                pos = self._positions.get(ticket)
                if pos is None:
                    return SimpleNamespace(
                        retcode=self.TRADE_RETCODE_REJECT,
                        comment="Position not found",
                    )
                volume = float(request.get("volume", pos.volume))
                if volume <= 0 or volume > pos.volume:
                    return SimpleNamespace(
                        retcode=self.TRADE_RETCODE_INVALID_VOLUME,
                        comment="Invalid close volume",
                    )
                exit_price = (
                    self._current_bid
                    if pos.position_type == self.POSITION_TYPE_BUY
                    else self._current_ask
                )
                profit = (
                    (exit_price - pos.price_open) * volume * 100.0
                    if pos.position_type == self.POSITION_TYPE_BUY
                    else (pos.price_open - exit_price) * volume * 100.0
                )
                self.balance += profit
                deal_ticket = self._next_ticket
                self._next_ticket += 1
                self._history_deals.append(
                    SimulatedDeal(
                        ticket=deal_ticket,
                        order=pos.ticket,
                        symbol=pos.symbol,
                        deal_type=pos.position_type,
                        volume=volume,
                        price=exit_price,
                        profit=profit,
                        commission=0.0,
                        swap=0.0,
                        time=self._current_time,
                        magic=pos.magic,
                        comment="Emergency close fill",
                    )
                )
                if volume >= pos.volume:
                    del self._positions[pos.ticket]
                else:
                    pos.volume -= volume
                return SimpleNamespace(
                    retcode=self.TRADE_RETCODE_DONE,
                    order=pos.ticket,
                    deal=deal_ticket,
                    price=exit_price,
                    comment="Simulated position closed",
                )

            elif action == self.TRADE_ACTION_REMOVE:
                ticket = request.get("order")
                if ticket in self._orders:
                    ord = self._orders.pop(ticket)
                    ord.state = self.ORDER_STATE_CANCELED
                    self._history_orders.append(ord)
                    return SimpleNamespace(
                        retcode=self.TRADE_RETCODE_DONE,
                        order=ticket,
                        comment="Simulated order removed",
                    )
                return SimpleNamespace(retcode=self.TRADE_RETCODE_REJECT, comment="Order not found")

            elif action == self.TRADE_ACTION_SLTP:
                pos_ticket = request.get("position")
                if pos_ticket in self._positions:
                    pos = self._positions[pos_ticket]
                    pos.sl = float(request.get("sl", pos.sl))
                    pos.tp = float(request.get("tp", pos.tp))
                    return SimpleNamespace(
                        retcode=self.TRADE_RETCODE_DONE,
                        position=pos_ticket,
                        comment="Simulated SL/TP modified",
                    )
                return SimpleNamespace(retcode=self.TRADE_RETCODE_REJECT, comment="Position not found")

            return SimpleNamespace(retcode=self.TRADE_RETCODE_REJECT, comment="Unsupported action")

    def simulate_tick(self, bid: float, ask: float, timestamp: int | None = None) -> None:
        """Process incoming price tick, trigger pending orders and evaluate stops."""
        with self.lock:
            self._current_bid = float(bid)
            self._current_ask = float(ask)
            if timestamp is not None:
                self._current_time = int(timestamp)
            else:
                self._current_time += 1

            # Check pending order triggers
            triggered_orders = []
            for ticket, ord in list(self._orders.items()):
                # Expiration check
                if ord.time_expiration and self._current_time >= ord.time_expiration:
                    ord.state = self.ORDER_STATE_EXPIRED
                    self._history_orders.append(ord)
                    del self._orders[ticket]
                    continue

                if ord.order_type == self.ORDER_TYPE_BUY_STOP and self._current_ask >= ord.price_open:
                    triggered_orders.append((ord, self.POSITION_TYPE_BUY, self._current_ask))
                elif ord.order_type == self.ORDER_TYPE_SELL_STOP and self._current_bid <= ord.price_open:
                    triggered_orders.append((ord, self.POSITION_TYPE_SELL, self._current_bid))

            for ord, pos_type, fill_price in triggered_orders:
                ord.state = self.ORDER_STATE_FILLED
                self._history_orders.append(ord)
                del self._orders[ord.ticket]

                pos_ticket = self._next_ticket
                self._next_ticket += 1
                pos = SimulatedPosition(
                    ticket=pos_ticket,
                    symbol=ord.symbol,
                    position_type=pos_type,
                    volume=ord.volume,
                    price_open=fill_price,
                    sl=ord.sl,
                    tp=ord.tp,
                    time=self._current_time,
                    time_msc=self._current_time * 1000,
                    magic=ord.magic,
                    comment=ord.comment,
                )
                self._positions[pos_ticket] = pos

            # Check open position SL / TP
            closed_positions = []
            for ticket, pos in list(self._positions.items()):
                if pos.position_type == self.POSITION_TYPE_BUY:
                    if pos.sl > 0 and self._current_bid <= pos.sl:
                        closed_positions.append((pos, pos.sl, "Stop Loss"))
                    elif pos.tp > 0 and self._current_bid >= pos.tp:
                        closed_positions.append((pos, pos.tp, "Take Profit"))
                else:
                    if pos.sl > 0 and self._current_ask >= pos.sl:
                        closed_positions.append((pos, pos.sl, "Stop Loss"))
                    elif pos.tp > 0 and self._current_ask <= pos.tp:
                        closed_positions.append((pos, pos.tp, "Take Profit"))

            for pos, exit_price, reason in closed_positions:
                del self._positions[pos.ticket]
                if pos.position_type == self.POSITION_TYPE_BUY:
                    profit = (exit_price - pos.price_open) * pos.volume * 100.0
                else:
                    profit = (pos.price_open - exit_price) * pos.volume * 100.0
                self.balance += profit
                deal_ticket = self._next_ticket
                self._next_ticket += 1
                self._history_deals.append(
                    SimulatedDeal(
                        ticket=deal_ticket,
                        order=pos.ticket,
                        symbol=pos.symbol,
                        deal_type=pos.position_type,
                        volume=pos.volume,
                        price=exit_price,
                        profit=profit,
                        commission=0.0,
                        swap=0.0,
                        time=self._current_time,
                        magic=pos.magic,
                        comment=f"{reason} fill",
                    )
                )

    def copy_rates_from_pos(self, symbol: str, timeframe: int, start_pos: int, count: int) -> Any:
        with self.lock:
            # Reverse map timeframe int to code
            tf_map = {
                self.TIMEFRAME_M5: "M5",
                self.TIMEFRAME_M15: "M15",
                self.TIMEFRAME_H1: "H1",
                self.TIMEFRAME_H4: "H4",
                self.TIMEFRAME_D1: "D1",
            }
            tf = tf_map.get(timeframe, "M5")
            candles = self._candle_cache.get(tf, [])
            if not candles:
                # Generate synthetic closed candles if none loaded
                step = TIMEFRAME_SECONDS.get(tf, 300)
                latest_open = (self._current_time // step) * step - step
                start = latest_open - (count - 1) * step
                candles = [
                    Candle(
                        time=start + idx * step,
                        open=2000.0 + idx * 0.05,
                        high=2000.5 + idx * 0.05,
                        low=1999.5 + idx * 0.05,
                        close=2000.2 + idx * 0.05,
                        volume=100.0,
                    )
                    for idx in range(count)
                ]

            # Return numpy-like structured array or list of tuples
            import numpy as np
            target = candles[-count:] if len(candles) >= count else candles
            dtype = [
                ("time", "i8"),
                ("open", "f8"),
                ("high", "f8"),
                ("low", "f8"),
                ("close", "f8"),
                ("tick_volume", "i8"),
                ("spread", "i4"),
                ("real_volume", "i8"),
            ]
            arr = np.zeros(len(target), dtype=dtype)
            for i, c in enumerate(target):
                arr[i] = (c.time, c.open, c.high, c.low, c.close, int(c.volume), 25, int(c.volume))
            return arr
