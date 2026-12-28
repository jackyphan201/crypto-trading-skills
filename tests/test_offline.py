import unittest
from test_skills import ROOT, load

reg = load(ROOT/'skills/market-regime/scripts/regime.py')
ex = load(ROOT/'skills/execution-analysis/scripts/replay.py')


def scenario():
    def tick(t):
        def book(token):
            return dict(token=token, ts=t-.1, sent=t-.05, received=t, asks=[[.5,50]], bids=[[.48,50]])
        return dict(start=600, expiry=900, market=1, target=100, sync_version=1, observed=t,
                    books=dict(Up=book('U'),Down=book('D')))
    return dict(start=600, cut=840, lag=2, side='Up', limit=.51, budget=10, model='min', rate=.02,
                rows=[tick(t) for t in (839.8,840.1,842,842.4,843)])


class Regime(unittest.TestCase):
    def setUp(self):
        self.data = dict(asof=18000, interval=300, window=12, bars=[[i*300,i*300,100+i] for i in range(61)])

    def test_late_correction(self):
        x = reg.describe(self.data)
        self.assertEqual(x['regime'],'TREND_UP')
        self.data['bars'].extend([[18000,18001,1],[18300,18300,10000]])
        self.assertEqual(reg.describe(self.data),x)

    def test_shock(self):
        self.data['bars'][-1][-1] = 50
        self.assertEqual(reg.describe(self.data)['regime'],'SHOCK')

    def test_flat_reference(self):
        for b in self.data['bars']:
            b[-1] = 100
        self.assertEqual(reg.describe(self.data)['regime'],'FLAT')
        self.data['bars'][-1][-1] = 101
        self.assertEqual(reg.describe(self.data)['regime'],'UNKNOWN')

    def test_range(self):
        for i,b in enumerate(self.data['bars']):
            b[-1] = 100+i%2
        self.assertEqual(reg.describe(self.data)['regime'],'RANGE')

    def test_missing_and_stale(self):
        for field,value in [('asof',18300),('window',13),('interval',301)]:
            with self.assertRaises(reg.Missing):
                reg.describe(dict(self.data,**{field:value}))


class Replay(unittest.TestCase):
    def test_first_eligible(self):
        x = ex.replay(scenario())
        self.assertEqual(x['status'],'PAPER_FILL')
        self.assertAlmostEqual(x['elapsed'],2.4)
        self.assertEqual(x['arrival']['fill']['breakeven'],.51)
        self.assertEqual(x['decision']['observed'],839.8)

    def test_cannot_cherry_pick(self):
        d = scenario()
        d['rows'][3]['books']['Up']['asks'] = [[.5,1]]
        self.assertEqual(ex.replay(d)['reason'],'arrival DEPTH_LIMIT')

    def test_mismatch(self):
        for k,v in [('target',101),('market',2),('sync_version',0)]:
            d = scenario()
            d['rows'][3][k] = v
            with self.assertRaises(ex.Missing):
                ex.replay(d)

    def test_synchronization(self):
        for k,v in [('token','X'),('ts',839.1),('received',840.2),('sent',841)]:
            d = scenario()
            d['rows'][0]['books']['Down'][k] = v
            with self.assertRaises(ex.Missing):
                ex.replay(d)

    def test_impact_spread_and_limit(self):
        for asks,reason in [([[.5,1],[.55,100]],'IMPACT'),([[.55,100]],'SPREAD'),([[.52,100]],'DEPTH_LIMIT')]:
            d = scenario()
            d['rows'][0]['books']['Up']['asks'] = asks
            if reason=='IMPACT':
                d['limit']=.56
            self.assertEqual(ex.replay(d)['reason'],'decision '+reason)

    def test_no_arrival(self):
        with self.assertRaises(ex.Missing):
            ex.replay(dict(scenario(), lag=5))


risk = load(ROOT/'skills/risk-manager/scripts/risk.py')
audit = load(ROOT/'skills/trade-review/scripts/review.py')


class Risk(unittest.TestCase):
    def setUp(self):
        self.d = dict(opening=100000,losses=500,single_cap=1500,day_cap=3000,open_cap=4000,
                      request=2000,positions=[['open-A',1300]])

    def test_caps(self):
        self.assertEqual(risk.assess(self.d)['allowed_cents'],1200)
        for k,v,allowed in [('opening',1900,100),('day_cap',1000,0),('single_cap',0,0),
                            ('open_cap',1350,50),('request',50,50)]:
            self.assertEqual(risk.assess(dict(self.d,**{k:v}))['allowed_cents'],allowed)

    def test_malformed(self):
        for d in [dict(self.d,positions=self.d['positions']*2), dict(self.d,request=True),
                  dict(self.d,single_cap=-1),dict(self.d,request=1.1)]:
            with self.assertRaises(risk.Missing):
                risk.assess(d)


class Review(unittest.TestCase):
    def setUp(self):
        self.r = dict(id='1',side='Up',p=.8,benchmark=.5,cut=840,expiry=900,settled=901,
                      result='Up',execution=ex.replay(scenario()))

    def test_joint(self):
        d = scenario()
        for row in d['rows']:
            row['market'] = 2
        d['limit'] = .4
        skip = dict(self.r,id='2',result='Down',execution=ex.replay(d))
        pending = dict(self.r,id='3',settled=1000)
        out = audit.review(dict(asof=910,cases=[self.r,skip,pending]))
        self.assertEqual((out['pending'],out['skips'],out['fills']),(1,1,1))
        self.assertEqual(out['coverage'],.5)
        self.assertAlmostEqual(out['brier'],.34)
        self.assertEqual(out['benchmark_brier'],.25)
        self.assertGreater(out['net'],0)

    def test_losing_debit(self):
        out = audit.review(dict(asof=910,cases=[dict(self.r,result='Down')]))
        self.assertEqual(out['net'],-out['spent'])

    def test_no_result(self):
        out = audit.review(dict(asof=900,cases=[self.r]))
        for field in ('net','accuracy','coverage','brier'):
            self.assertIsNone(out[field])

    def test_reject_bad_join(self):
        for cases in [[self.r,self.r],[dict(self.r,side='Down')],[dict(self.r,settled=899)],
                      [dict(self.r,id='other')]]:
            with self.assertRaises(audit.Missing):
                audit.review(dict(asof=910,cases=cases))

    def test_tampering(self):
        self.r['execution']['arrival']['fill']['spent'] = 1
        with self.assertRaises(audit.Missing):
            audit.review(dict(asof=910,cases=[self.r]))

    def test_inflated_budget(self):
        self.r['execution']['budget'] = 1000
        with self.assertRaises(audit.Missing):
            audit.review(dict(asof=910,cases=[self.r]))

    def test_future_book_before_batch_complete(self):
        d = scenario()
        b = d['rows'][3]['books']['Down']
        b.update(sent=842,received=842.1,ts=842.3)
        with self.assertRaises(ex.Missing):
            ex.replay(d)
