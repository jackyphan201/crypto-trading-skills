# Market data standard for skills

Every skill in this repository reads market data the same way, so an agent can use any of them without learning a venue. This file holds the rules. [sources.json](sources.json) holds the endpoints, and [ENDPOINTS.md](../docs/ENDPOINTS.md) shows them in readable form.

The approach comes from BinaryLab: read public endpoints, check the identity and age of every answer, and leave a gap when a value cannot be trusted.

## 1. Where data comes from

1. A skill calls only endpoints registered in `sources.json`. An endpoint has one id, written `venue.kind.name`, for example `binance.perp.mark`.
2. To find the endpoint for a need, look in the `needs` table. Use the one listed there, even if the venue offers another that looks similar.
3. Only read endpoints are allowed, and no script places an order. Market data comes from public endpoints without a key. `connect-exchange` is the only skill that reads an account, with a read-only key or a public address.
4. Use one venue for one conclusion. Never fill a gap of one venue with a value of another.

## 2. What makes a value usable

A value passes all of these or it is not reported:

| Check | Rule |
|---|---|
| Identity | Symbol, session, market and side in the answer match the ones asked for |
| Age | Time stamp of the venue, not of the download. Limits are in `max_age` |
| Clock | A time stamp more than 5 s in the future means the local clock is wrong |
| Cache | An `Age` header counts as age of the data |
| Candles | Closed candles only. Momentum also needs 16 in a row without a hole, the last one closed no more than 90 s ago |
| Order book | Prices and sizes are finite and positive, best ask is not below best bid, best price comes first after sorting |
| Results | The winner agrees with the target, the final price and the tie rule |

A value that fails is `null`, and `missing` gets its field name and the reason. An empty side of an order book is a real state of the market, so it is not listed there. Never replace it with an older value, an average or an estimate. One value may be worked out from others if the output says so, as `market.target_from` does.

## 3. Units

| Thing | Unit |
|---|---|
| Time | Unix seconds, UTC. Venues mix milliseconds, seconds and ISO text |
| Price | Quote currency of the instrument, as a number |
| Share price in a prediction market | 0 to 1. A winning share pays 1 |
| Difference between prices | Basis points, field name ends in `_bp` |
| Percent | Field name ends in `_pct` |
| Funding | Rate of one payment, plus `interval_h` and `per_day_pct` |
| Size | Base coin in perps, shares in prediction markets |

## 4. Shape of every answer

```json
{
  "schema": "perp.snapshot/1",
  "venue": "…", "observed": 1798190583.7,
  "not_published": ["fields this venue never offers"],
  "missing": [{"field": "book", "reason": "stale by 9 s, limit 6 s"}],
  "sources": [{"id": "binance.perp.book", "ts": 1798190581.5, "age_s": 2.2}],
  "paid_product": "yes | no | unknown"
}
```

`age_s` is `null` when the venue sends no time stamp for that answer. The number after the slash in `schema` goes up when a field is renamed, removed or changes meaning. Adding a field does not change it.

| Exit code | Meaning |
|---|---|
| 0 | Usable. `missing` may still list single fields |
| 2 | Wrong arguments |
| 3 | The venue asked to stop. Wait `retry_after_s` |
| 4 | Nothing usable |

## 5. Being a polite client

1. Status 403, 418 and 429 stop all calls to that host for the time in `Retry-After`, and for 120 s at least. A script keeps no state between runs, so the agent has to respect `retry_after_s`.
2. `slow_down` appears once 60% of the budget for this IP address is used. All programs on the same network share that budget.
3. One snapshot makes at most eight calls. For repeated reads leave at least 3 s between snapshots.
4. The client name is generic. Never send a name, an email address or a project name.

## 6. Where venues differ

These differences change results, so an adapter must handle each one.

**Perps**

| Topic | Binance | Hyperliquid |
|---|---|---|
| Symbol | `BTCUSDT` | `BTC` |
| Funding | Every 8 h for BTC, every 4 h or 1 h for some coins. Worked out from the last two payments | Every hour |
| Index price | `indexPrice` | `oraclePx` |
| Taker buy volume in candles | Column 9 | Not published |
| History | Newest rows, up to the limit | Oldest first, 500 payments per answer |

**Prediction markets**

| Topic | Binance | Polymarket | Kalshi |
|---|---|---|---|
| Frames | 5m, 15m, 1h, 1d | 5m, 15m | 15m |
| Settles on, 5m and 15m | Chainlink BTC/USDT at expiry | Chainlink BTC/USD, average of 60 s | CF Benchmarks BTC/USD, average of 60 s |
| Settles on, 1h and 1d | Binance spot candle close | | |
| Tie | 50-50, but Up on 1h | Up | Up |
| Taker fee per share at price p | `0.02 × min(p, 1 − p)` | `0.05 × p × (1 − p)` for BTC 5m and 15m, read from the market | `0.07 × multiplier × p × (1 − p)`, order total rounded up to the cent |
| Order book | Asks and bids of each side | Asks and bids of each side, best price last | Bids only. Ask of Up is 1 minus the bid of Down |
| Target | A few seconds after the start | Hidden by a cache for up to 300 s. The final price of the session before was the same number in 12 of 12 sessions checked | Soon after the start, present after 17 s when checked |
| Session times | Daily one starts at noon in New York | Start time is in the slug | In the listing |

Because the feeds differ, the same five minutes can end Up on one venue and Down on another.

## 7. How the skills fit together

A script either calls the network or reads files. `account.py` is the only one that does both, because it needs the key file. This keeps each script easy to check: the ones that see your files cannot send them anywhere.

Skills hand over JSON, through a file in `trading-desk/` or a pipe:

| Written by | Schema | Read by |
|---|---|---|
| perp-market-data | `perp.snapshot`, `perp.candles` | session-signals, trade-advisor, trade-watch, strategy-check, trade-journal |
| prediction-market-data | `prediction.snapshot`, `prediction.results` | session-signals, trade-advisor, trade-watch, trade-journal |
| session-signals | `signals` | forecast |
| forecast | `forecast` | trade-advisor, trade-journal |
| trade-advisor | `advice` | trade-watch, trade-journal |

Rules for the ones that judge:

1. A forecast starts at the chance the market gives and moves by a fixed step. The agent may attenuate the hint or abstain. Require distinct observed numeric paths for evidence and challenge. Reject unresolved conflict.
2. `tested` stays `false` until a frozen version of the method has beaten the market on data it never saw. All advice remains paper only even if an input claims validation.
3. Signals are grouped into families, and a family has one vote.
4. The journal takes nothing after the result could be known, and it never rewrites a line.
5. A verdict on profit needs at least 10 days and enough trades for the size of the edge. Below that the answer is "Not enough data".
6. A backtest enters at the next open, pays costs, and is compared with random entries. The newest part of the data stays sealed until the rule is final.

## 8. Adding an endpoint, a venue or a skill

1. Read the documentation and the terms of the venue. Record the terms under `licences`, with `paid_product` set to `yes`, `no` or `unknown` and with how you checked it.
2. Call the endpoint by hand. Look for the time stamp, the order of the rows, the row limit and an `Age` header.
3. Add the endpoint to `sources`, and to `needs` if it answers one.
4. Write an adapter class that inherits from `Venue`. Its name in lower case is the name of the venue. Convert everything to the units in section 3 there and nowhere else.
5. A new skill needs an entry under `skills` that names its scripts and the core modules each one uses, a `SKILL.md`, and scripts with the two `shared core` marker lines.
6. In a `SKILL.md`, end a line with `<!-- venue -->` if it belongs to one venue, or wrap a section in `<!-- >>> venue -->` and `<!-- <<< venue -->`. Builds without that venue drop it.
7. Run `python3 tools/build.py`, `python3 -m unittest discover tests` and `python3 tests/live.py`.

Each script must work alone, because a marketplace may run it from a temporary folder without the other files. That is why the build copies the core into every script instead of importing it. Change shared code in `core/` only.

## 9. Selling a skill

`python3 tools/build.py --zip --for-sale` packs a source only if `paid_product` is `yes` in `sources.json`. If a required adapter has no cleared sources, write no commercial ZIPs. Use --zip --offline separately for synthetic lessons and local CSVs. On 25 December 2026:

| Source | Paid product |
|---|---|
| Binance, Kalshi, Cointelegraph | `no` |
| Hyperliquid, Polymarket, CNBC, UN News, Decrypt | `unknown` |
| Federal Reserve, ECB | `yes`, with credit. For the ECB, tell buyers before they pay that its information is free on its website |

Get written permission, record it in `sources.json`, and build again. The packed files then hold no code and no name of the sources left out. Skills that only calculate have no data terms and can be packed today, but they need a source of market data to be useful.
