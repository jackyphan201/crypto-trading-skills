"""Write down one forecast before the result exists: a chance, the reasons, the reasons against and what would cancel it.

The chance starts at what the market says and moves by your push. The size of one push is fixed, so a feeling can never
become a number of its own."""
import argparse, hashlib, time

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

STEP = .18        # One push multiplies the odds by e^0.18, about 1.2. Chosen once, not fitted here.
MAX_AGE = dict(prediction=60, perp=180)   # Seconds. Older signals describe another market.
MIN_LEFT = 30     # Seconds a session must still have, or nobody can act on the forecast.
SIDES = dict(prediction=('Up', 'Down'), perp=('Long', 'Short'))


def forecast(d, push, reasons, against, cancel, horizon, now):
    m = d['market']
    need(m, 'the signals name no market')
    age = now - d['observed']
    need(0 <= age <= MAX_AGE[m['kind']], f'the signals are {age:.0f} s old, limit {MAX_AGE[m["kind"]]} s, read the market again')
    sides = SIDES[m['kind']]
    if m['kind'] == 'prediction':
        expiry, base, source = m['expiry'], (d['session'] or {}).get('market_up'), 'price of the market'
        need(expiry - now >= MIN_LEFT, f'only {max(0, expiry - now):.0f} s left in this session')
    else:
        need(horizon, 'a perp forecast needs --horizon in minutes')
        need(m['reference'], 'the signals hold no price')
        expiry, base, source = now + horizon * 60, .5, 'even chance'
    out = dict(schema='forecast/1', made=round(now, 3), expiry=round(expiry, 3), market=m, push=push, push_hint=d['push_hint'], tested=False,
               reasons=reasons, against=against, cancel=cancel)
    if base is None:
        need(push == 0, 'the market shows no price for one side, so there is nothing to start from, use --push 0')
    if push:
        need(reasons and against, 'give at least one --for and one --against')
        need(cancel, 'give at least one --cancel, for example "gap_bp < -3"')
        for text in cancel:
            rules(text, WATCHED[m['kind']])
        need(d.get('in_conflict') is False and d.get('push_hint') and push * d['push_hint'] > 0 and abs(push) <= abs(d['push_hint']),
             'conflicting or unsupported push, use --push 0')
        evidence = {}
        for path in reasons + against:
            value = lookup(d, path)
            need(path.startswith(('session.', 'pressure.')) and type(value) in (int, float),
                 'use observed numeric evidence paths such as pressure.flow_5m or choose --push 0')
            evidence[path] = value
        need(set(reasons).isdisjoint(against), 'cite distinct counterevidence')
        out.update(evidence=evidence, observed=d['observed'], method='logit shift 0.18, uncalibrated paper scenario')
        p = shifted(base, push, STEP)
        out.update(direction=sides[0] if p > .5 else sides[1], leans=sides[push < 0], chance={sides[0]: round(p, 4), sides[1]: round(1 - p, 4)}, start=dict(chance=round(base, 4), source=source))
        vol = (d.get('pressure') or {}).get('vol_1m_bp')
        if m['kind'] == 'perp' and vol:
            out['usual_move_bp'] = round(vol * math.sqrt(horizon), 1)
    else:
        need(reasons, 'say with --for why there is no view')
        out.update(direction='Skip', leans=None, chance=None if base is None else {sides[0]: round(base, 4), sides[1]: round(1 - base, 4)}, start=dict(chance=base, source=source))
    out['id'] = hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()[:12]
    return out


def main(argv=None, clock=time.time):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('signals', help='file written by session-signals, or - for standard input')
    p.add_argument('--push', type=int, choices=range(-2, 3), required=True, help='-2 strongly down, 0 no view, 2 strongly up')
    p.add_argument('--for', action='append', default=[], dest='reasons', help='numeric signal path, or explanation for Skip')
    p.add_argument('--against', action='append', default=[], help='distinct numeric counterevidence path')
    p.add_argument('--cancel', action='append', default=[], help='condition that ends the idea, for example "gap_bp < -3", repeat for more')
    p.add_argument('--horizon', type=float, help='perp only: minutes until the forecast is judged, 5 to 1440')
    p.add_argument('--minute-close', action='store_true', help='perp only, round expiry up to the next minute boundary for candle settlement')
    a = p.parse_args(argv)
    if a.horizon is not None and not 5 <= a.horizon <= 1440:
        p.error('--horizon must be 5 to 1440 minutes')
    try:
        d = load(a.signals, 'signals')
        now = clock()
        if a.minute_close:
            need(d['market']['kind'] == 'perp' and a.horizon, '--minute-close requires a perp horizon')
            a.horizon = (math.ceil(now / 60 + a.horizon) * 60 - now) / 60
        return say(forecast(d, a.push, [t.strip()[:300] for t in a.reasons if t.strip()], [t.strip()[:300] for t in a.against if t.strip()], a.cancel, a.horizon, now))
    except (Missing, KeyError, TypeError, ValueError, IndexError, ArithmeticError) as e:
        return say(dict(schema='forecast/1', missing=[dict(field='forecast', reason=str(e))]), False)


if __name__ == '__main__':
    sys.exit(main())
