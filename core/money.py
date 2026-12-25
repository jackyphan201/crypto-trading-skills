import math


# Fee per share at a price, before any rounding. Every venue charges the taker only.
def fee_min(price, rate):
    return rate * min(price, 1 - price)


def fee_quadratic(price, rate):
    return rate * price * (1 - price)


FEES = dict(min=fee_min, quadratic=fee_quadratic)


def cost(asks, budget, fee):
    """Spend up to the budget through the visible asks, fee included. Average cost per share is the win rate needed."""
    left, shares, raw, charged = budget, 0., 0., 0.
    for p, q in asks:
        if not 0 < p < 1:
            continue
        each = FEES[fee['model']](p, fee['rate'])
        n = min(q, left / (p + each))
        shares, raw, charged, left = shares + n, raw + n * p, charged + n * each, left - n * (p + each)
        if left <= 1e-9:
            break
    if not shares:
        return None
    if 'rounding' in fee:
        charged = math.ceil(charged * 100 - 1e-9) / 100
    spent = raw + charged
    return dict(shares=round(shares, 4), price=round(raw / shares, 6), fee=round(charged, 4), spent=round(spent, 4), breakeven=round(spent / shares, 6), covers_budget=left <= 1e-6)


def implied(asks_up, asks_down):
    """Chance of Up that the best asks of both sides imply."""
    return round(min(.995, max(.005, (asks_up[0][0] + 1 - asks_down[0][0]) / 2)), 6) if asks_up and asks_down else None
