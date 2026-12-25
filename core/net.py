import json, math, sys, time
import urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime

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
