"""Offline tests of the skills that work out signals, forecasts, advice, watching, scoring and backtests. All data is made up."""
import contextlib, hashlib, hmac, io, json, math, os, random, tempfile, unittest, urllib.parse
from pathlib import Path
from test_skills import NOW, ROOT, START, Web, binance_perp, load, perp, prediction, run

names = dict(account='connect-exchange', brief='market-brief', signals='session-signals', forecast='forecast', advise='trade-advisor', watch='trade-watch', journal='trade-journal', check='strategy-check')
account, brief, signals, forecast, advise, watch, journal, check = (load(ROOT / f'skills/{s}/scripts/{f}.py') for f, s in names.items())


def snapshot(up=.6, down=.42, bid=.58, left=180, gap=20., path=None, now=NOW, size=1000, budget=10, sid='7'):
    """A session of 300 s that started at START, target 100."""
    fee = dict(model='min', rate=.02)
    side = lambda ask, b: dict(asks=[[ask, size]] if ask else [], bids=[[b, size]], buy=prediction.cost([[ask, size]], budget, fee) if ask else None)
    return dict(schema='prediction.snapshot/1', venue='binance', asset='BTC', frame='5m', observed=now, budget=budget, fee=fee | dict(paid_by='taker'),
                market=dict(id=sid, start=START, expiry=now + left, open=True, target=100., seconds_left=left, settles_on=dict(tie='50-50')),
                price=dict(last=100 * (1 + gap / 1e4), vs_target_bp=gap, path=path or []), implied_up=prediction.implied([[up, 1]] if up else [], [[down, 1]] if down else []),
                sides=dict(Up=side(up, bid), Down=side(down, 1 - up - .02 if up else .01)))


def perp_snapshot(mid=100., flow=.3, ret=10., vol=3., mark=None, now=NOW, notional=5000):
    return dict(schema='perp.snapshot/1', venue='binance', symbol='BTC', observed=now, price=dict(mid=mid, mark=mark or mid, basis_bp=-3), funding=dict(per_day_pct=.03), open_interest=dict(change_1h_pct=.1),
                book=dict(imbalance_20=.1), momentum=dict(flow_5m=flow, ret_5m_bp=ret, vol_15m_bp=vol), order=dict(notional_usd=notional, buy=dict(price=mid, impact_bp=0.), sell=dict(price=mid, impact_bp=0.)))


def candles(closes, step=60, first=START, interval='1m', wick=0.):
    rows, before = [], closes[0]
    for i, c in enumerate(closes):
        rows.append([first + i * step, before, max(before, c) + wick, min(before, c) - wick, c, 10., 5.])
        before = c
    return dict(schema='perp.candles/1', venue='binance', symbol='BTC', observed=NOW, interval=interval, rows=rows)


class Desk(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)

    def put(self, name, data):
        (self.home / name).write_text(data if isinstance(data, str) else json.dumps(data))
        return str(self.home / name)

    def go(self, module, args, now=NOW, **more):
        text = io.StringIO()
        with contextlib.redirect_stdout(text):
            code = module.main([str(a) for a in args], clock=lambda: now, **more) if module not in (check, watch) else module.main([str(a) for a in args], **more)
        lines = text.getvalue()
        return ([json.loads(x) for x in lines.splitlines()] if module is watch else json.loads(lines)), code

    def refused(self, module, args, why, **more):
        d, code = self.go(module, args, **more)
        d = d[-1] if isinstance(d, list) else d
        self.assertEqual(code, 4)
        self.assertIn(why, d['say'] if 'say' in d else d['missing'][0]['reason'])

    def forecast(self, push=2, snap=None, now=NOW, cancel='gap_bp < -4', extra=()):
        s, _ = self.go(signals, [self.put('m.json', snap or snapshot(now=now)), self.put('p.json', perp_snapshot(now=now, flow=-.3 if push < 0 else .3, ret=-10 if push < 0 else 10))], now)
        f, code = self.go(forecast, [self.put('s.json', s), '--push', push, '--for', 'pressure.flow_5m', *(['--against', 'pressure.basis_bp', '--cancel', cancel] if push else []), *extra], now)
        self.assertEqual(code, 0, f)
        return f

    def perp_forecast(self, push=2, now=NOW, horizon=60):
        s, _ = self.go(signals, [self.put('p.json', perp_snapshot(now=now, flow=-.3 if push < 0 else .3, ret=-10 if push < 0 else 10))], now)
        f, code = self.go(forecast, [self.put('s.json', s), '--push', push, '--for', 'pressure.flow_5m', '--against', 'pressure.imbalance_20', '--cancel', 'flow_5m < -0.5', '--horizon', horizon], now)
        self.assertEqual(code, 0, f)
        return f


class Signals(Desk):
    def test_session_numbers(self):
        # 100 before the target is crossed once, then 0.1% above it, one price a second.
        path = [[START + i, 99.9 if i < 60 else 100.1] for i in range(121)]
        d, code = self.go(signals, [self.put('m.json', snapshot(path=path)), self.put('p.json', perp_snapshot())])
        s = d['session']
        self.assertEqual((code, s['gap_bp'], s['side'], s['crossings'], s['last_crossing_s_ago'], s['range_bp']), (0, 10, 'Up', 1, 60, 20))
        self.assertEqual(s['moves_bp'], {'15': 0, '30': 0, '60': 0} | {'60': 0})
        var = (math.log(100.1 / 99.9) ** 2 + 30 * 8.8e-10) / 150
        self.assertAlmostEqual(s['z'], math.log(1.001) / math.sqrt(var * 180), 3)
        self.assertFalse(d['formula_tested'])

    def test_formula_needs_a_fresh_long_path(self):
        for path in ([], [[START + 100 + i, 100.1] for i in range(21)], [[START + i, 100.1] for i in range(110)]):
            d, code = self.go(signals, [self.put('m.json', snapshot(path=path))])
            self.assertEqual((code, d['session']['formula_up'], d['missing'][0]['field']), (0, None, 'formula_up'))

    def test_prices_after_the_snapshot_are_ignored(self):
        path = [[START + i, 100.1] for i in range(121)]
        a, _ = self.go(signals, [self.put('m.json', snapshot(path=path))])
        b, _ = self.go(signals, [self.put('m.json', snapshot(path=path + [[NOW + 5, 90.]]))])
        self.assertEqual(a['session'], b['session'])

    def test_votes(self):
        rising = [[START + i, 100 + i / 100] for i in range(121)]
        for flow, hint, conflict in ((.3, 2, False), (.01, 1, False), (-.3, 0, True)):
            d, _ = self.go(signals, [self.put('m.json', snapshot(path=rising)), self.put('p.json', perp_snapshot(flow=flow))])
            self.assertEqual((d['push_hint'], d['in_conflict']), (hint, conflict))

    def test_trend_votes_only_on_a_perp(self):
        up = candles([100 * 1.001 ** i for i in range(700)], 3600, interval='1h')
        d, _ = self.go(signals, [self.put('p.json', perp_snapshot()), self.put('c.json', up)])
        self.assertEqual((d['trends'][0]['state'], d['push_hint'], [v['family'] for v in d['votes']]), ('strong uptrend', 2, ['price', 'flow', 'trend']))
        self.assertEqual(d['market']['kind'], 'perp')
        d, _ = self.go(signals, [self.put('m.json', snapshot()), self.put('p.json', perp_snapshot()), self.put('c.json', up)])
        self.assertNotIn('trend', [v['family'] for v in d['votes']])

    def test_other_files_are_refused(self):
        self.refused(signals, [self.put('x.json', dict(schema='advice/1'))], 'should hold')
        self.refused(signals, [self.put('x.json', 'no')], 'not JSON')
        self.refused(signals, [self.home / 'none.json'], 'cannot read')
        self.refused(signals, [self.put('m.json', snapshot()), self.put('p.json', dict(perp_snapshot(), symbol='ETH'))], 'different coins')


class Forecasts(Desk):
    def test_chance_starts_at_the_market(self):
        f = self.forecast(2)
        base = f['start']['chance']
        self.assertEqual((base, f['direction'], f['tested']), (.59, 'Up', False))
        self.assertAlmostEqual(f['chance']['Up'], 1 / (1 + math.exp(-(math.log(.59 / .41) + .36))), 4)
        self.assertAlmostEqual(sum(f['chance'].values()), 1, 6)
        down = self.forecast(-1, cancel='gap_bp > 40')
        self.assertEqual((down['leans'], down['direction']), ('Down', 'Up'))   # Cheaper than it should be, still the less likely side.

    def test_no_view_is_an_answer(self):
        f = self.forecast(0)
        self.assertEqual((f['direction'], f['leans'], f['chance']['Up']), ('Skip', None, .59))

    def test_what_a_forecast_must_carry(self):
        s = self.put('s.json', self.go(signals, [self.put('m.json', snapshot()), self.put('p.json', perp_snapshot())])[0])
        full = ['--push', 1, '--for', 'a', '--against', 'b', '--cancel', 'gap_bp < -4']
        self.refused(forecast, [s, '--push', 1, '--for', 'a', '--cancel', 'gap_bp < -4'], '--against')
        self.refused(forecast, [s, '--push', 1, '--for', 'a', '--against', 'b'], '--cancel')
        self.refused(forecast, [s, '--push', 0], 'why there is no view')
        for bad in ('__import__("os")', 'gap_bp', 'gap_bp < x', 'rsi14 < 30', 'gap_bp == 1'):
            self.refused(forecast, [s, *full[:-1], bad], 'unknown name' if bad.startswith('rsi') else 'write a condition')
        self.refused(forecast, [s, *full], 'read the market again', now=NOW + 61)
        self.refused(forecast, [self.put('s2.json', self.go(signals, [self.put('m.json', snapshot(left=20))])[0]), *full], 'left in this session')
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            forecast.main([s, '--push', '3'])

    def test_perp(self):
        f = self.perp_forecast(-1)
        self.assertEqual((f['direction'], f['expiry'], f['start']['chance']), ('Short', NOW + 3600, .5))
        self.assertEqual(f['usual_move_bp'], round(3 * math.sqrt(60), 1))
        s = self.put('s.json', self.go(signals, [self.put('p.json', perp_snapshot())])[0])
        self.refused(forecast, [s, '--push', 1, '--for', 'a', '--against', 'b', '--cancel', 'price < 90'], '--horizon')


class Advice(Desk):
    def advise(self, snap, push=2, args=(), **more):
        f = self.put('f.json', self.forecast(push))
        return self.go(advise, [f, self.put('now.json', snap), *args], **more)

    def test_enter(self):
        d, code = self.advise(snapshot())
        self.assertEqual((code, d['verdict'], d['side']), (0, 'ENTER', 'Up'))
        self.assertTrue(9.9999 <= d['ticket']['most_you_can_lose'] <= 10)
        s = d['sides']['Up']
        self.assertAlmostEqual(s['edge'], s['chance'] - (.6 + .02 * .4), 4)
        # One cent more than the highest price would eat into the margin.
        for ask, fits in ((s['max_price'], True), (s['max_price'] + .01, False)):
            self.assertEqual(s['chance'] - ask - .02 * min(ask, 1 - ask) >= .02 - 1e-9, fits)
        self.assertIn('paper trades only', d['good_for'])

    def test_wait_and_skip(self):
        for snap, verdict, why in ((snapshot(up=.7, down=.52), 'WAIT', 'needs a price of'), (snapshot(up=.65, down=.36), 'WAIT', 'needs a price of'),   # The second leaves a gain that is smaller than the margin.
                                   (snapshot(size=2), 'WAIT', 'cannot fill'), (snapshot(up=None), 'WAIT', 'nobody sells'),
                                   (snapshot(left=25), 'SKIP', 'too late'), (snapshot(gap=-5.), 'SKIP', 'cancelled by gap_bp < -4')):
            d, code = self.advise(snap)
            self.assertEqual((code, d['verdict']), (0, verdict), d)
            self.assertIn(why, d['why'][0])
            self.assertEqual(d['watch'] is None, verdict == 'SKIP')

    def test_cheaper_because_worse_is_no_bargain(self):
        d, _ = self.advise(snapshot(up=.4, down=.62, bid=.38))
        self.assertAlmostEqual(d['sides']['Up']['chance'], advise.shifted(.39, 2, .18), 4)
        self.assertLess(d['sides']['Up']['chance'], .5)

    def test_refusals(self):
        f = self.put('f.json', self.forecast())
        self.refused(advise, [f, self.put('n.json', snapshot(now=NOW - 16))], 'read it again')
        self.refused(advise, [f, self.put('n.json', snapshot(sid='8'))], 'another session')
        self.refused(advise, [f, self.put('n.json', perp_snapshot())], 'should hold')
        d, _ = self.advise(snapshot(), push=0)
        self.assertEqual((d['verdict'], d['watch']), ('SKIP', None))

    def test_perp_arithmetic(self):
        f = self.put('f.json', self.perp_forecast(2))
        go = lambda snap, *a: self.go(advise, [f, self.put('n.json', snap), '--stop', 99, '--target', 101.5, '--risk', 20, *a])[0]
        d = go(perp_snapshot(notional=5000), '--fee-bp', 5)
        funding = 100 * .0003 / 24
        costs = 100 * .001 + funding
        self.assertAlmostEqual(d['breakeven'], (1 + costs) / 2.5, 4)
        self.assertAlmostEqual(d['chance_target_first'], advise.shifted(.4, 2, .18), 4)
        self.assertAlmostEqual(d['ticket']['size'], 20 / (1 + costs), 6)
        self.assertAlmostEqual(d['ticket']['size'] * (1 + costs), 20, 5)   # The stop costs exactly the risk, fees included.
        self.assertEqual((d['verdict'], d['reward_to_risk']), ('ENTER', 1.5))
        self.assertIn('--notional', go(perp_snapshot(notional=100))['why'][0])
        self.assertEqual(go(perp_snapshot(), '--fee-bp', 40)['verdict'], 'SKIP')
        self.refused(advise, [f, self.put('n.json', perp_snapshot()), '--stop', 101, '--target', 102, '--risk', 20], 'losing side')
        self.refused(advise, [f, self.put('n.json', perp_snapshot())], 'needs --stop')


class Watching(Desk):
    def follow(self, plan, snaps, *args):
        now = [NOW]
        def replay():
            for snap in snaps:
                now[0] = snap['observed']
                yield json.dumps(snap)
        return self.go(watch, [*([self.put('a.json', plan)] if plan else []), *args], lines=replay(), clock=lambda: now[0])

    def advice(self, snap):
        return self.go(advise, [self.put('f.json', self.forecast()), self.put('n.json', snap)])[0]

    def test_entry(self):
        plan = self.advice(snapshot(up=.7, down=.52))
        dear, good = (snapshot(up=u, down=d, now=NOW + 5 * i, left=180 - 5 * i) for i, (u, d) in enumerate(((.7, .52), (.6, .42)), 1))
        out, code = self.follow(plan, [dear, dict(dear, observed=NOW + 7), good, dear])
        self.assertEqual((code, [e['event'] for e in out]), (0, ['WAITING', 'ENTRY']))   # Quiet while nothing changes, over at the first decision.
        self.assertEqual((out[1]['fill']['price'], out[1]['checked']), (good['sides']['Up']['buy']['breakeven'], 3))

    def test_it_does_not_buy_a_falling_side(self):
        plan = self.advice(snapshot(up=.7, down=.52))
        out, _ = self.follow(plan, [snapshot(up=.5, down=.62, now=NOW + 5, left=175)])
        self.assertEqual(out[0]['event'], 'WAITING')

    def test_ways_to_end(self):
        plan = self.advice(snapshot(up=.7, down=.52))
        late = dict(now=NOW + 5)
        for snap, event in ((snapshot(up=.7, down=.52, gap=-5., left=175, **late), 'CANCELLED'), (snapshot(up=.7, down=.52, left=20, **late), 'TOO_LATE'), (snapshot(sid='8', **late), 'SESSION_OVER'), (snapshot(now=NOW + 181), 'SESSION_OVER')):
            out, code = self.follow(plan, [snap])
            self.assertEqual((code, out[-1]['event']), (0, event))

    def test_losing_sight(self):
        plan, broken = self.advice(snapshot(up=.7, down=.52)), [dict(schema='prediction.snapshot/1', observed=NOW + i, market=None) for i in range(1, 5)]
        out, code = self.follow(plan, broken)
        self.assertEqual((code, [e['event'] for e in out]), (4, ['BLIND', 'STREAM_ENDED']))
        out, code = self.follow(plan, [])
        self.assertEqual((code, out[0]['event']), (4, 'STREAM_ENDED'))

    def test_open_trades(self):
        out, _ = self.follow(None, [snapshot(bid=.7)], '--open', '--kind', 'prediction', '--side', 'Up', '--size', 10, '--paid', .5)
        self.assertAlmostEqual(out[0]['unrealized'], 10 * (.7 - .02 * .3) - 5, 4)
        for side, stop, target, mark, event in (('Long', 98, 104, 97.9, 'STOP'), ('Long', 98, 104, 104, 'TARGET'), ('Short', 102, 96, 102.5, 'STOP'), ('Short', 102, 96, 95, 'TARGET')):
            args = ['--open', '--kind', 'perp', '--side', side, '--size', 2, '--paid', 100, '--stop', stop, '--target', target]
            out, _ = self.follow(None, [perp_snapshot(), perp_snapshot(mark=mark)], *args)
            self.assertEqual([e['event'] for e in out], ['WATCHING', event])
            self.assertAlmostEqual(out[1]['unrealized'], 2 * (mark - 100) * (1 if side == 'Long' else -1), 4)

    def test_refusals(self):
        skip = self.advice(snapshot(left=25))
        self.refused(watch, [self.put('a.json', skip)], 'nothing to watch', lines=iter([]))
        self.refused(watch, [self.put('a.json', self.advice(snapshot()))], 'should hold', lines=iter([json.dumps(perp_snapshot())]))


class Journals(Desk):
    def setUp(self):
        super().setUp()
        self.file = self.home / 'desk/journal.jsonl'

    def note(self, *args, now=NOW):
        return self.go(journal, [*args, '--journal', self.file], now)

    def results(self, winner, start=START, expiry=NOW + 180):
        return self.put('r.json', dict(schema='prediction.results/1', venue='binance', asset='BTC', frame='5m', observed=NOW + 200, rows=[[start, expiry, 100., 101. if winner == 'Up' else 99., winner]]))

    def test_a_session_from_start_to_score(self):
        f = self.forecast()
        self.assertEqual(self.note('add', self.put('f.json', f))[1], 0)
        a, _ = self.go(advise, [self.put('f.json', f), self.put('n.json', snapshot())])
        self.assertEqual(self.note('trade', self.put('a.json', a))[1], 0)
        self.assertEqual(self.note('settle', self.results('Up'))[0]['added'], 0)   # Not over yet, whatever the file says.
        self.assertEqual(self.note('settle', self.results('Up'), now=NOW + 181)[0]['added'], 2)
        self.assertEqual(self.note('settle', self.results('Down'), now=NOW + 181)[0]['added'], 0)   # A result is final.
        d, _ = self.note('report', now=NOW + 181)
        t = d['trades']['paper_prediction']
        self.assertEqual((d['forecasts']['judged'], d['forecasts']['right'], t['wins'], t['settled']), (1, 1, 1, 1))
        self.assertAlmostEqual(t['net'], a['ticket']['shares'] - 10, 3)
        self.assertAlmostEqual(d['forecasts']['error'], (1 - f['chance']['Up']) ** 2, 4)
        self.assertIn('Not enough data', t['verdict'])

    def test_closing_early(self):
        f = self.forecast()
        self.note('add', self.put('f.json', f))
        a, _ = self.go(advise, [self.put('f.json', f), self.put('n.json', snapshot())])
        self.note('trade', self.put('a.json', a))
        why = lambda out: (out[1], out[0]['missing'][0]['reason'])
        self.assertIn('not a trade', why(self.note('close', '--line', 1, '--price', .5))[1])
        self.assertIn('between 0 and 1', why(self.note('close', '--line', 2, '--price', 50))[1])
        self.assertIn('use settle', why(self.note('close', '--line', 2, '--price', .5, now=NOW + 180))[1])
        self.assertEqual(self.note('close', '--line', 2, '--price', .5, now=NOW + 60)[1], 0)
        self.assertIn('already has a result', why(self.note('close', '--line', 2, '--price', .9, now=NOW + 61))[1])
        self.note('settle', self.results('Up'), now=NOW + 181)   # The forecast is still judged, the trade keeps its price.
        d = self.note('report', now=NOW + 181)[0]
        t = d['trades']['paper_prediction']
        self.assertEqual((d['forecasts']['judged'], t['settled'], t['wins'], t['closed_early'], 'chance_by_luck' in t), (1, 1, 0, 1, False))
        self.assertAlmostEqual(t['net'], a['ticket']['shares'] * .5 - 10, 3)

    def test_nothing_enters_late_or_changed(self):
        f = self.forecast()
        why = lambda out: (out[1], out[0]['missing'][0]['reason'])
        self.assertIn('too late', why(self.note('add', self.put('f.json', f), now=NOW + 180))[1])
        self.assertIn('changed after', why(self.note('add', self.put('f.json', dict(f, push=1))))[1])
        self.note('add', self.put('f.json', f))
        self.assertIn('already', why(self.note('add', self.put('f.json', f)))[1])
        a, _ = self.go(advise, [self.put('f.json', f), self.put('n.json', snapshot())])
        self.assertIn('too late', why(self.note('trade', self.put('a.json', a), now=NOW + 180))[1])

    def test_tampering_is_noticed(self):
        self.note('add', self.put('f.json', self.forecast()))
        self.note('add', self.put('p.json', self.perp_forecast()))
        whole = self.file.read_text()
        self.assertEqual(self.note('report')[1], 0)
        lines = whole.splitlines(True)
        for bad in (whole.replace('0.59', '0.60', 1), lines[1], lines[1] + lines[0], whole.replace('"seal"', '"sea"', 1), whole + 'x\n'):
            self.file.write_text(bad)
            d, code = self.note('report')
            self.assertEqual(code, 4)
            self.assertIn('line', d['missing'][0]['reason'])

    def test_overlapping_forecasts_count_once(self):
        for push in (1, 2, 0):
            _, code = self.note('add', self.put('f.json', self.forecast(push)))
            self.assertEqual(code, 0 if push == 1 else 4)
        self.note('settle', self.results('Up'), now=NOW + 181)
        f = self.note('report', now=NOW + 181)[0]['forecasts']
        self.assertEqual((f['judged'], f['overlapping'], f['skipped']), (1, 0, 0))

    def test_perp_trades(self):
        flat = [100.] * 61
        for change, how, net in (({}, 'time', 0), ({5: 98.5}, 'stop', -1), ({5: 102.}, 'target', 1.5)):
            self.file.unlink(missing_ok=True)
            f = self.perp_forecast(2)
            self.note('add', self.put('f.json', f))
            a, _ = self.go(advise, [self.put('f.json', f), self.put('n.json', perp_snapshot()), '--stop', 99, '--target', 101.5, '--risk', 20])
            self.note('trade', self.put('a.json', a))
            c = self.put('c.json', candles([change.get(i, v) for i, v in enumerate(flat)], first=int(NOW)))
            self.assertEqual(self.note('settle', c, now=NOW + 3700)[0]['added'], 2)
            z = [json.loads(x) for x in self.file.read_text().splitlines()][-1]['data']
            self.assertEqual(z['outcome'], how)
            self.assertAlmostEqual(z['net'], a['ticket']['size'] * (net - 100 * a['costs_bp'] / 1e4), 3)

    def test_the_stop_counts_first_and_holes_wait(self):
        t = dict(side='Long', stop=99., target=101.)
        self.assertEqual(journal.judge_perp([[0, 100., 102., 98., 100.]], t, None), ('stop', 99.))
        self.assertEqual(journal.judge_perp([[0, 100., 102., 98., 100.]], dict(side='Short', stop=101., target=99.), None), ('stop', 101.))
        self.note('add', self.put('f.json', self.perp_forecast()))
        c = candles([100.] * 61, first=int(NOW))
        del c['rows'][30]
        self.assertEqual(self.note('settle', self.put('c.json', c), now=NOW + 3700)[0], dict(schema='journal.settled/1', added=0, still_open=1))

    def test_verdict_words(self):
        self.assertIn('10 days', journal.verdict(50, 30, 4, None))
        self.assertIn('Loses', journal.verdict(50, 3000, 20, [-.2, -.01]))
        self.assertIn('Not enough', journal.verdict(50, 3000, 20, [.01, .2]))
        self.assertIn('No edge', journal.verdict(5000, 3000, 20, [-.01, .01]))
        self.assertIn('Repeat it', journal.verdict(5000, 3000, 20, [.01, .02]))


class Strategies(Desk):
    def walk(self, n=3000, seed=3, pull=0.):
        rng, x, out = random.Random(seed), 0., []
        for _ in range(n):
            x += rng.gauss(0, .001) - pull * x
            out.append(100 * math.exp(x))
        return out

    def check(self, closes, *args):
        return self.go(check, [self.put('c.json', candles(closes, 900, interval='15m', wick=.02)), *args])[0]

    def test_a_planted_edge_is_found_and_noise_is_not(self):
        rule = ['--long', 'bollinger < -1.5', '--short', 'bollinger > 1.5', '--hold', 8, '--cost-bp', 2]
        good, noise = self.check(self.walk(pull=.08), *rule)['study'], self.check(self.walk(), *rule)['study']
        self.assertGreater(good['mean'], 0)
        self.assertLess(good['chance_random_does_as_well'], .01)
        self.assertGreater(noise['chance_random_does_as_well'], .05)

    def test_no_look_ahead(self):
        closes = self.walk(1200)
        rows = candles(closes, 900, interval='15m')['rows']
        other = [list(r) for r in rows]
        for r in other[800:]:
            r[1:5] = [v * 3 for v in r[1:5]]
        c = lambda rs: dict(hold=5, step=900, stop=1., target=1., cost_bp=5, price=0, fee_rate=.02, atr=check.indicators(rs)['atr_bp'])
        ways = [(1, check.rules('rsi14 < 45', check.NAMES)), (-1, check.rules('rsi14 > 55', check.NAMES))]
        a, b = (check.run(rs, check.indicators(rs), ways, c(rs), 0, 800) for rs in (rows, other))
        self.assertTrue(a)
        self.assertEqual(a, b)
        first = rows[0][0]
        self.assertTrue(all((t - first) / 900 <= 799 for t, _, _ in a))
        self.assertTrue(all(y[0] - x[0] >= 5 * 900 for x, y in zip(a, a[1:])))   # One trade at a time.

    def test_numbers_by_hand(self):
        rows = [[i * 900, 100., 100., 100., 100., 1., 0.] for i in range(10)]
        rows[4] = [3600, 100., 103., 99.5, 102., 1., 0.]
        base = dict(hold=3, step=900, stop=0, target=0, cost_bp=10, price=0, fee_rate=.02, atr=[100.] * 10)
        self.assertAlmostEqual(check.result(rows, 4, 1, base), -10)               # Closes at 100 again.
        self.assertAlmostEqual(check.result(rows, 4, 1, dict(base, hold=1)), 190)
        self.assertAlmostEqual(check.result(rows, 4, 1, dict(base, target=2)), 190)
        self.assertAlmostEqual(check.result(rows, 4, 1, dict(base, target=2, stop=.5)), -60)   # Both touched, the stop counts.
        self.assertAlmostEqual(check.result(rows, 4, -1, dict(base, stop=1)), -110)
        self.assertAlmostEqual(check.result(rows, 4, 1, dict(base, hold=1, price=.52)), 1 - .52 - .02 * .48)
        self.assertAlmostEqual(check.result(rows, 5, 1, dict(base, hold=1, price=.52)), -.52 - .02 * .48)   # A tie loses.
        self.assertIsNone(check.result(rows, 8, 1, base))

    def test_the_sealed_part_stays_sealed(self):
        d = self.check(self.walk(600), '--long', 'rsi14 < 40')
        self.assertIn('not shown', d['sealed'])
        args = ['--long', 'rsi14 < 40', '--unseal', '--trials', self.home / 'trials.jsonl']
        d = self.check(self.walk(600), *args)
        self.assertIn('overlaps', self.check(self.walk(600), *args)['missing'][0]['reason'])
        self.assertIn('verdict', d['sealed'])

    def test_refusals(self):
        c = self.put('c.json', candles(self.walk(400), 900, interval='15m'))
        self.refused(check, [c, '--long', 'magic > 1'], 'unknown name')
        self.refused(check, [self.put('few.json', candles(self.walk(100), 900, interval='15m')), '--long', 'rsi14 < 30'], 'too few')
        holes = candles(self.walk(400), 900, interval='15m')
        del holes['rows'][50:60]
        self.refused(check, [self.put('h.json', holes), '--long', 'rsi14 < 30'], 'missing')


class Account(unittest.TestCase):
    KEY, SECRET = 'TESTKEY123', 'TESTSECRET456'
    SAFE = dict(ipRestrict=True, createTime=1, enableReading=True, enableFixReadOnly=True, enableWithdrawals=False, enableFutures=False, enableSpotAndMarginTrading=False)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        saved, account.HOME = account.HOME, Path(folder.name) / 'desk'
        self.addCleanup(lambda: setattr(account, 'HOME', saved))
        self.path = account.key_file('binance')

    def key(self, mode=0o600, text=None):
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text(text or f'# note\napi_key={self.KEY}\napi_secret={self.SECRET}\n')
        self.path.chmod(mode)

    def go(self, args, *routes):
        d, code, web = run(account, args, *routes)
        self.assertNotIn(self.KEY, json.dumps(d))
        self.assertNotIn(self.SECRET, json.dumps(d))
        return d, code, web

    def test_the_form(self):
        d, code, web = self.go(['setup'])
        self.assertEqual((code, d['created'], web.calls), (0, True, []))
        self.assertEqual((self.path.stat().st_mode & 0o777, self.path.parent.stat().st_mode & 0o777), (0o600, 0o700))
        self.key()
        self.assertFalse(self.go(['setup'])[0]['created'])
        self.assertIn(self.KEY, self.path.read_text())   # A filled form is left alone.

    def test_no_call_without_a_proper_key(self):
        self.assertEqual(self.go(['check'])[1:][0], 4)
        for mode, text, why in ((0o600, 'api_key=\napi_secret=\n', 'empty'), (0o600, 'api_key=a b\napi_secret=x\n', 'something else'), (0o644, None, 'other users')):
            if why == 'other users' and os.name != 'posix':
                continue
            self.key(mode, text)
            d, code, web = self.go(['positions'])
            self.assertEqual((code, web.calls), (4, []))
            self.assertIn(why, d['missing'][0]['reason'])

    def test_signature_and_positions(self):
        self.key()
        rows = [dict(symbol='BTCUSDT', positionAmt='-0.5', entryPrice='100', markPrice='90', unRealizedProfit='5', liquidationPrice='150'), dict(symbol='ETHUSDT', positionAmt='0', entryPrice='0', markPrice='1', unRealizedProfit='0', liquidationPrice='0')]
        shares = dict(positions=[dict(marketTopicTitle='BTC up or down', marketTitle='x', outcomeName='Up', shares='16', avgPrice='0.6', currentPrice='0.7', unrealizedPnl='1.6', endDate=int(NOW * 1000))])
        d, code, web = self.go(['positions'], ('apiRestrictions', '', self.SAFE), ('positionRisk', '', rows), ('wallet/list', '', dict(wallets=[dict(walletAddress='0xabc')])), ('position/list', '', shares))
        self.assertEqual((code, d['missing'], d['read']), (0, [], ['perp', 'prediction']))
        self.assertEqual([(r['kind'], r['side'], r['size']) for r in d['rows']], [('perp', 'Short', .5), ('prediction', 'Up', 16)])
        for url in web.calls:
            query, sign = urllib.parse.urlsplit(url).query.rsplit('&signature=', 1)
            self.assertEqual(sign, hmac.new(self.SECRET.encode(), query.encode(), hashlib.sha256).hexdigest())
            self.assertNotIn(self.SECRET, url)
            self.assertIn(f'timestamp={int(NOW * 1000)}', query)

    def test_a_key_that_can_act_is_refused(self):
        self.key()
        for right in ('enableWithdrawals', 'enableFutures', 'enableSpotAndMarginTrading', 'enableSomethingNew'):
            d, code, web = self.go(['positions'], ('apiRestrictions', '', dict(self.SAFE, **{right: True})), ('positionRisk', '', []))
            self.assertEqual((code, len(web.calls), d['rows']), (4, 1, []))
            self.assertIn(right, d['missing'][0]['reason'])
            d, code, _ = self.go(['check'], ('apiRestrictions', '', dict(self.SAFE, **{right: True})))
            self.assertEqual((code, d['key']['read_only'], d['key']['can_also']), (4, False, [right]))
        d, code, _ = self.go(['check'], ('apiRestrictions', '', self.SAFE))
        self.assertEqual((code, d['key']['read_only']), (0, True))

    def test_a_refused_part_does_not_hide_the_rest(self):
        self.key()
        d, code, _ = self.go(['positions'], ('apiRestrictions', '', self.SAFE), ('positionRisk', '', []), ('wallet/list', '', 401))
        self.assertEqual((code, d['read'], d['missing'][0]['field']), (0, ['perp'], 'prediction'))

    def test_only_reading_requests(self):
        code = (ROOT / 'skills/connect-exchange/scripts/account.py').read_text()
        self.assertNotRegex(code, r"method=|'(POST|PUT|DELETE)'|/order|/withdraw|/transfer|leverage\?")
        self.assertTrue(all('body' not in v or v['body']['type'] in ('clearinghouseState', 'userFills') for v in account.SOURCES.values()))

    def test_public_address(self):
        a = '0x' + 'a' * 40
        z = dict(time=int(NOW * 1000), assetPositions=[dict(position=dict(coin='ETH', szi='-2', entryPx='10', positionValue='18', unrealizedPnl='2', liquidationPx=None))])
        d, code, _ = self.go(['positions', '--venue', 'hyperliquid', '--address', a], ('/info', 'clearinghouseState', z))
        self.assertEqual((code, d['rows'][0]['side'], d['rows'][0]['price'], d['not_published']), (0, 'Short', 9, ['prediction']))
        for bad in ([], ['--address', '0x1'], ['--address', '0x' + '/' * 40]):
            d, code, web = self.go(['positions', '--venue', 'hyperliquid', *bad])
            self.assertEqual((code, web.calls), (4, []))


class Feed(Web):
    """Answers with raw text instead of JSON."""

    def __call__(self, request, timeout):
        out = super().__call__(request, timeout)
        text = json.loads(out.read())
        fresh = io.BytesIO(text.encode())
        fresh.headers = out.headers
        return fresh


class News(unittest.TestCase):
    def item(self, title, link, hours=1):
        when = brief.time.strftime('%a, %d %b %Y %H:%M:%S +0000', brief.time.gmtime(NOW - hours * 3600))
        return f'<item><title>{title}</title><link>{link}</link><pubDate>{when}</pubDate></item>'

    def read(self, *routes, args=()):
        web, text = Feed(*routes), io.StringIO()
        with contextlib.redirect_stdout(text):
            code = brief.main(list(args), brief.Reader(web, lambda: NOW))
        return json.loads(text.getvalue()), code

    def test_headlines(self):
        fed = ''.join([self.item('Board publishes minutes', 'https://www.federalreserve.gov/a', 2), self.item('Rates unchanged', 'https://www.federalreserve.gov/b', 5), self.item('Elsewhere', 'https://evil.example/x'),
                       self.item('Old', 'https://www.federalreserve.gov/c', 30), self.item('Tomorrow', 'https://www.federalreserve.gov/d', -5)])
        coin = self.item('Bitcoin climbs', 'https://cointelegraph.com/n?utm_source=rss', 8) + self.item('Rates unchanged', 'https://cointelegraph.com/m', 9)
        d, code = self.read(('federalreserve', '', f'<rss>{fed}</rss>'), ('cointelegraph', '', f'<rss>{coin}</rss>'))
        self.assertEqual((code, [h['title'] for h in d['headlines']], [h['about'] for h in d['headlines']]), (0, ['Bitcoin climbs', 'Rates unchanged', 'Board publishes minutes'], ['coin', 'macro', 'other']))
        self.assertEqual(d['headlines'][0]['url'], 'https://cointelegraph.com/n')
        self.assertEqual((d['read'], len(d['missing'])), (dict(fed=2, cointelegraph=2), 4))

    def test_hostile_feeds(self):
        bomb = '<!DOCTYPE x [<!ENTITY a "aaaa">]><rss><item><title>&a;</title></item></rss>'
        for body in (bomb, 'not a feed', '<rss></rss>'):
            d, code = self.read(('federalreserve', '', body))
            self.assertEqual((code, d['headlines']), (4, []))

    def test_words_are_matched_whole(self):
        for title, about in (('Ether rises', 'other'), ('BTC falls', 'coin'), ('Embittered warden', 'other'), ('Oil jumps', 'macro'), ('New ETF filed', 'crypto')):
            self.assertEqual(brief.relevance(title, 'BTC'), about)


class Stream(unittest.TestCase):
    def test_pace_and_end(self):
        now, text = [1000.], io.StringIO()
        pause = lambda s: now.__setitem__(0, now[0] + s)

        def take():
            now[0] += 1.5
            return dict(n=1), False
        with contextlib.redirect_stdout(text):
            self.assertEqual(perp.stream(take, 5, 21, lambda: now[0], pause), 0)
        self.assertEqual((len(text.getvalue().splitlines()), now[0]), (5, 1021.5))   # At 0, 5, 10, 15 and 20 seconds.
        with contextlib.redirect_stdout(text):
            self.assertEqual(perp.stream(lambda: (dict(n=1), True), 5, 21, lambda: now[0], pause), 3)

    def test_a_venue_that_says_stop_ends_the_watch(self):
        web, text = Web(('fapi', '', 429), ('api.binance', '', 429)), io.StringIO()
        with contextlib.redirect_stdout(text):
            self.assertEqual(perp.main(['watch'], perp.Reader(web, lambda: NOW)), 3)
        self.assertEqual(len(text.getvalue().splitlines()), 1)

    def test_long_histories_are_read_in_pages(self):
        rows = [[int((NOW - 60 * (2500 - i)) * 1000), '1', '1', '1', str(i), '10', 0, '0', 0, '6', '0', '0'] for i in range(2500)]

        class Paged(Web):
            def __call__(self, request, timeout):
                q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(request.full_url).query))
                self.routes = [('klines', '', [r for r in rows if r[0] <= int(q['endTime'])][-int(q['limit']):])]
                return super().__call__(request, timeout)
        web, text = Paged(), io.StringIO()
        with contextlib.redirect_stdout(text):
            code = perp.main(['candles', '--limit', '2200'], perp.Reader(web, lambda: NOW))
        got = json.loads(text.getvalue())
        self.assertEqual((code, len(got['rows']), got['gaps'], len(web.calls), got['rows'][-1][4]), (0, 2200, 0, 3, 2499))


if __name__ == '__main__':
    unittest.main()
