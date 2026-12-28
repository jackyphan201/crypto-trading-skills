"""Replay one frozen binary purchase using synchronized local books."""
# >>> shared core
import argparse, json, math, sys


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


def number(x, low=0, high=1e12):
    need(type(x) in (int, float) and low <= x <= high, 'invalid number')
    return x


def run(handler, argv):
    parser = argparse.ArgumentParser(description=handler.__doc__)
    parser.add_argument('scenario', help='local JSON file or - for stdin')
    args = parser.parse_args(argv)
    try:
        return say(handler(load(args.scenario)))
    except (Missing, ArithmeticError, KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        return say(dict(status='UNAVAILABLE', reason=str(exc) if isinstance(exc, Missing) else 'invalid scenario'), False)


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
# <<< shared core


def paired(row, at):
    seen = number(row['observed'])
    need(row['sync_version'] == 1 and seen <= at < row['expiry'], 'late or incompatible snapshot')
    books = [row['books'][s] for s in ('Up','Down')]
    tokens = [b['token'] for b in books]
    need(all(tokens) and tokens[0] != tokens[1] and row['market'], 'invalid market identity')
    for b in books:
        sent = number(b['sent'], row['start'], seen)
        number(b['received'], sent, seen)
        need(max(row['start'], at-2) <= number(b['ts']) <= b['received'], 'stale or future exchange time')
        for k in ('asks','bids'):
            levels = b[k]
            need(isinstance(levels, list), 'missing levels')
            for p,q in levels:
                number(p, 1e-10, 1-1e-10)
                number(q, 1e-10, 1e14)
            prices = [p for p,q in levels]
            need(prices == sorted(set(prices), reverse=k=='bids'), 'invalid depth ordering')
    need(abs(books[0]['ts']-books[1]['ts']) <= .5, 'unsynchronized books')
    return row['market'], tokens, number(row['target'], 1e-12)


def replay(data):
    """Use a local ticks log or inline rows. Never use the outcome to select a side."""
    start = number(data['start'])
    cut = number(data['cut'], start, start+300)
    lag = number(data['lag'], .001, 60)
    need(cut+lag < start+300, 'arrival after expiry')
    side = data['side']
    need(side in ('Up','Down'), 'freeze one side')
    budget = number(data['budget'], .01, 1e8)
    limit = number(data['limit'], .0001, .9999)
    fee = dict(model=data['model'], rate=number(data['rate'], 0, 1))
    need(fee['model'] in FEES, 'unknown fee model')
    if 'ticks' in data:
        try:
            with open(data['ticks'], encoding='utf-8') as f:
                rows = (json.loads(line) for line in f if line.strip())
                rows = [r for r in rows if r['start']==start]
        except OSError:
            raise Missing('unreadable tick file')
    else:
        rows = data['rows']
    before = after = None
    prev = -1
    for r in rows:
        if r['start'] != start:
            continue
        t = number(r['observed'], start, start+300)
        need(t > prev and r['expiry']==start+300, 'duplicate, unordered or wrong expiry')
        prev = t
        if t <= cut:
            before = r
        elif cut+lag <= t <= cut+lag+2 and after is None:
            if all(min(r['books'][s]['ts'],r['books'][s]['sent']) >= cut+lag for s in ('Up','Down')):
                after = r
    need(before is not None, 'no decision book')
    need(cut-before['observed'] <= 2, 'decision snapshot older than two seconds')
    identity = paired(before, cut)
    out = dict(schema='execution/1', status='SKIP', side=side, start=start, cut=cut,
               budget=budget, limit=limit, fee=fee, lag=lag, market=identity[0])
    for stage,row in [('decision',before),('arrival',after)]:
        need(row is not None, 'no timely arrival book')
        need(paired(row,row['observed']) == identity, 'market, target or token changed')
        book = row['books'][side]
        fill = cost(book['asks'], budget, fee)
        quality = liquidity(book, fill, limit)
        out[stage] = dict(observed=row['observed'], fill=fill, quality=quality)
        if quality['blocked']:
            out['reason'] = stage+' '+quality['blocked']
            return out
    out.update(status='PAPER_FILL', elapsed=after['observed']-cut,
               cost_change=fill['breakeven']-out['decision']['fill']['breakeven'])
    return out


def main(argv=None):
    return run(replay, argv)


if __name__ == '__main__':
    sys.exit(main())
