import operator, re


RULE = re.compile(r'\s*([a-z0-9_]+)\s*(<=|>=|<|>)\s*(-?\d+(?:\.\d+)?)\s*')
COMPARE = {'<': operator.lt, '>': operator.gt, '<=': operator.le, '>=': operator.ge}


def rules(text, names):
    """Conditions such as "rsi14 < 30, ema200 > 0" as [(name, sign, number)]. Nothing in the text is ever run."""
    out = []
    for part in text.split(','):
        m = RULE.fullmatch(part)
        need(m, "write a condition using a field, comparator and number, e.g. price < 100")
        need(m[1] in names, f'unknown name {m[1]}, use one of: {", ".join(names)}')
        out.append((m[1], m[2], float(m[3])))
    return out


def true(rule, values):
    """Whether one condition holds, or None when its value is unknown."""
    v = values.get(rule[0])
    return None if v is None else COMPARE[rule[1]](v, rule[2])


# What a condition can name while a market is being watched.
WATCHED = dict(prediction=('gap_bp', 'price', 'implied_up', 'ask_up', 'ask_down', 'seconds_left'), perp=('price', 'mark', 'flow_5m', 'ret_5m_bp', 'vol_15m_bp', 'imbalance_20', 'funding_day_pct'))


def reading(d):
    """The values above, taken from a snapshot."""
    price = d.get('price') or {}
    if d['schema'].startswith('prediction'):
        ask = {k: s['asks'][0][0] if s['asks'] else None for k, s in (d.get('sides') or {}).items()}
        return dict(gap_bp=price.get('vs_target_bp'), price=price.get('last'), implied_up=d.get('implied_up'), ask_up=ask.get('Up'), ask_down=ask.get('Down'), seconds_left=(d.get('market') or {}).get('seconds_left'))
    m, book = d.get('momentum') or {}, d.get('book') or {}
    return dict(price=price.get('mid'), mark=price.get('mark'), flow_5m=m.get('flow_5m'), ret_5m_bp=m.get('ret_5m_bp'), vol_15m_bp=m.get('vol_15m_bp'), imbalance_20=book.get('imbalance_20'), funding_day_pct=(d.get('funding') or {}).get('per_day_pct'))
