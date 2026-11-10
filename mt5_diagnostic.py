import MetaTrader5 as mt5

try:
    print("INITIALIZE:", mt5.initialize())
    print("LAST ERROR:", mt5.last_error())

    terminal = mt5.terminal_info()
    print("\nTERMINAL INFO:")
    print(terminal)

    account = mt5.account_info()
    print("\nACCOUNT STATUS:")
    if account:
        print("Connected account detected")
        print("Trade mode:", account.trade_mode)
        print("Trade allowed:", account.trade_allowed)
        print("Expert allowed:", account.trade_expert)
    else:
        print("Account information unavailable")

    print("\nGOLD SYMBOLS:")
    symbols = mt5.symbols_get()
    if symbols:
        matches = [s.name for s in symbols if "XAU" in s.name.upper() or "GOLD" in s.name.upper()]
        print(matches[:50])
    else:
        print("Could not retrieve symbols:", mt5.last_error())

    print("\nXAUUSD TEST:")
    print("Symbol info:", mt5.symbol_info("XAUUSD"))
    print("Select result:", mt5.symbol_select("XAUUSD", True))
    print("Last error:", mt5.last_error())

finally:
    mt5.shutdown()
