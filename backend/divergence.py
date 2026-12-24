# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Confirmed MACD histogram waves shared by research and forward observation."""
from collections import deque
from indicators import macd

WINDOW = 10
SHAPES = (2, 3)


def divergence_events(bars, histogram, bullish):
    """Confirmation index -> intervening price level. Only sign-separated waves are compared."""
    previous = deque(maxlen=2)
    events = {count: {} for count in SHAPES}
    trough = price_extreme = bridge = level = None
    emitted = set()
    for i, (bar, histogram_value) in enumerate(zip(bars, histogram)):
        if histogram_value is None:
            continue
        value = histogram_value if bullish else -histogram_value
        if value >= 0:
            if trough is not None:
                previous.append((trough, price_extreme))
                trough = price_extreme = None
                emitted.clear()
            opposite_extreme = -bar['high'] if bullish else bar['low']
            bridge = opposite_extreme if bridge is None else min(bridge, opposite_extreme)
            continue
        if trough is None:
            level, bridge = bridge, None
        prior = histogram[i - 1] if i else None
        if not bullish and prior is not None:
            prior = -prior
        rising = trough is not None and prior == trough and value > trough
        trough = value if trough is None else min(trough, value)
        extreme = bar['low'] if bullish else -bar['high']
        price_extreme = extreme if price_extreme is None else min(price_extreme, extreme)
        if rising:
            for count in SHAPES:
                waves = [*list(previous)[-(count - 1):], (trough, price_extreme)]
                if count not in emitted and len(waves) == count and all(
                    a[0] < b[0] and a[1] > b[1] for a, b in zip(waves, waves[1:])
                ):
                    events[count][i] = level
                    emitted.add(count)
    return events


def bottom_tags(bars):
    histogram = macd([bar['close'] for bar in bars])['hist']
    events = divergence_events(bars, histogram, bullish=True)
    return {str(n): any(i >= len(bars) - WINDOW for i in events[n]) for n in SHAPES}
