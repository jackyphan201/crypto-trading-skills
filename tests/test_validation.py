import math
import random
import unittest
from test_skills import ROOT, load

v = load(ROOT / 'skills/strategy-check/scripts/validate.py')


class QuantValidation(unittest.TestCase):
    def setUp(self):
        rng = random.Random(18)
        self.x = [rng.gauss(0,2) for _ in range(320)]
        self.t = list(range(len(self.x)))

    def test_positive_stationary(self):
        d = v.fit_garch(self.x)
        self.assertGreater(d['omega'], 0)
        self.assertLess(d['alpha']+d['beta'], 1)
        self.assertGreaterEqual(min(d['alpha'],d['beta']),0)
        h = sum(x*x for x in self.x)/len(self.x)
        for x in self.x:
            h = d['omega']+d['alpha']*x*x+d['beta']*h
        self.assertAlmostEqual(h,d['next_variance'])

    def test_future_mutation_does_not_change_predictions(self):
        f,s = v.walk(self.t,self.x,120,50,150)
        _,z = v.walk(self.t,self.x[:205]+[900.]*115,120,50,150)
        self.assertEqual(s[:55], z[:55])
        self.assertEqual(s[55]['variance'], z[55]['variance'])
        self.assertNotEqual(s[56]['variance'], z[56]['variance'])
        self.assertEqual([a['t'] for a in s],self.t[150:])
        self.assertTrue(all(k['train_end']<k['test_from'] for k in f))
        self.assertEqual(f[-1]['n'],20)

    def test_bad_input(self):
        for x in [[0.]*300,[math.nan]*300]:
            with self.assertRaises(v.Missing):
                v.fit_garch(x)
        with self.assertRaises(v.Missing):
            v.walk([0]+self.t[:-1],self.x,110,40,120)
        with self.assertRaises(v.Missing):
            v.reality([{'a':1},{'b':1}],200,1)

    def test_joint_draws_and_centering(self):
        panel = [dict(x=i%2-0.4) for i in range(60)]
        r = v.reality(panel,399,2)
        self.assertEqual(r['p'],v.reality([dict(x=k['x'],y=k['x']) for k in panel],399,2)['p'])
        self.assertAlmostEqual(r['statistic'],math.sqrt(60)*.1)
        self.assertEqual(v.reality([dict(a=0)]*40,199)['p'],1)
        self.assertEqual(v.reality([dict(a=1,b=-1)]*40,199)['p'],.005)

    def test_grouping(self):
        _,s = v.walk(self.t,self.x,120,50,150)
        d = v.summarize(s,12,199,2)
        self.assertEqual((d['excluded_tail'],d['reality']['n']),(2,14))
        self.assertTrue(d['reality']['exploratory'])
