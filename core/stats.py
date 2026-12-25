import math, random


def cdf(x):
    return .5 * (1 + math.erf(x / math.sqrt(2)))


def probability(z):
    return min(.995, max(.005, cdf(z)))


def shifted(p, push, step):
    """Move a chance by a push of -2 to 2. One push changes the odds by the same factor wherever p stands."""
    v = min(.98, max(.02, p))
    return min(.98, max(.02, 1 / (1 + math.exp(-(math.log(v / (1 - v)) + step * push)))))


def wilson(wins, n):
    """95% interval of a win rate."""
    if not n:
        return None
    r, z = wins / n, 1.96
    middle, half = r + z * z / (2 * n), z * math.sqrt(r * (1 - r) / n + z * z / (4 * n * n))
    return [round((middle - half) / (1 + z * z / n), 4), round((middle + half) / (1 + z * z / n), 4)]


def luck(prices, wins):
    """Chance of at least this many wins if every trade were worth exactly what it needs to break even."""
    if len(prices) > 1500:
        mean, sd = sum(prices), math.sqrt(sum(p * (1 - p) for p in prices))
        return 1 - cdf((wins - .5 - mean) / sd)
    d = [1.]
    for p in prices:
        d = [(d[i] * (1 - p) if i < len(d) else 0) + (d[i - 1] * p if i else 0) for i in range(len(d) + 1)]
    return min(1., sum(d[wins:]))


def by_day(pairs, rounds=1000, least=10):
    """95% interval of the mean when whole days are drawn again. Trades of one day are not independent.

    pairs: (Unix time, value). None with fewer than `least` days."""
    days = {}
    for at, value in pairs:
        a = days.setdefault(int(at // 86400), [0., 0])
        a[0] += value
        a[1] += 1
    if len(days) < least:
        return None
    rng, v = random.Random(17), list(days.values())
    means = sorted(sum(a for a, _ in b) / sum(n for _, n in b) for b in (rng.choices(v, k=len(v)) for _ in range(rounds)))
    return [round(means[int(rounds * .025)], 6), round(means[int(rounds * .975)], 6)]


def drawdown(values):
    total = peak = worst = 0.
    for v in values:
        total += v
        peak = max(peak, total)
        worst = max(worst, peak - total)
    return worst
