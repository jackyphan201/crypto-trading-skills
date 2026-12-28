import unittest
from test_desk import Desk, snapshot, advise, watch
from test_skills import ROOT, load

edge = load(ROOT/'skills/decision-lab/scripts/edge.py')


def history():
    return [dict(id=i,decision=2*i,settled=2*i+1,p=.82,won=i<24) for i in range(30)]


def example():
    book = dict(id=99,side='Up',asks=[[.70,100]],bids=[[.68,100]],observed=99)
    return dict(id=99,side='Up',p=.82,history=history(),book=book,arrival_book=dict(book,observed=102),
                decision=100,arrival=102,expiry=160,budget=10,rate=.02,slip=.01,margin=.02)


class Research(unittest.TestCase):
    def test_calibrated_ev(self):
        out=edge.run(example())
        self.assertEqual(out['verdict'],'PAPER_FILL')
        self.assertAlmostEqual(out['calibration']['probability'],.8125)
        self.assertAlmostEqual(out['arrival_check']['ev']['ev_per_share'],.0883)
        self.assertLessEqual(out['arrival_check']['fill']['spent'],10)

    def test_no_future_or_duplicate(self):
        for change in (dict(settled=100),dict(id='1'),dict(id=99),dict(won='True'),dict(p=2)):
            d=example()
            d['history'][0].update(change)
            with self.assertRaises(edge.Missing):
                edge.run(d)

    def test_unknown(self):
        self.assertEqual(edge.run(dict(example(),p=.9))['reason'],'INSUFFICIENT_CALIBRATION')
        self.assertEqual(edge.run(dict(example(),history=history()[:-1]))['verdict'],'SKIP')
        self.assertEqual(edge.run(dict(example(),arrival_book=None))['verdict'],'WAIT')

    def test_no_profitable_fill(self):
        for p,c,code in [(1,1,'PAYOUT_LIMIT'),(.7,.7,'NO_EDGE'),(.99,1.01,'PAYOUT_LIMIT')]:
            self.assertEqual(edge.economics(p,1,c,0)['blocked'],code)

    def test_arrival_rejection(self):
        for patch in [dict(observed=111),dict(bids=[]),dict(asks=[[.81,100]]),dict(bids=[[.71,100]]),
                      dict(asks=[[.7,.1],[.75,100]]),dict(asks=[[.7,.1]]),dict(bids=[[.60,90]])]:
            d=example()
            d['arrival_book'].update(patch)
            self.assertEqual(edge.run(d)['verdict'],'SKIP',patch)

    def test_decision_never_uses_future_book(self):
        d=example()
        d['book']['observed']=101
        self.assertEqual(edge.run(d)['reason'],'STALE_OR_MISSING')
        d=example()
        d['arrival_book']['id']=100
        with self.assertRaises(edge.Missing):
            edge.run(d)

    def test_limit_depth(self):
        d=example()
        d['arrival_book']['asks']=[[.70,13],[.85,20]]
        self.assertEqual(edge.run(d)['arrival_check']['liquidity']['blocked'],'DEPTH_LIMIT')


class Integration(Desk):
    def test_watch_blocks_spread(self):
        snap=snapshot()
        a,_=self.go(advise,[self.put('f',self.forecast()),self.put('s',snap)])
        self.assertGreater(a['economics']['expected_net'],0)
        self.assertNotEqual(watch.entry(a['watch'],'prediction',snapshot(bid=.40))[0],'ENTRY')

    def test_calibration_route(self):
        f=self.forecast()
        prior=dict(schema='calibration/1',venue='binance',coin='BTC',frame='5m',rows=history())
        for r in prior['rows']:
            r.update(p=f['chance'][f['leans']],id='old'+str(r['id']))
        args=[self.put('f',f),self.put('s',snapshot()),'--calibration',self.put('h',prior)]
        result,code=self.go(advise,args)
        self.assertEqual(code,0)
        self.assertEqual(result['calibration']['n'],30)
        prior['rows'].pop()
        args[-1]=self.put('h',prior)
        self.assertEqual(self.go(advise,args)[0]['verdict'],'SKIP')
