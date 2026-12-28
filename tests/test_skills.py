"""Offline tests. Every answer of a venue is made up here, so no market data is stored in the repository."""
import ast, contextlib, importlib.util, io, json, re, shlex, sys, tempfile, unittest, unittest.mock, urllib.error, zipfile
from email.message import Message
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NOW = 1_800_000_120.0   # 2027-01-15 08:02:00 UTC, two minutes into a 5m and a 15m session.
START = 1_800_000_000


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sys.dont_write_bytecode = True
perp = load(ROOT / 'skills/perp-market-data/scripts/perp.py')
prediction = load(ROOT / 'skills/prediction-market-data/scripts/prediction.py')
build = load(ROOT / 'tools/build.py')
REG = build.registry()


class Web:
    """Stands in for the network. Routes are (part of the URL, part of the body, answer)."""

    def __init__(self, *routes):
        self.routes, self.calls = list(routes), []

    def __call__(self, request, timeout):
        body = (request.data or b'').decode()
        self.calls.append(request.full_url)
        for url, part, answer in self.routes:
            if url in request.full_url and part in body:
                headers = Message()
                if isinstance(answer, tuple):
                    answer, extra = answer
                    for k, v in extra.items():
                        headers[k] = v
                if isinstance(answer, int):
                    raise urllib.error.HTTPError(request.full_url, answer, 'no', headers, io.BytesIO())
                out = io.BytesIO(json.dumps(answer).encode())
                out.headers = headers
                return out
        raise urllib.error.HTTPError(request.full_url, 404, 'no', Message(), io.BytesIO())


def run(module, args, *routes):
    web, text = Web(*routes), io.StringIO()
    with contextlib.redirect_stdout(text):
        code = module.main(args, module.Reader(web, lambda: NOW))
    return json.loads(text.getvalue()), code, web


def candles(last_open=NOW - 60, n=17):
    """Close goes up by 1 each minute, volume 10, taker buys 6."""
    return [[int((last_open - 60 * (n - 1 - i)) * 1000), '1', '1', '1', str(100 + i), '10', 0, '0', 0, '6', '0', '0'] for i in range(n)]


def binance_perp(**change):
    ms = int(NOW * 1000)
    r = dict(
        mark=dict(markPrice='101', indexPrice='100', lastFundingRate='0.0001', nextFundingTime=ms + 1000, time=ms - 1000),
        funding=[dict(fundingTime=ms - 32400000, fundingRate='0.0001'), dict(fundingTime=ms - 3600000, fundingRate='0.0002')],
        oi=dict(openInterest='50', time=ms - 1000),
        history=[dict(sumOpenInterest=str(100 + i), timestamp=ms - 300000 * (12 - i)) for i in range(13)],
        book=dict(E=ms - 500, bids=[['99', '3'], ['98', '1']], asks=[['101', '1'], ['102', '9']]),
        spot=dict(bids=[['99.5', '1']], asks=[['100.5', '1']]), candles=candles())
    r.update(change)
    return [('premiumIndex', '', r['mark']), ('fundingRate', '', r['funding']), ('openInterestHist', '', r['history']), ('openInterest?', '', r['oi']),
            ('fapi/v1/depth', '', r['book']), ('api/v3/depth', '', r['spot']), ('klines', '', r['candles'])]


class Perp(unittest.TestCase):
    def test_snapshot_numbers(self):
        d, code, web = run(perp, ['snapshot', '--notional', '305'], *binance_perp())
        self.assertEqual((code, d['missing']), (0, []))
        self.assertEqual(d['price'], dict(mark=101, index=100, mark_index_bp=100, mid=100, spot_mid=100, basis_bp=0))
        self.assertEqual((d['funding']['interval_h'], d['funding']['per_day_pct']), (8, .03))
        self.assertEqual((d['open_interest']['usd'], d['open_interest']['change_1h_pct']), (5050, 12))
        self.assertEqual(d['book']['imbalance_20'], round((4 - 10) / 14, 4))
        # 101 USD buys 1 coin at 101, the other 204 USD buy 2 coins at 102.
        self.assertEqual(d['order']['buy'], dict(price=round(305 / 3, 6), impact_bp=166.67))
        self.assertEqual(d['order']['sell']['price'], round(305 / (3 + 8 / 98), 6))
        self.assertEqual(d['momentum']['flow_5m'], .2)
        self.assertEqual(d['momentum']['last_close'], 116)
        self.assertEqual(d['momentum']['ret_5m_bp'], round(1e4 * (116 / 111 - 1), 2))
        self.assertLessEqual(len(web.calls), 8)

    def test_open_candle_is_ignored(self):
        rows = candles(NOW - 60) + [[int(NOW * 1000), '1', '1', '1', '999', '10', 0, '0', 0, '6', '0', '0']]
        d, _, _ = run(perp, ['snapshot'], *binance_perp(candles=rows))
        self.assertEqual(d['momentum']['last_close'], 116)

    def test_old_or_broken_values_leave_a_gap(self):
        ms = int(NOW * 1000)
        old = dict(E=ms - 7000, bids=[['99', '3']], asks=[['101', '1']])
        crossed = dict(E=ms, bids=[['102', '3']], asks=[['101', '1']])
        future = dict(E=ms + 60000, bids=[['99', '3']], asks=[['101', '1']])
        for book, why in ((old, 'stale'), (crossed, 'crossed'), (future, 'future')):
            d, code, _ = run(perp, ['snapshot'], *binance_perp(book=book))
            self.assertEqual((code, d['book'], d['price']['mid'], d['order']), (0, None, None, None))
            self.assertIn(why, d['missing'][0]['reason'])
        hole = candles()
        del hole[8]
        for rows, why in ((candles(NOW - 180), 'stale'), (hole, 'hole')):
            d, _, _ = run(perp, ['snapshot'], *binance_perp(candles=rows))
            self.assertIsNone(d['momentum'])
            self.assertIn(why, d['missing'][0]['reason'])

    def test_thin_book_gives_no_fill(self):
        d, _, _ = run(perp, ['snapshot', '--notional', '5000'], *binance_perp())
        self.assertEqual((d['order']['buy'], d['order']['sell']), (None, None))

    def test_hyperliquid(self):
        ms = int(NOW * 1000)
        ctx = [dict(universe=[dict(name='ETH'), dict(name='BTC')]), [{}, dict(markPx='101', oraclePx='100', funding='0.00001', openInterest='7')]]
        book = dict(time=ms, levels=[[dict(px='99', sz='1')], [dict(px='101', sz='1')]])
        bars = [dict(t=v[0], o='1', h='1', l='1', c=v[4], v='10') for v in candles()]
        routes = [('/info', 'metaAndAssetCtxs', ctx), ('/info', 'l2Book', book), ('/info', 'candleSnapshot', bars)]
        d, code, _ = run(perp, ['snapshot', '--venue', 'hyperliquid', '--notional', '50'], *routes)
        self.assertEqual((code, d['missing'], d['price']['mark'], d['price']['mid']), (0, [], 101, 100))
        self.assertEqual((d['funding']['per_day_pct'], d['open_interest']['usd'], d['momentum']['flow_5m']), (.024, 707, None))
        self.assertIn('momentum.flow_5m', d['not_published'])
        d, code, _ = run(perp, ['snapshot', '--venue', 'hyperliquid', '--symbol', 'NOPE'], routes[0])
        self.assertEqual(code, 4)

    def test_long_funding_history_is_read_in_pages(self):
        first = int((NOW - 601 * 3600) * 1000)
        rows = [dict(time=first + i * 3600000, fundingRate=str(i)) for i in range(1, 601)]

        class Paged(Web):
            def __call__(self, request, timeout):
                since = json.loads(request.data)['startTime']
                self.routes = [('/info', '', [r for r in rows if r['time'] >= since][:500])]
                return super().__call__(request, timeout)
        web, text = Paged(), io.StringIO()
        with contextlib.redirect_stdout(text):
            code = perp.main(['funding', '--venue', 'hyperliquid', '--limit', '600'], perp.Reader(web, lambda: NOW))
        got = json.loads(text.getvalue())['rows']
        self.assertEqual((code, len(web.calls), len(got), got[-1][1]), (0, 2, 600, 600))

    def test_limits(self):
        for status, header, wait in ((429, {'Retry-After': '300'}, 300), (418, {}, 120), (403, {'Retry-After': '5'}, 120), (429, {'Retry-After': 'Fri, 15 Jan 2027 08:12:00 GMT'}, 600)):
            d, code, _ = run(perp, ['candles'], ('klines', '', (status, header)))
            self.assertEqual((code, d['retry_after_s'], d['missing'][0]['reason']), (3, wait, 'rate limited'))
        r = perp.Reader(Web(('klines', '', 429)), lambda: NOW)
        for _ in range(3):
            with self.assertRaises(perp.Limited):
                r.call('binance.perp.candles', symbol='X', interval='1m', limit=1, until=1)
        self.assertEqual(len(r.opener.calls), 1)   # Blocked once, never asked again.
        d, _, _ = run(perp, ['candles'], ('klines', '', (candles(), {'x-mbx-used-weight-1m': '1500'})))
        self.assertIn('slow_down', d)

    def test_bad_arguments(self):
        for args in (['snapshot', '--symbol', 'BTC&x=1'], ['candles', '--limit', '0'], ['snapshot', '--notional', '-1'], ['snapshot', '--notional', 'nan']):
            with self.assertRaises(SystemExit) as e, contextlib.redirect_stderr(io.StringIO()):
                perp.main(args)
            self.assertEqual(e.exception.code, 2)


def binance_session(frame='5m', length=300, start=START, provider='CHAINLINK', target=100.0):
    return dict(code='000000', data=dict(
        eventSlug=f'btc-up-or-down-{frame}', timeframe=prediction.Binance.words[frame], startDate=start * 1000, endDate=(start + length) * 1000, vendor='V', feeRateBps=200, description='rules',
        eventMetadata=dict(extra=dict(priceFeedSymbol='BTCUSDT', priceFeedProvider=provider, startPrice=target)),
        ungroupedMarkets=[dict(marketId=7, tradingStatus='OPEN', settled=False, outcomes=[dict(name='Up', tokenId='u'), dict(name='Down', tokenId='d')])]))


def binance_book(side, asks, bids, age=1):
    return dict(code='000000', data=dict(outcome=side, tokenId=side[0].lower(), timestamp=int((NOW - age) * 1000), asks=[dict(price=p, size=q) for p, q in asks], bids=[dict(price=p, size=q) for p, q in bids]))


def binance_prediction(session=None, up=None, down=None):
    price = dict(code='000000', data=dict(symbol='BTCUSDT', data=[dict(timestamp=int((NOW - 1) * 1000), price=101.0)]))
    return [('event/detail', '', session or binance_session()), ('price-history', '', price),
            ('order-book', '"u"', up or binance_book('Up', [(.6, 10), (.7, 100)], [(.59, 5)])),
            ('order-book', '"d"', down or binance_book('Down', [(.42, 100)], [(.4, 5)]))]


def polymarket_event(start, target=None, final=None, closed=False, paid='["0.5", "0.5"]', step=300):
    iso = lambda t: prediction.time.strftime('%Y-%m-%dT%H:%M:%SZ', prediction.time.gmtime(t))
    return [dict(endDate=iso(start + step), description='rules', eventMetadata={k: v for k, v in (('priceToBeat', target), ('finalPrice', final)) if v},
                 markets=[dict(id='1', eventStartTime=iso(start), outcomes='["Up", "Down"]', clobTokenIds='["u", "d"]', acceptingOrders=True, closed=closed, outcomePrices=paid, feeSchedule=dict(exponent=1, rate=.05))])]


class Prediction(unittest.TestCase):
    def test_binance_numbers(self):
        d, code, web = run(prediction, ['snapshot', '--frame', '5m', '--budget', '13.24'], *binance_prediction())
        self.assertEqual((code, d['missing'], d['market']['seconds_left'], d['market']['target_from']), (0, [], 180, 'venue'))
        self.assertEqual((d['price']['vs_target_bp'], d['implied_up']), (100, .59))
        # 10 shares at 0.60 + 0.008 fee = 6.08, then 7.16 left buys 10.0 shares at 0.70 + 0.006 = 0.706.
        n = 10 + 7.16 / .706
        buy = d['sides']['Up']['buy']
        self.assertAlmostEqual(buy['shares'], n, 4)
        self.assertAlmostEqual(buy['breakeven'], 13.24 / n, 5)
        self.assertTrue(buy['covers_budget'])
        self.assertLessEqual(len(web.calls), 8)

    def test_wrong_answers_are_refused(self):
        late = binance_session(start=START - 300)
        d, code, _ = run(prediction, ['snapshot', '--frame', '5m'], *binance_prediction(session=late))
        self.assertEqual((code, d['market'], d['missing'][0]['reason']), (4, None, 'answer is for another session'))
        for up, why in ((binance_book('Down', [(.6, 1)], []), 'another side'), (binance_book('Up', [(.6, 1)], [], age=7), 'stale'), (binance_book('Up', [(.6, 1)], [(.7, 1)]), 'crossed'), (binance_book('Up', [(1.2, 1)], []), 'between 0 and 1')):
            d, code, _ = run(prediction, ['snapshot', '--frame', '5m'], *binance_prediction(up=up))
            self.assertEqual((code, d['sides']['Up']['buy'], d['implied_up']), (0, None, None))
            self.assertIn(why, d['missing'][0]['reason'])
        d, code, _ = run(prediction, ['snapshot', '--frame', '5m'], *binance_prediction(session=binance_session(provider='OTHER')))
        self.assertEqual((code, d['missing'][0]['reason']), (4, 'settlement source has changed'))

    def test_tie_rule_of_each_frame(self):
        for frame, length, provider, tie in (('5m', 300, 'CHAINLINK', '50-50'), ('15m', 900, 'CHAINLINK', '50-50'), ('1h', 3600, 'BINANCE', 'Up'), ('1d', 86400, 'BINANCE', '50-50')):
            d, _, _ = run(prediction, ['snapshot', '--frame', frame], *binance_prediction(session=binance_session(frame, length, provider=provider)))
            self.assertEqual(d['market']['settles_on']['tie'], tie)

    def test_nobody_sells_the_leading_side(self):
        d, code, _ = run(prediction, ['snapshot', '--frame', '5m'], *binance_prediction(up=binance_book('Up', [], [(.99, 5)]), down=binance_book('Down', [(.01, 5)], [])))
        self.assertEqual((code, d['missing'], d['sides']['Up']['buy'], d['implied_up']), (0, [], None, None))
        self.assertIsNotNone(d['sides']['Down']['buy'])

    def test_missing_target_is_reported(self):
        d, code, _ = run(prediction, ['snapshot', '--frame', '5m'], *binance_prediction(session=binance_session(target=None)))
        self.assertEqual((code, d['market']['target'], d['missing'][0]['field']), (0, None, 'market.target'))
        self.assertNotIn('vs_target_bp', d['price'])

    def polymarket(self, now, before):
        book = lambda t: dict(asset_id=t, timestamp=str(int(NOW * 1000)), asks=[dict(price='0.9', size='1'), dict(price='0.5', size='100')], bids=[dict(price='0.1', size='1'), dict(price='0.4', size='100')])
        return run(prediction, ['snapshot', '--venue', 'polymarket', '--frame', '5m', '--budget', '5.125'],
                   (f'updown-5m-{START}', '', (now, {'Age': '250'})), (f'updown-5m-{START - 300}', '', before), ('token_id=u', '', book('u')), ('token_id=d', '', book('d')))

    def test_polymarket(self):
        d, code, _ = self.polymarket(polymarket_event(START, 100.0), 404)
        self.assertEqual((code, d['market']['target_from'], d['sides']['Up']['asks'][0], d['sides']['Up']['bids'][0]), (0, 'venue', [.5, 100], [.4, 100]))
        self.assertEqual(d['sides']['Up']['buy'], dict(shares=10, price=.5, fee=.125, spent=5.125, breakeven=.5125, covers_budget=True))
        self.assertEqual({s['id']: s['age_s'] for s in d['sources']}['polymarket.prediction.session'], 250)

    def test_polymarket_target_behind_the_cache(self):
        d, _, _ = self.polymarket(polymarket_event(START), polymarket_event(START - 300, 90.0, 95.0, True, '["1", "0"]'))
        self.assertEqual((d['market']['target'], d['market']['target_from'], d['missing']), (95, 'final price of the session before', []))
        d, _, _ = self.polymarket(polymarket_event(START), polymarket_event(START - 300))
        self.assertEqual((d['market']['target'], d['market']['target_from'], d['missing'][0]['field']), (None, None, 'market.target'))

    def test_kalshi_asks_come_from_the_other_side(self):
        market = dict(ticker='T', strike_type='greater_or_equal', open_time='2027-01-15T08:00:00Z', close_time='2027-01-15T08:15:00Z', status='active', floor_strike=100, rules_primary='rules')
        book = dict(orderbook_fp=dict(yes_dollars=[['0.1000', '9'], ['0.4000', '100']], no_dollars=[['0.2000', '9'], ['0.5000', '100']]))
        d, code, _ = run(prediction, ['snapshot', '--venue', 'kalshi', '--budget', '5.175'], ('/orderbook', '', book), ('/series/', '', dict(series=dict(fee_type='quadratic', fee_multiplier=1))), ('/markets?', '', dict(markets=[market])))
        self.assertEqual((code, d['missing']), (0, []))
        self.assertEqual((d['sides']['Up']['asks'][0], d['sides']['Up']['bids'][0], d['sides']['Down']['asks'][0]), ([.5, 100], [.4, 100], [.6, 100]))
        self.assertEqual((d['sides']['Up']['buy']['shares'], d['sides']['Up']['buy']['fee']), (9.99, .18))   # 10 shares would exceed the budget after rounding.

    def test_results_must_agree_with_prices(self):
        def topic(i, target, final, winner):
            start = (START - 3600 * i) * 1000
            return dict(startDate=start, endDate=start + 3600000, variantData=dict(startPrice=target, endPrice=final), markets=[dict(status='RESOLVED', outcomes=[dict(name=n, winner=n == winner) for n in ('Up', 'Down')])])
        topics = [topic(1, 10, 11, 'Up'), topic(2, 10, 9, 'Up'), topic(3, 10, 10, 'Up'), topic(4, 10, None, None), topic(5, 10, 9, 'Down')]
        route = ('settled', '', dict(code='000000', data=dict(marketTopics=topics)))
        d, code, _ = run(prediction, ['results', '--frame', '1h'], route)
        self.assertEqual((code, [r[4] for r in d['rows']], d['left_out']), (0, ['Up', 'Up', 'Down'], 2))
        d, _, _ = run(prediction, ['results', '--frame', '5m'], route)   # A tie is nobody's win on this frame.
        self.assertEqual((len(d['rows']), d['left_out']), (2, 3))


class Repository(unittest.TestCase):
    def test_generated_parts_are_current(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertFalse(build.main(['--check']), out.getvalue())

    def test_registry(self):
        for k, v in REG['sources'].items():
            self.assertRegex(k, r'^[a-z]+\.(perp|spot|prediction|account|news)\.[a-z_]+$')
            self.assertTrue(v['url'].startswith('https://') and v['gives'] and v['weight'] and v['status'] in ('official', 'website'), k)
            self.assertIn(k.split('.')[0], REG['licences'])
        self.assertEqual(set(REG['licences']), set(build.NAMES))
        self.assertTrue(all(v['paid_product'] in ('yes', 'no', 'unknown') for v in REG['licences'].values()))
        for kind, rows in REG['needs'].items():
            self.assertTrue(all(x in REG['sources'] for row in rows for x in row[1:] if x))
            self.assertLessEqual({k for k in REG['sources'] if k.split('.')[1] == kind}, {x for row in rows for x in row[1:]})
        self.assertEqual(set(REG['skills']), {p.name for p in (ROOT / 'skills').iterdir() if p.is_dir()})

    def scripts(self):
        for skill, scripts in REG['skills'].items():
            self.assertEqual({p.name for p in (ROOT / 'skills' / skill).glob('scripts/*')} - {'__pycache__'}, set(scripts))
            for script, spec in scripts.items():
                yield skill, spec, (ROOT / 'skills' / skill / 'scripts' / script).read_text()

    def test_scripts_use_exactly_the_registered_endpoints(self):
        for skill, spec, code in self.scripts():
            own = code.split('# <<< shared core')[1]
            self.assertNotRegex(own.replace('http://purl.org/dc/elements/1.1/', ''), r'https?://', skill)   # No address outside the registry. The one left out is the name of a date tag, never opened.
            if 'sources' in spec and spec['sources'] != 'news':   # The news script reads every source it has.
                called = set(re.findall(r"(?:call|answer|signed)\('([a-z_.]+)'", own))
                self.assertEqual(called, set(build.endpoints(REG, spec['sources'], build.venues_of(REG, spec['sources']))), skill)

    def test_scripts_are_safe_to_ship(self):
        for skill, spec, code in self.scripts():
            tree = ast.parse(code)
            names = {a.name.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {n.module.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
            called = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            allowed = {'argparse', 'calendar', 'concurrent', 'datetime', 'email', 'hashlib', 'json', 'math', 'operator', 'random', 're', 'statistics', 'sys', 'time', 'urllib', 'xml'}
            if skill in ('decision-lab', 'strategy-check'):
                allowed.add('csv')
            if skill == 'connect-exchange':     # The only script that has both a file and the network.
                allowed |= {'hmac', 'os', 'pathlib', 'stat'}
            elif 'sources' in spec:             # Network, no files.
                self.assertNotIn('open', called, skill)
            else:                               # Files, no network.
                self.assertNotIn('urllib', names, skill)
                allowed |= {'pathlib'}
            self.assertLessEqual(names, allowed, skill)
            self.assertFalse(called & {'eval', 'exec', 'compile', '__import__', 'input'}, skill)
            self.assertLess(len(code), 26_000, skill)

    def test_skill_files(self):
        for skill in REG['skills']:
            text = (ROOT / 'skills' / skill / 'SKILL.md').read_text()
            head = re.match(r'---\nname: (.+)\ndescription: (.+)\n---\n', text)
            self.assertEqual(head[1], skill)
            self.assertLessEqual(len(head[2]), 1024)
            self.assertNotIn(': ', head[2])      # Would end the text early for a YAML reader.
            self.assertFalse(any(n in head[2] for n in build.NAMES.values()))   # Editions differ in venues.
            self.assertIn('## Requires', text)
            for name in re.findall(r'`((?:[a-z]+-)+[a-z]+)`', text):
                self.assertIn(name, set(REG['skills']) | {'trading-desk'}, f'{skill} names {name}')
            for path in re.findall(r'<([a-z-]+)>/scripts/(\w+\.py)', text):
                self.assertIn(path[1], REG['skills'][path[0]])

    def test_commands_in_the_instructions_parse(self):
        """Every example command is accepted by the script it names."""
        seen = 0
        for skill in REG['skills']:
            text = (ROOT / 'skills' / skill / 'SKILL.md').read_text()
            for block in re.findall(r'```bash\n(.*?)```', text, re.S):
                for command in re.split(r'\n|\s\|\s|\s&(?:\s|$)', block.replace('\\\n', ' ')):
                    m = re.match(r'\s*python3 (?:(?:<([a-z-]+)>|\$S/([a-z-]+))/)?scripts/(\w+)\.py (.*)', command)
                    if not m:
                        continue
                    module, args = load(ROOT / 'skills' / (m[1] or m[2] or skill) / 'scripts' / f'{m[3]}.py'), shlex.split(m[4].split('>')[0] if '"' not in m[4] else re.sub(r'> trading-desk/\S+', '', m[4]))
                    class Parsed(Exception):
                        pass
                    real = module.argparse.ArgumentParser.parse_args

                    def parse(self, argv=None):
                        real(self, argv)
                        raise Parsed
                    with unittest.mock.patch.object(module.argparse.ArgumentParser, 'parse_args', parse), self.assertRaises(Parsed, msg=command):
                        module.main(args)
                    seen += 1
        self.assertGreater(seen, 25)

    def test_shipped_text_is_clean(self):
        for skill in REG['skills']:
            for name, text in build.packed(build.render(REG, skill, list(build.NAMES))).items():
                self.assertNotRegex(text, r'BinaryLab|/Users/|@[a-z]+\.', f'{skill}/{name}')
                self.assertNotRegex(text, r'<!-- (>>> |<<< )?(' + '|'.join(build.NAMES) + ') -->', f'{skill}/{name}')

    def test_paid_edition(self):
        with tempfile.TemporaryDirectory() as folder:
            root, saved = Path(folder), build.ROOT
            for part in ('standard', 'core', 'skills', 'docs'):
                for f in (ROOT / part).rglob('*'):
                    if f.is_file() and '__pycache__' not in f.parts:
                        to = root / f.relative_to(ROOT)
                        to.parent.mkdir(parents=True, exist_ok=True)
                        to.write_bytes(f.read_bytes())
            try:
                (root / 'LICENSE').write_bytes((ROOT / 'LICENSE').read_bytes())
                build.ROOT = root
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(build.main(['--zip', '--for-sale']), 1)
                    self.assertFalse(list(root.glob('dist/for-sale/*.zip')))
                    reg = build.registry()
                    for v in ('hyperliquid', 'polymarket'):
                        reg['licences'][v]['paid_product'] = 'yes'
                    (root / 'standard/sources.json').write_text(json.dumps(reg))
                    self.assertEqual(build.main(['--zip', '--for-sale']), 0)
                with zipfile.ZipFile(root / f'dist/for-sale/{build.PACK}.zip') as z:
                    self.assertEqual({n.split('/')[0] for n in z.namelist()}, set(reg['skills']))
                    for name in z.namelist():
                        text = z.read(name).decode()
                        self.assertNotRegex(text, r'(?i)binance|kalshi|predict_fun|cointelegraph|cnbc|decrypt\b', name)
                        self.assertNotIn('<!-- binance', text)
                    z.extractall(root / 'out')
                sold = {s: load(root / f'out/{s}/scripts/{f}.py') for s, f in (('perp-market-data', 'perp'), ('prediction-market-data', 'prediction'), ('connect-exchange', 'account'), ('market-brief', 'brief'))}
                self.assertEqual({s: m.VENUES for s, m in sold.items()}, {'perp-market-data': ('hyperliquid',), 'prediction-market-data': ('polymarket',), 'connect-exchange': ('hyperliquid', 'polymarket'), 'market-brief': ('fed', 'ecb')})
                self.assertEqual(list(sold['connect-exchange'].ADAPTERS), ['hyperliquid', 'polymarket'])
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(sold['connect-exchange'].main(['setup']), 0)
            finally:
                build.ROOT = saved


if __name__ == '__main__':
    unittest.main()
