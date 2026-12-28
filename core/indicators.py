import math


def ema(x, a):
    out = [x[0]]
    for v in x[1:]:
        out.append(out[-1] + a * (v - out[-1]))
    return out


def rolling(x, n, f):
    return [f(x[i - n + 1:i + 1]) if i >= n - 1 and None not in x[i - n + 1:i + 1] else None for i in range(len(x))]


def rsi(c, n):
    d = [0.] + [b - a for a, b in zip(c, c[1:])]
    up, down = ema([max(v, 0) for v in d], 1 / n), ema([max(-v, 0) for v in d], 1 / n)
    return [100 * u / (u + w) if u + w > 1e-12 else None for u, w in zip(up, down)]


def indicators(rows):
    """{name: one value per candle}. Row i uses nothing that happened after candle i closed.

    rows: [open time, open, high, low, close, volume, ...] of closed candles, oldest first."""
    h, l, c, v = ([r[i] for r in rows] for i in (2, 3, 4, 5))
    before = [c[0]] + c[:-1]
    atr = [max(x, 1e-9) for x in ema([max(a - b, abs(a - p), abs(b - p)) for a, b, p in zip(h, l, before)], 1 / 14)]
    up, down = [0.] + [b - a for a, b in zip(h, h[1:])], [0.] + [a - b for a, b in zip(l, l[1:])]
    plus = [100 * x / a for x, a in zip(ema([u if u > d and u > 0 else 0. for u, d in zip(up, down)], 1 / 14), atr)]
    minus = [100 * x / a for x, a in zip(ema([d if d > u and d > 0 else 0. for u, d in zip(up, down)], 1 / 14), atr)]
    e = {n: ema(c, 2 / (n + 1)) for n in (7, 12, 21, 26, 50, 200)}
    macd = [a - b for a, b in zip(e[12], e[26])]
    mean = rolling(c, 20, lambda w: sum(w) / 20)
    sd = rolling(c, 20, lambda w: math.sqrt(max(sum((x - sum(w) / 20) ** 2 for x in w) / 20, 1e-12)))
    r14, low, high = rsi(c, 14), rolling(l, 20, min), rolling(h, 20, max)
    rlo, rhi, busy = rolling(r14, 14, min), rolling(r14, 14, max), rolling(v, 60, lambda w: sum(w) / 60)
    ready = lambda n, x: [a if i >= 3 * n else None for i, a in enumerate(x)]   # A long average needs time to forget its start.
    prior = [None] + high[:-1]
    squares = [math.log(x / prev) ** 2 for x, prev in zip(c, before)]
    ewma = ema(squares, .06)
    return dict(
        prior_high20=prior, breakout20=[None if a is None else int(x > a) for x, a in zip(c, prior)],
        ewma_bp=ready(20, [1e4 * math.sqrt(v) for v in ewma]),
        close=c, rsi7=ready(7, rsi(c, 7)), rsi14=ready(14, r14),
        stoch_rsi=[None if a is None or b <= a else (x - a) / (b - a) for x, a, b in zip(r14, rlo, rhi)],
        macd=ready(26, [(a - b) / t for a, b, t in zip(macd, ema(macd, .2), atr)]),
        bollinger=[None if m is None else (x - m) / s for x, m, s in zip(c, mean, sd)],
        ema7_21=ready(21, [(a - b) / t for a, b, t in zip(e[7], e[21], atr)]),
        ema50=ready(50, [(a - b) / t for a, b, t in zip(c, e[50], atr)]),
        ema200=ready(200, [(a - b) / t for a, b, t in zip(c, e[200], atr)]),
        adx=ready(14, ema([100 * abs(p - m) / max(p + m, 1e-9) for p, m in zip(plus, minus)], 1 / 14)),
        di=ready(14, [p - m for p, m in zip(plus, minus)]),
        roc10=[None if i < 10 else (c[i] - c[i - 10]) / atr[i] for i in range(len(c))],
        atr_bp=ready(14, [1e4 * a / x for a, x in zip(atr, c)]),
        volume_ratio=[None if b is None else x / max(b, 1e-9) for x, b in zip(v, busy)],
        channel20=[None if a is None or b <= a else (x - a) / (b - a) for x, a, b in zip(c, low, high)])
