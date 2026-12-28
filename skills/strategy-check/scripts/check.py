"""Try entry rules on past candles without looking ahead, and compare them with entering at random.

A signal uses closed candles only and trades at the open of the next one. The newest part of the data stays sealed until
you ask for it once with --unseal. Uses no network."""
import argparse, statistics

# >>> shared core, written by tools/build.py, do not edit here
import json, math, operator, random, re, sys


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


RULE = re.compile(r'\s*([a-z0-9_]+)\s*(<=|>=|<|>)\s*(-?\d+(?:\.\d+)?)\s*')
COMPARE = {'<': operator.lt, '>': operator.gt, '<=': operator.le, '>=': operator.ge}


def rules(text, names):
    """Conditions such as "rsi14 < 30, ema200 > 0" as [(name, sign, number)]. Nothing in the text is ever run."""
    out = []
    for part in text.split(','):
        m = RULE.fullmatch(part)
        need(m, f'write a condition as "name < number", not "{part.strip()}"')
        need(m[1] in names, f'unknown name {m[1]}, use one of: {", ".join(names)}')
        out.append((m[1], m[2], float(m[3])))
    return out


def true(rule, values):
    """Whether one condition holds, or None when its value is unknown."""
    v = values.get(rule[0])
    return None if v is None else COMPARE[rule[1]](v, rule[2])


# What a condition can name while a market is being watched.
WATCHED = dict(prediction=('gap_bp', 'price', 'implied_up', 'ask_up', 'ask_down', 'seconds_left'), perp=('price', 'mark', 'flow_5m', 'ret_5m_bp', 'vol_15m_bp', 'imbalance_20', 'funding_day_pct'))


def reading(d):
    """The values above, taken from a snapshot."""
    price = d.get('price') or {}
    if d['schema'].startswith('prediction'):
        ask = {k: s['asks'][0][0] if s['asks'] else None for k, s in (d.get('sides') or {}).items()}
        return dict(gap_bp=price.get('vs_target_bp'), price=price.get('last'), implied_up=d.get('implied_up'), ask_up=ask.get('Up'), ask_down=ask.get('Down'), seconds_left=(d.get('market') or {}).get('seconds_left'))
    m, book = d.get('momentum') or {}, d.get('book') or {}
    return dict(price=price.get('mid'), mark=price.get('mark'), flow_5m=m.get('flow_5m'), ret_5m_bp=m.get('ret_5m_bp'), vol_15m_bp=m.get('vol_15m_bp'), imbalance_20=book.get('imbalance_20'), funding_day_pct=(d.get('funding') or {}).get('per_day_pct'))
# <<< shared core

import hashlib
from pathlib import Path

NAMES = ('close', 'rsi7', 'rsi14', 'stoch_rsi', 'macd', 'bollinger', 'ema7_21', 'ema50', 'ema200', 'adx', 'di', 'roc10', 'atr_bp', 'volume_ratio', 'channel20', 'prior_high20', 'breakout20', 'ewma_bp')
STEP = {'1m': 60, '5m': 300, '15m': 900, '30m': 1800, '1h': 3600, '4h': 14400, '1d': 86400}
FEW = 30


def merge(files):
    """Candles of one market from one or more files, oldest first."""
    rows, head = {}, None
    for name in files:
        d = load(name, 'perp.candles')
        key = tuple(d[k] for k in ('venue', 'symbol', 'interval'))
        need(head in (None, key), 'the files hold different markets or intervals')
        head = key
        for r in d['rows']:
            need(r[0] not in rows or rows[r[0]] == r, 'conflicting candles at the same timestamp')
            rows[r[0]] = r
    out = [rows[t] for t in sorted(rows)]
    step = STEP[head[2]]
    holes = sum(round((b[0] - a[0]) / step) - 1 for a, b in zip(out, out[1:]))
    need(len(out) >= 300, f'{len(out)} candles are too few, read 300 or more')
    need(holes <= len(out) / 100, f'{holes} candles are missing, more than 1%')
    return head, out, holes


def result(rows, i, way, c):
    """Net result of entering at the open of candle i, in basis points or per share. None if the data ends first."""
    last = i + c['hold'] - 1
    if last >= len(rows) or (i and rows[i][0] - rows[i-1][0] != c['step']) or rows[last][0] - rows[i][0] != (c['hold'] - 1) * c['step']:
        return None
    start = rows[i][1]
    if c['price']:   # An up/down session as long as the hold. A tie loses.
        return ((rows[last][4] - start) * way > 0) - c['price'] - c['fee_rate'] * min(c['price'], 1 - c['price'])
    end = rows[last][4]
    unit = c['atr'][i - 1] * start / 1e4 if c['atr'][i - 1] else None
    if c['stop'] or c['target']:
        if not unit:
            return None
        for r in rows[i:last + 1]:
            if c['stop'] and (r[3] if way > 0 else -r[2]) <= start * way - c['stop'] * unit:
                end = start - way * c['stop'] * unit
                break   # The stop comes first when one candle touches both.
            if c['target'] and (r[2] if way > 0 else -r[3]) >= start * way + c['target'] * unit:
                end = start + way * c['target'] * unit
                break
    return 1e4 * way * (end / start - 1) - c['cost_bp']


def run(rows, values, ways, c, first, last):
    """One trade at a time inside [first, last). Returns [(time, side, net)]."""
    out, i = [], first
    while i < last - 1:
        now = {k: v[i] for k, v in values.items()}
        way = next((w for w, wanted in ways if wanted and all(true(r, now) for r in wanted)), 0)
        net = result(rows, i + 1, way, c) if way and i + c['hold'] < last else None
        if net is None:
            i += 1
            continue
        out.append((rows[i + 1][0], way, net))
        i += c['hold']
    return out


def judge(rows, found, c, first, last, tries=1000):
    """Numbers of the trades, next to the same number of trades at random times on the same sides."""
    n, unit = len(found), 'per share' if c['price'] else 'bp'
    if not n:
        return dict(trades=0, verdict='The rules never fired here.')
    nets = [x[2] for x in found]
    mean, wins, run_, worst = statistics.fmean(nets), sum(v > 0 for v in nets), 0, 0
    for v in nets:
        run_ = run_ + 1 if v <= 0 else 0
        worst = max(worst, run_)
    # Randomize times independently of the observed entry locations.
    # Compress away hold-1 bars per prior trade before sampling without replacement.
    days, starts = {}, {}
    for t, side, _ in found:
        days.setdefault(t // 86400, []).append(side)
    hold = c['hold']
    for i in range(first + 1, last - hold + 1):
        day = rows[i][0] // 86400
        if day in days:
            pair = {w: result(rows, i, w, c) for w in set(days[day])}
            if None not in pair.values():
                starts.setdefault(day, []).append((i, pair))
    blocks = []
    for day, sides in days.items():
        opts = starts.get(day, [])
        width = len(opts) - (hold - 1) * (len(sides) - 1)
        if width < len(sides):
            return dict(trades=n, verdict='Insufficient comparison windows.')
        blocks.append((opts, sides, width))
    rng, better, total, accepted = random.Random(17), 0, 0., 0
    for _ in range(tries):
        draws, next_slot = [], first + 1
        for opts, sides, width in blocks:
            rng.shuffle(sides)
            start = max(0, next_slot - opts[0][0])
            if width - start < len(sides):
                break
            times = sorted(rng.sample(range(start, width), len(sides)))
            for k, offset in enumerate(times):
                i, pair = opts[offset + k * (hold - 1)]
                if i < next_slot:
                    break
                draws.append(pair[sides[k]])
                next_slot = i + hold
            else:
                continue
            break
        if len(draws) == n:
            guess = statistics.fmean(draws)
            total += guess
            accepted += 1
            better += guess >= mean
    if not accepted:
        return dict(trades=n, verdict='Insufficient non-overlapping comparison windows.')
    tries = accepted
    ci, by_chance = by_day([(x[0], x[2]) for x in found]), (better + 1) / (tries + 1)
    lost = -sum(v for v in nets if v < 0)
    say_ = ('Too few trades to say anything.' if n < FEW else 'Loses after costs.' if mean <= 0 else 'Makes money here, but entering at random does as well.' if by_chance > .05 else
            'Better than random here. Only new data can confirm it.')
    return dict(trades=n, long=sum(x[1] > 0 for x in found), short=sum(x[1] < 0 for x in found), wins=wins, win_rate=round(wins / n, 4), win_rate_95=wilson(wins, n), unit=unit, mean=round(mean, 4), mean_95=ci,
                total=round(sum(nets), 2), profit_factor=round(sum(v for v in nets if v > 0) / lost, 3) if lost else None, worst_drop=round(drawdown(nets), 2), longest_losing_run=worst,
                random_draws=accepted, random_mean=round(total / tries, 4), chance_random_does_as_well=round(by_chance, 4), verdict=say_)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('files', nargs='+', help='candles written by perp-market-data, 300 rows or more')
    p.add_argument('--long', default='', help='conditions for buying, for example "rsi14 < 30, ema200 > 0"')
    p.add_argument('--short', default='', help='conditions for selling')
    p.add_argument('--hold', type=int, default=12, help='candles until the trade is closed')
    p.add_argument('--stop', type=float, default=0, help='stop distance in average ranges (ATR), 0 for none')
    p.add_argument('--target', type=float, default=0, help='target distance in average ranges (ATR), 0 for none')
    p.add_argument('--cost-bp', type=float, default=12, help='all costs of one trade, in and out, in basis points')
    p.add_argument('--share-price', type=float, default=0, help='treat each trade as an up/down share bought at this price, for example 0.52')
    p.add_argument('--fee-rate', type=float, default=.02, help='with --share-price: fee rate on the smaller of price and 1 - price')
    p.add_argument('--sealed', type=float, default=.3, help='part of the data kept for the end')
    p.add_argument('--unseal', action='store_true', help='show the sealed part. Do it once, after the rules are final')
    p.add_argument('--trials', help='append trials to this local JSONL file, required for --unseal')
    a = p.parse_args(argv)
    if not (a.long or a.short) or not 1 <= a.hold <= 500 or not 0 <= a.cost_bp <= 500 or min(a.stop, a.target) < 0 or not 0 <= a.share_price < 1 or not .1 <= a.sealed <= .6 or not 0 <= a.fee_rate <= .5:
        p.error('give --long or --short, --hold 1 to 500, --cost-bp 0 to 500, --share-price below 1, --sealed 0.1 to 0.6')
    try:
        ways = [(1, rules(a.long, NAMES) if a.long else []), (-1, rules(a.short, NAMES) if a.short else [])]
        (venue, symbol, interval), rows, holes = merge(a.files)
        values = indicators(rows)
        c = dict(hold=a.hold, step=STEP[interval], stop=a.stop, target=a.target, cost_bp=a.cost_bp, price=a.share_price, fee_rate=a.fee_rate, atr=values['atr_bp'])
        cut = int(len(rows) * (1 - a.sealed))
        out = dict(schema='strategy.check/1', baseline='non-overlapping entries matched by UTC day and side counts', proxy=bool(a.share_price), venue=venue, symbol=symbol, interval=interval, candles=len(rows), missing_candles=holes, first=rows[0][0], sealed_from=rows[cut][0], last=rows[-1][0],
                   rules=dict(long=a.long or None, short=a.short or None, hold=a.hold, stop=a.stop or None, target=a.target or None, cost_bp=None if a.share_price else a.cost_bp, share_price=a.share_price or None),
                   study=judge(rows, run(rows, values, ways, c, 0, cut), c, 0, cut))
        need(not a.unseal or a.trials, '--unseal requires --trials PATH')
        if a.trials:
            path = Path(a.trials)
            key = [venue, symbol, interval, rows[cut][0], rows[-1][0]]
            record = dict(period=key, data=hashlib.sha256(json.dumps(rows).encode()).hexdigest(),
                          rules=out['rules'], fee_rate=a.fee_rate, opened=a.unseal)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('a+', encoding='utf-8') as log:
                log.seek(0)
                prior = [json.loads(line) for line in log]
                need(not any(t['opened'] and t['period'][:3] == key[:3] and
                             t['period'][3] <= key[4] and rows[0][0] <= t['period'][4] for t in prior),
                     'input overlaps an opened holdout, reserve a new period')
                log.write(json.dumps(record) + '\n')
                out['trial'] = len(prior) + 1
        out['sealed'] = judge(rows, run(rows, values, ways, c, cut, len(rows)), c, cut, len(rows)) if a.unseal else 'not shown. Keep one --trials PATH and open once with --unseal.'
        return say(dict(out, missing=[]))
    except (Missing, OSError, KeyError, TypeError, ValueError, IndexError, ArithmeticError) as e:
        return say(dict(schema='strategy.check/1', missing=[dict(field='check', reason=str(e))]), False)


if __name__ == '__main__':
    sys.exit(main())
