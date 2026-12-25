---
name: trade-advisor
description: Check whether a trade idea is worth its price right now. Compares a forecast with the live order book, fees and break-even rate, then says ENTER, WAIT or SKIP with the highest price that still makes sense, the size, and the most that can be lost. Works for up/down shares and for perps with a stop and a target. Use it when the user asks whether to enter, at what price, how much, or if the odds are worth it.
---

# Trade advisor

A forecast can be right and the trade still bad, because the price is too high. This skill checks the price.

Input is `forecast.json` from `forecast` and a snapshot read just now. The snapshot may be at most 15 seconds old for a session and 60 for a perp, so read and check in one command.

## Up/down session

```bash
python3 <prediction-market-data>/scripts/prediction.py snapshot --asset BTC --frame 5m --budget 10 \
  | python3 scripts/advise.py trading-desk/forecast.json - > trading-desk/advice.json
```

The budget is the one given to the snapshot. Use the amount the user named. If they named none, use 10 and say so.

## Perp

```bash
python3 <perp-market-data>/scripts/perp.py snapshot --symbol BTC --notional 4000 \
  | python3 scripts/advise.py trading-desk/forecast.json - --stop 50200 --target 51100 --risk 20 --fee-bp 5 > trading-desk/advice.json
```

`--risk` is the most this trade may lose, in USD, and it has to come from the user. The stop goes where the idea is wrong, not where the loss feels comfortable. Ask for the user's own taker fee. 5 basis points is only a common value.

## The answer

| Verdict | Meaning |
|---|---|
| `ENTER` | The chance beats the break-even rate by the margin, the book can fill the size, and there is time left |
| `WAIT` | The idea stands and the price does not. `trade-watch` can wait for it |
| `SKIP` | No view, no time, cancelled, or no price that would make sense |

| Field | Meaning |
|---|---|
| `why` | The deciding reason with its numbers. Quote it |
| `sides.*.breakeven` | Win rate needed at this price, fee included |
| `sides.*.edge` | Chance minus break-even rate |
| `sides.*.max_price` | Highest whole-cent price that still leaves the margin |
| `must_beat_market_by` | How much more often than the market expects you have to be right |
| `ticket` | Shares or size, cost, and the most you can lose |
| `good_for` | `paper trades only` as long as the forecast is untested |

The chance here can be lower than in the forecast. If the market has turned since then, the side is cheaper because it got worse, and the script counts that.

## Telling the user

Verdict, side and highest price in the first line. Then the reason, the most they can lose, and how long the check is good for (10 seconds). While `good_for` says paper trades only, call it a paper trade. The user places any order. You never do.

If the user wants to enter on `SKIP`, show the number that speaks against it once, then respect the decision and record the trade in `trade-journal`.

This is arithmetic on a forecast. It is not financial advice, and it does not know the user's situation.

## Requires

Python 3.9 or later. No packages, no key, no network. The script reads the files you name and writes nothing.
