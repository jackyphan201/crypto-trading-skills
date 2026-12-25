---
name: trading-desk
description: Run the whole trading routine from market data to a scored journal, one step at a time. Chooses which skill comes next, passes files between them, and keeps to the clock of short sessions. Use it when the user wants a full analysis, a complete trade plan, a daily routine, or asks what to do now in an up/down market or a perp, and no single skill covers the request.
---

# Trading desk

This skill gives the order. The skills it names do the work, so read each one's instructions when you reach it.

## Pick the route

| The user wants | Route |
|---|---|
| A call on the current up/down session | Session |
| A perp idea with entry, stop and size | Perp |
| "Watch my trade" | `trade-watch`, after `connect-exchange` if the position is unknown |
| "What is going on today" | `market-brief` |
| "Does my strategy work" | `strategy-check` for past data, `trade-journal` for their own trades |
| To link an account | `connect-exchange` |

Only the skills a route names are needed. If one is not installed, say which step is left out.

## Session route

Files go into `trading-desk/` in the current folder. `S` is the folder that holds these skills.

1. **Clock.** Read when the session is between 45 seconds and half of its length old. Too early and there is no volatility yet, too late and there is no time to act. Otherwise wait for the next session and say so.
2. **Read and combine** in one command:

   ```bash
   S=~/.claude/skills; mkdir -p trading-desk
   python3 $S/prediction-market-data/scripts/prediction.py snapshot --asset BTC --frame 5m --budget 10 --path > trading-desk/market.json &
   python3 $S/perp-market-data/scripts/perp.py snapshot --symbol BTC > trading-desk/perp.json & wait
   python3 $S/session-signals/scripts/signals.py trading-desk/market.json trading-desk/perp.json | tee trading-desk/signals.json
   ```

3. **Forecast** with `forecast`, then lock it with `trade-journal add`. In a 5-minute session decide within 20 seconds. If that is not enough to name a reason and a counter-reason, the answer is `--push 0`.
4. **Check the price** with `trade-advisor` on a fresh snapshot.
5. **Act on the verdict.** `ENTER`: tell the user and record the paper trade. `WAIT`: start `trade-watch` in the background. `SKIP`: say why and stop. Skipping most sessions is normal.
6. **Settle** after the end with `trade-journal settle`, and show the report every 20 settled forecasts.

Done when the forecast is settled in the journal. A session without a result in the journal is unfinished, whatever happened in the chat.

## Perp route

1. `market-brief` if the user has not had one today.
2. Snapshot and candles for two intervals, one near the holding time and one longer, then `session-signals`.
3. `forecast` with `--horizon`, then `trade-journal add`.
4. Ask the user for the most they want to lose. Place stop and target from the chart, then `trade-advisor`.
5. `trade-watch` while the trade is open, `trade-journal settle` with one-minute candles at the end.

## House rules

- One forecast per session. No second one because the price moved.
- Every number comes from a script of these skills. A field in `missing` is unknown, so name it and do not fill it.
- Paper trading is the default. `--real` is only for orders the user placed.
- No order is ever placed from here. No stake is raised after a loss. No profit is promised.
- If the journal has settled trades, mention its verdict before a new `ENTER`.
- Stop for the day when the user's own limit is reached. If they have none, ask once whether they want one.

## Requires

The other skills of this pack, Python 3.9 or later, and internet access for the two market data skills.
