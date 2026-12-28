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
