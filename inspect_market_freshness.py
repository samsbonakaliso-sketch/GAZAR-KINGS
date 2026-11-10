import MetaTrader5 as mt5
from datetime import datetime, timezone

symbol = "XAUUSDm"

timeframes = {
    "D1": mt5.TIMEFRAME_D1,
    "H4": mt5.TIMEFRAME_H4,
    "H1": mt5.TIMEFRAME_H1,
    "M15": mt5.TIMEFRAME_M15,
    "M5": mt5.TIMEFRAME_M5,
}

try:
    print("INITIALIZE:", mt5.initialize())
    print("UTC NOW:", datetime.now(timezone.utc))

    tick = mt5.symbol_info_tick(symbol)

    if tick:
        print("LAST TICK UTC:", datetime.fromtimestamp(tick.time, timezone.utc))
        print("BID:", tick.bid, "ASK:", tick.ask)
    else:
        print("NO CURRENT TICK:", mt5.last_error())

    for name, tf in timeframes.items():
        rates = mt5.copy_rates_from_pos(symbol, tf, 0, 3)

        print(f"\n{name} LAST 3 BARS:")

        if rates is None:
            print("ERROR:", mt5.last_error())
            continue

        for bar in rates:
            print(
                datetime.fromtimestamp(int(bar["time"]), timezone.utc),
                "OPEN:", bar["open"],
                "CLOSE:", bar["close"]
            )

finally:
    mt5.shutdown()
