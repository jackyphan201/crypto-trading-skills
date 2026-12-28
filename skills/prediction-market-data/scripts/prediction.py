"""Crypto up/down prediction markets in one format for every venue. Reads public data only: no key, no account, no orders."""
import argparse, calendar
# >>> shared core, written by tools/build.py, do not edit here
import json, math, sys, time
import urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime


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


BLOCKED = (403, 418, 429)
MIN_WAIT = 120      # Seconds to stay away after a venue says stop.
CLOCK_SLACK = 5     # A time stamp this far in the future means a wrong clock, not fresh data.


class Limited(Missing):
    """The venue asked us to stop calling."""


def fill_in(template, values):
    """Put values into a request body. A bare "{name}" keeps its type, so numbers stay numbers."""
    if isinstance(template, dict):
        return {k: fill_in(v, values) for k, v in template.items()}
    if isinstance(template, str) and template[:1] == '{' and template[-1:] == '}':
        return values[template[1:-1]]
    return template


class Reader:
    """Makes the calls of one run. Knows the endpoints only by their id in SOURCES."""

    def __init__(self, opener=urllib.request.urlopen, clock=time.time):
        self.opener, self.clock = opener, clock
        self.held, self.busy, self.used, self.missing = {}, {}, {}, []

    def call(self, source, _head=None, _query='', **values):
        s = SOURCES[source]
        url = s['url'].format_map({k: urllib.parse.quote(str(v), safe='') for k, v in values.items()}) + _query
        host = urllib.parse.urlsplit(url).hostname
        if self.held.get(host, 0) > self.clock():
            raise Limited('rate limited')
        body = json.dumps(fill_in(s['body'], values)).encode() if 'body' in s else None
        head = {'Accept': 'application/json', 'User-Agent': 'market-data-skill/1.0'}
        if body:
            head['Content-Type'] = 'application/json'
        head.update(_head or {})
        try:
            with self.opener(urllib.request.Request(url, data=body, headers=head), timeout=8) as r:
                raw, seen = r.read(), r.headers
        except urllib.error.HTTPError as e:
            if e.code in BLOCKED:
                self.held[host] = self.clock() + self.wait(e.headers.get('Retry-After'))
                raise Limited('rate limited') from None
            try:
                code = json.loads(e.read(2000))['code']   # The number only. A message can hold an IP address.
            except (ValueError, KeyError, TypeError):
                code = None
            raise Missing(f'HTTP {e.code}' + (f' ({code})' if isinstance(code, int) else '')) from None
        except OSError as e:
            raise Missing('network: ' + str(getattr(e, 'reason', e))[:80]) from None
        rule = HOSTS.get(host, {})
        spent = seen.get(rule.get('used_header', '')) or ''
        if spent.isdigit():
            self.busy[host] = round(max(self.busy.get(host, 0), int(spent) / rule['per_minute']), 2)
        # An Age header means a cache answered. The data is at least that old, whatever the clock says.
        age = seen.get('Age') or ''
        self.used[source] = round(self.clock() - int(age), 3) if age.isdigit() else self.used.get(source)
        if s.get('text'):
            return raw
        try:
            return json.loads(raw)
        except ValueError:
            raise Missing('answer is not JSON') from None

    def wait(self, header):
        try:
            seconds = float(header)
        except (TypeError, ValueError):
            try:
                seconds = parsedate_to_datetime(header).timestamp() - self.clock()
            except (TypeError, ValueError):
                seconds = 0
        return max(MIN_WAIT, seconds)

    def fresh(self, source, stamp, limit=None):
        """Accept a venue time stamp in Unix seconds, or refuse the value it belongs to."""
        age = self.clock() - stamp
        limit = SOURCES[source].get('max_age') if limit is None else limit
        if age < -CLOCK_SLACK:
            raise Missing('time stamp is in the future, check the clock of this computer')
        if limit is not None and age > limit:
            raise Missing(f'stale by {age:.0f} s, limit {limit} s')
        self.used[source] = round(stamp, 3)
        return stamp

    def gather(self, jobs):
        """Run independent reads side by side. One that fails leaves a gap with a reason, never a guess."""
        out = {}
        with ThreadPoolExecutor(max(1, len(jobs))) as pool:
            waiting = {k: pool.submit(f) for k, f in jobs.items()}
            for k, job in waiting.items():
                try:
                    out[k] = job.result()
                except Missing as e:
                    self.missing.append(dict(field=k, reason=str(e)))
                except (KeyError, IndexError, TypeError, ValueError, ZeroDivisionError) as e:
                    self.missing.append(dict(field=k, reason=f'unexpected answer ({type(e).__name__})'))
        return out

    def again(self):
        """Forget the last snapshot, but not a venue that asked us to stop."""
        self.used, self.missing = {}, []
        return self

    def footer(self, *venues):
        now = self.clock()
        out = dict(missing=self.missing,
                   sources=[dict(id=k, ts=t, age_s=None if t is None else round(now - t, 1)) for k, t in sorted(self.used.items())],
                   paid_product=LICENCES[venues[0]] if len(venues) == 1 else {v: LICENCES[v] for v in venues})
        if self.held:
            out['retry_after_s'] = round(max(self.held.values()) - now)
        if any(v > .6 for v in self.busy.values()):
            out['slow_down'] = 'over 60% of the request budget of this IP address is used'
        return out


class Venue:
    """Base of the adapters. A subclass is offered under its own name in lower case."""


def adapters():
    return {c.__name__.lower(): c for c in Venue.__subclasses__()}


def levels(rows, best_first):
    """Order book side as [[price, size]] with the best price first, whatever order the venue uses."""
    out = sorted(([float(p), float(q)] for p, q in rows), key=lambda x: x[0], reverse=best_first == 'high')
    need(all(p > 0 and q >= 0 and math.isfinite(p * q) for p, q in out), 'bad order book level')
    return [x for x in out if x[1] > 0]


def not_crossed(asks, bids):
    need(not asks or not bids or asks[0][0] >= bids[0][0], 'order book is crossed')


def stream(take, every, seconds, clock=time.time, sleep=time.sleep):
    """One compact snapshot per line until the time is up, for a program that reads them from a pipe."""
    end = clock() + seconds
    try:
        while True:
            at = clock()
            out, held = take()
            print(json.dumps(out, allow_nan=False, ensure_ascii=False, separators=(',', ':')), flush=True)
            if held:
                return 3
            if at + every > end:
                return 0
            sleep(max(0, at + every - clock()))
    except (BrokenPipeError, KeyboardInterrupt):   # The reader has what it wanted.
        sys.stderr.close()
        return 0


# Fee per share at a price, before any rounding. Every venue charges the taker only.
def fee_min(price, rate):
    return rate * min(price, 1 - price)


def fee_quadratic(price, rate):
    return rate * price * (1 - price)


FEES = dict(min=fee_min, quadratic=fee_quadratic)


def cost(asks, budget, fee):
    """Spend up to the budget through the visible asks, fee included. Average cost per share is the win rate needed."""
    step = fee.get('size_step', .0001)
    if not (0 < step <= 1e9 and 0 < budget < 1e12 and 0 <= fee['rate'] <= 1):
        return None
    def billed(x):
        return math.ceil(x * 100 - 1e-10) / 100 if fee.get('rounding') else x

    shares = raw = charged = 0.
    full = False
    for p, q in sorted(asks):
        if not 0 < p < 1 or not 0 < q < 1e15:
            return None
        each = FEES[fee['model']](p, fee['rate'])
        def fits(n):
            return raw + n * step * p + billed(charged + n * step * each) <= budget + 1e-12
        lo, hi = 0, math.floor(q / step + 1e-9)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if fits(mid):
                lo = mid
            else:
                hi = mid - 1
        full = not fits(lo + 1)
        n = lo * step
        shares, raw, charged = shares + n, raw + n * p, charged + n * each
        if full:
            break
    if not shares:
        return None
    charged = billed(charged)
    spent = raw + charged
    return dict(shares=round(shares, 10), price=round(raw / shares, 6), fee=round(charged, 10), spent=min(budget, round(spent, 10)), breakeven=round(spent / shares, 8), covers_budget=full)


def implied(asks_up, asks_down):
    """Chance of Up that the best asks of both sides imply."""
    return round(min(.995, max(.005, (asks_up[0][0] + 1 - asks_down[0][0]) / 2)), 6) if asks_up and asks_down else None


VENUES = ('binance', 'polymarket', 'kalshi')
LICENCES = {'binance': 'no', 'polymarket': 'unknown', 'kalshi': 'no'}
HOSTS = {}
SOURCES = {
    'binance.prediction.session': {'url': 'https://www.binance.com/bapi/defi/v1/public/wallet-direct/prediction/web/market/event/detail', 'body': {'eventSlug': '{slug}', 'startDate': '{start_ms}'}},
    'binance.prediction.book': {'url': 'https://www.binance.com/bapi/defi/v1/public/wallet-direct/prediction/msite-web/order-book', 'body': {'marketId': '{market}', 'tokenId': '{token}', 'vendor': '{vendor}'}, 'max_age': 6},
    'binance.prediction.price': {'url': 'https://www.binance.com/bapi/defi/v1/public/wallet-direct/prediction/msite-web/crypto/price-history', 'body': {'symbol': '{symbol}', 'interval': '1w', 'targetPoints': 120, 'timeframe': '{timeframe}'}, 'max_age': 6},
    'binance.prediction.results': {'url': 'https://www.binance.com/bapi/defi/v1/public/wallet-direct/prediction/market/list/crypto/up-down/settled', 'body': {'symbol': '{symbol}', 'timeframe': '{timeframe}'}},
    'polymarket.prediction.session': {'url': 'https://gamma-api.polymarket.com/events?slug={slug}'},
    'polymarket.prediction.book': {'url': 'https://clob.polymarket.com/book?token_id={token}', 'max_age': 30},
    'kalshi.prediction.sessions': {'url': 'https://external-api-read.kalshi.com/trade-api/v2/markets?series_ticker={series}&status={status}&limit={limit}'},
    'kalshi.prediction.book': {'url': 'https://external-api-read.kalshi.com/trade-api/v2/markets/{ticker}/orderbook?depth=20'},
    'kalshi.prediction.series': {'url': 'https://external-api-read.kalshi.com/trade-api/v2/series/{series}'},
}
# <<< shared core

STEP = {'5m': 300, '15m': 900, '1h': 3600, '1d': 86400}


def iso(text):
    """Unix seconds of a time such as 2026-12-25T09:15:00Z."""
    return calendar.timegm(time.strptime(text[:19], '%Y-%m-%dT%H:%M:%S'))


class Binance(Venue):
    no_target = 'not published yet, it appears a few seconds after the start'
    frames = ('5m', '15m', '1h', '1d')
    not_published = ()
    words = {'5m': '5 min', '15m': '15 min', '1h': '1 hour', '1d': 'daily'}
    # Who settles each frame, on what, and what a tie does. Read from the rules of the markets, all three differ by frame.
    settle = {'5m': ('CHAINLINK', 'price at expiry', '50-50'), '15m': ('CHAINLINK', 'price at expiry', '50-50'),
              '1h': ('BINANCE', 'close of the one-hour spot candle', 'Up'), '1d': ('BINANCE', 'close of the one-minute spot candle at expiry', '50-50')}

    def __init__(self, r, asset, frame):
        self.r, self.asset, self.frame, self.pair = r, asset, frame, asset + 'USDT'
        self.slug = f'{asset.lower()}-up-or-down-{frame}'

    def answer(self, source, **values):
        z = self.r.call(source, **values)
        need(z.get('code') == '000000' and z.get('data'), 'venue returned an error')
        return z['data']

    def session(self, at):
        # The venue returns the session that contains this time. Rounding it here would break the daily one,
        # which starts at noon in New York and not at midnight UTC.
        d = self.answer('binance.prediction.session', slug=self.slug, start_ms=int(at) * 1000)
        start, end = d['startDate'] / 1000, d['endDate'] / 1000
        need(d['eventSlug'] == self.slug and d['timeframe'] == self.words[self.frame] and start <= at < end, 'answer is for another session')
        m, = d['ungroupedMarkets']
        x = d['eventMetadata']['extra']
        need(x['priceFeedSymbol'] == self.pair, 'answer is for another asset')
        provider, method, tie = self.settle[self.frame]
        need(x['priceFeedProvider'] == provider, 'settlement source has changed')
        self.vendor, self.market = d['vendor'], m['marketId']
        self.tokens = {o['name']: o['tokenId'] for o in m['outcomes']}
        need(set(self.tokens) == {'Up', 'Down'}, 'sides are not Up and Down')
        return dict(id=str(m['marketId']), start=start, expiry=end, open=m['tradingStatus'] == 'OPEN' and not m['settled'],
                    target=float(x['startPrice']) if x.get('startPrice') else None, target_from='venue',
                    settles_on=dict(provider=provider, symbol=self.pair, method=method, tie=tie),
                    rules=d['description'], fee=dict(model='min', rate=d['feeRateBps'] / 1e4))

    def book(self, side):
        z = self.answer('binance.prediction.book', market=self.market, token=self.tokens[side], vendor=self.vendor)
        need(z['outcome'] == side and z['tokenId'] == self.tokens[side], 'answer is for another side')
        self.r.fresh('binance.prediction.book', z['timestamp'] / 1000)
        return [(v['price'], v['size']) for v in z['asks']], [(v['price'], v['size']) for v in z['bids']]

    def price(self):
        z = self.answer('binance.prediction.price', symbol=self.pair, timeframe=self.words[self.frame])
        need(z['symbol'] == self.pair, 'answer is for another asset')
        last = max(z['data'], key=lambda v: v['timestamp'])
        return dict(last=float(last['price']), ts=self.r.fresh('binance.prediction.price', last['timestamp'] / 1000),
                    path=sorted([round(v['timestamp'] / 1000, 1), float(v['price'])] for v in z['data']))

    def results(self, count):
        z = self.answer('binance.prediction.results', symbol=self.pair, timeframe=self.words[self.frame])
        for d in z['marketTopics'][:count]:
            x, (m,) = d['variantData'], d['markets']
            won = [o['name'] for o in m['outcomes'] if o.get('winner') is True]
            yield d['startDate'] / 1000, d['endDate'] / 1000, x['startPrice'], x['endPrice'], won[0] if len(won) == 1 and m['status'] == 'RESOLVED' else None, self.settle[self.frame][2]


class Polymarket(Venue):
    frames = ('5m', '15m')
    no_target = 'hidden by the listing cache of the venue, which can last 300 s'
    not_published = ('price',)
    price = None

    def __init__(self, r, asset, frame):
        self.r, self.asset, self.frame = r, asset, frame

    def event(self, start):
        found = self.r.call('polymarket.prediction.session', slug=f'{self.asset.lower()}-updown-{self.frame}-{int(start)}')
        need(len(found) == 1, 'session is not listed')
        d = found[0]
        m, = d['markets']
        need(iso(m['eventStartTime']) == start and iso(d['endDate']) == start + STEP[self.frame], 'answer is for another session')
        need(json.loads(m['outcomes']) == ['Up', 'Down'], 'sides are not Up and Down')
        return d, m, d.get('eventMetadata') or {}

    def session(self, at):
        step = STEP[self.frame]
        start = at // step * step
        d, m, x = self.event(start)
        target, origin = x.get('priceToBeat'), 'venue'
        if not target:
            # The listing is cached for up to 300 s, so the target can stay hidden for most of a session.
            # A session starts at the final price of the one before it.
            target, origin = self.event(start - step)[2].get('finalPrice'), 'final price of the session before'
        fee = m['feeSchedule']
        need(fee['exponent'] == 1, 'fee formula has changed')
        self.tokens = dict(zip(('Up', 'Down'), json.loads(m['clobTokenIds'])))
        return dict(id=m['id'], start=start, expiry=start + step, open=bool(m['acceptingOrders']) and not m['closed'],
                    target=float(target) if target else None, target_from=origin if target else None,
                    settles_on=dict(provider='CHAINLINK', symbol=self.asset + 'USD', method='average of the last 60 s', tie='Up'),
                    rules=d['description'], fee=dict(model='quadratic', rate=float(fee['rate'])))

    def book(self, side):
        z = self.r.call('polymarket.prediction.book', token=self.tokens[side])
        need(z['asset_id'] == self.tokens[side], 'answer is for another side')
        self.r.fresh('polymarket.prediction.book', int(z['timestamp']) / 1000)
        return [(v['price'], v['size']) for v in z['asks']], [(v['price'], v['size']) for v in z['bids']]

    def results(self, count):
        step = STEP[self.frame]
        last = self.r.clock() // step * step

        def one(i):
            start = last - i * step
            try:
                d, m, x = self.event(start)
            except Limited:
                raise
            except Missing:
                return start, start + step, None, None, None, 'Up'
            paid = tuple(float(v) for v in json.loads(m['outcomePrices']))
            won = {(1, 0): 'Up', (0, 1): 'Down'}.get(paid) if m['closed'] else None
            return start, start + step, x.get('priceToBeat'), x.get('finalPrice'), won, 'Up'

        with ThreadPoolExecutor(4) as pool:
            yield from pool.map(one, range(1, count + 1))


class Kalshi(Venue):
    no_target = 'not published yet, it appears soon after the start'
    frames = ('15m',)
    not_published = ('price',)
    price = None

    def __init__(self, r, asset, frame):
        self.r, self.asset, self.series = r, asset, f'KX{asset}15M'

    def markets(self, status, limit):
        found = self.r.call('kalshi.prediction.sessions', series=self.series, status=status, limit=limit)['markets']
        need(found, 'session is not listed')
        need(all(m['strike_type'] == 'greater_or_equal' for m in found), 'market type has changed')
        return found

    def session(self, at):
        m = next((m for m in self.markets('open', 5) if iso(m['open_time']) <= at < iso(m['close_time'])), None)
        need(m is not None, 'no session is open')
        s = self.r.call('kalshi.prediction.series', series=self.series)['series']
        need(s['fee_type'] == 'quadratic', 'fee formula has changed')
        self.ticker, self.both = m['ticker'], None
        return dict(id=m['ticker'], start=iso(m['open_time']), expiry=iso(m['close_time']), open=m['status'] == 'active',
                    target=float(m['floor_strike']) if m.get('floor_strike') else None, target_from='venue',
                    settles_on=dict(provider='CF Benchmarks', symbol=self.asset + 'USD', method='average of the last 60 s', tie='Up'),
                    rules=m['rules_primary'], fee=dict(model='quadratic', rate=round(.07 * s['fee_multiplier'], 6), rounding='order fee rounded up to the cent'))

    def book(self, side):
        # Kalshi lists bids only. Buying Up is taking a Down bid at one minus its price.
        z = self.r.call('kalshi.prediction.book', ticker=self.ticker)['orderbook_fp']
        up, down = z.get('yes_dollars') or [], z.get('no_dollars') or []
        own, other = (up, down) if side == 'Up' else (down, up)
        return [(round(1 - float(p), 4), q) for p, q in other], own

    def results(self, count):
        for m in self.markets('settled', count):
            won = dict(yes='Up', no='Down').get(m.get('result'))
            final = float(m['expiration_value']) if m.get('expiration_value') else None
            yield iso(m['open_time']), iso(m['close_time']), m.get('floor_strike'), final, won, 'Up'


ADAPTERS = adapters()


def snapshot(r, venue, asset, frame, budget, path=False):
    v = ADAPTERS[venue](r, asset, frame)
    head = dict(schema='prediction.snapshot/1', venue=venue, asset=asset, frame=frame, observed=round(r.clock(), 3))
    m = r.gather(dict(market=lambda: v.session(r.clock()))).get('market')
    if not m:
        return head | dict(market=None, not_published=list(v.not_published)) | r.footer(venue), False
    if m['target'] is None:
        r.missing.append(dict(field='market.target', reason=v.no_target))

    def side(name):
        raw_asks, raw_bids = v.book(name)
        asks, bids = levels(raw_asks, 'low'), levels(raw_bids, 'high')
        not_crossed(asks, bids)
        need(all(0 < p < 1 for p, _ in asks + bids), 'share price is not between 0 and 1')
        return asks, bids

    jobs = {k: (lambda k=k: side(k)) for k in ('Up', 'Down')}
    if v.price:
        jobs['price'] = v.price
    got = r.gather(jobs)
    fee, price, now = m.pop('fee'), got.get('price'), r.clock()
    if price and not path:
        del price['path']
    if price and m['target']:
        price['vs_target_bp'] = round(1e4 * (price['last'] / m['target'] - 1), 2)
    if not m['start'] <= now < m['expiry']:
        r.missing.append(dict(field='market', reason='session ended while reading, ask again'))
        m['open'] = False
    books = {k: got.get(k, ([], [])) for k in ('Up', 'Down')}
    out = head | dict(
        observed=round(now, 3), market=m | dict(seconds_left=round(max(0, m['expiry'] - now), 1)), price=price,
        implied_up=implied(books['Up'][0], books['Down'][0]),
        sides={k: dict(asks=a[:5], bids=b[:5], buy=cost(a, budget, fee)) for k, (a, b) in books.items()},
        budget=budget, fee=fee | dict(paid_by='taker'), not_published=list(v.not_published)) | r.footer(venue)
    return out, any(k in got for k in ('Up', 'Down'))


def results(r, venue, asset, frame, count):
    """Finished sessions, newest first. A row counts only when the winner agrees with the two prices."""
    v = ADAPTERS[venue](r, asset, frame)
    rows, pending = [], 0

    def read():
        nonlocal pending
        for start, end, target, final, won, tie in v.results(count):
            if target and final and won and (float(final) != float(target) or tie == 'Up') and won == ('Up' if float(final) >= float(target) else 'Down'):
                rows.append([start, end, float(target), float(final), won])
            else:
                pending += 1
        return True

    r.gather(dict(results=read))
    return dict(schema='prediction.results/1', venue=venue, asset=asset, frame=frame, observed=round(r.clock(), 3),
                columns=['start', 'expiry', 'target', 'final', 'winner'], rows=rows, left_out=pending) | r.footer(venue), bool(rows)


def main(argv=None, reader=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', choices=('snapshot', 'results', 'watch'))
    p.add_argument('--venue', choices=VENUES, default=VENUES[0])
    p.add_argument('--asset', default='BTC', help='for example BTC or ETH')
    p.add_argument('--frame', choices=STEP, default='15m', help='length of the session')
    p.add_argument('--budget', type=float, default=10, help='order size in USD for the cost of each side')
    p.add_argument('--limit', type=int, default=12, help='finished sessions to list, 1 to 24')
    p.add_argument('--path', action='store_true', help='add the price path of the last minutes, second by second')
    p.add_argument('--every', type=float, default=5, help='watch: seconds between snapshots, 3 or more')
    p.add_argument('--for', type=float, default=240, dest='seconds', help='watch: seconds until it stops, up to 14400')
    a = p.parse_args(argv)
    asset = a.asset.upper()
    if not asset.isalnum() or not 1 <= a.limit <= 24 or not 0 < a.budget < 1e7 or not 3 <= a.every <= 600 or not 0 < a.seconds <= 14400:
        p.error('asset must be letters and digits, limit 1 to 24, budget above 0, --every 3 to 600, --for up to 14400')
    if a.frame not in ADAPTERS[a.venue].frames:
        p.error(f'{a.venue} offers {", ".join(ADAPTERS[a.venue].frames)}')
    r = reader or Reader()
    if a.command == 'watch':
        return stream(lambda: (snapshot(r.again(), a.venue, asset, a.frame, a.budget)[0], bool(r.held)), a.every, a.seconds)
    out, usable = snapshot(r, a.venue, asset, a.frame, a.budget, a.path) if a.command == 'snapshot' else results(r, a.venue, asset, a.frame, a.limit)
    return say(out, usable, bool(r.held))


if __name__ == '__main__':
    sys.exit(main())
