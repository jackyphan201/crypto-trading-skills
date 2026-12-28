"""A diary that cannot be tidied up afterwards. Forecasts and trades go in before the result exists, results come from data.

Every line carries a fingerprint of the line before it, so a changed or deleted line is noticed. Uses no network."""
import argparse, hashlib, statistics, time
from pathlib import Path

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
# <<< shared core

MIN_DAYS = 10
WORTH = dict(prediction=.02, perp=.1)   # Edge worth finding: 2 cents a share, or a tenth of the amount at risk.


def seal(prev, row):
    return hashlib.sha256((prev + json.dumps(row, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()[:16]


class Journal:
    def __init__(self, path, clock=time.time):
        self.path, self.clock, self.rows = Path(path), clock, []
        prev = ''
        for i, line in enumerate(self.path.read_text(encoding='utf-8').splitlines() if self.path.exists() else [], 1):
            try:
                row = json.loads(line)
                mark = row.pop('seal')
            except (ValueError, KeyError, AttributeError):
                raise Missing(f'line {i} of the journal is damaged') from None
            need(row.get('n') == i and mark == seal(prev, row), f'line {i} of the journal was changed or removed after it was written')
            prev = mark
            self.rows.append(row)
        self.last = prev

    def write(self, kind, data):
        row = dict(n=len(self.rows) + 1, at=round(self.clock(), 3), type=kind, data=data)
        self.last = seal(self.last, row)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(dict(row, seal=self.last), ensure_ascii=False, allow_nan=False) + '\n')
        self.rows.append(row)
        return row['n']

    def of(self, kind):
        return [r for r in self.rows if r['type'] == kind]

    def forecast(self, key):
        return next((r['data'] for r in self.of('forecast') if r['data']['id'] == key), None)


def add(j, f):
    need('id' in f, 'this forecast was refused, make a new one')
    plain = {k: v for k, v in f.items() if k != 'id'}
    need(hashlib.sha256(json.dumps(plain, sort_keys=True).encode()).hexdigest()[:12] == f['id'], 'the forecast file was changed after it was made')
    need(j.clock() < f['expiry'], 'too late, the result of this forecast may already be known')
    need(not j.forecast(f['id']), 'this forecast is already in the journal')
    def key(item):
        m = item['market']
        return (m['kind'], m['venue'], m['coin'], m.get('frame'), m.get('start', item['made']), item['expiry'])
    need(not any(key(r['data']) == key(f) for r in j.of('forecast')), 'forecast already locked for this session, including Skip')
    return j.write('forecast', f)


def trade(j, advice, price, size, real):
    f = j.forecast(advice.get('forecast'))
    need(f, 'add the forecast of this advice to the journal first')
    need(j.clock() < f['expiry'], 'too late, the result of this trade may already be known')
    if not real:
        need(advice.get('verdict') == 'ENTER' and 0 <= j.clock() - advice['made'] < advice.get('good_for_s', 0),
             'a paper fill needs fresh ENTER advice')
        need(not any(r['data']['forecast'] == f['id'] and r['data']['mode'] == 'paper' for r in j.of('trade')), 'paper fill already recorded')
    need(advice.get('ticket') or price and size, 'the advice holds no price, give --price and --size')
    kind, t, plan = f['market']['kind'], advice.get('ticket') or {}, advice.get('watch') or {}
    row = dict(forecast=f['id'], mode='real' if real else 'paper', side=advice['side'], verdict=advice['verdict'])
    if kind == 'prediction':
        row.update(size=size or t['shares'], cost=price or round(t['spent'] / t['shares'], 6))
        need(0 < row['cost'] < 1, 'the price of a share is between 0 and 1')
        row['spent'] = t['spent'] if price is None and size is None else round(row['size'] * row['cost'], 8)
    else:
        need(plan or price and size, 'the advice was SKIP, give --price and --size if you traded anyway')
        row.update(size=size or t['size'], cost=price or advice['entry'], stop=advice['stop'], target=advice['target'], costs_bp=advice['costs_bp'])
        row['risk'] = round(row['size'] * (abs(row['cost'] - row['stop']) + row['cost'] * row['costs_bp'] / 1e4), 4)
    return j.write('trade', row)


def close(j, line, price):
    """A trade sold before its end. Its result is the price it was sold at."""
    r = next((r for r in j.of('trade') if r['n'] == line), None)
    need(r, f'line {line} of the journal is not a trade')
    need(line not in {z['data']['row'] for z in j.of('result')}, 'this trade already has a result')
    x, f = r['data'], j.forecast(r['data']['forecast'])
    need(j.clock() < f['expiry'], 'the time of this trade is over, use settle')
    if f['market']['kind'] == 'prediction':
        need(0 < price < 1, 'the price of a share is between 0 and 1')
        net = x['size'] * price - x['spent']
    else:
        net = x['size'] * ((price - x['cost']) * (1 if x['side'] == 'Long' else -1) - x['cost'] * x['costs_bp'] / 1e4)
    return j.write('result', dict(row=line, source='closed early', outcome='closed', final=price, won=net > 0, net=round(net, 4)))


def judge_perp(rows, t, f):
    """How a perp trade ended on one-minute candles. When a candle touches both, the stop counts."""
    way = 1 if t['side'] == 'Long' else -1
    for r in rows:
        if (r[3] if way > 0 else -r[2]) <= t['stop'] * way:
            return 'stop', t['stop']
        if (r[2] if way > 0 else -r[3]) >= t['target'] * way:
            return 'target', t['target']
    return 'time', rows[-1][4]


def settle(j, d):
    """Add the results this file proves. Returns (added, still open)."""
    done = {r['data']['row'] for r in j.of('result')}
    added = waiting = 0
    known = {(int(r[0]), int(r[1])): r for r in d['rows']} if d['schema'].startswith('prediction') else {}
    for r in list(j.rows):
        if r['type'] not in ('forecast', 'trade') or r['n'] in done:
            continue
        x = r['data']
        f = x if r['type'] == 'forecast' else j.forecast(x['forecast'])
        m, out = f['market'], None
        if j.clock() < f['expiry']:
            waiting += 1
            continue
        if known and m['kind'] == 'prediction' and (m['venue'], m['coin'], m['frame']) == (d['venue'], d['asset'], d['frame']):
            z = known.get((int(m['start']), int(m['expiry'])))
            if z and z[4] in ('Up', 'Down') and (m.get('target') is None or z[2] == m['target']) and (
                    z[4] == ('Up' if z[3] > z[2] else 'Down' if z[3] < z[2] else m.get('tie'))):
                out = dict(outcome=z[4], final=z[3])
                if r['type'] == 'trade':
                    won = x['side'] == z[4]
                    out.update(won=won, net=round(x['size'] * won - x['spent'], 4))
        elif d['schema'].startswith('perp') and m['kind'] == 'perp' and d['interval'] == '1m' and (m['venue'], m['coin']) == (d['venue'], d['symbol']):
            rows = [v for v in d['rows'] if r['at'] <= v[0] and v[0] + 60 <= f['expiry']]
            whole = rows and rows[0][0] - r['at'] < 60 and f['expiry'] == rows[-1][0] + 60 and all(b[0] - a[0] == 60 for a, b in zip(rows, rows[1:]))
            if whole and r['type'] == 'forecast':
                final = rows[-1][4]
                out = dict(outcome='Long' if final > m['reference'] else 'Short' if final < m['reference'] else 'Flat', final=final)
            elif whole:
                how, price = judge_perp(rows, x, f)
                net = x['size'] * ((price - x['cost']) * (1 if x['side'] == 'Long' else -1) - x['cost'] * x['costs_bp'] / 1e4)
                out = dict(outcome=how, final=price, won=net > 0, net=round(net, 4))
        if out:
            j.write('result', dict(row=r['n'], source=d['schema'], **out))
            added += 1
        else:
            waiting += 1
    return added, waiting


def forecasts(j, results):
    """Direction and chance of the forecasts, one per stretch of time so that the same move is not counted twice."""
    until, rows, count = {}, [], dict(skipped=0, overlapping=0, unsettled=0, flat=0)
    for r in j.of('forecast'):
        f = r['data']
        key = (f['market']['kind'], f['market']['venue'], f['market']['coin'])
        z = results.get(r['n'])
        if f['direction'] == 'Skip':
            count['skipped'] += 1
        elif f['made'] < until.get(key, 0):
            count['overlapping'] += 1
        else:
            until[key] = f['expiry']
            if not z:
                count['unsettled'] += 1
            elif z['outcome'] == 'Flat':
                count['flat'] += 1
            else:
                first = next(iter(f['chance']))
                hit = z['outcome'] == first
                rows.append((r['at'], z['outcome'] == f['direction'], (f['chance'][first] - hit) ** 2, (f['start']['chance'] - hit) ** 2))
    n, right = len(rows), sum(x[1] for x in rows)
    out = dict(judged=n, opportunities=len(j.of('forecast')), **count)
    if n:
        out.update(right=right, rate=round(right / n, 4), rate_95=wilson(right, n), error=round(statistics.fmean(x[2] for x in rows), 4), error_of_start=round(statistics.fmean(x[3] for x in rows), 4),
                   error_gain_95=by_day([(x[0], x[3] - x[2]) for x in rows]))
    return out


def verdict(n, needed, days, ci):
    if not n:
        return 'No settled trade yet.'
    if ci is None:
        return f'Not enough data: {days} of {MIN_DAYS} days with trades. No conclusion is possible.'
    if ci[1] < 0:
        return 'Loses money after costs in this sample.'
    if n < needed:
        return f'Not enough data: {n} of about {needed} trades needed to see an edge worth having.'
    return 'Shows a gain in this sample. Repeat it on new days before trusting it.' if ci[0] > 0 else 'No edge visible.'


def trades(j, results, mode, kind):
    rows, waiting = [], 0
    for r in j.of('trade'):
        t = r['data']
        if t['mode'] != mode or j.forecast(t['forecast'])['market']['kind'] != kind:
            continue
        z = results.get(r['n'])
        if z:
            unit = z['net'] / (t['size'] if kind == 'prediction' else t['risk'])
            rows.append((r['at'], z['won'], t['cost'], unit, z['net'], t.get('spent') or t.get('risk'), z['outcome'] == 'closed'))
        else:
            waiting += 1
    if not rows and not waiting:
        return None
    n, wins, days = len(rows), sum(x[1] for x in rows), len({int(x[0] // 86400) for x in rows})
    out = dict(settled=n, open=waiting, closed_early=sum(x[6] for x in rows), days=days)
    if n:
        units = [x[3] for x in rows]
        ci = by_day([(x[0], x[3]) for x in rows], least=MIN_DAYS)
        needed = max(30, math.ceil((1.96 + .84) ** 2 * (statistics.pvariance(units) or .25) / WORTH[kind] ** 2))
        out.update(wins=wins, win_rate=round(wins / n, 4), win_rate_95=wilson(wins, n), net=round(sum(x[4] for x in rows), 4), staked=round(sum(x[5] for x in rows), 4),
                   mean_per='share' if kind == 'prediction' else 'amount at risk', mean=round(statistics.fmean(units), 4), mean_95=ci, worst_drop=round(drawdown([x[4] for x in rows]), 4), trades_needed=needed)
        if kind == 'prediction':
            held = [x for x in rows if not x[6]]   # Only a share kept to the end wins or loses as a whole.
            if held:
                costs = [x[2] for x in held]
                out.update(breakeven=round(statistics.fmean(costs), 4), chance_by_luck=round(luck(costs, sum(x[1] for x in held)), 4))
        out['verdict'] = verdict(n, needed, days, ci)
    else:
        out['verdict'] = verdict(0, 0, 0, None)
    return out


def report(j):
    results = {r['data']['row']: r['data'] for r in j.of('result')}
    found = {f'{mode}_{kind}': trades(j, results, mode, kind) for mode in ('paper', 'real') for kind in ('prediction', 'perp')}
    return dict(schema='journal.report/1', file=str(j.path), lines=len(j.rows), unbroken=True, forecasts=forecasts(j, results), trades={k: v for k, v in found.items() if v},
                reading='error is the mean squared distance between chance and result, lower is better. A forecast adds something only if error is below error_of_start.')


def main(argv=None, clock=time.time):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('command', choices=('add', 'trade', 'close', 'settle', 'report'))
    p.add_argument('files', nargs='*', help='add: forecast, trade: advice, settle: results or one-minute candles')
    p.add_argument('--journal', default='trading-desk/journal.jsonl')
    p.add_argument('--line', type=int, help='close: line number of the trade')
    p.add_argument('--price', type=float, help='trade: average price really paid, close: price really received. For shares after the fee')
    p.add_argument('--size', type=float, help='trade: shares or coins you really bought')
    p.add_argument('--real', action='store_true', help='trade: you placed it with real money. Without this it is a paper trade')
    a = p.parse_args(argv)
    if (a.command in ('report', 'close')) != (not a.files) or (a.command == 'close') != bool(a.line) or a.command == 'close' and not a.price or any(v is not None and not 0 < v < 1e9 for v in (a.price, a.size)):
        p.error('add, trade and settle need a file, close needs --line and --price, report takes none, price and size are above 0')
    try:
        j = Journal(a.journal, clock)
        if a.command == 'report':
            return say(report(j))
        if a.command == 'settle':
            got = [settle(j, load(f, 'prediction.results', 'perp.candles')) for f in a.files]
            return say(dict(schema='journal.settled/1', added=sum(g[0] for g in got), still_open=got[-1][1]))
        need(len(a.files) == 1 or a.command == 'close', 'one file at a time')
        n = close(j, a.line, a.price) if a.command == 'close' else add(j, load(a.files[0], 'forecast')) if a.command == 'add' else trade(j, load(a.files[0], 'advice'), a.price, a.size, a.real)
        return say(dict(schema='journal.line/1', line=n, type=j.rows[-1]['type'], locked_at=j.rows[-1]['at'], file=str(j.path)))
    except (Missing, KeyError, TypeError, ValueError, IndexError, ArithmeticError) as e:
        return say(dict(schema='journal.refused/1', missing=[dict(field='journal', reason=str(e))]), False)


if __name__ == '__main__':
    sys.exit(main())
