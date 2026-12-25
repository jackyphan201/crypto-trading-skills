"""Read a stream of snapshots and speak up only when something changes: an entry opens, an idea is cancelled, a stop is hit.

Pipe the watch command of a market data skill into it. It ends at the first event that needs a decision, so whoever
started it is told at once. It uses no network, places nothing and closes nothing."""
import argparse, time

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
    need(not kinds or str(data.get('schema', '')).split('/')[0] in kinds, f'{name} should hold {" or ".join(kinds)}, not {data.get("schema")}')
    return data


def lookup(data, path):
    """The value at "flow.flow_5m", or None."""
    for part in path.split('.'):
        data = data.get(part) if isinstance(data, dict) else None
    return data


# Fee per share at a price, before any rounding. Every venue charges the taker only.
def fee_min(price, rate):
    return rate * min(price, 1 - price)


def fee_quadratic(price, rate):
    return rate * price * (1 - price)


FEES = dict(min=fee_min, quadratic=fee_quadratic)


def cost(asks, budget, fee):
    """Spend up to the budget through the visible asks, fee included. Average cost per share is the win rate needed."""
    left, shares, raw, charged = budget, 0., 0., 0.
    for p, q in asks:
        if not 0 < p < 1:
            continue
        each = FEES[fee['model']](p, fee['rate'])
        n = min(q, left / (p + each))
        shares, raw, charged, left = shares + n, raw + n * p, charged + n * each, left - n * (p + each)
        if left <= 1e-9:
            break
    if not shares:
        return None
    if 'rounding' in fee:
        charged = math.ceil(charged * 100 - 1e-9) / 100
    spent = raw + charged
    return dict(shares=round(shares, 4), price=round(raw / shares, 6), fee=round(charged, 4), spent=round(spent, 4), breakeven=round(spent / shares, 6), covers_budget=left <= 1e-6)


def implied(asks_up, asks_down):
    """Chance of Up that the best asks of both sides imply."""
    return round(min(.995, max(.005, (asks_up[0][0] + 1 - asks_down[0][0]) / 2)), 6) if asks_up and asks_down else None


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

STEP = .18       # The same push as in the forecast.
BLIND_AFTER = 3  # Snapshots in a row without the needed values before it says so.
ENDS = {'ENTRY', 'CANCELLED', 'TOO_LATE', 'SESSION_OVER', 'STOP', 'TARGET', 'EXPIRED'}


def entry(plan, kind, d):
    """State of a planned trade in one snapshot, and what to say about it."""
    side = plan['side']
    if kind == 'perp':
        now = (d.get('order') or {}).get('buy' if side == 'Long' else 'sell')
        if not now:
            return 'blind', 'no order book', None
        good = now['price'] <= plan['worst_price'] if side == 'Long' else now['price'] >= plan['worst_price']
        return ('ENTRY' if good else 'away'), f'{side} fills near {now["price"]}, the plan allows {plan["worst_price"]}', dict(price=now['price'])
    if d['market']['seconds_left'] < plan['until_seconds_left']:
        return 'TOO_LATE', f'{d["market"]["seconds_left"]:.0f} s left and the price never fitted', None
    buy, up = d['sides'][side]['buy'], d['implied_up']
    if up is None:
        return 'blind', 'one side has no seller', None
    if not buy['covers_budget']:
        return 'thin', 'the book cannot fill the budget', None
    # A side that is cheaper because it got worse is no bargain, so the chance follows the market down.
    p = min(plan['chance'], shifted(up if side == 'Up' else 1 - up, plan['push'], STEP))
    edge = p - buy['breakeven']
    return ('ENTRY' if edge >= plan['margin'] - 1e-9 else 'away'), f'{side} costs {buy["breakeven"]:.3f} with the fee against a chance of {p:.3f}, edge {edge:+.3f}', dict(price=buy['breakeven'], size=buy['shares'], spent=buy['spent'])


def holding(plan, kind, d, size, paid):
    """State of an open trade in one snapshot, and what it is worth."""
    side = plan['side']
    if kind == 'perp':
        mark = d['price'].get('mark') or d['price'].get('mid')
        if not mark:
            return 'blind', 'no price', None
        way = 1 if side == 'Long' else -1
        worth = round(size * (mark - paid) * way, 4)
        for name, limit, past in (('STOP', plan.get('stop'), -1), ('TARGET', plan.get('target'), 1)):
            if limit and (mark - limit) * way * past >= 0:
                return name, f'{side} {name.lower()} {limit} reached, mark price {mark}', worth
        return 'open', f'mark price {mark}', worth
    left, got = size, 0.
    for p, q in d['sides'][side]['bids']:
        n = min(left, q)
        got, left = got + n * (p - FEES[d['fee']['model']](p, d['fee']['rate'])), left - n
    worth = None if left > 1e-6 else round(got - size * paid, 4)
    return 'open', f'{side} could be sold for {got:.2f}' if worth is not None else f'the visible bids do not cover {size:g} shares', worth


def follow(lines, plan, kind, market, cancel, expiry, size=None, paid=None, beat=0, clock=time.time, tell=print):
    """Read snapshots until a decision is needed. Returns the exit code."""
    checks = [(t, r) for t in cancel for r in rules(t, WATCHED[kind])]
    seen = blind = 0
    state = last = told = None
    gap = 0.

    def event(name, text, **more):
        tell(json.dumps(dict(schema='watch.event/1', at=round(clock(), 1), event=name, say=text, **{k: v for k, v in more.items() if v is not None}), ensure_ascii=False), flush=True)

    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or not str(d.get('schema', '')).startswith(f'{kind}.snapshot'):
            raise Missing(f'the stream should hold {kind}.snapshot lines, use the watch command of the matching market data skill')
        seen, now = seen + 1, d['observed']
        gap, last, worth, fill = max(gap, now - last if last else 0), now, None, None
        if kind == 'perp' and market:
            need(d['symbol'] == market['coin'] and d['venue'] == market['venue'], 'the stream shows another market than the plan')
        if expiry and now >= expiry:
            name, text = ('EXPIRED' if size else 'SESSION_OVER'), 'the time of this trade is over, settle it in the journal'
        elif kind == 'prediction' and not d.get('market'):
            name, text = 'blind', 'the session could not be read'
        elif kind == 'prediction' and market and d['market']['id'] != market['id']:
            name, text = 'SESSION_OVER', 'a new session has started, settle this one in the journal'
        else:
            values = reading(d)
            hit = next((t for t, r in checks if true(r, values)), None)
            if size:
                name, text, worth = holding(plan, kind, d, size, paid)
            else:
                name, text, fill = entry(plan, kind, d)
            if hit and name not in ('STOP', 'TARGET'):
                name, text = 'CANCELLED', f'{hit} is true now'
        blind = blind + 1 if name == 'blind' else 0
        if name in ENDS:
            event(name, text, fill=fill if name == 'ENTRY' else None, unrealized=worth, seconds_left=(d.get('market') or {}).get('seconds_left'), checked=seen, longest_gap_s=round(gap, 1))
            return 0
        if name != 'blind' or blind == BLIND_AFTER:
            if name != state:
                event(dict(blind='BLIND', thin='THIN', away='WAITING', open='WATCHING')[name], text, unrealized=worth)
                told = now
            elif beat and now - told >= beat:
                event('STILL', text, unrealized=worth)
                told = now
            state = name
    event('STREAM_ENDED', 'the stream stopped before anything needed a decision, nobody is watching now', checked=seen, longest_gap_s=round(gap, 1))
    return 0 if seen and not blind else 4


def main(argv=None, lines=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('advice', nargs='?', help='file written by trade-advisor. Leave it out to watch a trade of your own')
    p.add_argument('--open', action='store_true', help='the trade is already open, needs --size and --paid')
    p.add_argument('--size', type=float, help='shares, or coins of a perp')
    p.add_argument('--paid', type=float, help='average price paid, for shares with the fee included')
    p.add_argument('--kind', choices=('prediction', 'perp'), help='without advice: type of market')
    p.add_argument('--side', choices=('Up', 'Down', 'Long', 'Short'), help='without advice: your side')
    p.add_argument('--stop', type=float)
    p.add_argument('--target', type=float)
    p.add_argument('--cancel', action='append', default=[], help='one more condition that ends the idea, for example "gap_bp < -3"')
    p.add_argument('--beat', type=float, default=0, help='also report every so many seconds while nothing changes')
    a = p.parse_args(argv)
    if a.open and not (a.size and a.paid and a.size > 0 and a.paid > 0) or not a.advice and not (a.open and a.kind and a.side):
        p.error('an open trade needs --size and --paid, and without an advice file also --kind and --side')
    if a.kind and (a.side in ('Long', 'Short')) != (a.kind == 'perp'):
        p.error('prediction trades are Up or Down, perp trades Long or Short')
    try:
        if a.advice:
            advice = load(a.advice, 'advice')
            plan = advice.get('watch')
            need(plan, 'this advice says SKIP, there is nothing to watch')
            market, kind = advice['market'], advice['market']['kind']
        else:
            plan, market, kind = dict(side=a.side, stop=a.stop, target=a.target, cancel=[], expiry=None), None, a.kind
        plan = dict(plan, **{k: v for k, v in (('stop', a.stop), ('target', a.target)) if v})
        return follow(lines or sys.stdin, plan, kind, market, plan['cancel'] + a.cancel, plan['expiry'], a.size if a.open else None, a.paid, a.beat)
    except Missing as e:
        print(json.dumps(dict(schema='watch.event/1', event='REFUSED', say=str(e)), ensure_ascii=False), flush=True)   # One line, like every event.
        return 4


if __name__ == '__main__':
    sys.exit(main())
