"""Describe a completed price path without using future observations."""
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
import statistics


def describe(data):
    """Classify the last n log returns relative to the previous four disjoint windows."""
    cut = number(data['asof'])
    step = number(data['interval'], 1, 86400)
    n = data.get('window', 24)
    need(type(n) is int and 12 <= n <= 288, 'window must be 12..288')
    points = []
    for close, seen, price in data['bars']:
        number(close)
        number(seen, close)
        if seen <= cut:
            points.append((close, number(price, 1e-12)))
    need(len(points) >= 5*n+1, 'insufficient closed bars')
    points = points[-5*n-1:]
    need(all(b[0]-a[0] == step for a,b in zip(points, points[1:])), 'gap or duplicate')
    need(cut-points[-1][0] < step, 'stale last close')
    r = [math.log(b[1]/a[1]) for a,b in zip(points, points[1:])]
    def rms(xs):
        return math.sqrt(statistics.mean(v*v for v in xs))
    base = statistics.median(rms(r[i:i+n]) for i in range(0, 4*n, n))
    current = r[-n:]
    path = sum(map(abs, current))
    efficiency = abs(sum(current))/path if path else 0
    ratio = rms(current)/base if base else None
    label = ('FLAT' if not path else 'UNKNOWN' if not base else
             'SHOCK' if abs(r[-1]) >= 4*base else
             ('TREND_UP' if sum(current)>0 else 'TREND_DOWN') if efficiency >= .60 else
             'RANGE' if efficiency <= .25 else 'MIXED')
    volatility = ('UNKNOWN' if ratio is None else 'HIGH' if ratio>=1.5 else
                  'LOW' if ratio<=.67 else 'NORMAL')
    return dict(schema='regime/1', asof=cut, last_close=points[-1][0], interval=step,
                window=n, regime=label, volatility=volatility, efficiency=efficiency,
                rms_ratio=ratio, current_rms=rms(current), reference_rms=base,
                log_change=sum(current), last_return=r[-1])


def main(argv=None):
    return run(describe, argv)


if __name__ == '__main__':
    sys.exit(main())
