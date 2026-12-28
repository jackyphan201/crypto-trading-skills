"""Rolling variance forecasts and White's Reality Check. Offline, Python standard library."""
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

import argparse, csv, math, random, statistics, sys


def fit_garch(returns):
    """Zero-mean Gaussian quasi likelihood over a fixed stationary grid, training only."""
    squares = [x*x for x in returns]
    need(len(squares) >= 100 and all(map(math.isfinite, squares)), 'need 100 finite returns')
    scale = statistics.fmean(squares)
    need(scale > 1e-12, 'flat training window')
    best = None
    for alpha in (.025, .05, .1, .15, .2):
        for persistence in (.85, .92, .96, .98, .995):
            beta = persistence - alpha
            for ratio in (.5, 1., 2.):
                omega = ratio * scale * (1 - persistence)
                h, objective = scale, 0.
                for y in squares:
                    objective += math.log(h) + y/h
                    h = omega + alpha*y + beta*h
                candidate = (objective, omega, alpha, beta, h)
                if best is None or candidate < best:
                    best = candidate
    loss, omega, alpha, beta, h = best
    return dict(omega=omega, alpha=alpha, beta=beta, next_variance=h, training_qlike=loss/len(squares))


def walk(times, returns, train, step, first):
    """h[i] is forecast before observing return i. First index is exclusive of development."""
    need(len(times) == len(returns) and 100 <= train <= first < len(times) and step > 0, 'invalid split')
    need(len(set(times)) == len(times) and all(b-a == times[1]-times[0] > 0 for a,b in zip(times,times[1:])), 'expected regular, ordered grid')
    need(all(math.isfinite(x) and abs(x)<1e9 for x in returns), 'invalid return')
    folds, scores = [], []
    for start in range(first, len(times), step):
        stop = min(start+step, len(times))
        past = returns[start-train:start]
        fit = fit_garch(past)
        h = fit['next_variance']
        baseline = statistics.fmean(v*v for v in past)
        ew = baseline
        for r in past:
            ew = .94*ew + .06*r*r
        folds.append(dict(train_from=times[start-train], train_end=times[start-1], test_from=times[start],
                          test_end=times[stop-1], n=stop-start, **fit))
        for i in range(start, stop):
            y = returns[i]**2
            variances = dict(constant=baseline, ewma=max(ew,1e-12), garch=h)
            scores.append(dict(t=times[i], fold=len(folds), realized=y, variance=variances,
                               loss={k:math.log(v)+y/v for k,v in variances.items()}))
            h = fit['omega'] + fit['alpha']*y + fit['beta']*h
            ew = .94*ew + .06*y
    return folds, scores


def reality(rows, draws=1999, block=3, seed=17):
    """Unstudentized max mean. Positive differential means better than benchmark."""
    n = len(rows)
    need(n >= 2 and 1 <= block <= n and draws >= 99, 'invalid bootstrap dimensions')
    names = list(rows[0])
    need(names and all(r.keys()==rows[0].keys() and all(math.isfinite(v) for v in r.values()) for r in rows),
         'need a complete paired panel')
    columns = [[r[k] for r in rows] for k in names]
    means = [statistics.fmean(c) for c in columns]
    observed = max(means)
    rng = random.Random(seed)
    exceed = 0
    for _ in range(draws):
        # One circular stationary bootstrap index path shared across all candidates.
        j = rng.randrange(n)
        idx = [j]
        for _ in range(n-1):
            j = rng.randrange(n) if rng.random() < 1/block else (j+1)%n
            idx.append(j)
        centered = max(statistics.fmean(c[i] for i in idx)-m for c,m in zip(columns,means))
        exceed += centered >= observed - 1e-14
    return dict(n=n, mean_block=block, draws=draws, seed=seed, mean_advantage=dict(zip(names, means)),
                best=names[means.index(observed)], statistic=math.sqrt(n)*observed,
                p=(1+exceed)/(1+draws), exploratory=n < max(20, 5*block))


def summarize(scores, per_block, draws, block):
    need(per_block > 0, 'group size must be positive')
    names = list(scores[0]['loss'])
    losses = {k:statistics.fmean(r['loss'][k] for r in scores) for k in names}
    panel = []
    for j in range(0, len(scores)-per_block+1, per_block):
        group = scores[j:j+per_block]
        panel.append({k:statistics.fmean(r['loss']['constant']-r['loss'][k] for r in group)
                      for k in names if k!='constant'})
    return dict(mean_qlike=losses, grouped_by=per_block, excluded_tail=len(scores)%per_block,
                reality=reality(panel, draws, block))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('file')
    p.add_argument('--panel', action='store_true', help='paired benchmark-relative advantage columns, one row per unit')
    p.add_argument('--column', default='S')
    p.add_argument('--train', type=int, default=4032)
    p.add_argument('--first', type=int, default=8640)
    p.add_argument('--step', type=int, default=1440)
    p.add_argument('--group', type=int, default=288)
    p.add_argument('--block', type=float, default=3)
    p.add_argument('--draws', type=int, default=1999)
    p.add_argument('--details', action='store_true')
    a = p.parse_args(argv)
    try:
        with open(a.file, encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            fields = reader.fieldnames
            need(fields and len(set(fields))==len(fields) and len(fields)>=2, 'need unique columns')
            data = list(reader)
        need(all(None not in r and None not in r.values() for r in data), 'wrong column count')
        times = [int(r[fields[0]]) for r in data]
        need(all(b>a for a,b in zip(times,times[1:])), 'timestamps must strictly increase')
        if a.panel:
            panel = [{k:float(r[k]) for k in fields[1:]} for r in data]
            return say(dict(schema='reality/1', **reality(panel,a.draws,a.block)))
        need(a.column in fields[1:], 'choose a return column')
        folds, scores = walk(times,[float(r[a.column]) for r in data],a.train,a.step,a.first)
        result = summarize(scores,a.group,a.draws,a.block)
        return say(dict(schema='variance.oos/1', n=len(scores), folds=folds, **result,
                        **({'scores':scores} if a.details else {})))
    except (OSError, Missing, ValueError, csv.Error, ArithmeticError) as exc:
        return say(dict(schema='validation.error/1', reason=str(exc)), False)


if __name__ == '__main__':
    sys.exit(main())
