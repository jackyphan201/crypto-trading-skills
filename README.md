# Market API skills

Agent skills that read public market data the same way for every venue, plus the standard they follow.

| Skill | Reads | Venues |
|---|---|---|
| [perp-market-data](skills/perp-market-data/SKILL.md) | Mark, index, funding, open interest, order book, price impact, candles, momentum | Binance, Hyperliquid |
| [prediction-market-data](skills/prediction-market-data/SKILL.md) | Session, target, books of both sides, fee, break-even win rate, past results | Binance, Polymarket, Kalshi |

Both need Python 3.9 or later and nothing else. They use public data only, need no key, and cannot place orders.

- [standard/STANDARD.md](standard/STANDARD.md): the rules every skill follows, and where venues differ
- [docs/ENDPOINTS.md](docs/ENDPOINTS.md): which endpoint to call for each need, with parameters, limits and data terms
- [docs/HUONG-DAN.md](docs/HUONG-DAN.md): guide in Vietnamese

## Try it

```bash
python3 skills/perp-market-data/scripts/perp.py snapshot --venue hyperliquid --symbol BTC
python3 skills/prediction-market-data/scripts/prediction.py snapshot --venue binance --frame 5m
```

## Install in Claude Code

Unpack a ZIP from `dist/personal` into `~/.claude/skills/`, or copy a folder from `skills/` there.

## Build, test and pack

```bash
python3 tools/build.py                    # copy the core and the endpoints into each skill
python3 -m unittest discover tests        # offline
python3 tests/live.py                     # calls every endpoint once
python3 tools/build.py --zip              # dist/personal, every venue, for your own use
python3 tools/build.py --zip --for-sale   # dist/for-sale, only venues cleared for a paid product
```

## Before you sell or share a skill

The for-sale build packs a venue only if `paid_product` is `yes` in `standard/sources.json`. On 2026-12-25 no venue had that status: Binance and Kalshi are `no`, Hyperliquid and Polymarket are `unknown`. Get written permission, record it there, and build again. The packed files then contain no code or name of the venues left out.

This project is not affiliated with or endorsed by any venue. It reports market data and gives no trading advice.
