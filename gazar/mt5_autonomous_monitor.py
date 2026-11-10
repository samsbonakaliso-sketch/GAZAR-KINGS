"""Continuous MT5 read-only market monitor. Stop safely with Ctrl+C."""
from __future__ import annotations
import argparse, json, time
from dataclasses import asdict
from pathlib import Path
from .mt5_data import CandleStore, MT5ReadOnlyClient, collect_closed_market_data
from .monitoring import AutonomousMonitor, MonitorJournal

def main() -> int:
    p=argparse.ArgumentParser(description="Continuously monitor closed MT5 candles (read-only; no trading)")
    p.add_argument("--symbol",required=True,help="Exact broker symbol, e.g. XAUUSDm")
    p.add_argument("--bars",type=int,default=300)
    p.add_argument("--interval",type=int,default=30,help="Polling interval in seconds")
    p.add_argument("--database",default="data/gazar_market_data.db")
    p.add_argument("--journal",default="data/gazar_monitor_journal.db")
    args=p.parse_args()
    if args.bars<60: p.error("--bars must be at least 60")
    if args.interval<5: p.error("--interval must be at least 5 seconds")
    client=MT5ReadOnlyClient(); candles=CandleStore(args.database)
    monitor=AutonomousMonitor(MonitorJournal(args.journal))
    try:
        client.connect(); print(f"GAZAR READ-ONLY MONITOR | {args.symbol} | Ctrl+C to stop",flush=True)
        while True:
            snapshot=collect_closed_market_data(
                client,candles,symbol=args.symbol,bars=args.bars,
            )
            cycle=monitor.process(symbol=args.symbol,series=snapshot.candles,
                                  quality=snapshot.quality,
                                  now=snapshot.synchronization["cutoff"])
            output={"mode":"READ_ONLY_AUTONOMOUS_MONITOR","cycle":cycle.to_dict(),
                    "symbol_snapshot":asdict(snapshot.symbol_snapshot),
                    "data_quality":{tf:asdict(report)
                                    for tf,report in snapshot.quality.items()},
                    "synchronization":snapshot.synchronization,"orders_sent":0,
                    "database":str(Path(args.database).resolve()),"journal":str(Path(args.journal).resolve())}
            print(json.dumps(output,default=str,indent=2),flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nMonitor stopped by user. No orders were sent.",flush=True); return 0
    finally: client.close()

if __name__=="__main__": raise SystemExit(main())
