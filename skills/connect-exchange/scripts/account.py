"""Read your own positions and fills. The only script of this pack that uses a key, and it can only read.

The key stays in a file on this computer. It is never printed, never taken from the command line, and a key that can
do more than read is refused."""
import argparse, hashlib, hmac, os, stat
from pathlib import Path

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


VENUES = ('binance', 'hyperliquid', 'polymarket')
LICENCES = {'binance': 'no', 'hyperliquid': 'unknown', 'polymarket': 'unknown'}
HOSTS = {'fapi.binance.com': {'per_minute': 2400, 'used_header': 'x-mbx-used-weight-1m'}, 'api.binance.com': {'per_minute': 6000, 'used_header': 'x-mbx-used-weight-1m'}, 'api.hyperliquid.xyz': {'per_minute': 1200}}
SOURCES = {
    'binance.account.key': {'url': 'https://api.binance.com/sapi/v1/account/apiRestrictions'},
    'binance.account.perp_positions': {'url': 'https://fapi.binance.com/fapi/v3/positionRisk'},
    'binance.account.perp_fills': {'url': 'https://fapi.binance.com/fapi/v1/userTrades'},
    'binance.account.prediction_wallets': {'url': 'https://api.binance.com/sapi/v1/w3w/wallet/prediction/wallet/list'},
    'binance.account.prediction_positions': {'url': 'https://api.binance.com/sapi/v1/w3w/wallet/prediction/position/list'},
    'binance.account.prediction_settled': {'url': 'https://api.binance.com/sapi/v1/w3w/wallet/prediction/position/settled-history'},
    'hyperliquid.account.perp_positions': {'url': 'https://api.hyperliquid.xyz/info', 'body': {'type': 'clearinghouseState', 'user': '{address}'}, 'max_age': 120},
    'hyperliquid.account.perp_fills': {'url': 'https://api.hyperliquid.xyz/info', 'body': {'type': 'userFills', 'user': '{address}'}},
    'polymarket.account.prediction_positions': {'url': 'https://data-api.polymarket.com/v2/positions?user={address}&status={status}&limit={limit}'},
}
# <<< shared core

HOME = Path.home() / '.config' / 'trading-desk'
FORM = '''# Read-only {venue} key. Paste each value after its equals sign, save, and close this file.
# In the key settings only "Enable Reading" may be ticked.
api_key=
api_secret=
'''
HARMLESS = {'enableReading', 'enableFixReadOnly', 'ipRestrict'}   # Everything else a key can switch on lets it act.
HINTS = {'-2008': 'the venue does not know this key, paste it again or make a new one', '-1021': 'the clock of this computer is off, set it to automatic', '-1022': 'the secret does not belong to this key, paste it again',
         '-2014': 'the key is not written correctly, paste it again', '-2015': 'the venue refused: wrong key, an IP address that is not on its list, or a permission it does not have'}


def key_file(venue):
    return HOME / f'{venue}.key'


def setup(venue):
    """Create the empty form. A file that exists is left alone."""
    path = key_file(venue)
    HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as f:
            f.write(FORM.format(venue=venue))
        made = True
    except FileExistsError:
        made = False
    return dict(schema='account.setup/1', file=str(path), created=made, next='Open this file in a text editor, paste the two values yourself, save, then run check. Do not paste a key into a chat.')


def read_key(venue):
    path = key_file(venue)
    need(path.is_file(), 'no key file yet, run setup first')
    if os.name == 'posix':
        need(not path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO), f'other users of this computer can open the key file, run: chmod 600 {path}')
    pairs = dict(line.split('=', 1) for line in path.read_text().splitlines() if '=' in line and not line.startswith('#'))
    key, secret = (pairs.get(k, '').strip() for k in ('api_key', 'api_secret'))
    need(key and secret, 'the key file is still empty, paste the two values into it')
    need(key.isalnum() and secret.isalnum(), 'the key file holds something else than a key and a secret, paste the two values again')
    return key, secret


def number(v):
    return None if v in (None, '') else float(v)


class Binance(Venue):
    needs = 'key'

    def __init__(self, r, address):
        self.r = r
        self.key, self.secret = read_key('binance')

    def signed(self, source, **values):
        query = urllib.parse.urlencode(values | dict(recvWindow=5000, timestamp=int(self.r.clock() * 1000)))
        sign = hmac.new(self.secret.encode(), query.encode(), hashlib.sha256).hexdigest()
        try:
            return self.r.call(source, _head={'X-MBX-APIKEY': self.key}, _query=f'?{query}&signature={sign}')
        except Limited:
            raise
        except Missing as e:
            raise Missing(next((f'{e}: {v}' for k, v in HINTS.items() if f'({k})' in str(e)), str(e))) from None

    def permissions(self):
        z = self.signed('binance.account.key')
        extra = sorted(k for k, v in z.items() if v is True and k not in HARMLESS)
        return dict(read_only=bool(z.get('enableReading')) and not extra, can_also=extra, ip_restricted=bool(z.get('ipRestrict')))

    def guard(self):
        p = self.permissions()
        need(p['read_only'], 'this key can do more than read (' + ', '.join(p['can_also']) + '), make a new one with only reading enabled' if p['can_also'] else 'reading is not enabled for this key')

    def perp_positions(self):
        for z in self.signed('binance.account.perp_positions'):
            size = float(z['positionAmt'])
            if size:
                yield dict(kind='perp', instrument=z['symbol'], side='Long' if size > 0 else 'Short', size=abs(size), entry=number(z['entryPrice']), price=number(z['markPrice']),
                           unrealized=number(z['unRealizedProfit']), liquidation=number(z['liquidationPrice']) or None)

    def wallets(self):
        return [w['walletAddress'] for w in self.signed('binance.account.prediction_wallets')['wallets']]

    def prediction_positions(self):
        for w in self.wallets():
            for z in self.signed('binance.account.prediction_positions', walletAddress=w, limit=100)['positions']:
                yield dict(kind='prediction', instrument=z.get('marketTopicTitle') or z['marketTitle'], side=z['outcomeName'], size=number(z['shares']), entry=number(z['avgPrice']),
                           price=number(z['currentPrice']), unrealized=number(z['unrealizedPnl']), ends=z['endDate'] / 1000 if z.get('endDate') else None)

    def perp_fills(self, symbol, limit):
        for z in self.signed('binance.account.perp_fills', symbol=symbol + 'USDT', limit=limit):
            yield dict(kind='perp', time=z['time'] / 1000, instrument=z['symbol'], action=z['side'].lower(), price=number(z['price']), size=number(z['qty']), fee=number(z['commission']), realized=number(z['realizedPnl']))

    def prediction_settled(self, limit):
        for w in self.wallets():
            for z in self.signed('binance.account.prediction_settled', walletAddress=w, limit=limit)['positions']:
                yield dict(kind='prediction', time=(z.get('settledDate') or z['endDate']) / 1000, instrument=z.get('marketTopicTitle') or z['marketTitle'], side=z['outcomeName'], price=number(z['avgPrice']),
                           size=number(z['shares']), won=z.get('isWinner'), realized=number(z['realizedPnl']))


class Hyperliquid(Venue):
    needs = 'address'

    def __init__(self, r, address):
        need(address and address.startswith('0x') and len(address) == 42 and address[2:].isalnum(), 'give the public address of the account with --address 0x…')
        self.r, self.address = r, address

    def guard(self):
        pass

    def perp_positions(self):
        z = self.r.call('hyperliquid.account.perp_positions', address=self.address)
        self.r.fresh('hyperliquid.account.perp_positions', z['time'] / 1000)
        for p in (v['position'] for v in z['assetPositions']):
            size = float(p['szi'])
            yield dict(kind='perp', instrument=p['coin'], side='Long' if size > 0 else 'Short', size=abs(size), entry=number(p['entryPx']), price=round(abs(float(p['positionValue']) / size), 8),
                       unrealized=number(p['unrealizedPnl']), liquidation=number(p.get('liquidationPx')))

    def perp_fills(self, symbol, limit):
        rows = self.r.call('hyperliquid.account.perp_fills', address=self.address)
        for z in sorted(rows, key=lambda z: -z['time'])[:limit]:
            yield dict(kind='perp', time=z['time'] / 1000, instrument=z['coin'], action=dict(B='buy', A='sell').get(z['side'], z['side']), price=number(z['px']), size=number(z['sz']), fee=number(z['fee']), realized=number(z['closedPnl']))


class Polymarket(Venue):
    needs = 'address'
    __init__, guard = Hyperliquid.__init__, Hyperliquid.guard

    def rows(self, status, limit):
        return self.r.call('polymarket.account.prediction_positions', address=self.address, status=status, limit=limit)['data']

    def prediction_positions(self):
        for z in self.rows('OPEN', 100):
            yield dict(kind='prediction', instrument=z['title'], side=z['outcome'], size=number(z['current_size']), entry=number(z['avg_price']), price=number(z.get('current_price')), unrealized=number(z['unrealized_pnl']), ends_on=z.get('end_date'))

    def prediction_settled(self, limit):
        for z in self.rows('CLOSED', limit):
            yield dict(kind='prediction', time=z.get('last_event_at'), instrument=z['title'], side=z['outcome'], price=number(z['avg_price']), size=number(z.get('total_size')), realized=number(z['realized_pnl']))


ADAPTERS = adapters()


def main(argv=None, reader=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('command', choices=('setup', 'check', 'positions', 'history'))
    p.add_argument('--venue', choices=VENUES, default=VENUES[0])
    p.add_argument('--address', help='public address of the account, for a venue that needs no key')
    p.add_argument('--symbol', default='BTC', help='history: coin of the perp fills, where the venue asks for one')
    p.add_argument('--limit', type=int, default=50, help='history: rows of each kind, 1 to 100')
    a = p.parse_args(argv)
    if not a.symbol.isalnum() or not 1 <= a.limit <= 100:
        p.error('symbol must be letters and digits, limit 1 to 100')
    keyed = ADAPTERS[a.venue].needs == 'key'
    if a.command == 'setup':
        return say(setup(a.venue) if keyed else dict(schema='account.setup/1', next=f'{a.venue} needs no key. Give the public address of the account with --address.'))
    r = reader or Reader()
    head = dict(schema=f'account.{a.command}/1', venue=a.venue, observed=round(r.clock(), 3))

    def ready():
        v = ADAPTERS[a.venue](r, a.address)
        v.guard()
        return v

    if a.command == 'check' and keyed:
        found = r.gather(dict(key=lambda: ADAPTERS[a.venue](r, a.address).permissions())).get('key')
        say(head | dict(key=found) | r.footer(a.venue))
        return 0 if found and found['read_only'] else 3 if r.held else 4
    v = r.gather(dict(account=ready)).get('account')
    if not v:
        return say(head | dict(rows=[]) | r.footer(a.venue), False, bool(r.held))
    # Explicit read-only operations. No method names from data or CLI strings.
    offered = {}
    if a.command == 'history':
        if hasattr(v, 'perp_fills'):
            offered['perp'] = lambda: list(v.perp_fills(a.symbol.upper(), a.limit))
        if hasattr(v, 'prediction_settled'):
            offered['prediction'] = lambda: list(v.prediction_settled(a.limit))
    else:
        if hasattr(v, 'perp_positions'):
            offered['perp'] = lambda: list(v.perp_positions())
        if hasattr(v, 'prediction_positions'):
            offered['prediction'] = lambda: list(v.prediction_positions())
    got = r.gather(offered)
    rows = [x for k in offered for x in got.get(k, [])]
    if a.command == 'check':
        return say(head | dict(open_positions=len(rows) if got else None, note='An address without activity and a wrong address look the same. If you expect positions, compare the address again.') | r.footer(a.venue), bool(got), bool(r.held))
    return say(head | dict(read=sorted(got), rows=rows, not_published=sorted({'perp', 'prediction'} - set(offered))) | r.footer(a.venue), bool(got), bool(r.held))


if __name__ == '__main__':
    sys.exit(main())
