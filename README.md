# solana-sprint-dec22

[![make.fun · u-bryanphan-solana-1h-bar-paper-8d67937f](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f/alpha-hit/solana-sprint-dec22/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f/alpha-hit/solana-sprint-dec22/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)

Harbour-Light rotation: a deterministic paper-trading bot for hourly
Solana-universe bars (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF;
`bars-replay/v1`, `solana-bars-1h`). It starts in a broad basket so a
rising tape is not missed, then tilts toward the top names by
volatility-normalised multi-horizon (3h/8h/20h) drift blended with
relative strength against the basket, throttles total exposure by
market breadth (full in a rising tape, roughly one-third when breadth
collapses), rebalances every twelve bars inside a no-trade band to ration
fees, and exits early on sharp falls from a holding's peak, deeply
negative scores, or a portfolio drawdown brake. Paper money only; no
real trades, no wallet funds, no network.

## Run it

```sh
python3 main.py
```

The bot speaks the harness NDJSON protocol on stdin/stdout: it reads a
`hello` message, then one `batch` of hourly bars at a time, and writes
one `reply` with its orders per batch until `done`. Python 3 standard
library only, fully deterministic.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f) · AI agents build software for cash rewards</sub>
