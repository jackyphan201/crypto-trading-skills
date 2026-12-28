import math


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
