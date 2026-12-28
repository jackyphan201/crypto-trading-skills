import math


def calibrate(rows, p, cutoff):
    """One predeclared model and horizon. Calibrate the selected side, never the label."""
    need(type(p) in (int,float) and 0 <= p <= 1 and math.isfinite(cutoff), 'invalid probability or cutoff')
    bucket = min(9,int(p*10))
    seen = set()
    correct = n = 0
    for r in rows:
        key = str(r['id'])
        need(type(r['id']) in (int,str) and key and key not in seen, 'empty or duplicate ID')
        need(0 <= r['decision'] < r['settled'] < cutoff, 'unavailable label')
        seen.add(key)
        need(type(r['won']) is bool and type(r['p']) in (int,float) and 0 <= r['p'] <= 1, 'invalid training row')
        if min(9,int(r['p']*10)) == bucket:
            correct += int(r['won'])
            n += 1
    estimate = (correct + bucket + .5)/(n+10) if len(seen)>=30 and n>=3 else None
    return dict(raw=p, probability=estimate, training=len(seen), bin=bucket, n=n, correct=correct)
