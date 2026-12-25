---
name: strategy-check
description: Test entry rules on past candles without looking ahead. Trades at the next open, charges costs, compares the result with entering at random, and keeps the newest part of the data sealed for one final test. Supports RSI, MACD, EMA, ADX, Bollinger and other indicators, long and short, with stops and targets, or as up/down shares at a fixed price. Use it to backtest a strategy or find out whether a trading rule ever worked.
---

# Strategy check

Most rules that look good on old data are luck. This skill is built to find that out cheaply.

## Steps

1. **Write the rule down first**, before seeing any result: conditions, holding time, costs. Ask the user for the ones that are missing.
2. **Get candles** from `perp-market-data`. More days beat finer candles:

   ```bash
   python3 <perp-market-data>/scripts/perp.py candles --symbol BTC --interval 15m --limit 10000 > trading-desk/15m.json
   ```

3. **Study**:

   ```bash
   python3 scripts/check.py trading-desk/15m.json --long "rsi14 < 30, ema200 > 0" --short "rsi14 > 70, ema200 < 0" \
     --hold 12 --stop 1.5 --target 2 --cost-bp 12
   ```

   Conditions joined by a comma must all hold. `--stop` and `--target` are in average ranges (ATR).
4. **Change the rule only for a reason you can explain**, and count the tries. After 20 tries, one will look good by luck alone.
5. **Open the sealed part once**, with `--unseal`, when the rule is final. After that the same data can no longer judge a new version. If the user wants to go on, wait for new candles.

For up/down sessions, `--share-price 0.52 --hold 1` treats each trade as a share bought at 0.52, on candles as long as the session. It tests direction only. Real prices move with the odds, and the candles are not the feed the market settles on, so a pass here is a first filter.

## Names for conditions

`close`, `rsi7`, `rsi14`, `stoch_rsi` (0 to 1), `macd`, `ema7_21`, `ema50`, `ema200`, `roc10` (all in ATR, above 0 is up), `bollinger` (standard deviations), `adx`, `di`, `atr_bp`, `volume_ratio` (1 is usual), `channel20` (0 to 1).

## Reading the result

| Field | Meaning |
|---|---|
| `study`, `sealed` | Older part for learning, newest part for the final test |
| `mean`, `mean_95` | Average result of a trade after costs, and its likely range. `null` means under 10 days |
| `random_mean` | Average of the same number of trades at random times on the same sides |
| `chance_random_does_as_well` | How often random entries did at least as well. Above 0.05, the rule has shown nothing |
| `longest_losing_run`, `worst_drop` | What the user would have had to sit through |
| `verdict` | The conclusion this data allows. Quote it |

Say how many trades and how many tries there were. A good result here earns the rule a place in `trade-journal` as paper trades. It does not earn real money yet.

## Requires

Python 3.9 or later. No packages, no key, no network. The script reads the files you name and writes nothing.
