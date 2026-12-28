"""Draw the chart pictures of the README into docs/img, light and dark.

python3 tools/draw.py

Every price is made up. The results drawn next to them are worked out by the skills' own code."""
import importlib.util, math, random, sys, types
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core.indicators import ema, indicators
from core.money import cost, implied
from core.odds import shifted

SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, 'SF Mono', Menlo, Consolas, monospace"
THEMES = dict(
    dark=dict(page='#0d1117', card='#151b23', line='#3d444d', grid='#212830', ink='#f0f6fc', soft='#9198a1', up='#3fb950', down='#f85149', fast='#58a6ff', slow='#bc8cff', on='#04120a', bubble='#1f3a5f'),
    light=dict(page='#ffffff', card='#f6f8fa', line='#d1d9e0', grid='#eaeef2', ink='#1f2328', soft='#59636e', up='#1a7f37', down='#cf222e', fast='#0969da', slow='#8250df', on='#ffffff', bubble='#ddf4ff'))


def skill(name, script):
    spec = importlib.util.spec_from_file_location(script, ROOT / f'skills/{name}/scripts/{script}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def candles(points, wick, noise, seed):
    """Candles that pass through the points [(index, price)], as [time, open, high, low, close, volume]."""
    rng, rows, before = random.Random(seed), [], points[0][1]
    fixed = dict(points)
    for (a, p), (b, q) in zip(points, points[1:]):
        for i in range(a, b):
            c = fixed.get(i + 1) or p + (q - p) * (i + 1 - a) / (b - a) + rng.gauss(0, noise)
            top, low = max(before, c) + abs(rng.gauss(0, wick)), min(before, c) - abs(rng.gauss(0, wick))
            rows.append([i, before, top, low, c, 40 + 60 * rng.random() + 900 * abs(c - before) / before * 1e3 / 4])
            before = c
    return rows


class Picture:
    def __init__(self, theme, width, height, title, text):
        self.t, self.w, self.h = THEMES[theme], width, height
        self.parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="t d" font-family="{SANS}">',
                      f'<title id="t">{escape(title)}</title><desc id="d">{escape(text)}</desc>']
        self.box(1, 1, width - 2, height - 2, 'page', r=16, stroke='line')

    def ink(self, name):
        return self.t.get(name, name)

    def box(self, x, y, w, h, fill, r=0, stroke=None, alpha=1):
        self.parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" fill="{self.ink(fill)}"' + (f' rx="{r}"' if r else '') + (f' stroke="{self.ink(stroke)}" stroke-width="1.5"' if stroke else '') + (f' opacity="{alpha}"' if alpha < 1 else '') + '/>')

    def line(self, x1, y1, x2, y2, color='line', w=1.5, dash=None):
        self.parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{self.ink(color)}" stroke-width="{w}"' + (f' stroke-dasharray="{dash}"' if dash else '') + '/>')

    def path(self, points, color, w=2.5, fill=None, alpha=1):
        d = 'M' + 'L'.join(f'{x:.1f} {y:.1f}' for x, y in points)
        self.parts.append(f'<path d="{d}{"Z" if fill else ""}" fill="{self.ink(fill) if fill else "none"}"' + ('' if fill else f' stroke="{self.ink(color)}" stroke-width="{w}" stroke-linejoin="round" stroke-linecap="round"') + (f' opacity="{alpha}"' if alpha < 1 else '') + '/>')

    def text(self, x, y, s, size=18, color='ink', bold=False, mono=False, anchor='start'):
        self.parts.append(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{self.ink(color)}"' + (' font-weight="700"' if bold else '') + (f' font-family="{MONO}"' if mono else '') + (f' text-anchor="{anchor}"' if anchor != 'start' else '') + f'>{escape(s)}</text>')

    def tag(self, x, y, s, fill, color='on', size=17):
        """A price label on the axis."""
        w = len(s) * size * .61 + 14
        self.box(x, y - 14, w, 28, fill, r=4)
        self.text(x + 7, y + 6, s, size, color, True, True)

    def chart(self, rows, x, y, w, h, low, high, ticks, unit='{:,.0f}'):
        """Grid, axis and candles. Returns the functions that place an index and a price."""
        step = w / len(rows)
        at, level = lambda i: x + (i - rows[0][0] + .5) * step, lambda p: y + h * (high - p) / (high - low)
        for p in ticks:
            self.line(x, level(p), x + w, level(p), 'grid')
            self.text(x + w + 10, level(p) + 6, unit.format(p), 17, 'soft', mono=True)
        for i, o, top, bottom, c, *_ in rows:
            color = 'up' if c >= o else 'down'
            self.line(at(i), level(top), at(i), level(bottom), color, 2)
            self.box(at(i) - step * .34, level(max(o, c)), step * .68, max(2, abs(level(o) - level(c))), color, r=1)
        return at, level

    def save(self, name):
        (ROOT / f'docs/img/{name}.svg').write_text('\n'.join(self.parts + ['</svg>']) + '\n')


def hero(theme):
    fee, target = dict(model='min', rate=.02), 50412.
    buy, market = cost([[.62, 500]], 10, fee), implied([[.62, 1]], [[.40, 1]])
    chance = shifted(market, 1, .18)
    assert buy['breakeven'] + .02 <= chance
    rows = candles([(0, 50310), (30, 50365), (52, 50290), (70, 50352), (84, 50448), (94, 50392), (102, 50440), (107, 50412), (108, 50396), (109, 50404), (110, 50431)], 9, 12, 11)
    fast, slow, rsi = ema([r[4] for r in rows], 2 / 8), ema([r[4] for r in rows], 2 / 22), indicators(rows)['rsi14']
    seen = rows[-52:]
    p = Picture(theme, 1280, 680, 'Crypto trading skills for AI agents', f'A one-minute BTC chart with candles, moving averages, volume and RSI. Next to it a chat: is Up worth 62 cents? Enter at 62 cents or less. The forecast says {chance:.1%}, break-even is {buy["breakeven"]:.1%}, the market says {market:.1%}. Made-up prices.')
    p.text(40, 62, 'Is this trade worth its price?', 40, bold=True)
    p.text(40, 96, 'Trading skills for Claude, Codex and Gemini: read the market, plan the entry, keep the score.', 21, 'soft')
    x, w = 40, 730
    p.text(x, 146, 'BTC', 21, bold=True)
    p.text(x + 52, 146, '1m', 19, 'soft', mono=True)
    for k, (name, color) in enumerate((('EMA 7', 'fast'), ('EMA 21', 'slow'))):
        p.line(x + 110 + k * 112, 140, x + 134 + k * 112, 140, color, 3)
        p.text(x + 141 + k * 112, 146, name, 17, 'soft')
    low, high = min(r[3] for r in seen) - 6, max(r[2] for r in seen) + 10
    step = w / len(seen)
    p.box(x + w - 3 * step, 165, 3 * step, 435, 'fast', alpha=.12)
    p.text(x + w, 158, 'this session', 17, 'fast', anchor='end')
    at, level = p.chart(seen, x, 165, w, 285, low, high, [v for v in range(50200, 50600, 50) if low + 8 < v < high - 8 and abs(v - 50412) > 18 and abs(v - 50431) > 18])
    p.line(x, level(target), x + w, level(target), 'soft', 2, '7 6')
    p.text(x + 6, level(target) - 9, 'target', 17, 'soft')
    for values, color in ((slow, 'slow'), (fast, 'fast')):
        p.path([(at(r[0]), level(values[r[0]])) for r in seen], color)
    p.tag(x + w + 4, level(target) + 7, f'{target:,.0f}', 'soft', 'page')
    p.tag(x + w + 4, level(rows[-1][4]) - 7, f'{rows[-1][4]:,.0f}', 'up')
    most = max(r[5] for r in seen)
    for r in seen:
        p.box(at(r[0]) - step * .34, 512 - 46 * r[5] / most, step * .68, 46 * r[5] / most, 'up' if r[4] >= r[1] else 'down', alpha=.55)
    p.text(x + w + 10, 508, 'Volume', 17, 'soft')
    place = lambda v: 600 - 70 * v / 100
    for v in (30, 70):
        p.line(x, place(v), x + w, place(v), 'line', 1.5, '4 5')
        p.text(x + w + 10, place(v) + 6, str(v), 17, 'soft', mono=True)
    p.path([(at(r[0]), place(rsi[r[0]])) for r in seen], 'slow')
    p.text(x + w + 38, place(50) + 6, f'RSI {rsi[-1]:.0f}', 17, 'soft')
    a, b = 890, 350
    p.box(a, 122, b, 490, 'card', r=14, stroke='line')
    p.box(a + 48, 142, b - 68, 74, 'bubble', r=12)
    p.text(a + 64, 172, 'BTC, this 5-minute session.', 18)
    p.text(a + 64, 199, 'Is Up worth 62¢?', 18)
    p.text(a + 24, 252, 'Your agent', 18, 'soft', True)
    p.box(a + 24, 268, b - 48, 62, 'up', r=10)
    p.text(a + b / 2, 309, 'ENTER at 62¢ or less', 24, 'on', True, anchor='middle')
    for k, (name, value, color) in enumerate((('Forecast', chance, 'up'), ('Break-even', buy['breakeven'], 'ink'), ('Market', market, 'ink'))):
        y = 372 + k * 38
        p.text(a + 24, y, name, 19, 'soft')
        p.text(a + b - 24, y, f'{value:.1%}', 21, color, True, True, 'end')
        p.line(a + 24, y + 13, a + b - 24, y + 13, 'line', 1)
    p.text(a + 24, 496, f'${buy["spent"]:.0f} buys', 19, 'soft')
    p.text(a + b - 24, 496, f'{buy["shares"]:.1f} shares', 19, 'ink', True, True, 'end')
    p.text(a + 24, 530, 'Most you can lose', 19, 'soft')
    p.text(a + b - 24, 530, f'${buy["spent"]:.0f}', 19, 'down', True, True, 'end')
    p.text(a + 24, 576, 'Paper trade. The forecast is untested.', 17, 'soft')
    p.text(40, 652, 'Drawing with made-up prices. The skills answer in the chat and cannot place an order.', 17, 'soft')
    p.save(f'hero-{theme}')


def plan(theme):
    entry, stop, target, risk = 50459.1, 50200., 51200., 20.
    f = dict(leans='Long', push=2, made=0, expiry=14400, market=dict(coin='BTC', venue='demo'))
    d = dict(symbol='BTC', venue='demo', price=dict(mid=50458.6), funding=dict(per_day_pct=.03), order=dict(notional_usd=4000, buy=dict(price=entry, impact_bp=.1), sell=dict(price=50458.1, impact_bp=.1)))
    verdict, _, out, _ = skill('trade-advisor', 'advise').perp(f, d, .02, stop, target, risk, 5)
    assert verdict == 'ENTER', verdict
    rows = candles([(0, 50060), (12, 50330), (20, 50210), (34, 50760), (42, 50640), (50, 50459), (53, 50520), (56, 50440), (60, 50610)], 32, 34, 5)
    p = Picture(theme, 1280, 560, 'A long trade with its entry, stop and target', f'Candles on a 15-minute BTC chart. Entry {entry:,.0f}, stop {stop:,.0f}, target {target:,.0f}. The size is chosen so that the stop costs {risk:.0f} dollars. Made-up prices.')
    x, w = 40, 760
    p.text(x, 54, 'BTC perp', 22, bold=True)
    p.text(x + 106, 54, '15m', 19, 'soft', mono=True)
    p.text(x + 170, 54, 'Entry, stop and target before the trade', 20, 'soft')
    low, high, y, h = 49960, 51290, 80, 410
    level = lambda v: y + h * (high - v) / (high - low)
    start = x + 50 * w / 72
    p.box(start, level(target), x + w - start, level(entry) - level(target), 'up', alpha=.2)
    p.box(start, level(entry), x + w - start, level(stop) - level(entry), 'down', alpha=.2)
    for v in (50000, 50400, 50800):
        p.line(x, level(v), start, level(v), 'grid')
        if abs(v - entry) > 70:
            p.text(x + w + 10, level(v) + 6, f'{v:,.0f}', 17, 'soft', mono=True)
    p.chart(rows, x, y, w * 60 / 72, h, low, high, [])
    for v, color in ((target, 'up'), (entry, 'fast'), (stop, 'down')):
        p.line(start, level(v), x + w, level(v), color, 2.5)
        p.tag(x + w + 4, level(v), f'{v:,.0f}', color, 'on' if theme == 'dark' else 'page')
    p.text(x + w - 10, level(target) + 26, f'target +${out["ticket"]["gain_at_target"]:.2f}', 19, 'up', True, anchor='end')
    p.text(x + w - 10, level(stop) - 12, f'stop −${risk:.0f}', 19, 'down', True, anchor='end')
    a, b = 910, 330
    p.box(a, 60, b, 430, 'card', r=14, stroke='line')
    p.text(a + 24, 100, 'LONG', 24, 'up', True)
    p.text(a + b - 24, 100, 'trade-advisor', 17, 'soft', mono=True, anchor='end')
    ticket = out['ticket']
    for k, (name, value, color) in enumerate((('Entry', f'{entry:,.1f}', 'ink'), ('Stop', f'{stop:,.1f}', 'down'), ('Target', f'{target:,.1f}', 'up'), ('Size', f'{ticket["size"]:.4f} BTC', 'ink'), ('Reward to risk', f'{out["reward_to_risk"]:.2f}', 'ink'),
                                              ('Break-even', f'{out["breakeven"]:.1%}', 'ink'), ('Forecast', f'{out["chance_target_first"]:.1%}', 'ink'))):
        yy = 146 + k * 40
        p.text(a + 24, yy, name, 18, 'soft')
        p.text(a + b - 24, yy, value, 18, color, True, True, 'end')
        p.line(a + 24, yy + 13, a + b - 24, yy + 13, 'line', 1)
    p.box(a + 24, 422, b - 48, 50, 'page', r=10, stroke='fast')
    p.box(a + 38, 441, 12, 12, 'fast', r=6)
    p.text(a + 60, 453, 'trade-watch is on', 18, 'ink', True)
    p.text(40, 532, 'Drawing with made-up prices. The forecast is untested. A stop that has to hold belongs at the exchange.', 17, 'soft')
    p.save(f'plan-{theme}')


def book(theme):
    rng, mid, spend = random.Random(4), 50460., 50000
    ladder = lambda way: [(mid + way * (.5 + 2 * i), round(.03 + .05 * i * rng.uniform(.5, 1.4) + .12 * rng.random(), 3)) for i in range(26)]
    asks, bids = ladder(1), ladder(-1)
    fill = skill('perp-market-data', 'perp').impact(asks, mid, spend)
    average, impact = fill['price'], fill['impact_bp']
    coins, eaten, left = spend / average, 0, spend
    while left > 1e-6 * spend:
        left -= min(left, asks[eaten][0] * asks[eaten][1])
        eaten += 1
    p = Picture(theme, 1280, 540, 'What a 50,000 dollar market buy costs', f'An order book with its depth curve. A market buy of 50,000 dollars takes the first {eaten} ask levels and fills at {average:,.1f} on average, {impact:.1f} basis points above the middle. Made-up prices.')
    x, w, y, h = 40, 700, 90, 370
    p.text(x, 54, 'Order book depth', 22, bold=True)
    p.text(x + 200, 54, 'What would a $50k market buy cost me?', 20, 'soft')
    total = lambda rows: [sum(s for _, s in rows[:i + 1]) for i in range(len(rows))]
    ca, cb = total(asks), total(bids)
    most, reach = max(ca[-1], cb[-1]) * 1.08, 52
    at, level = lambda v: x + w * (v - mid + reach) / (2 * reach), lambda v: y + h * (1 - v / most)
    for v in range(0, int(most) + 1, 5):
        p.line(x, level(v), x + w, level(v), 'grid')
        if v:
            p.text(x + w + 8, level(v) + 6, str(v), 17, 'soft', mono=True)

    def steps(rows, sums, end):
        points, before = [(at(rows[0][0]), level(0))], 0.
        for (price, _), s in zip(rows, sums):
            points += [(at(price), level(before)), (at(price), level(s))]
            before = s
        return points + [(end, level(before))]
    for rows, sums, color, end in ((bids, cb, 'up', x), (asks, ca, 'down', x + w)):
        line = steps(rows, sums, end)
        p.path(line + [(end, level(0))], color, fill=color, alpha=.18)
        p.path(line, color, 3)
    last = asks[eaten - 1][0]
    cut = [q for q in steps(asks, ca, x + w) if q[0] <= at(last) + .1][:2 * eaten]
    p.path(cut + [(at(last), level(coins)), (at(last), level(0))], 'down', fill='down', alpha=.55)
    p.line(at(mid), y - 8, at(mid), y + h, 'soft', 2, '6 6')
    p.line(at(last) - 14, level(coins) - 6, at(last) - 14, level(coins) - 62, 'ink')
    p.text(at(last) - 22, level(coins) - 96, 'your $50k', 19, 'ink', True)
    p.text(at(last) - 22, level(coins) - 73, f'takes {eaten} levels', 17, 'soft')
    p.text(at(mid), y + h + 26, f'mid {mid:,.0f}', 17, 'soft', mono=True, anchor='middle')
    p.text(x + 90, y + h + 26, 'bids', 18, 'up', True)
    p.text(x + w - 90, y + h + 26, 'asks', 18, 'down', True, anchor='end')
    p.text(x + w, y + h + 26, 'BTC', 17, 'soft', mono=True)
    a, b, line = 780, 460, 27
    p.box(a, 30, b, 444, 'card', r=14, stroke='line')
    p.text(a + 24, 62, 'Price', 17, 'soft')
    p.text(a + b - 24, 62, 'Size', 17, 'soft', anchor='end')
    show = 6
    wide = max(s for _, s in asks[:show] + bids[:5])
    for k, (price, size, color) in enumerate([(*r, 'down') for r in asks[:show][::-1]] + [(*r, 'up') for r in bids[:5]]):
        yy = 88 + k * line + (12 if k >= show else 0)
        span = 230 * size / wide
        p.box(a + b - 16 - span, yy - 19, span, 24, color, r=3, alpha=.22)
        p.text(a + 24, yy, f'{price:,.1f}', 18, color, True, True)
        p.text(a + b - 24, yy, f'{size:.3f}', 18, 'ink', mono=True, anchor='end')
    p.line(a + 24, 76 + show * line, a + b - 24, 76 + show * line, 'line', 1.5)
    for k, (name, value) in enumerate((('Average fill', f'{average:,.1f}'), ('Above the middle', f'{impact:.1f} bp, ${coins * (average - mid):.2f}'))):
        p.text(a + 24, 424 + k * 32, name, 19, 'soft')
        p.text(a + b - 24, 424 + k * 32, value, 19, 'ink', True, True, 'end')
    p.text(40, 516, 'Drawing with made-up prices. Trading fees come on top.', 17, 'soft')
    p.save(f'book-{theme}')


def journal(theme):
    rng, rows, shares = random.Random(23), [], 16
    for i in range(60):
        paid = round(rng.uniform(.55, .68), 3)
        won = rng.random() < paid
        rows.append((i, paid, won, round(shares * (won - paid), 4)))
    # The report itself comes from the skill, fed with these trades, five a day.
    j = types.SimpleNamespace(of=lambda kind: [dict(n=i, at=(i // 5) * 86400, data=dict(mode='paper', forecast=0, size=shares, cost=paid, spent=shares * paid)) for i, paid, _, _ in rows], forecast=lambda _: dict(market=dict(kind='prediction')))
    r = skill('trade-journal', 'journal').trades(j, {i: dict(net=net, won=won, outcome='Up') for i, _, won, net in rows}, 'paper', 'prediction')
    assert r['verdict'].startswith('Not enough data'), r
    p = Picture(theme, 1280, 540, 'The journal after 60 paper trades', f'Profit and loss of 60 paper trades. Win rate {r["win_rate"]:.1%}, break-even {r["breakeven"]:.1%}, net {r["net"]:+.2f} dollars. Verdict: {r["verdict"]} Made-up trades.')
    x, w, y, h = 40, 730, 90, 270
    p.text(x, 54, 'Profit and loss', 22, bold=True)
    p.text(x + 172, 54, '60 paper trades, after fees', 20, 'soft')
    curve = [0.]
    for row in rows:
        curve.append(curve[-1] + row[3])
    low, high = min(curve) - 6, max(curve) + 6
    at, level = lambda i: x + w * i / 60, lambda v: y + h * (high - v) / (high - low)
    for v in range(-100, 101, 20):
        if low < v < high:
            p.line(x, level(v), x + w, level(v), 'soft' if v == 0 else 'grid', 1.5, '6 6' if v == 0 else None)
            p.text(x + w + 10, level(v) + 6, f'{"−" if v < 0 else "+" if v else ""}${abs(v)}', 17, 'soft', mono=True)
    line = [(at(i), level(v)) for i, v in enumerate(curve)]
    p.path(line + [(at(60), level(0)), (at(0), level(0))], 'fast', fill='fast', alpha=.14)
    p.path(line, 'fast', 3)
    p.parts.append(f'<circle cx="{line[-1][0]:.1f}" cy="{line[-1][1]:.1f}" r="6" fill="{p.t["fast"]}"/>')
    middle, tall = 420, 46 / max(abs(row[3]) for row in rows)
    for i, _, won, net in rows:
        p.box(at(i) + 2, middle - net * tall if won else middle, w / 60 - 4, abs(net) * tall, 'up' if won else 'down', r=1)
    p.text(x + w + 10, middle - 10, 'won', 17, 'up')
    p.text(x + w + 10, middle + 24, 'lost', 17, 'down')
    a, b = 880, 360
    p.box(a, 60, b, 414, 'card', r=14, stroke='line')
    p.text(a + 24, 98, 'Any good?', 22, bold=True)
    p.text(a + b - 24, 98, 'trade-journal', 17, 'soft', mono=True, anchor='end')
    for k, (name, value) in enumerate((('Win rate', f'{r["win_rate"]:.1%}'), ('Break-even', f'{r["breakeven"]:.1%}'), ('Net', f'{"−" if r["net"] < 0 else "+"}${abs(r["net"]):.2f}'), ('Worst drop', f'−${r["worst_drop"]:.2f}'), ('Odds of plain luck', f'{r["chance_by_luck"]:.0%}'))):
        yy = 146 + k * 42
        p.text(a + 24, yy, name, 19, 'soft')
        p.text(a + b - 24, yy, value, 20, 'ink', True, True, 'end')
        p.line(a + 24, yy + 14, a + b - 24, yy + 14, 'line', 1)
    p.box(a + 24, 360, b - 48, 92, 'page', r=10, stroke='line')
    p.text(a + 42, 394, 'NOT ENOUGH DATA', 20, 'ink', True)
    p.text(a + 42, 426, f'60 of about {r["trades_needed"]:,} trades needed', 18, 'soft')
    p.text(40, 516, 'Drawing with made-up trades, not a track record.', 17, 'soft')
    p.save(f'journal-{theme}')
    return r


if __name__ == '__main__':
    for name in THEMES:
        for draw in (hero, plan, book, journal):
            draw(name)
