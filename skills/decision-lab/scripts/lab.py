"""Offline lessons and matched-session execution audits. USD, binary 1/0 payouts."""
# >>> shared core
import json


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
# <<< shared core

import argparse, csv, math, statistics, sys


def lesson(ask, fee, delay, ttl):
    need(0 < ask < 1 and 0 <= fee < 1 - ask and 0 <= delay < 1e8 and 0 < ttl < 1e8, 'invalid price, fee or clock')
    cost = round(ask + fee, 10)
    return dict(schema='lesson/1', synthetic=True, units='USD per share', ask=ask, fee=fee, breakeven=cost,
                win_net=round(1 - cost, 10), lose_net=-cost, delay_s=delay, ttl_s=ttl,
                status='EXPIRED' if delay >= ttl else 'SKIP', reason='late response' if delay >= ttl else 'no validated probability')


FIELDS = 'session_id model_id decision_at response_at quote_at valid_until expiry side ask size fee outcome p_up'.split()


def audit(stream, delay=0, multiplier=1, selected=None):
    need(0 <= delay < 1e8 and 0 <= multiplier < 1e5, 'invalid stress parameters')
    reader = csv.DictReader(stream)
    need(reader.fieldnames == FIELDS, 'expected CSV header ' + ','.join(FIELDS))
    sessions, models, entries = {}, set(), []
    for x in reader:
        line = reader.line_num
        def check(ok, msg):
            need(ok, f'line {line}: {msg}')
        check(None not in x and None not in x.values(), 'wrong column count')
        session, model = x['session_id'], x['model_id']
        check(session.strip() and model.strip(), 'empty ID')
        if selected and session not in selected:
            continue
        models.add(model)
        group = sessions.setdefault(session, {})
        check(model not in group, 'duplicate model/session')
        def number(k):
            try:
                v = float(x[k])
            except ValueError:
                raise Missing(f'line {line}: invalid {k}') from None
            check(math.isfinite(v) and 0 <= v <= 1e12, 'invalid ' + k)
            return v
        start, end = number('decision_at'), number('expiry')
        side, y = x['side'], x['outcome']
        check(end > start and side in ('Up', 'Down', 'Skip') and y in ('Up', 'Down', ''), 'invalid session')
        if group:
            other = next(iter(group.values()))
            check((start, end, y) == (other['start'], other['end'], other['outcome']), 'inconsistent session label or clock')
        row = dict(session=session, model=model, start=start, end=end, side=side, outcome=y, status='skip')
        entries.append(row)
        group[model] = row
        if side == 'Skip':
            continue
        row['status'] = 'missing_time'
        if not x['response_at']:
            continue
        arrival = number('response_at') + delay
        check(arrival >= start + delay, 'response before decision')
        row.update(arrival=arrival, delay_s=arrival-start)
        if arrival >= end:
            row['status'] = 'late'
            continue
        if y:
            row['right'] = side == y
            if x['p_up']:
                p = number('p_up')
                check(p <= 1, 'probability outside [0,1]')
                row['brier'] = (p - (y == 'Up')) ** 2
        if not x['quote_at'] or not x['valid_until']:
            continue
        q, until = number('quote_at'), number('valid_until')
        check(q < until, 'empty validity interval')
        if not q <= arrival < until:
            row['status'] = 'late' if arrival >= until else 'quote_after_response'
            continue
        if not all(x[k] for k in ('ask', 'size', 'fee')):
            row['status'] = 'missing_price_size_or_fee'
            continue
        ask, size, fee = map(number, ('ask', 'size', 'fee'))
        check(0 < ask < 1 and size > 0, 'invalid quote')
        row.update(status='pending', until=min(until, end), ask=ask, size=size)
        if y:
            gross = size * (int(row['right']) - ask)
            row.update(status='filled', gross=gross, fee=fee*multiplier, net=round(gross-fee*multiplier, 10))
    need(entries, 'empty CSV')
    need(not selected or set(selected) == set(sessions), 'unknown session ID')
    common = set()
    for key, group in sessions.items():
        if len(group) == len(models) and all(r['status'] == 'filled' for r in group.values()):
            if max(r['arrival'] for r in group.values()) < min(r['until'] for r in group.values()):
                common.add(key)

    def metrics(rows, n):
        def values(k):
            return [r[k] for r in rows if k in r]
        mean = lambda a: statistics.fmean(a) if a else None
        lat, net = sorted(values('delay_s')), values('net')
        return dict(opportunities=n, rows=len(rows), scored=len(values('right')), accuracy=mean(values('right')),
                    brier_n=len(values('brier')), brier=mean(values('brier')), responded=len(lat),
                    p50_s=statistics.median(lat) if lat else None, p95_s=lat[math.ceil(.95*len(lat))-1] if lat else None,
                    fills=len(net), coverage=len(net)/n if n else None, gross=round(sum(values('gross')), 8) if net else None,
                    fees=round(sum(values('fee')), 8) if net else None, net=round(sum(net), 8) if net else None,
                    without_best=round(sum(net)-max(net), 8) if len(net)>1 else None)

    return dict(schema='audit/1', assumption='USD fixed quotes valid until exclusive boundary, size supplied, paper only',
                extra_delay_s=delay, fee_multiple=multiplier, common_sessions=sorted(common),
                models={m: dict(own=metrics([r for r in entries if r['model']==m], len(sessions)),
                                common=metrics([sessions[k][m] for k in sorted(common)], len(common))) for m in sorted(models)},
                rows=entries)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='mode', required=True)
    demo = sub.add_parser('demo')
    for name, value in [('ask', .62), ('fee', .0076), ('delay', 2), ('ttl', 10)]:
        demo.add_argument('--'+name, type=float, default=value)
    report = sub.add_parser('audit')
    report.add_argument('csv')
    report.add_argument('--session', action='append', help='restrict to a fixed session ID, repeatable')
    report.add_argument('--extra-delay', type=float, default=0)
    report.add_argument('--fee-multiple', type=float, default=1)
    a = p.parse_args(argv)
    try:
        if a.mode == 'demo':
            return say(lesson(a.ask, a.fee, a.delay, a.ttl))
        with open(a.csv, newline='', encoding='utf-8-sig') as stream:
            return say(audit(stream, a.extra_delay, a.fee_multiple, a.session))
    except (Missing, OSError, ValueError, csv.Error) as e:
        return say(dict(schema='lab.error/1', error=str(e)), False)


if __name__ == '__main__':
    sys.exit(main())
