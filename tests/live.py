"""Call every registered endpoint once and check that the fields we rely on are still there. Then run each skill on each venue.

Endpoints that need a key are called without one: the venue has to answer that the key is missing, which proves the address is right and nothing more.
"""
import importlib.util, json, subprocess, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def has(data, path):
    for part in path.split('.'):
        data = data[int(part)] if isinstance(data, list) else data[part]
    return data is not None


def no_key(url):
    try:
        urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'market-data-skill/1.0'}), timeout=10)
        return 'ANSWERED WITHOUT A KEY'
    except urllib.error.HTTPError as e:
        code = json.loads(e.read() or b'{}').get('code')
        return 'ok' if code in (-1102, -2014, -2015) else f'FAILED: HTTP {e.code} ({code})'


def main():
    reg = json.loads((ROOT / 'standard/sources.json').read_text())
    perp, prediction = load(ROOT / 'skills/perp-market-data/scripts/perp.py'), load(ROOT / 'skills/prediction-market-data/scripts/prediction.py')
    account, brief = load(ROOT / 'skills/connect-exchange/scripts/account.py'), load(ROOT / 'skills/market-brief/scripts/brief.py')
    owner = dict(perp=perp, spot=perp, prediction=prediction, account=account, news=brief)
    now, bad = time.time(), 0
    ms, quarter = int(now * 1000), int(now // 900 * 900)
    r = prediction.Reader()
    values = dict(symbol='BTCUSDT', interval='1m', limit=2, start_ms=ms, until=ms, address='0x' + '1' * 40, series='KXBTC15M', status='open', timeframe='15 min', slug='btc-up-or-down-15m')
    d = r.call('binance.prediction.session', **values)['data']
    values.update(vendor=d['vendor'], market=d['ungroupedMarkets'][0]['marketId'])
    token = {'binance': d['ungroupedMarkets'][0]['outcomes'][0]['tokenId'],
             'polymarket': json.loads(r.call('polymarket.prediction.session', slug=f'btc-updown-15m-{quarter}')[0]['markets'][0]['clobTokenIds'])[0]}
    values['ticker'] = r.call('kalshi.prediction.sessions', **values)['markets'][0]['ticker']

    def check(item):
        key, spec = item
        venue, kind, _ = key.split('.')
        v = dict(values, token=token.get(venue))
        if venue == 'hyperliquid':
            v.update(symbol='BTC', since=ms - 7200000, until=ms)
        if key == 'polymarket.prediction.session':
            v['slug'] = f'btc-updown-15m-{quarter}'
        if key == 'polymarket.account.prediction_positions':
            v['status'] = 'OPEN'
        if spec.get('key'):
            return key, no_key(spec['url'])
        try:
            answer = owner[kind].Reader().call(key, **v)
            if kind == 'news':
                found = list(brief.parse(key, answer, now, 24 * 365))
                return key, 'ok' if found else 'NO HEADLINE IN A YEAR'
            if key == 'hyperliquid.account.perp_fills' and answer == []:
                return key, 'ok'   # The empty account has no trades. The field names are covered by the offline tests.
            lost = []
            for path in spec['gives']:
                try:
                    ok = has(answer, path)
                except (KeyError, IndexError, TypeError, ValueError):
                    ok = False
                if not ok:
                    lost.append(path)
            return key, 'ok' if not lost else 'FIELDS GONE: ' + ', '.join(lost)
        except tuple(m.Missing for m in owner.values()) as e:
            return key, f'FAILED: {e}'

    with ThreadPoolExecutor(6) as pool:
        for key, state in pool.map(check, reg['sources'].items()):
            bad += state != 'ok'
            print(f'{key:34} {state}')
    runs = [('perp-market-data/scripts/perp.py', c, '--venue', v) for v in perp.VENUES for c in ('snapshot', 'candles', 'funding')]
    runs += [('prediction-market-data/scripts/prediction.py', c, '--venue', v, '--frame', f) for v, a in prediction.ADAPTERS.items() for f in a.frames for c in ('snapshot', 'results')]

    runs += [('market-brief/scripts/brief.py', '--hours', '168')]

    def execute(args):
        p = subprocess.run([sys.executable, str(ROOT / 'skills' / args[0]), *args[1:]], capture_output=True, text=True, timeout=60)
        return args, p.returncode, json.loads(p.stdout) if p.stdout else {}, p.stderr[-200:]

    with ThreadPoolExecutor(4) as pool:
        for args, code, out, err in pool.map(execute, runs):
            bad += code != 0
            print(f'{" ".join(args[1:]):52} exit {code}  missing {[m["field"] + ": " + m["reason"] for m in out.get("missing", [])]} {err}')
    print('all good' if not bad else f'{bad} problems')
    return bool(bad)


if __name__ == '__main__':
    sys.exit(main())
