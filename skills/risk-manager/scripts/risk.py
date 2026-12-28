"""Bound the loss of a prepaid binary paper position under simultaneous losses."""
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


def assess(d):
    """Use integer cents. Starting equity precedes realized losses and open reserves."""
    def cents(x):
        need(type(x) is int and 0 <= x <= 10**14, 'expected nonnegative integer cents')
        return x
    equity, lost, single, daily, portfolio, asked = (cents(d[k]) for k in
        ('opening','losses','single_cap','day_cap','open_cap','request'))
    need(equity and asked and isinstance(d['positions'],list), 'missing equity, request or positions')
    held = {}
    for key,value in d['positions']:
        need(isinstance(key,str) and key.strip() and key not in held, 'duplicate or missing position')
        held[key] = cents(value)
    reserved = sum(held.values())
    room = dict(cash=equity-lost-reserved, daily=daily-lost-reserved,
                portfolio=portfolio-reserved, single=single)
    allowed = max(0,min(asked,*room.values()))
    return dict(schema='risk/1', status='BLOCK' if not allowed else 'REDUCE' if allowed<asked else 'WITHIN_LIMITS',
                requested_cents=asked, allowed_cents=allowed, reserved_cents=reserved,
                remaining_before=room, constraints=[k for k,v in room.items() if v<asked],
                worst_loss_cents=lost+reserved+allowed)


def main(argv=None):
    return run(assess, argv)


if __name__ == '__main__':
    sys.exit(main())
