"""Audit frozen paper forecasts separately from their observed fill outcomes."""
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
# <<< shared core


def review(d):
    """One experiment, one forecast per binary contract, one unit paid per winning share."""
    asof = number(d['asof'])
    seen = set()
    details = []
    n = hits = fills = skips = 0
    brier = baseline = net = spent = 0.
    for row in d['cases']:
        key = row['id']
        need(isinstance(key,str) and key.strip() and key not in seen, 'duplicate or missing contract')
        seen.add(key)
        side = row['side']
        need(side in ('Up','Down'), 'missing forecast direction')
        p = number(row['p'],0,1)
        ref = number(row['benchmark'],0,1)
        cut = number(row['cut'],0,asof)
        expiry = number(row['expiry'])
        need(cut < expiry, 'forecast after cutoff')
        item = dict(id=key,state='PENDING')
        details.append(item)
        if row.get('settled') is None or number(row['settled'],expiry)>asof:
            continue
        need(row['result'] in ('Up','Down'), 'invalid settlement')
        won = side == row['result']
        n += 1
        hits += int(won)
        brier += (p-won)**2
        baseline += (ref-won)**2
        item.update(correct=won, state='SKIP')
        e = row['execution']
        need(e['schema']=='execution/1' and e['side']==side and e['cut']==cut and
             e['start']+300==expiry and str(e['market'])==key, 'unmatched execution')
        if e['status']=='SKIP':
            skips += 1
            item['blocker'] = e['reason']
            continue
        need(e['status']=='PAPER_FILL', 'unknown execution status')
        a,b = e['decision'],e['arrival']
        need(e['start']<=a['observed']<=cut and cut+number(e['lag'],.001,60)<=b['observed']<expiry
             and b['observed']<=cut+e['lag']+2,'invalid fill time')
        costs = []
        for stage in (a,b):
            f = stage['fill']
            need(stage['quality']['blocked'] is None and f['covers_budget'] is True, 'blocked execution')
            debit = number(f['spent'],1e-9,number(e['budget']))
            # Both supported fee models cost at most one unit per share including fees.
            # A fully covered budget must have less than one share step unspent.
            need(e['budget']-debit <= .000100001, 'budget does not match full fill')
            shares = number(f['shares'],.0001,1e14)
            need(abs(number(f['price'],0,1)*shares+number(f['fee'])-debit)<=1e-6*shares+1e-9,
                 'inconsistent fee or price')
            costs.append(debit/shares)
        fills += 1
        realized = shares*won-debit
        net += realized
        spent += debit
        item.update(state='FILLED',net=realized, cost_change=costs[1]-costs[0],
                    ev_at_decision=p-costs[0], ev_at_arrival=p-costs[1])
    return dict(schema='review/1', cases=len(details), pending=len(details)-n, judged=n,
                accuracy=hits/n if n else None, brier=brier/n if n else None,
                benchmark_brier=baseline/n if n else None, skips=skips, fills=fills,
                coverage=fills/n if n else None, spent=spent, net=net if fills else None, details=details)


def main(argv=None):
    return run(review, argv)


if __name__ == '__main__':
    sys.exit(main())
