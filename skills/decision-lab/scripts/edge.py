"""Paper decision and fill recheck on a 1/0 contract. Times are UTC seconds."""
# >>> shared core
import json, math, sys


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


def calibrate(rows, p, cutoff):
    """One predeclared model and horizon. Calibrate the selected side, never the label."""
    need(type(p) in (int,float) and 0 <= p <= 1 and math.isfinite(cutoff), 'invalid probability or cutoff')
    bucket = min(9,int(p*10))
    seen = set()
    correct = n = 0
    for r in rows:
        key = str(r['id'])
        need(type(r['id']) in (int,str) and key and key not in seen, 'empty or duplicate ID')
        need(0 <= r['decision'] < r['settled'] < cutoff, 'unavailable label')
        seen.add(key)
        need(type(r['won']) is bool and type(r['p']) in (int,float) and 0 <= r['p'] <= 1, 'invalid training row')
        if min(9,int(r['p']*10)) == bucket:
            correct += int(r['won'])
            n += 1
    estimate = (correct + bucket + .5)/(n+10) if len(seen)>=30 and n>=3 else None
    return dict(raw=p, probability=estimate, training=len(seen), bin=bucket, n=n, correct=correct)
# <<< shared core
import argparse, sys

FEES['premium'] = lambda price, rate: price*rate


def evaluate(p, book, now, expiry, budget=10, rate=.02, slip=.01, margin=.02, cap=None):
    """Simulate the given book only. Never substitute an activity print for depth."""
    need(0 <= rate <= 1 and 0 <= slip < 1 and 0 < budget <= 1e9 and 0 <= p <= 1 and 0 <= margin <= .5,
         'invalid scenario')
    if not book or not 0 <= now-book['observed'] <= 5 or now >= expiry:
        return dict(blocked='STALE_OR_MISSING')
    limit = (p-margin)/(1+rate)-slip
    if cap is not None:
        limit = min(limit, cap)
    if not book.get('asks') or not book.get('bids'):
        return dict(blocked='MISSING_DEPTH')
    need(all(0 < price < 1 and 0 < size < 1e15 for price,size in book['asks']), 'invalid asks')
    if book['asks'][0][0] + slip >= 1:
        return dict(blocked='PAYOUT_LIMIT')
    asks = [[price+slip,q] for price,q in book['asks'] if price+slip < 1]
    fill = cost(asks,budget,dict(model='premium',rate=rate))
    if not fill:
        return dict(blocked='UNFILLABLE')
    micro = liquidity(book,dict(fill,price=fill['price']-slip),limit)
    ev = economics(p,fill['shares'],fill['spent'],margin)
    return dict(probability=p,limit=limit,fill=fill,liquidity=micro,ev=ev,blocked=ev['blocked'] or micro['blocked'])


def run(d):
    now, expiry = d['decision'],d['expiry']
    history = d['history']
    need(str(d['id']) not in {str(r['id']) for r in history}, 'current session in training')
    cal = calibrate(history,d['p'],now)
    result = dict(schema='edge.report/1', calibration=cal, verdict='SKIP')
    if cal['probability'] is None:
        return dict(result,reason='INSUFFICIENT_CALIBRATION')
    def check(book, at, cap=None):
        need(book['id']==d['id'] and book['side']==d['side'] and d['side'] in ('Up','Down'), 'book mismatch')
        return evaluate(cal['probability'],book,at,expiry,d['budget'],d['rate'],d['slip'],d['margin'],cap)
    first = check(d['book'],now)
    result['decision_check'] = first
    if first['blocked']:
        return dict(result,reason=first['blocked'])
    if not d.get('arrival_book'):
        return dict(result,verdict='WAIT',reason='RECHECK_REQUIRED')
    need(now <= d['arrival'] <= d['arrival_book']['observed'], 'invalid arrival window')
    if d['arrival_book']['observed'] > now + 10:
        return dict(result,reason='DEADLINE')
    final = check(d['arrival_book'],d['arrival_book']['observed'],first['limit'])
    return dict(result,arrival_check=final,verdict='SKIP' if final['blocked'] else 'PAPER_FILL',reason=final['blocked'])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario')
    args = parser.parse_args(argv)
    try:
        return say(run(load(args.scenario,'edge.input')))
    except (Missing,KeyError,TypeError,ValueError,ArithmeticError,IndexError) as e:
        return say(dict(schema='edge.error/1',reason=str(e)),False)


if __name__=='__main__':
    sys.exit(main())
