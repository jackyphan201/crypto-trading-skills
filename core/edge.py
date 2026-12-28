import math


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
