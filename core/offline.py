import argparse, math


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
