---
name: session-signals
description: Turn raw market snapshots into signals for an up/down session or a perp. Works out the distance to the target, recent moves, volatility, a formula chance, buying pressure, and trend from RSI, MACD, EMA, ADX, Bollinger and more, then counts one vote per family so related signals are not counted twice. Use it after reading market data and before making a forecast, or when the user asks what the indicators say.
---

# Session signals

Input is JSON from `prediction-market-data` and `perp-market-data`. The script uses no network.

## Steps

For an up/down session, read both markets at the same moment and then combine them:

```bash
mkdir -p trading-desk
python3 <prediction-market-data>/scripts/prediction.py snapshot --asset BTC --frame 5m --budget 10 --path > trading-desk/market.json
python3 <perp-market-data>/scripts/perp.py snapshot --symbol BTC > trading-desk/perp.json
python3 scripts/signals.py trading-desk/market.json trading-desk/perp.json > trading-desk/signals.json
```

`--path` matters: without it there is no volatility and no formula chance. Read at least 45 seconds after the session opened, because the formula needs 30 seconds of prices.

For a perp, give the snapshot and candles of one or more intervals:

```bash
python3 <perp-market-data>/scripts/perp.py candles --symbol BTC --interval 1h --limit 700 > trading-desk/1h.json
python3 scripts/signals.py trading-desk/perp.json trading-desk/1h.json > trading-desk/signals.json
```

Averages need history. With fewer than 600 candles `ema200` stays `null`, and that is correct.

## What comes back

| Field | Meaning |
|---|---|
| `session.gap_bp` | Distance from the target in basis points. Positive is the Up side |
| `session.moves_bp` | Change over the last 15, 30 and 60 seconds |
| `session.crossings`, `.last_crossing_s_ago` | How often the price changed sides in this session |
| `session.market_up` | Chance of Up in the prices of the market |
| `session.formula_up` | Chance of Up if the price only wandered at random from here. Compare it with `market_up`. It has not been shown to beat the market |
| `pressure.flow_5m` | Taker buying minus selling over five closed minutes, from -1 to 1 |
| `pressure.vol_1m_bp` | Usual size of a one-minute move |
| `trends[].state` | Strong or weak trend, sideways, or changing, at the last closed candle |
| `trends[]` numbers | `macd`, `ema…`, `roc10` are in average ranges (ATR). `bollinger` is in standard deviations. `channel20` runs from 0 at the 20-candle low to 1 at the high |
| `votes` | One vote for each family: price, flow, trend |
| `push_hint` | -2 to 2. 2 only when every family pushes the same way at full strength, 0 when they disagree |

## Rules for using the output

1. Read `missing` first and tell the user what is unknown.
2. Signals of one family move together. RSI, MACD and EMA all saying "up" is one piece of evidence.
3. Funding, open interest and the order book are context. They describe how crowded a side is and give no direction alone.
4. `inputs[].age_s` shows how old the data was. For a session of 5 or 15 minutes, read again when it is over 60 seconds.
5. Signals describe the past and the present. The step to the future belongs to `forecast`.

## Requires

Python 3.9 or later. No packages, no key, no network. The script reads the files you name and writes nothing.
