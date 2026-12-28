"""Turn market snapshots into signals: distance to the target, pressure, volatility, trend and a formula chance.

Reads JSON files of the market data skills, or - for standard input. Uses no network and says nothing about the future
beyond one formula that has not been shown to beat the market."""
import argparse, time

# >>> shared core, written by tools/build.py, do not edit here
import json, math, random, sys


class Missing(Exception):
    """A value that is absent or cannot be trusted."""


def need(ok, why):
    if not ok:
        raise Missing(why)


def say(out, usable=True, limited=False):
    """Print the answer with one top-level field per line, and return the exit code."""
    text = lambda v: json.dumps(v, allow_nan=False, ensure_ascii=False)
    print('{' + ',\n '.join(f'{text(k)}: {text(v)}' for k, v in out.items()) + '}')
    return 0 if usable else 3 if limited else 4


def finite(v):
    if isinstance(v, dict):
        return all(map(finite, v.values()))
    if isinstance(v, list):
        return all(map(finite, v))
    return not isinstance(v, float) or math.isfinite(v)


def load(name, *kinds):
    """One JSON file written by another skill, or standard input for "-". The schema says what it is."""
    try:
        if name == '-':
            data = json.load(sys.stdin)
        else:
            with open(name, encoding='utf-8') as f:
                data = json.load(f)
    except OSError as e:
        raise Missing(f'cannot read {name}: {e.strerror}') from None
    except ValueError:
        raise Missing(f'{name} is not JSON') from None
    need(isinstance(data, dict), f'{name} is not an object')
    need(not kinds or data.get('schema') in tuple(k + '/1' for k in kinds), f'{name} should hold {" or ".join(kinds)}, not {data.get("schema")}')
    need(finite(data), 'non-finite input')
    return data


def lookup(data, path):
    """The value at "flow.flow_5m", or None."""
    for part in path.split('.'):
        data = data.get(part) if isinstance(data, dict) else None
    return data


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
# <<< shared core

PRIOR_VAR, PRIOR_SECONDS = 8.8e-10, 30   # Keeps the volatility away from zero while the price has barely moved.
MIN_SPAN, MIN_POINTS, MAX_AGE = 30, 8, 5
FLOW_BALANCED = .02   # Taker flow this close to zero pushes nowhere.
STEP = {'1m': 60, '5m': 300, '15m': 900, '30m': 1800, '1h': 3600, '4h': 14400, '1d': 86400}
sign = lambda v: (v > 0) - (v < 0)
rounded = lambda v, n: None if v is None else round(v, n)


def variance(points):
    """Variance of the log price per second, or None when the path is too short."""
    if len(points) < MIN_POINTS or points[-1][0] - points[0][0] < MIN_SPAN:
        return None
    total, span = sum(math.log(b[1] / a[1]) ** 2 for a, b in zip(points, points[1:])), points[-1][0] - points[0][0]
    return (total + PRIOR_SECONDS * PRIOR_VAR) / (span + PRIOR_SECONDS)


def session(d, missing):
    """Where the price stands in an up/down session, from the path of the settlement feed."""
    m, price, cut = d['market'], d.get('price') or {}, d['observed']
    out = dict(target=m['target'], seconds_left=m['seconds_left'], market_up=d['implied_up'], formula_up=None)
    path = [p for p in price.get('path', []) if p[0] <= cut]
    if not path or not m['target'] or not m['seconds_left']:
        missing.append(dict(field='formula_up', reason='needs a target, a running session and the price path, read the snapshot with --path'))
        return out
    last, own = path[-1], [p for p in path if p[0] >= m['start']] or path[-1:]
    gap = lambda p: 1e4 * (p / m['target'] - 1)

    def move(seconds):
        a = next((p for p in reversed(path) if p[0] <= last[0] - seconds), None)
        return round(1e4 * (last[1] / a[1] - 1), 2) if a and last[0] - seconds - a[0] < 5 else None

    sides = [(t, sign(p - m['target'])) for t, p in own if p != m['target']]
    turns = [b[0] for a, b in zip(sides, sides[1:]) if a[1] != b[1]]
    out.update(price=last[1], gap_bp=round(gap(last[1]), 2), side='Up' if last[1] > m['target'] else 'Down' if last[1] < m['target'] else None,
               moves_bp={str(s): move(s) for s in (15, 30, 60)}, range_bp=round(1e4 * (max(p for _, p in own) - min(p for _, p in own)) / m['target'], 2),
               crossings=len(turns), last_crossing_s_ago=round(cut - turns[-1]) if turns else None)
    var = variance(own)
    if var is None or cut - last[0] > MAX_AGE:
        missing.append(dict(field='formula_up', reason='needs 30 s of prices of this session, the last one at most 5 s old'))
        return out
    if 'average' in m['settles_on'].get('method', '').lower() or cut >= m['expiry']:
        missing.append(dict(field='formula_up', reason='terminal model invalid for averaging or expired session'))
        return out
    z = math.log(last[1] / m['target']) / math.sqrt(var * (m['expiry'] - cut))
    return dict(out, volatility_bp=round(1e4 * math.sqrt(var), 4), z=round(z, 4), formula_up=round(probability(z), 4))


def pressure(d):
    """What the perp snapshot says about buying and selling."""
    m, book, price = d.get('momentum') or {}, d.get('book') or {}, d.get('price') or {}
    return dict(flow_5m=m.get('flow_5m'), ret_5m_bp=m.get('ret_5m_bp'), vol_1m_bp=m.get('vol_15m_bp'), imbalance_20=book.get('imbalance_20'), basis_bp=price.get('basis_bp'),
                funding_day_pct=(d.get('funding') or {}).get('per_day_pct'), open_interest_1h_pct=(d.get('open_interest') or {}).get('change_1h_pct'))


def trend(d):
    """Indicators at the last closed candle, and the state of the market they describe."""
    rows = d['rows']
    need(len(rows) >= 60, 'needs 60 closed candles or more')
    v = {k: rounded(x[-1], 3) for k, x in indicators(rows).items()}
    adx, slow, fast, di = v['adx'], v['ema50'], v['ema7_21'], v['di']
    way = 0 if None in (adx, slow, fast, di) else 1 if slow > 0 and fast > 0 and di > 0 else -1 if slow < 0 and fast < 0 and di < 0 else 0
    state = 'unknown' if None in (adx, slow, fast, di) else ('strong ' if adx >= 25 else 'weak ') + ('uptrend' if way > 0 else 'downtrend') if way else 'sideways' if adx < 20 else 'changing'
    return dict(interval=d['interval'], candles=len(rows), last_closed=rows[-1][0] + STEP[d['interval']], state=state, way=way, **v)


def votes(s, p, trends):
    """One vote per family. Signals of one family move together, so they never count twice."""
    out = []
    moves = [sign(v) for v in (s or {}).get('moves_bp', {}).values() if v is not None]
    if moves:
        total = sum(moves)
        out.append(dict(family='price', push=sign(total), full=abs(total) == len(moves) == 3, seen=s['moves_bp']))
    elif p and p['ret_5m_bp'] is not None and p['vol_1m_bp']:
        size = p['ret_5m_bp'] / (p['vol_1m_bp'] * math.sqrt(5))
        out.append(dict(family='price', push=sign(size) if abs(size) > .5 else 0, full=abs(size) > 1, seen=dict(ret_5m_bp=p['ret_5m_bp'], in_usual_moves=round(size, 2))))
    if p and p['flow_5m'] is not None:
        out.append(dict(family='flow', push=0 if abs(p['flow_5m']) <= FLOW_BALANCED else sign(p['flow_5m']), full=True, seen=dict(flow_5m=p['flow_5m'])))
    if trends and not s:   # A trend over hours says little about the next few minutes, so it has no vote on a short session.
        total = sum(t['way'] for t in trends)
        out.append(dict(family='trend', push=sign(total), full=all(t['way'] == sign(total) and t['adx'] >= 25 for t in trends) and total != 0, seen={t['interval']: t['state'] for t in trends}))
    return out


def hint(found):
    """-2 to 2. Two only when every family pushes the same way with full strength, 0 when they disagree."""
    ways = {v['push'] for v in found if v['push']}
    if len(ways) != 1:
        return 0
    return ways.pop() * (2 if len(found) > 1 and all(v['push'] and v['full'] for v in found) else 1)


def main(argv=None, clock=time.time):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('files', nargs='+', help='snapshots and candles written by the market data skills')
    a = p.parse_args(argv)
    missing, s, flow, trends, used = [], None, None, [], []
    market = None
    try:
        for d in (load(f, 'prediction.snapshot', 'perp.snapshot', 'perp.candles') for f in a.files):
            kind = d['schema'].split('/')[0]
            used.append(dict(schema=d['schema'], venue=d['venue'], coin=d.get('asset') or d.get('symbol'), observed=d['observed'], age_s=round(clock() - d['observed'], 1)))
            try:
                if kind == 'prediction.snapshot':
                    need(d.get('market'), 'the snapshot holds no session')
                    s = session(d, missing)
                    market = dict(kind='prediction', venue=d['venue'], coin=d['asset'], frame=d['frame'], **{k: d['market'][k] for k in ('id', 'start', 'expiry', 'target')}, settles_on=d['market']['settles_on'], tie=d['market']['settles_on']['tie'])
                elif kind == 'perp.snapshot':
                    flow = pressure(d)
                    market = market or dict(kind='perp', venue=d['venue'], coin=d['symbol'], reference=(d.get('price') or {}).get('mid'))
                else:
                    trends.append(trend(d))
            except (Missing, KeyError, TypeError, ValueError, IndexError, ArithmeticError) as e:
                missing.append(dict(field=kind, reason=str(e)))
        need(len({u['coin'] for u in used}) == 1, 'the files are about different coins')
    except (Missing, KeyError, TypeError, ValueError, IndexError, ArithmeticError) as e:
        return say(dict(schema='signals/1', missing=[dict(field='files', reason=str(e))]), False)
    found = votes(s, flow, trends)
    ways = {v['push'] for v in found if v['push']}
    return say(dict(schema='signals/1', observed=min(u['observed'] for u in used), market=market, session=s, pressure=flow, trends=trends or None, votes=found, push_hint=hint(found),
                    in_conflict=len(ways) > 1, formula_tested=False, inputs=used, missing=missing), bool(s or flow or trends))


if __name__ == '__main__':
    sys.exit(main())
