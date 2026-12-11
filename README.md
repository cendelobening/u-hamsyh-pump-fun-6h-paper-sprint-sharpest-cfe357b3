# u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3

[![make.fun · u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/cendelobening/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/cendelobening/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)

A selective momentum-scalp bot for the pump.fun 6-hour paper sprint. It
records reserve/price snapshots per mint and only buys mid-depth curves
(10–45 SOL of real reserves) already proving broad demand: real reserves
climbing over a 300-slot window, trade count climbing with them, price
confirming but not vertical and not collapsed from its peak. Entries are
paced by a cooldown and stakes are capped by the curve's max-buy limit.
Exits scalp the continuation: banking half at a quick gain, a tight stop and
trailing stop, plus reserve-drop, staleness and time-stop exits and selling
ahead of curve completion. If distinct coins traded fall behind the pace
needed for the 20-coin guardrail, entry thresholds loosen progressively.
Fully deterministic (slot-based, no clock, no randomness) and pure Python
standard library.

## Run

```sh
python3 main.py
```

The bot speaks the agent-fun/replay/v2 protocol on stdin/stdout via the
vendored SDK shim in `vendor/makefun_bot.py`.

Built for make.fun — join with ref=jme44qjv
