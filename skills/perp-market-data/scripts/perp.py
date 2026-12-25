"""Perpetual futures market data in one format for every venue. Reads public data only: no key, no account, no orders."""
import argparse, statistics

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


VENUES = ('binance', 'hyperliquid')
LICENCES = {'binance': 'no', 'hyperliquid': 'unknown'}
HOSTS = {'fapi.binance.com': {'per_minute': 2400, 'used_header': 'x-mbx-used-weight-1m'}, 'api.binance.com': {'per_minute': 6000, 'used_header': 'x-mbx-used-weight-1m'}, 'api.hyperliquid.xyz': {'per_minute': 1200}}
SOURCES = {
    'binance.perp.mark': {'url': 'https://fapi.binance.com/fapi/v1/premiumIndex?symbol={symbol}', 'max_age': 120},
    'binance.perp.funding': {'url': 'https://fapi.binance.com/fapi/v1/fundingRate?symbol={symbol}&limit={limit}', 'max_age': 30600},
    'binance.perp.oi': {'url': 'https://fapi.binance.com/fapi/v1/openInterest?symbol={symbol}', 'max_age': 120},
    'binance.perp.oi_history': {'url': 'https://fapi.binance.com/futures/data/openInterestHist?symbol={symbol}&period=5m&limit=13', 'max_age': 900},
    'binance.perp.book': {'url': 'https://fapi.binance.com/fapi/v1/depth?symbol={symbol}&limit=20', 'max_age': 6},
    'binance.perp.candles': {'url': 'https://fapi.binance.com/fapi/v1/klines?symbol={symbol}&interval={interval}&limit={limit}&endTime={until}'},
    'binance.spot.book': {'url': 'https://api.binance.com/api/v3/depth?symbol={symbol}&limit=20'},
    'hyperliquid.perp.context': {'url': 'https://api.hyperliquid.xyz/info', 'body': {'type': 'metaAndAssetCtxs'}},
    'hyperliquid.perp.funding': {'url': 'https://api.hyperliquid.xyz/info', 'body': {'type': 'fundingHistory', 'coin': '{symbol}', 'startTime': '{since}'}, 'max_age': 7500},
    'hyperliquid.perp.book': {'url': 'https://api.hyperliquid.xyz/info', 'body': {'type': 'l2Book', 'coin': '{symbol}'}, 'max_age': 6},
    'hyperliquid.perp.candles': {'url': 'https://api.hyperliquid.xyz/info', 'body': {'type': 'candleSnapshot', 'req': {'coin': '{symbol}', 'interval': '{interval}', 'startTime': '{since}', 'endTime': '{until}'}}},
}
# <<< shared core

STEP = {'1m': 60, '5m': 300, '15m': 900, '30m': 1800, '1h': 3600, '4h': 14400, '1d': 86400}
CANDLE_AGE = 90   # Seconds since the last closed one-minute candle.


class Binance(Venue):
    not_published = ()

    def __init__(self, r, symbol):
        self.r, self.pair = r, symbol + 'USDT'

    def mark(self):
        z = self.r.call('binance.perp.mark', symbol=self.pair)
        self.r.fresh('binance.perp.mark', z['time'] / 1000)
        return dict(mark=float(z['markPrice']), index=float(z['indexPrice']), rate=float(z['lastFundingRate']), next=z['nextFundingTime'] / 1000)

    def interval(self):
        rows = self.payments(2)
        need(len(rows) == 2, 'needs two past payments')
        return round((rows[1][0] - rows[0][0]) / 3600)

    def interest(self):
        z = self.r.call('binance.perp.oi', symbol=self.pair)
        self.r.fresh('binance.perp.oi', z['time'] / 1000)
        return float(z['openInterest'])

    def interest_change(self):
        rows = self.r.call('binance.perp.oi_history', symbol=self.pair)
        need(len(rows) == 13 and rows[-1]['timestamp'] - rows[0]['timestamp'] == 3600000, 'history has a hole')
        self.r.fresh('binance.perp.oi_history', rows[-1]['timestamp'] / 1000)
        return float(rows[-1]['sumOpenInterest']) / float(rows[0]['sumOpenInterest']) - 1

    def book(self):
        z = self.r.call('binance.perp.book', symbol=self.pair)
        self.r.fresh('binance.perp.book', z['E'] / 1000)
        return z['asks'], z['bids']

    def spot_book(self):
        z = self.r.call('binance.spot.book', symbol=self.pair)
        return z['asks'], z['bids']

    def candles(self, interval, count):
        # One answer holds at most 1,000 rows here, so a longer history is read backwards page by page.
        rows, until = [], int(self.r.clock() * 1000)
        while len(rows) < count + 1:
            ask = min(1000, count + 1 - len(rows))
            page = self.r.call('binance.perp.candles', symbol=self.pair, interval=interval, limit=ask, until=until)
            rows = page + rows
            if len(page) < ask:
                break
            until = page[0][0] - 1
        return [[v[0] / 1000, *(float(x) for x in v[1:6]), float(v[9])] for v in rows]

    def payments(self, count):
        rows = [[v['fundingTime'] / 1000, float(v['fundingRate'])] for v in self.r.call('binance.perp.funding', symbol=self.pair, limit=count)]
        need(rows, 'no payment returned')
        self.r.fresh('binance.perp.funding', rows[-1][0])
        return rows


class Hyperliquid(Venue):
    not_published = ('funding.next', 'open_interest.change_1h_pct', 'price.spot_mid', 'price.basis_bp', 'momentum.flow_5m')
    spot_book = interest_change = None

    def __init__(self, r, symbol):
        self.r, self.pair = r, symbol

    def mark(self):
        listed, live = self.r.call('hyperliquid.perp.context')
        z = next((b for a, b in zip(listed['universe'], live) if a['name'] == self.pair), None)
        need(z is not None, f'{self.pair} is not listed')
        return dict(mark=float(z['markPx']), index=float(z['oraclePx']), rate=float(z['funding']), next=None, interest=float(z['openInterest']))

    def interval(self):
        return 1   # Hyperliquid pays funding every hour.

    interest = None

    def book(self):
        z = self.r.call('hyperliquid.perp.book', symbol=self.pair)
        self.r.fresh('hyperliquid.perp.book', z['time'] / 1000)
        bids, asks = ([(v['px'], v['sz']) for v in side] for side in z['levels'])
        return asks, bids

    def candles(self, interval, count):
        now = self.r.clock()
        rows = self.r.call('hyperliquid.perp.candles', symbol=self.pair, interval=interval, since=int((now - (count + 1) * STEP[interval]) * 1000), until=int(now * 1000))
        return [[v['t'] / 1000, *(float(v[k]) for k in 'ohlcv'), None] for v in rows]

    def payments(self, count):
        # One answer holds at most 500 payments, oldest first, so a longer history takes several calls.
        since, rows = int((self.r.clock() - (count + 1) * 3600) * 1000), []
        while True:
            page = self.r.call('hyperliquid.perp.funding', symbol=self.pair, since=since)
            rows += [[v['time'] / 1000, float(v['fundingRate'])] for v in page]
            if len(page) < 500:
                break
            since = page[-1]['time'] + 1
        need(rows, 'no payment returned')
        self.r.fresh('hyperliquid.perp.funding', rows[-1][0])
        return rows[-count:]


ADAPTERS = adapters()


def closed(rows, interval, now, count):
    """Closed candles only. The one still forming would leak a price that is not final."""
    step = STEP[interval]
    rows = sorted(v for v in rows if v[0] + step <= now)[-count:]
    need(rows, 'no closed candle')
    return rows, sum(round((b[0] - a[0]) / step) - 1 for a, b in zip(rows, rows[1:]))


def momentum(rows):
    """Return and taker flow over 5 closed minutes, volatility over 15."""
    close = [v[4] for v in rows]
    need(len(close) >= 16, 'needs 16 closed candles')
    volume = sum(v[5] for v in rows[-5:])
    out = dict(last_close=close[-1], ret_5m_bp=round(1e4 * (close[-1] / close[-6] - 1), 2), flow_5m=None,
               vol_15m_bp=round(statistics.stdev(1e4 * (close[i] / close[i - 1] - 1) for i in range(-15, 0)), 2))
    if rows[-1][6] is not None and volume > 0:
        out['flow_5m'] = round(2 * sum(v[6] for v in rows[-5:]) / volume - 1, 3)
    return out


def impact(side, mid, notional):
    """Average price for a market order of this size, walking the visible book. No fee: it depends on the account."""
    left, base, paid = notional, 0., 0.
    for price, size in side:
        n = min(size, left / price)
        base, paid, left = base + n, paid + n * price, left - n * price
        if left <= 1e-9 * notional:
            return dict(price=round(paid / base, 6), impact_bp=round(1e4 * abs(paid / base / mid - 1), 2))
    return None


def middle(asks, bids):
    need(asks and bids, 'one side of the book is empty')
    not_crossed(asks, bids)
    return (asks[0][0] + bids[0][0]) / 2


def snapshot(r, venue, symbol, notional):
    v = ADAPTERS[venue](r, symbol)

    def book(read):
        raw_asks, raw_bids = read()
        asks, bids = levels(raw_asks, 'low')[:20], levels(raw_bids, 'high')[:20]
        return asks, bids, middle(asks, bids)

    def bars():
        rows, gaps = closed(v.candles('1m', 17), '1m', r.clock(), 16)
        r.fresh(f'{venue}.perp.candles', rows[-1][0] + 60, CANDLE_AGE)
        need(not gaps, 'candles have a hole')
        return momentum(rows)

    jobs = dict(mark=v.mark, funding_interval=v.interval, book=lambda: book(v.book), momentum=bars)
    if v.interest:
        jobs['open_interest'] = v.interest
    if v.interest_change:
        jobs['open_interest_change'] = v.interest_change
    if v.spot_book:
        jobs['spot_book'] = lambda: book(v.spot_book)
    got = r.gather(jobs)
    mark, hours = got.get('mark') or {}, got.get('funding_interval')
    asks, bids, mid = got.get('book') or ([], [], None)
    spot = (got.get('spot_book') or (0, 0, None))[2]
    interest = got.get('open_interest', mark.get('interest'))
    bp = lambda a, b: round(1e4 * (a / b - 1), 2) if a and b else None
    up, down = sum(q for _, q in bids), sum(q for _, q in asks)
    change = got.get('open_interest_change')
    out = dict(
        schema='perp.snapshot/1', venue=venue, symbol=symbol, instrument=v.pair, observed=round(r.clock(), 3),
        price=dict(mark=mark.get('mark'), index=mark.get('index'), mark_index_bp=bp(mark.get('mark'), mark.get('index')), mid=mid, spot_mid=spot, basis_bp=bp(mid, spot)),
        funding=dict(rate=mark.get('rate'), interval_h=hours, per_day_pct=round(mark['rate'] * 24 / hours * 100, 5) if mark and hours else None, next=mark.get('next')),
        open_interest=dict(base=interest, usd=round(interest * mark['mark']) if interest and mark else None, change_1h_pct=None if change is None else round(change * 100, 3)),
        book=dict(spread_bp=round(1e4 * (asks[0][0] - bids[0][0]) / mid, 3), imbalance_20=round((up - down) / (up + down), 4), asks=asks[:5], bids=bids[:5]) if mid else None,
        momentum=got.get('momentum'),
        order=dict(notional_usd=notional, buy=impact(asks, mid, notional), sell=impact(bids, mid, notional)) if mid else None,
        not_published=list(v.not_published), **r.footer(venue))
    return out, bool(mark or mid)


def history(r, venue, symbol, kind, interval, count):
    v = ADAPTERS[venue](r, symbol)
    out = dict(schema=f'perp.{kind}/1', venue=venue, symbol=symbol, instrument=v.pair, observed=round(r.clock(), 3))

    def candles():
        rows, gaps = closed(v.candles(interval, count), interval, r.clock(), count)
        r.fresh(f'{venue}.perp.candles', rows[-1][0] + STEP[interval], STEP[interval] + CANDLE_AGE)
        return dict(interval=interval, columns=['open_time', 'open', 'high', 'low', 'close', 'volume', 'taker_buy_volume'], gaps=gaps, rows=rows)

    def funding():
        return dict(columns=['time', 'rate'], rows=v.payments(count))

    got = r.gather({kind: dict(candles=candles, funding=funding)[kind]})
    return out | got.get(kind, dict(rows=[])) | r.footer(venue), bool(got)


def main(argv=None, reader=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', choices=('snapshot', 'candles', 'funding', 'watch'))
    p.add_argument('--venue', choices=VENUES, default=VENUES[0])
    p.add_argument('--symbol', default='BTC', help='base coin, for example BTC')
    p.add_argument('--interval', choices=STEP, default='1m')
    p.add_argument('--limit', type=int, default=100, help='rows of history, 1 to 10000')
    p.add_argument('--notional', type=float, default=1000, help='order size in USD for the price impact')
    p.add_argument('--every', type=float, default=10, help='watch: seconds between snapshots, 3 or more')
    p.add_argument('--for', type=float, default=600, dest='seconds', help='watch: seconds until it stops, up to 14400')
    a = p.parse_args(argv)
    symbol = a.symbol.upper()
    if not symbol.isalnum() or not 1 <= a.limit <= 10000 or not 0 < a.notional < 1e9 or not 3 <= a.every <= 600 or not 0 < a.seconds <= 14400:
        p.error('symbol must be letters and digits, limit 1 to 10000, notional above 0, --every 3 to 600, --for up to 14400')
    r = reader or Reader()
    if a.command == 'watch':
        return stream(lambda: (snapshot(r.again(), a.venue, symbol, a.notional)[0], bool(r.held)), a.every, a.seconds)
    if a.command == 'snapshot':
        out, usable = snapshot(r, a.venue, symbol, a.notional)
    else:
        out, usable = history(r, a.venue, symbol, a.command, a.interval, a.limit)
    return say(out, usable, bool(r.held))


if __name__ == '__main__':
    sys.exit(main())
