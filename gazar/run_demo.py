from .market_engine import Bar, MarketPhaseEngine
import math, random, time

def main():
    random.seed(7)
    bars = []
    price = 2000.0
    now = int(time.time()) - 100 * 60
    for i in range(100):
        drift = 0.015 if i > 78 else 0.0
        change = random.gauss(drift, 0.35 if i < 78 else 0.75)
        o = price
        price += change
        h, l = max(o, price) + random.random() * 0.12, min(o, price) - random.random() * 0.12
        bars.append(Bar(now + i * 60, o, h, l, price, random.randint(50, 200)))
    snapshot = MarketPhaseEngine().analyze(bars)
    print("GAZAR AI — DEMO SNAPSHOT")
    for k, v in snapshot.to_dict().items():
        print(f"{k}: {v}")

if __name__ == "__main__":
    main()
