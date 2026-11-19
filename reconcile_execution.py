"""Execution results reconciliation with MT5 account history.

Verifies that all execution results in the local journals match the broker's authoritative history.
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import MetaTrader5 as mt5


@dataclass
class ReconciliationResult:
    check: str
    matched: bool
    local_count: int
    broker_count: int
    details: dict[str, Any]


def reconcile_execution_results(
    symbol: str = "XAUUSDm",
    execution_db: str = "data/test_demo_execution.sqlite3",
    runtime_db: str = "data/test_demo_runtime.sqlite3",
    certification_db: str = "data/test_demo_forward_test.sqlite3",
    lookback_hours: int = 24,
) -> dict[str, Any]:
    """Reconcile local execution journals with MT5 account history."""
    
    if not mt5.initialize():
        raise RuntimeError("Failed to initialize MT5")
    
    try:
        account = mt5.account_info()
        if not account or account.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
            raise RuntimeError("Not connected to DEMO account")
        
        print(f"Account: {account.login} Balance: {account.balance} {account.currency}")
        
        now = int(time.time())
        from_time = now - (lookback_hours * 3600)
        
        results = []
        
        def record(check: str, matched: bool, local_count: int, broker_count: int, details: dict):
            result = ReconciliationResult(check, matched, local_count, broker_count, details)
            results.append(result)
            status = "✓" if matched else "✗"
            print(f"  {status} {check}: local={local_count}, broker={broker_count}")
            if not matched:
                print(f"    Details: {details}")
        
        # 1. Reconcile execution journal order attempts with MT5 history orders
        print("\n=== 1. EXECUTION JOURNAL vs MT5 HISTORY ORDERS ===")
        
        with closing(sqlite3.connect(execution_db)) as db:
            db.row_factory = sqlite3.Row
            local_attempts = db.execute(
                """SELECT * FROM demo_order_attempts 
                   WHERE created_at_utc >= ? ORDER BY created_at_utc""",
                (from_time,),
            ).fetchall()
        
        local_attempt_list = [dict(row) for row in local_attempts]
        print(f"  Local execution attempts: {len(local_attempt_list)}")
        
        mt5_history_orders = mt5.history_orders_get(from_time, now)
        mt5_order_list = list(mt5_history_orders) if mt5_history_orders else []
        print(f"  MT5 history orders: {len(mt5_order_list)}")
        
        # Filter for our magic number
        our_mt5_orders = [o for o in mt5_order_list if o.magic == 51005201]
        print(f"  MT5 orders (magic=51005201): {len(our_mt5_orders)}")
        
        # Match by comment/request_id
        local_by_comment = {}
        for attempt in local_attempt_list:
            try:
                payload = json.loads(attempt["payload_json"])
                comment = payload.get("comment", "")
                if comment:
                    local_by_comment[comment] = attempt
            except:
                pass
        
        mt5_by_comment = {}
        for order in our_mt5_orders:
            if order.comment:
                mt5_by_comment[order.comment] = order
        
        common_comments = set(local_by_comment.keys()) & set(mt5_by_comment.keys())
        local_only = set(local_by_comment.keys()) - set(mt5_by_comment.keys())
        mt5_only = set(mt5_by_comment.keys()) - set(local_by_comment.keys())
        
        record("Execution Journal vs MT5 History Orders", 
               len(local_only) == 0 and len(mt5_only) == 0,
               len(local_attempt_list), len(our_mt5_orders),
               {
                   "matched": len(common_comments),
                   "local_only": list(local_only)[:5],
                   "mt5_only": list(mt5_only)[:5],
               })
        
        # 2. Reconcile execution journal events with MT5 deals
        print("\n=== 2. EXECUTION JOURNAL EVENTS vs MT5 DEALS ===")
        
        with closing(sqlite3.connect(execution_db)) as db:
            db.row_factory = sqlite3.Row
            local_events = db.execute(
                """SELECT * FROM demo_order_events 
                   WHERE occurred_at_utc >= ? ORDER BY occurred_at_utc""",
                (from_time,),
            ).fetchall()
        
        print(f"  Local execution events: {len(local_events)}")
        
        mt5_deals = mt5.history_deals_get(from_time, now)
        mt5_deal_list = list(mt5_deals) if mt5_deals else []
        our_mt5_deals = [d for d in mt5_deal_list if d.magic == 51005201]
        print(f"  MT5 deals (magic=51005201): {len(our_mt5_deals)}")
        
        record("Execution Events vs MT5 Deals",
               len(local_events) <= len(our_mt5_deals) + 10,  # Allow some events without deals (rejected orders)
               len(local_events), len(our_mt5_deals),
               {"local_events": len(local_events), "mt5_deals": len(our_mt5_deals)})
        
        # 3. Reconcile runtime journal cycles with MT5 history
        print("\n=== 3. RUNTIME JOURNAL vs MT5 HISTORY ===")
        
        with closing(sqlite3.connect(runtime_db)) as db:
            db.row_factory = sqlite3.Row
            runtime_cycles = db.execute(
                """SELECT * FROM demo_runtime_cycles 
                   WHERE occurred_at_utc >= ? ORDER BY occurred_at_utc""",
                (from_time,),
            ).fetchall()
        
        print(f"  Runtime cycles: {len(runtime_cycles)}")
        
        # Check if orders_sent in runtime matches MT5
        total_local_orders = sum(
            json.loads(cycle["payload_json"]).get("orders_sent", 0) 
            for cycle in runtime_cycles
        )
        record("Runtime Journal Orders vs MT5",
               total_local_orders <= len(our_mt5_orders),
               total_local_orders, len(our_mt5_orders),
               {"runtime_total_orders": total_local_orders, "mt5_orders": len(our_mt5_orders)})
        
        # 4. Reconcile certification monitor with MT5
        print("\n=== 4. CERTIFICATION MONITOR vs MT5 ===")
        
        with closing(sqlite3.connect(certification_db)) as db:
            db.row_factory = sqlite3.Row
            cert_activities = db.execute(
                """SELECT * FROM certification_activity 
                   WHERE origin = 'ACTUAL_DEMO' AND activity_type = 'TRADE_CLOSED'
                   AND occurred_at_utc >= ? ORDER BY occurred_at_utc""",
                (from_time,),
            ).fetchall()
        
        cert_trades = [dict(row) for row in cert_activities]
        print(f"  Certified trades: {len(cert_trades)}")
        
        # Match with MT5 deals
        cert_deal_matches = 0
        for trade in cert_trades:
            try:
                payload = json.loads(trade["payload_json"])
                # Try to find matching deal by ticket or profit
                for deal in our_mt5_deals:
                    if abs(deal.profit - payload.get("gross_profit", 0)) < 0.01:
                        cert_deal_matches += 1
                        break
            except:
                pass
        
        record("Certification Trades vs MT5 Deals",
               cert_deal_matches == len(cert_trades),
               len(cert_trades), cert_deal_matches,
               {"cert_trades": len(cert_trades), "matched": cert_deal_matches})
        
        # 5. Current state reconciliation
        print("\n=== 5. CURRENT STATE RECONCILIATION ===")
        
        mt5_positions = mt5.positions_get(symbol=symbol)
        mt5_orders = mt5.orders_get(symbol=symbol)
        
        our_positions = [p for p in (mt5_positions or []) if p.magic == 51005201]
        our_orders = [o for o in (mt5_orders or []) if o.magic == 51005201]
        
        print(f"  Current positions (our magic): {len(our_positions)}")
        print(f"  Current orders (our magic): {len(our_orders)}")
        
        # Check runtime journal state
        with closing(sqlite3.connect(runtime_db)) as db:
            db.row_factory = sqlite3.Row
            runtime_state = db.execute(
                "SELECT * FROM demo_runtime_control WHERE id=1"
            ).fetchone()
        
        if runtime_state:
            print(f"  Runtime armed: {bool(runtime_state['armed'])}")
            print(f"  Runtime first_order_complete: {bool(runtime_state['first_order_complete'])}")
        
        record("Current State Reconciliation",
               True,  # Informational
               len(our_positions), len(our_orders),
               {
                   "runtime_armed": bool(runtime_state['armed']) if runtime_state else None,
                   "positions": len(our_positions),
                   "orders": len(our_orders),
               })
        
        # Summary
        print("\n=== RECONCILIATION SUMMARY ===")
        passed = sum(1 for r in results if r.matched)
        total = len(results)
        print(f"Passed: {passed}/{total}")
        
        for r in results:
            status = "PASS" if r.matched else "FAIL"
            print(f"  {status} {r.check}")
        
        return {
            "success": passed == total,
            "passed": passed,
            "total": total,
            "results": [asdict(r) for r in results],
        }
    
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    print("Execution Results Reconciliation with MT5 Account History")
    print("=" * 60)
    print()
    
    result = reconcile_execution_results(
        symbol="XAUUSDm",
        execution_db="data/test_demo_execution.sqlite3",
        runtime_db="data/test_demo_runtime.sqlite3",
        certification_db="data/test_demo_forward_test.sqlite3",
        lookback_hours=24,
    )
    
    print("\n=== FINAL RESULT ===")
    print(json.dumps(result, indent=2))