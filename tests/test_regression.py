"""Offline review reproductions, prompt contracts and distribution smoke tests."""
import contextlib
import io
import json
import math
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from test_skills import ROOT, NOW, load, build, prediction
from test_desk import Desk, advise, snapshot, perp_snapshot, watch, signals, check, forecast, journal

lab = load(ROOT / 'skills/decision-lab/scripts/lab.py')
sample = (ROOT / 'skills/decision-lab/assets/demo.csv').read_text()


class Review(Desk):
    def advise(self, snap, f=None, at=NOW):
        return self.go(advise, [self.put('f', f or self.forecast()), self.put('s', snap)], at)[0]

    def test_01_rounded_fee(self):
        fee = dict(model='quadratic', rate=.07, rounding='cent')
        for step in (1, .01, .0001):
            for ask in (.01, .5, .62, .99):
                for budget in (.01, 1, 5.175, 10):
                    result = prediction.cost([[ask, 1000]], budget, dict(fee, size_step=step))
                    if result:
                        q = result['shares']
                        self.assertLessEqual(result['spent'], budget)
                        self.assertLessEqual(q * ask + result['fee'], budget + 1e-10)
                        self.assertAlmostEqual(q / step, round(q / step), 6)
                        self.assertAlmostEqual(result['fee'], math.ceil(q*.07*ask*(1-ask)*100-1e-10)/100)
        self.assertLessEqual(prediction.cost([[.62, 100]], 10, fee)['spent'], 10)

    def test_02_flat_and_warmup(self):
        rows = [[i*60, 100, 100, 100, 100, 1] for i in range(601)]
        data = check.indicators(rows)
        for k in ('rsi14', 'stoch_rsi', 'channel20'):
            self.assertIsNone(data[k][-1])
        self.assertIsNone(data['ema200'][599])
        self.assertEqual(data['ema200'][600], 0)
        self.assertEqual(signals.trend(dict(rows=rows[:100], interval='1m'))['state'], 'unknown')

    def test_breakout_excludes_current_high(self):
        rows = [[i*60, 100, 101, 100, 100, 1] for i in range(60)]
        d = check.indicators(rows + [[3600, 100, 105, 100, 102, 1]])
        self.assertEqual(d['prior_high20'][-1], 101)
        self.assertEqual(d['breakout20'][-1], 1)
        self.assertAlmostEqual(d['ewma_bp'][-1], 1e4*math.sqrt(.06)*math.log(1.02))

    def test_03_conflict_free_text_and_reused_paths(self):
        s = self.go(signals, [self.put('p', perp_snapshot())])[0]
        for conflict, pro, con in [(True, 'pressure.flow_5m', 'pressure.basis_bp'), (False, 'ok', 'no'),
                                   (False, 'pressure.flow_5m', 'pressure.flow_5m')]:
            with self.assertRaises(forecast.Missing):
                forecast.forecast(dict(s, in_conflict=conflict), 1, [pro], [con], ['price < 95'], 5, NOW)

    def test_04_first_skip_locks_session(self):
        log = journal.Journal(self.home / 'journal', clock=lambda: NOW+2)
        journal.add(log, self.forecast(0))
        with self.assertRaises(journal.Missing):
            journal.add(log, self.forecast(1, snapshot(now=NOW+1, left=179), NOW+1))
        self.assertEqual(len(log.rows), 1)

    def test_05_clock_and_missing_cancel_independent(self):
        snap = snapshot(left=34)
        f = self.forecast(snap=snap)
        d = self.advise(snap, f, NOW+14)
        self.assertEqual((d['seconds_left'], d['verdict'], d['good_for_s']), (20, 'SKIP', 0))
        self.assertEqual(self.advise(dict(snapshot(), price=None))['verdict'], 'SKIP')
        self.assertEqual(self.advise(dict(snap, price=None), f, NOW+14)['verdict'], 'SKIP')
        self.assertEqual(self.advise(snap, f)['good_for_s'], 4)

    def test_06_expired_at_processing(self):
        d = self.advise(snapshot())
        events = []
        watch.follow([json.dumps(snapshot())], d['watch'], 'prediction', d['market'], [], NOW+180,
                     clock=lambda: NOW+185, tell=lambda msg, **kw: events.append(json.loads(msg)))
        self.assertEqual(events[0]['event'], 'SESSION_OVER')
        self.assertNotIn('fill', events[0])

    def test_07_no_future_close(self):
        log = journal.Journal(self.home/'log', clock=lambda: NOW)
        f = self.perp_forecast(horizon=5.5)
        journal.add(log, f)
        log.clock = lambda: NOW+400
        for future in (50, 150):
            rows = [[NOW+i*60,100,150,50,future if i == 5 else 100,1] for i in range(6)]
            self.assertEqual(journal.settle(log, dict(schema='perp.candles/1', interval='1m',
                                                     symbol='BTC', venue='binance', rows=rows)), (0, 1))

    def test_08_wait_cannot_become_entry_on_same_depth(self):
        f = self.perp_forecast()
        d = perp_snapshot(notional=1000)
        verdict, _, _, plan = advise.perp(f, d, .02, 99, 102, 100, 0)
        self.assertEqual(verdict, 'WAIT')
        plan['model'] = f
        self.assertEqual(watch.entry(plan, 'perp', d)[0], 'thin')
        self.assertEqual(watch.entry(plan, 'perp', perp_snapshot(notional=11000))[0], 'ENTRY')
        for broken in (dict(d, funding={}), dict(d, order=dict(d['order'], sell=None))):
            self.assertNotEqual(watch.entry(plan, 'perp', broken)[0], 'ENTRY')

    def test_09_single_window(self):
        rows = [[i*60,100,101,99,100,1] for i in range(300)]
        for hold, expected in ((210,0), (209,1), (208,1)):
            c = dict(hold=hold, step=60, price=0, atr=[1]*300, stop=0, target=0, cost_bp=12)
            found = check.run(rows, {'close':[100]*300}, [(1,[('close','>',0)])], c, 0, 210)
            self.assertEqual(check.judge(rows, found, c, 0, 210)['trades'], expected)

    def test_wrong_market_and_version(self):
        for patch in [dict(venue='wrong'), dict(asset='ETH'), dict(frame='1h'), dict(schema='prediction.snapshot/2')]:
            self.assertIsNone(self.advise(dict(snapshot(), **patch))['verdict'])
        self.assertFalse(self.advise(snapshot(), dict(self.forecast(), tested=True))['tested'])

    def test_average_contract_has_no_terminal_formula(self):
        snap = snapshot(path=[[NOW-i,100+i/100] for i in reversed(range(70))])
        snap['market']['settles_on']['method'] = 'average of the last 60 s'
        self.assertIsNone(signals.session(snap, [])['formula_up'])

    def test_expired_or_duplicate_paper_fill(self):
        f = self.forecast()
        d = self.advise(snapshot(), f)
        j = journal.Journal(self.home/'log', clock=lambda: NOW)
        journal.add(j, f)
        j.clock = lambda: NOW+10
        with self.assertRaises(journal.Missing):
            journal.trade(j, d, None, None, False)
        j.clock = lambda: NOW+1
        journal.trade(j, d, None, None, False)
        with self.assertRaises(journal.Missing):
            journal.trade(j, d, None, None, False)

    def test_aligned_expiry_is_explicit(self):
        d = self.go(signals, [self.put('p', perp_snapshot())])[0]
        args = [self.put('s', d), '--push', 0, '--for', 'skip', '--horizon', 5]
        self.assertEqual(self.go(forecast, args, NOW+20)[0]['expiry'], NOW+320)
        self.assertEqual(self.go(forecast, args+['--minute-close'], NOW+20)[0]['expiry'], NOW+360)

    def test_missing_proxy_and_closed_market(self):
        for patch in [dict(target_from='previous'), dict(open=False)]:
            d = snapshot()
            d['market'].update(patch)
            self.assertEqual(self.advise(d)['verdict'], 'SKIP')

    def test_duplicate_candle_conflict(self):
        d = dict(schema='perp.candles/1', interval='1m', symbol='BTC', venue='demo', rows=[[0,100],[0,101]])
        with self.assertRaisesRegex(check.Missing, 'conflicting'):
            check.merge([self.put('dup', d)])


class Lessons(unittest.TestCase):
    def test_lesson_and_delay(self):
        self.assertEqual(lab.lesson(.62,.0076,2,10)['breakeven'], .6276)
        self.assertEqual(lab.lesson(.62,.0076,10,10)['status'], 'EXPIRED')

    def test_own_vs_common(self):
        d = lab.audit(io.StringIO(sample))
        a = d['models']['A']['own']
        self.assertEqual((a['scored'],a['fills'],a['net']), (3,2,-.2356))
        self.assertEqual(d['common_sessions'], ['S1'])
        self.assertEqual(lab.audit(io.StringIO(sample),3,2)['models']['B']['own']['net'], -.416)
        self.assertEqual(lab.audit(io.StringIO(sample),3,2,['S1'])['models']['A']['own']['net'], .3648)

    def test_no_fill_is_unknown(self):
        d = lab.audit(io.StringIO(sample),60)
        self.assertIsNone(d['models']['A']['own']['net'])
        self.assertIsNone(d['models']['A']['common']['accuracy'])

    def test_data_quality(self):
        for bad in (sample+sample.splitlines()[1], sample.replace('0.62','nan'), sample.replace('S1,B','S1,A'),
                    sample.replace('Up,0.49','Down,0.49'), sample.replace('100,102','100,99')):
            with self.assertRaises(lab.Missing):
                lab.audit(io.StringIO(bad))

    def test_portable_offline_zip(self):
        with tempfile.TemporaryDirectory() as temp:
            import shutil
            dest = Path(temp)
            for folder in ['skills','standard','core','docs']:
                shutil.copytree(ROOT/folder, dest/folder)
            shutil.copyfile(ROOT/'LICENSE', dest/'LICENSE')
            with unittest.mock.patch.object(build, 'ROOT', dest), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(build.main(['--zip','--offline']), 0)
            with zipfile.ZipFile(dest/'dist/offline/decision-lab.zip') as archive:
                self.assertEqual(len(archive.namelist()),5)
                self.assertIn('decision-lab/scripts/edge.py',archive.namelist())
                archive.extractall(dest/'clean path')
            cwd = dest/'clean path/decision-lab'
            result = subprocess.check_output([sys.executable, 'scripts/lab.py', 'audit', 'assets/demo.csv'], cwd=cwd)
            self.assertEqual(json.loads(result)['common_sessions'], ['S1'])

    def test_agent_routes_and_prompt_depths(self):
        for name in ['AGENTS.md', 'GEMINI.md', 'CLAUDE.md']:
            self.assertIn('decision-lab', (ROOT/name).read_text())
        for folder in (ROOT/'skills').iterdir():
            if folder.is_dir() and folder.name != 'decision-lab':
                text = (folder/'SKILL.md').read_text()
                for mode in ['Beginner','Analyst','Researcher']:
                    self.assertIn('**'+mode+'**', text)
