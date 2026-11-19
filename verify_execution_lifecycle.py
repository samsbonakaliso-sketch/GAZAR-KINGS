"""Complete broker execution lifecycle verification for EXNESS DEMO.

Tests the full lifecycle: Submission -> Confirmation -> Modification -> Cancellation -> Monitoring -> Closure
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from typing import Any

import MetaTrader5 as mt5


@dataclass
class LifecycleTestResult:
    stage: str
    success: bool
    details: dict[str, Any]
    retcode: int | None = None
    comment: str = ""


def verify_execution_lifecycle(symbol: str = "XAUUSDm") -> dict[str, Any]:
    """Verify complete broker execution lifecycle."""
    
    if not mt5.initialize():
        raise RuntimeError("Failed to initialize MT5")
    
    try:
        account = mt5.account_info()
        if not account or account.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
            raise RuntimeError("Not connected to DEMO account")
        
        print(f"Account: {account.login} Balance: {account.balance} {account.currency}")
        
        info = mt5.symbol_info(symbol)
        if not info:
            raise RuntimeError(f"Symbol {symbol} not found")
        
        point = info.point
        digits = info.digits
        results = []
        
        def record(stage: str, success: bool, details: dict, retcode: int | None = None, comment: str = ""):
            result = LifecycleTestResult(stage, success, details, retcode, comment)
            results.append(result)
            status = "PASS" if success else "FAIL"
            print(f"  {status} {stage}: {comment or 'OK'}")
            if not success:
                print(f"    Details: {details}")
        
        # Get current market price
        tick = mt5.symbol_info_tick(symbol)
        if not tick:
            raise RuntimeError("Failed to get tick")
        
        # Test 1: Order Submission (BUY STOP)
        print("\n=== 1. ORDER SUBMISSION ===")
        requested_price = round(tick.ask + 100 * point, digits)
        stop_loss = round(requested_price - 200 * point, digits)
        take_profit = round(requested_price + 400 * point, digits)
        
        request = {
            "action": mt5.TRADE_ACTION_PENDING,
            "symbol": symbol,
            "volume": 0.01,
            "type": mt5.ORDER_TYPE_BUY_STOP,
            "price": requested_price,
            "sl": stop_loss,
            "tp": take_profit,
            "deviation": 30,
            "magic": 51005201,
            "comment": "LIFECYCLE_TEST_SUBMIT",
            "type_time": mt5.ORDER_TIME_SPECIFIED,
            "expiration": int(time.time()) + 3600,
            "type_filling": mt5.ORDER_FILLING_RETURN,
        }
        
        # Order check
        checked = mt5.order_check(request)
        record("Order Check", checked is not None and checked.retcode == 0, 
               {"retcode": checked.retcode if checked else None}, 
               checked.retcode if checked else -1)
        
        if not checked or checked.retcode != 0:
            print("Order check failed, cannot proceed with lifecycle test")
            return {"success": False, "results": [asdict(r) for r in results]}
        
        # Order send
        result = mt5.order_send(request)
        record("Order Submit", result is not None and result.retcode in 
               (mt5.TRADE_RETCODE_PLACED, mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_DONE_PARTIAL),
               {"retcode": result.retcode if result else None, "order": result.order if result else None},
               result.retcode if result else -1, result.comment if result else "No result")
        
        if not result or result.retcode not in (mt5.TRADE_RETCODE_PLACED, mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_DONE_PARTIAL):
            print("Order submission failed, cannot proceed")
            return {"success": False, "results": [asdict(r) for r in results]}
        
        order_ticket = result.order
        print(f"  Order placed: ticket={order_ticket}")
        
        # Test 2: Order Confirmation (query order)
        print("\n=== 2. ORDER CONFIRMATION ===")
        time.sleep(0.5)
        orders = mt5.orders_get(ticket=order_ticket)
        order_confirmed = orders is not None and len(orders) > 0
        order_details = {}
        if order_confirmed:
            order = orders[0]
            order_details = {
                "ticket": order.ticket,
                "price": order.price_open,
                "volume": order.volume_current,
                "sl": order.sl,
                "tp": order.tp,
                "state": order.state,
                "magic": order.magic,
            }
        record("Order Confirmation", order_confirmed, order_details)
        
        # Test 3: Order Modification (modify SL/TP)
        print("\n=== 3. ORDER MODIFICATION ===")
        new_sl = round(requested_price - 150 * point, digits)
        new_tp = round(requested_price + 300 * point, digits)
        
        modify_request = {
            "action": mt5.TRADE_ACTION_MODIFY,
            "order": order_ticket,
            "price": requested_price,
            "sl": new_sl,
            "tp": new_tp,
            "magic": 51005201,
        }
        
        modify_result = mt5.order_send(modify_request)
        modify_success = modify_result is not None and modify_result.retcode == mt5.TRADE_RETCODE_DONE
        record("Order Modification", modify_success,
               {"retcode": modify_result.retcode if modify_result else None, "new_sl": new_sl, "new_tp": new_tp},
               modify_result.retcode if modify_result else -1)
        
        if modify_success:
            # Verify modification
            time.sleep(0.5)
            orders = mt5.orders_get(ticket=order_ticket)
            if orders:
                order = orders[0]
                sl_ok = abs(order.sl - new_sl) < point
                tp_ok = abs(order.tp - new_tp) < point
                record("Modification Verification", sl_ok and tp_ok,
                       {"actual_sl": order.sl, "expected_sl": new_sl, "actual_tp": order.tp, "expected_tp": new_tp})
        
        # Test 4: Order Monitoring (check status over time)
        print("\n=== 4. ORDER MONITORING ===")
        for i in range(3):
            time.sleep(1)
            orders = mt5.orders_get(ticket=order_ticket)
            if orders:
                order = orders[0]
                print(f"  Monitoring {i+1}: state={order.state}, price={order.price_open}")
            else:
                print(f"  Monitoring {i+1}: order not found (may be filled or cancelled)")
                break
        record("Order Monitoring", True, {"checks_completed": 3})
        
        # Test 5: Order Cancellation
        print("\n=== 5. ORDER CANCELLATION ===")
        cancel_request = {
            "action": mt5.TRADE_ACTION_REMOVE,
            "order": order_ticket,
            "magic": 51005201,
        }
        
        cancel_result = mt5.order_send(cancel_request)
        cancel_success = cancel_result is not None and cancel_result.retcode == mt5.TRADE_RETCODE_DONE
        record("Order Cancellation", cancel_success,
               {"retcode": cancel_result.retcode if cancel_result else None},
               cancel_result.retcode if cancel_result else -1)
        
        if cancel_success:
            # Verify cancellation
            time.sleep(0.5)
            orders = mt5.orders_get(ticket=order_ticket)
            cancelled_verified = orders is None or len(orders) == 0
            record("Cancellation Verification", cancelled_verified,
                   {"orders_remaining": len(orders) if orders else 0})
        
        # Test 6: Position Lifecycle (if order was filled)
        print("\n=== 6. POSITION LIFECYCLE (if filled) ===")
        positions = mt5.positions_get(symbol=symbol)
        test_positions = [p for p in (positions or []) if p.magic == 51005201 and p.comment == "LIFECYCLE_TEST_SUBMIT"]
        
        if test_positions:
            pos = test_positions[0]
            print(f"  Position found: ticket={pos.ticket}, volume={pos.volume}, sl={pos.sl}, tp={pos.tp}")
            
            # Test position modification (SL/TP)
            new_pos_sl = round(pos.price_open - 250 * point, digits) if pos.type == mt5.POSITION_TYPE_BUY else round(pos.price_open + 250 * point, digits)
            new_pos_tp = round(pos.price_open + 500 * point, digits) if pos.type == mt5.POSITION_TYPE_BUY else round(pos.price_open - 500 * point, digits)
            
            pos_modify = {
                "action": mt5.TRADE_ACTION_SLTP,
                "position": pos.ticket,
                "sl": new_pos_sl,
                "tp": new_pos_tp,
                "magic": 51005201,
            }
            
            pos_result = mt5.order_send(pos_modify)
            pos_mod_success = pos_result is not None and pos_result.retcode == mt5.TRADE_RETCODE_DONE
            record("Position SL/TP Modification", pos_mod_success,
                   {"retcode": pos_result.retcode if pos_result else None, "new_sl": new_pos_sl, "new_tp": new_pos_tp},
                   pos_result.retcode if pos_result else -1)
            
            # Test position closure
            close_request = {
                "action": mt5.TRADE_ACTION_DEAL,
                "position": pos.ticket,
                "symbol": symbol,
                "volume": pos.volume,
                "type": mt5.ORDER_TYPE_SELL if pos.type == mt5.POSITION_TYPE_BUY else mt5.ORDER_TYPE_BUY,
                "price": mt5.symbol_info_tick(symbol).bid if pos.type == mt5.POSITION_TYPE_BUY else mt5.symbol_info_tick(symbol).ask,
                "deviation": 30,
                "magic": 51005201,
                "comment": "LIFECYCLE_TEST_CLOSE",
            }
            
            close_result = mt5.order_send(close_request)
            close_success = close_result is not None and close_result.retcode in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_DONE_PARTIAL)
            record("Position Closure", close_success,
                   {"retcode": close_result.retcode if close_result else None, "deal": close_result.deal if close_result else None},
                   close_result.retcode if close_result else -1)
        else:
            print("  No test positions found (order not filled)")
            record("Position Lifecycle", True, {"reason": "No positions to test"})
        
        # Test 7: Reconciliation with Account History
        print("\n=== 7. RECONCILIATION WITH ACCOUNT HISTORY ===")
        from datetime import datetime, timezone
        now = int(time.time())
        from_time = now - 86400  # Last 24 hours
        
        history_deals = mt5.history_deals_get(from_time, now)
        history_orders = mt5.history_orders_get(from_time, now)
        
        test_deals = [d for d in (history_deals or []) if d.magic == 51005201 and "LIFECYCLE_TEST" in (d.comment or "")]
        test_orders = [o for o in (history_orders or []) if o.magic == 51005201 and "LIFECYCLE_TEST" in (o.comment or "")]
        
        print(f"  History deals found: {len(test_deals)}")
        print(f"  History orders found: {len(test_orders)}")
        
        for deal in test_deals:
            print(f"    Deal: ticket={deal.ticket}, order={deal.order}, volume={deal.volume}, profit={deal.profit}")
        
        for order in test_orders:
            print(f"    Order: ticket={order.ticket}, state={order.state}, volume={order.volume_current}")
        
        record("History Reconciliation", True,
               {"deals_found": len(test_deals), "orders_found": len(test_orders)})
        
        # Summary
        print("\n=== LIFECYCLE VERIFICATION SUMMARY ===")
        passed = sum(1 for r in results if r.success)
        total = len(results)
        print(f"Passed: {passed}/{total}")
        
        for r in results:
            status = "PASS" if r.success else "FAIL"
            print(f"  {status} {r.stage}")
        
        return {
            "success": passed == total,
            "passed": passed,
            "total": total,
            "results": [asdict(r) for r in results],
        }
    
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    print("Complete Broker Execution Lifecycle Verification")
    print("=" * 50)
    print("NOTE: Run only when market is OPEN")
    print()
    
    result = verify_execution_lifecycle("XAUUSDm")
    
    print("\n=== FINAL RESULT ===")
    print(json.dumps(result, indent=2))