<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/hero-dark.svg">
    <img src="docs/img/hero-light.svg" width="900" alt="A BTC candlestick chart with moving averages, volume and RSI, next to a chat with your agent. Is Up worth 62 cents? Enter at 62 cents or less. The forecast says 65.2%, break-even is 62.8%, the market says 61.0%. Made-up prices.">
  </picture>
</p>

# Crypto Trading Skills

Sixteen trading skills for Claude, Codex and Gemini, made for crypto perps and up/down markets. Ask whether a trade is worth its price, get the highest price to pay and the size that fits your risk, and find out later whether the call was any good. Paper trades only.

[![test](https://github.com/jackyphan201/crypto-trading-skills/actions/workflows/test.yml/badge.svg)](https://github.com/jackyphan201/crypto-trading-skills/actions/workflows/test.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-0969da)](LICENSE)

Works with Binance, Hyperliquid, Polymarket and Kalshi. Plain Python, nothing to `pip install`, no key needed for market data. It can't place an order.

[What you can ask](#what-you-can-ask) · [Install](#install) · [Start here](#start-here) · [One session](#one-session-start-to-finish) · [The sixteen](#the-sixteen) · [Does it make money?](#does-it-make-money) · [Tiếng Việt](docs/HUONG-DAN.md)

## What you can ask

### "Where do I get in, and where am I wrong?"

Name a stop, a target and the most you're willing to lose. [trade-advisor](skills/trade-advisor/SKILL.md) works out the size and how often the target has to come first to pay for the trade. [trade-watch](skills/trade-watch/SKILL.md) tells you when the price reaches either one.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/plan-dark.svg">
    <img src="docs/img/plan-light.svg" width="900" alt="A 15-minute BTC chart with a long trade: entry 50,459, stop 50,200, target 51,200. The size is 0.0640 BTC, so the stop costs 20 dollars. Break-even 31.3%, forecast 33.4%. Made-up prices.">
  </picture>
</p>

### "What will this order really cost me?"

[perp-market-data](skills/perp-market-data/SKILL.md) walks the live order book with your order size and returns the average fill, next to funding, open interest and momentum.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/book-dark.svg">
    <img src="docs/img/book-light.svg" width="900" alt="An order book with its depth curve. A 50,000 dollar market buy takes six ask levels and fills 1.3 basis points above the middle. Made-up prices.">
  </picture>
</p>

### "Are my calls any good?"

[trade-journal](skills/trade-journal/SKILL.md) locks each call before the result exists, then scores it after fees. Being up $45 after 60 trades can still be luck, and it will say so.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/journal-dark.svg">
    <img src="docs/img/journal-light.svg" width="900" alt="Profit and loss of 60 paper trades. Win rate 66.7%, break-even 61.9%, net plus 45.60 dollars, 27% odds of plain luck. Verdict: not enough data. Made-up trades.">
  </picture>
</p>

The charts are drawings. The skills answer in text, inside your agent session.

## Install

```bash
git clone https://github.com/jackyphan201/crypto-trading-skills.git
mkdir -p ~/.claude/skills && cp -R crypto-trading-skills/skills/* ~/.claude/skills/
```

Start a new Claude Code session and type:

```text
Run the trading desk on this 5-minute BTC session. Paper trade, $10.
```

You need Python 3.9 or later.

## Start here

| You are | First task | Output |
|---|---|---|
| Beginner | “Teach me with one synthetic share.” | Cost, win/loss and break-even |
| Analyst | “Check this paper scenario using my budget and deadline.” | Evidence, invalidation and an expiring simulation |
| Researcher | “Compare both models with three extra seconds of delay.” | Matched opportunities, coverage and net after fees |

[Agent instructions](AGENTS.md) · [Methods and limits](docs/METHODS.md) · [Offline lab](skills/decision-lab/SKILL.md)

Run from this checkout without keys or installation.

```bash
python3 skills/decision-lab/scripts/lab.py demo
python3 skills/decision-lab/scripts/lab.py audit skills/decision-lab/assets/demo.csv --extra-delay 3 --fee-multiple 2
```

The first command returns SKIP at 62.76% break-even. The second replays hypothetical purchases. Only S1 is common. Neither is evidence of profit. For a portable lab run `python3 tools/build.py --zip --offline`. Extract dist/offline/decision-lab.zip and run from the decision-lab folder.

For Codex use AGENTS.md. Gemini and Claude entry files point to the same instructions. If the host does not load those files automatically, explicitly provide AGENTS.md and the relevant SKILL.md. No background jobs are assumed.

## One session, start to finish

The prices here are invented. The arithmetic is what the scripts return for them.

```text
You      BTC, this 5-minute session. Is Up worth 62 cents?

Claude   Up 65.2%, the market says 61.0%. Untested.

         For      buyers lead the last five minutes (flow 0.22), price up 2.4 bp in 30 s
         Against  the price crossed the target only 51 s ago
         Cancel   if it falls 4 bp below the target

         ENTER at 62 cents or less. $10 buys 15.9337 shares.
         With the fee you need 62.8% to break even. The most you can lose is $10.

         Paper scenario only. Settle later with verified results.
```

At 63 cents the answer would have been WAIT, with the price that would change it. Then you can say "tell me when to get in", and `trade-watch` speaks up when the price fits or the idea falls apart.

## The sixteen

| Skill | Say something like | You get |
|---|---|---|
| [market-regime](skills/market-regime/SKILL.md) | "What kind of market was it at cutoff?" | Closed-bar trend, range, shock and relative volatility |
| [risk-manager](skills/risk-manager/SKILL.md) | "What can this paper budget lose?" | Remaining daily and portfolio capacity in cents |
| [execution-analysis](skills/execution-analysis/SKILL.md) | "Would the quoted depth survive the delay?" | Frozen side, two synchronized books, costs and rejection reasons |
| [trade-review](skills/trade-review/SKILL.md) | "Was the forecast wrong or did costs change?" | Matched forecast errors, fill coverage and net after fees |
| [decision-lab](skills/decision-lab/SKILL.md) | "Why did I lose despite being right?" | Synthetic lesson, CSV audit, delayed comparisons |
| [trading-desk](skills/trading-desk/SKILL.md) | "Run the whole thing" | Selected skills, in the right order, on the clock of the session |
| [market-brief](skills/market-brief/SKILL.md) | "What's moving BTC today?" | Headlines from six feeds, sorted by relevance, with source and age |
| [perp-market-data](skills/perp-market-data/SKILL.md) | "What would a $50k market buy cost me?" | Price impact, funding, open interest, order book, candles |
| [prediction-market-data](skills/prediction-market-data/SKILL.md) | "What are the odds right now?" | Target, both order books, fee, break-even rate, past results |
| [session-signals](skills/session-signals/SKILL.md) | "What do the indicators say?" | RSI, MACD, ADX and the rest, counted as one vote per family |
| [forecast](skills/forecast/SKILL.md) | "Up or Down?" | A direction or a Skip, the case against, and what would cancel it |
| [trade-advisor](skills/trade-advisor/SKILL.md) | "Is it worth 62 cents?" | ENTER, WAIT or SKIP, the highest price, the size, the most you can lose |
| [trade-watch](skills/trade-watch/SKILL.md) | "Tell me when to get in" | Silence until a price, a stop, a target or a cancel condition is hit |
| [trade-journal](skills/trade-journal/SKILL.md) | "Are my calls any good?" | Hit rate next to break-even rate, profit after costs, odds of plain luck |
| [strategy-check](skills/strategy-check/SKILL.md) | "Did buying RSI under 30 ever work?" | A backtest against random entries, with the newest data sealed |
| [connect-exchange](skills/connect-exchange/SKILL.md) | "Show me my positions" | Your open positions and fills, read-only |

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/flow-dark.svg">
    <img src="docs/img/flow-light.svg" width="900" alt="Market data goes to session-signals, then forecast, then trade-advisor. WAIT leads to trade-watch. The forecast is locked in trade-journal before the result, and trades go there on ENTER or once the price fits.">
  </picture>
</p>

## Binary execution research

[Decision Lab](skills/decision-lab/SKILL.md#calibrated-expected-value-and-execution-replay) checks a calibrated forecast against a decision book and an arrival book. Use `python3 skills/decision-lab/scripts/edge.py scenario.json` for an offline scenario. The [advisor](skills/trade-advisor/SKILL.md#evidence-and-costs) and watch share net expected value, payout, price limit, spread, depth and impact checks. No orders are sent.

## Research validation

Run locally on a regularly spaced CSV with integer timestamps and five-minute returns in basis points. Use the appropriate time split for your own data. For a paired panel, the first column is time and every other column is candidate advantage relative to one frozen benchmark.

```sh
python3 skills/strategy-check/scripts/validate.py features.csv --column S --train 4032 --first 8640 --step 1440 --group 288 --draws 4999
python3 skills/strategy-check/scripts/validate.py panel.csv --panel --block 3 --draws 4999
```

See [validation protocol](skills/strategy-check/SKILL.md#volatility-research-and-whites-reality-check). GARCH models conditional variance. The maximum statistic tests the candidate family jointly. A lower variance loss does not establish trading profits.

## Does it make money?

We don't know. The forecast method has not been shown to beat the market, and every forecast it makes says `"tested": false`.

The journal is there to find out. It locks each forecast before the result exists, and a line edited later breaks the chain. At prices around 62 cents you need roughly 4,600 trades before a 2-cent edge stands out from luck, so expect to read "Not enough data" for a long time.

## What it won't do

- Place, change or close an order. You do that at the exchange.
- Use an API key that can trade, transfer or withdraw.
- Fill in a number it could not read. Stale or doubtful values come back empty, with the reason.
- Forecast the same session twice because the price moved.
- Suggest a bigger stake after a loss.

`trade-watch` runs only while your Claude session and your computer are on. A stop that has to hold belongs at the exchange.

## Your account (optional)

Say "connect my exchange" and Claude walks you through it. For Binance you create a key with only **Enable Reading** ticked and paste it into a private file on your own computer. Don't paste it into the chat. Hyperliquid and Polymarket need only your public address.

Binance files its prediction accounts under a trading permission, so a read-only key may not see those positions. We haven't tested this with a real key. If it fails, record those trades in the journal.

## Which venue does what

| | Binance | Hyperliquid | Polymarket | Kalshi |
|---|---|---|---|---|
| Up/down sessions | 5m, 15m, 1h, 1d | | 5m, 15m | 15m |
| Perps | ✓ | ✓ | | |
| Your positions | read-only key | public address | public address | |

The same five minutes can end Up on one venue and Down on another, because they settle on different price feeds. [STANDARD.md](standard/STANDARD.md#6-where-venues-differ) lists the differences, and [ENDPOINTS.md](docs/ENDPOINTS.md) lists every address the skills call.

## Change it, test it, pack it

Edit `core/`, `standard/sources.json` or a skill, then:

```bash
python3 tools/build.py                    # copy the shared parts into each skill
python3 -m unittest discover tests        # offline, about two seconds
python3 tests/live.py                     # call every endpoint once
python3 tools/build.py --zip              # one ZIP per skill and one for the pack
python3 tools/draw.py                     # redraw the chart pictures
```

**Distribution check.** If any required source is blocked the full build exits 1 and writes no commercial ZIP. Nothing is published. Run `python3 tools/build.py --zip --for-sale`, which leaves out every source whose terms don't allow a paid product. As of 25 December 2026 that removes all four venues, so get written permission first and record it in `standard/sources.json`. The [standard](standard/STANDARD.md#9-selling-a-skill) has the details.

## Buy me a coffee

These skills are free and open source. If they save you time, you can buy me a coffee. Thank you!

- PayPal: [paypal.me/LongPhan402](https://www.paypal.com/paypalme/LongPhan402)
- Revolut: [revolut.me/long_phan201](https://revolut.me/long_phan201)
- In Vietnam: scan this with any banking app (VietQR / NAPAS 247)

<img src="docs/img/vietqr.png" width="240" alt="VietQR code for a transfer to Phan Huy Thanh Long at BIDV">

## Not financial advice

These skills do arithmetic on public prices. They don't know your situation, and you can lose everything you put into a trade. No exchange or news source named here is affiliated with this project or endorses it.

## License

The code is [MIT](LICENSE): use it, change it, share it, sell it, and keep the copyright notice. The market data and headlines it reads belong to their sources and follow [their terms](docs/ENDPOINTS.md).
