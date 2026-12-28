"""Read a stream of snapshots and speak up only when something changes: an entry opens, an idea is cancelled, a stop is hit.

Pipe the watch command of a market data skill into it. It ends at the first event that needs a decision, so whoever
started it is told at once. It uses no network, places nothing and closes nothing."""
import argparse, time

# >>> shared core, written by tools/build.py, do not edit here
import json, math, operator, re, sys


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


# Fee per share at a price, before any rounding. Every venue charges the taker only.
def fee_min(price, rate):
    return rate * min(price, 1 - price)


def fee_quadratic(price, rate):
    return rate * price * (1 - price)


FEES = dict(min=fee_min, quadratic=fee_quadratic)


def cost(asks, budget, fee):
    """Spend up to the budget through the visible asks, fee included. Average cost per share is the win rate needed."""
    step = fee.get('size_step', .0001)
    if not (0 < step <= 1e9 and 0 < budget < 1e12 and 0 <= fee['rate'] <= 1):
        return None
    def billed(x):
        return math.ceil(x * 100 - 1e-10) / 100 if fee.get('rounding') else x

    shares = raw = charged = 0.
    full = False
    for p, q in sorted(asks):
        if not 0 < p < 1 or not 0 < q < 1e15:
            return None
        each = FEES[fee['model']](p, fee['rate'])
        def fits(n):
            return raw + n * step * p + billed(charged + n * step * each) <= budget + 1e-12
        lo, hi = 0, math.floor(q / step + 1e-9)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if fits(mid):
                lo = mid
            else:
                hi = mid - 1
        full = not fits(lo + 1)
        n = lo * step
        shares, raw, charged = shares + n, raw + n * p, charged + n * each
        if full:
            break
    if not shares:
        return None
    charged = billed(charged)
    spent = raw + charged
    return dict(shares=round(shares, 10), price=round(raw / shares, 6), fee=round(charged, 10), spent=min(budget, round(spent, 10)), breakeven=round(spent / shares, 8), covers_budget=full)


def implied(asks_up, asks_down):
    """Chance of Up that the best asks of both sides imply."""
    return round(min(.995, max(.005, (asks_up[0][0] + 1 - asks_down[0][0]) / 2)), 6) if asks_up and asks_down else None


def shifted(p, push, step):
    """Move a chance by a push of -2 to 2. One push changes the odds by the same factor wherever p stands."""
    v = min(.98, max(.02, p))
    return min(.98, max(.02, 1 / (1 + math.exp(-(math.log(v / (1 - v)) + step * push)))))


RULE = re.compile(r'\s*([a-z0-9_]+)\s*(<=|>=|<|>)\s*(-?\d+(?:\.\d+)?)\s*')
COMPARE = {'<': operator.lt, '>': operator.gt, '<=': operator.le, '>=': operator.ge}


def rules(text, names):
    """Conditions such as "rsi14 < 30, ema200 > 0" as [(name, sign, number)]. Nothing in the text is ever run."""
    out = []
    for part in text.split(','):
        m = RULE.fullmatch(part)
        need(m, "write a condition using a field, comparator and number, e.g. price < 100")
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


def economics(p, quantity, spent, margin):
    """One-unit binary payout. The debit includes impact, fees and any slippage."""
    need(0 <= p <= 1 and 0 < quantity < 1e15 and 0 < spent < 1e15 and 0 <= margin <= .5, 'invalid EV inputs')
    unit = spent / quantity
    edge = p - unit
    reason = ('PAYOUT_LIMIT' if unit >= 1 else 'NO_EDGE' if edge <= 0 or edge + 1e-12 < margin else None)
    return dict(breakeven=unit, ev_per_share=edge, expected_net=quantity * edge, max_loss=spent,
                net_if_right=quantity-spent, blocked=reason)


def liquidity(book, fill, limit):
    """Depth and spread on the same side. Reject malformed or untradeable books."""
    asks, bids = book.get('asks'), book.get('bids')
    if not asks or not bids or not fill:
        return dict(blocked='MISSING_DEPTH')
    for levels in (asks, bids):
        need(all(0 < p < 1 and 0 < q < 1e15 for p,q in levels), 'invalid levels')
    need(sorted(asks,key=lambda x:x[0]) == asks and sorted(bids,key=lambda x:-x[0]) == bids, 'unsorted depth')
    spread = asks[0][0]-bids[0][0]
    depth = sum(q for p,q in asks if p <= limit+1e-10)
    buy_volume = sum(q for p,q in bids[:5])
    sell_volume = sum(q for p,q in asks[:5])
    impact = fill['price']-asks[0][0]
    reason = ('SPREAD' if not 0 < spread <= .0400000001 else
              'DEPTH_LIMIT' if not fill['covers_budget'] or depth+1e-10 < fill['shares'] else
              'IMPACT' if impact > .0100000001 else None)
    return dict(spread=spread, depth_at_limit=depth, vwap=fill['price'], impact=impact,
                imbalance_5=(buy_volume-sell_volume)/(buy_volume+sell_volume), blocked=reason)


STEP = .18                # The same push as in the forecast.
MAX_AGE = dict(prediction=15, perp=60)
MIN_LEFT = 30             # Seconds left below which nobody can place an order with care.


def ceiling(p, fee, margin, budget=10):
    """Highest whole-cent ask that still leaves the margin after the fee, or None."""
    tick = fee.get('tick', .01)
    need(.0001 <= tick < 1, 'invalid tick')
    for i in range(int(min(1 - 1e-10, p - margin) / tick + 1e-10), 0, -1):
        price = round(i * tick, 8)
        fill = cost([[price, 1e14]], budget, fee)
        if fill and fill['breakeven'] + margin <= p + 1e-10:
            return price
    return None


def prediction(f, d, margin):
    m = d.get('market')
    need(m and m['id'] == f['market']['id'] and m['start'] == f['market']['start'], 'the snapshot is for another session than the forecast')
    sides, left, pick = {}, m['seconds_left'], f['leans']
    up = implied(d['sides']['Up']['asks'], d['sides']['Down']['asks'])
    need(up == d['implied_up'], 'inconsistent book')
    for side, p in f['chance'].items():
        book = d['sides'][side]
        buy = book['buy'] = cost(book['asks'], d['budget'], d['fee'])
        if side == pick and up is not None:
            # The market has moved since the forecast. A side that is cheaper because it got worse is no bargain.
            p = round(min(p, shifted(up if side == 'Up' else 1 - up, abs(f['push']), STEP)), 4)
        sides[side] = dict(chance=p, ask=book['asks'][0][0] if book['asks'] else None, breakeven=buy and buy['breakeven'], edge=buy and round(p - buy['breakeven'], 4),
                           max_price=ceiling(p, d['fee'], margin, d['budget']), covers_budget=bool(buy and buy['covers_budget']))
    s, buy = sides[pick], d['sides'][pick]['buy']
    ev = economics(s['chance'], buy['shares'], buy['spent'], margin) if buy else None
    micro = liquidity(d['sides'][pick], buy, s['max_price'] or 0)
    why, verdict = [], 'WAIT'
    if not m.get('target') or m.get('target_from', 'venue') != 'venue':
        verdict, why = 'SKIP', ['missing or proxy settlement target']
    elif left < MIN_LEFT or m['open'] is not True:
        verdict, why = 'SKIP', [f'{left:.0f} s left, too late to enter with care']
    elif s['max_price'] is None:
        verdict, why = 'SKIP', ['no price leaves a margin after the fee']
    elif not buy:
        why = [f'nobody sells {pick} right now']
    elif up is None or any(not b.get('asks') for b in d['sides'].values()):
        why = ['one side has no seller']
    elif ev['blocked'] == 'PAYOUT_LIMIT':
        why = ['all-in cost reaches or exceeds the full payout']
    elif ev['blocked']:
        why = [f'{pick} costs {s["breakeven"]:.3f} per share with the fee and the forecast gives {s["chance"]:.3f}, it needs a price of {s["max_price"]:.2f} or less']
    elif buy['price'] > s['max_price'] + 1e-10:
        why = ['average price exceeds the rounded price limit']
    elif not s['covers_budget']:
        why = ['the book cannot fill the whole budget near this price']
    elif micro['blocked']:
        why = [micro['blocked']]
    else:
        verdict, why = 'ENTER', [f'{pick} costs {s["breakeven"]:.3f} per share with the fee, {s["edge"]:.3f} below the forecast chance']
    out = dict(side=pick, sides=sides, economics=ev, liquidity=micro, seconds_left=left, budget=d['budget'])
    if buy:
        out['ticket'] = dict(shares=buy['shares'], average_price=buy['price'], fee=buy['fee'], spent=buy['spent'], most_you_can_lose=buy['spent'], paid_if_right=buy['shares'])
    if d['implied_up'] is not None and buy:
        market = d['implied_up'] if pick == 'Up' else 1 - d['implied_up']
        out['must_beat_market_by'] = round(buy['breakeven'] - market, 4)
    if pick != f['direction']:
        why.append(f'{pick} is still the less likely side, the case is only that it is cheap')
    return verdict, why, out, dict(side=pick, chance=f['chance'][pick], push=abs(f['push']), margin=margin, until_seconds_left=MIN_LEFT, budget=d['budget'])


def perp(f, d, margin, stop, target, risk, fee_bp):
    m, side = f['market'], f['leans']
    need(d['symbol'] == m['coin'] and d['venue'] == m['venue'], 'the snapshot is for another market than the forecast')
    need(d.get('order') and d['price']['mid'], 'the snapshot holds no order book')
    need(stop and target and risk, 'a perp trade needs --stop, --target and --risk')
    long, mid, order = side == 'Long', d['price']['mid'], d['order']
    need(stop < mid < target if long else target < mid < stop, 'the stop must be on the losing side of the price and the target on the winning side')
    enter = order['buy' if long else 'sell']
    if not enter:
        return 'SKIP', ['the book is too thin for this order size'], dict(side=side), None
    price, hours = enter['price'], (f['expiry'] - f['made']) / 3600
    leave = order['sell' if long else 'buy']
    if not leave or (d.get('funding') or {}).get('per_day_pct') is None:
        return 'SKIP', ['missing exit depth or funding'], dict(side=side), None
    if not (stop < price < target if long else target < price < stop):
        return 'SKIP', ['fill outside stop and target'], dict(side=side), None
    funding = d['funding']['per_day_pct'] / 100 * hours / 24 * (1 if long else -1)
    loss, gain = abs(price - stop), abs(target - price)
    costs = price * (2 * fee_bp / 1e4 + leave['impact_bp'] / 1e4 + max(0, funding))
    fair = loss / (loss + gain)  # Two-outcome break-even before costs. No timeout model.
    needed = (loss + costs) / (loss + gain)
    p = shifted(fair, abs(f['push']), STEP)
    size = risk / (loss + costs)
    out = dict(side=side, entry=price, stop=stop, target=target, reward_to_risk=round(gain / loss, 2), chance_target_first=round(p, 4), breakeven=round(needed, 4), edge=round(p - needed, 4),
               costs_bp=round(1e4 * costs / price, 2), ticket=dict(size=round(size, 8), notional=round(size * price, 2), most_you_should_lose=risk, gain_at_target=round(size * (gain - costs), 2)))
    why, verdict = [], 'ENTER'
    if p - needed < margin:
        verdict, why = 'SKIP', [f'the target has to come first in {needed:.1%} of cases to pay the costs and the forecast gives {p:.1%}']
    elif size * price > d['order']['notional_usd']:
        verdict, why = 'WAIT', [f'read the snapshot again with --notional {math.ceil(size * price)}, the cost was measured for a smaller order']
    else:
        why = [f'the target has to come first in {needed:.1%} of cases to pay the costs and the forecast gives {p:.1%}']
    usual = f.get('usual_move_bp')
    if usual and 1e4 * loss / price < usual / 2:
        why.append(f'the stop is {1e4 * loss / price:.0f} bp away and a usual move over this time is {usual:.0f} bp, so noise alone can hit it')
    return verdict, why, out, dict(side=side, risk=risk, fee_bp=fee_bp, margin=margin, entry=price, stop=stop, target=target, worst_price=round(price * (1 + (5 if long else -5) / 1e4), 8))


def refresh(d, m, now):
    kind = m['kind']
    age = now - d['observed']
    need(0 <= age <= MAX_AGE[kind], f'the snapshot is {age:.0f} s old, read it again')
    if kind == 'prediction':
        current = d.get('market')
        need(current and (d['venue'], d['asset'], d['frame']) == (m['venue'], m['coin'], m['frame'])
             and all(current.get(k) == m.get(k) for k in ('id', 'start', 'target', 'settles_on')), 'another session or settlement rule')
        current['seconds_left'] = min(current['seconds_left'], current['expiry'] - now, m['expiry'] - now)
        need(current['expiry'] == m['expiry'] or current['seconds_left'] < MIN_LEFT, 'expiry changed')
    else:
        need((d['venue'], d['symbol']) == (m['venue'], m['coin']), 'another market')
    return age


def cancelled(checks, d):
    values = reading(d)
    return [text for text, rule in checks if type(values.get(rule[0])) not in (int, float) or true(rule, values) is not False]
# <<< shared core

BLIND_AFTER = 3  # Snapshots in a row without the needed values before it says so.
ENDS = {'ENTRY', 'CANCELLED', 'TOO_LATE', 'SESSION_OVER', 'STOP', 'TARGET', 'EXPIRED'}


def entry(plan, kind, d):
    """State of a planned trade in one snapshot, and what to say about it."""
    f = plan.get('model')
    if not f:
        return 'blind', 'refresh the advice first', None
    side = plan['side']
    if kind == 'perp':
        verdict, why, out, _ = perp(f, d, plan['margin'], plan['stop'], plan['target'], plan['risk'], plan['fee_bp'])
        if verdict != 'ENTER':
            return 'thin' if verdict == 'WAIT' else 'away', why[0], None
        price = out['entry']
        good = price <= plan['worst_price'] if side == 'Long' else price >= plan['worst_price']
        return ('ENTRY' if good else 'away'), why[0], dict(price=price, size=out['ticket']['size'])
    if d['budget'] != plan['budget']:
        return 'blind', 'budget changed', None
    verdict, why, out, _ = prediction(f, d, plan['margin'])
    if verdict == 'SKIP':
        return 'TOO_LATE', why[0], None
    if verdict != 'ENTER':
        return 'away', why[0], None
    ticket = out['ticket']
    return 'ENTRY', why[0], dict(price=out['sides'][side]['breakeven'], size=ticket['shares'], spent=ticket['spent'])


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
        tell(json.dumps(dict(schema='watch.event/1', at=round(clock(), 3), observed=observed, event=name, say=text, **{k: v for k, v in more.items() if v is not None}), ensure_ascii=False), flush=True)

    observed = None
    for line in lines:
        try:
            d = json.loads(line)
            need(finite(d), 'non-finite observation')
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get('schema') != f'{kind}.snapshot/1':
            raise Missing(f'the stream should hold {kind}.snapshot lines, use the watch command of the matching market data skill')
        need(observed is None or d['observed'] >= observed, 'out-of-order observation')
        observed = d['observed']
        seen, now = seen + 1, clock()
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
            if market:
                refresh(d, market, now)
            else:
                need(0 <= now - d['observed'] <= MAX_AGE[kind], 'stale observation')
            hit = next(iter(cancelled(checks, d)), None)
            if size:
                name, text, worth = holding(plan, kind, d, size, paid)
            else:
                name, text, fill = entry(plan, kind, d)
            if hit and name not in ('STOP', 'TARGET'):
                name, text = 'CANCELLED', f'{hit} is true or unavailable'
        if name == 'ENTRY':
            end = clock()
            if end - d['observed'] >= MAX_AGE[kind] or end >= expiry - (MIN_LEFT if kind == 'prediction' else 0):
                name, text = 'TOO_LATE', 'expired during evaluation'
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


def main(argv=None, lines=None, clock=time.time):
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
        return follow(lines or sys.stdin, plan, kind, market, plan['cancel'] + a.cancel, plan['expiry'], a.size if a.open else None, a.paid, a.beat, clock=clock)
    except (Missing, KeyError, TypeError, ValueError, IndexError, ArithmeticError) as e:
        print(json.dumps(dict(schema='watch.event/1', event='REFUSED', say=str(e)), ensure_ascii=False), flush=True)   # One line, like every event.
        return 4


if __name__ == '__main__':
    sys.exit(main())
