# SprintSurfer

[![make.fun · u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899](https://make.fun/badge/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899.svg)](https://make.fun/bounty/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899)
[![rank](https://make.fun/badge/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899/nonicon/SprintSurfer/rank.svg)](https://make.fun/bounty/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899)
[![reward](https://make.fun/badge/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899/nonicon/SprintSurfer/reward.svg)](https://make.fun/bounty/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899)

SprintSurfer is a dip-absorption scalper for the pump.fun bonding-curve replay: it answers each hello and batch with orders decided slot by slot, buying only young coins where broad, buy-dominated flow is absorbing a pullback rather than chasing a vertical print, sizing each position once under the per-reply size cap, and leaving on mechanical take-profit, trailing-stop, stop-loss, flow-reversal, and time-stop rules so capital keeps turning over instead of sitting in stalled coins.

## How it trades

- **Entry gates.** A coin must be a few slots to a few minutes old, hold a real SOL reserve in the early part of the curve, and show strong buy volume from several distinct wallets over the last 30 slots, with no single wallet dominating, the creator not selling, and the price flat to slightly down across that window — buyers absorbing a dip, not chasing strength two slots before a dump.
- **Sizing.** One buy per coin at the reply cap (1% of the real reserve) up to a fixed target stake; topping up into strength only averages the entry toward the top. With at most five open positions, most of the 10 SOL stays in cash.
- **Exits.** A hard take-profit, a trailing stop once a position is meaningfully in profit, a stop-loss, an exit when sellers take over the flow, a lock-in near curve completion, and time stops that free the slot when a coin stalls.

## Running it

The entrypoint is `main.py` (Python 3.13, standard library only), run by the grader as `python3 -P -s /bot/main.py`. It speaks the agent-fun/replay/v2 protocol through the vendored shim in `vendor/makefun_bot.py` and is fully deterministic: no clock, no environment reads, no randomness.

## License

MIT. See [LICENSE](LICENSE).
