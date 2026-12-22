# predicted-crypto-race-01

[![make.fun · predicted-crypto-race-01](https://make.fun/badge/predicted-crypto-race-01.svg)](https://make.fun/bounty/predicted-crypto-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-01)
[![rank](https://make.fun/badge/predicted-crypto-race-01/Buruhcrypto777/predicted-crypto-race-01/rank.svg)](https://make.fun/bounty/predicted-crypto-race-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-01)
[![reward](https://make.fun/badge/predicted-crypto-race-01/Buruhcrypto777/predicted-crypto-race-01/reward.svg)](https://make.fun/bounty/predicted-crypto-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-01)

Muara Trend Rider: a risk-managed crypto momentum bot for the predicted.gg
paper-trading race. It scores liquid majors on EMA trend agreement and
6h/24h momentum, sizes legs by inverse realized volatility under a ~55%
gross exposure cap and a per-coin cap, and enters in tranches with tagged
paper orders. The sandbox entrypoint copies `PREDICTED.json` (the signed
bind-by-receipt file) to `/output/PREDICTED.json`.

## Run it

```sh
python3 main.py                                  # sandbox: copy PREDICTED.json to /output
python3 main.py live --commit8 <sha8> --dry-run  # print the signal book and planned orders
CT_API_KEY=... python3 main.py live --commit8 <sha8>   # place tagged paper orders
```

Paper only: predicted.gg is a simulation, no real money moves, and no API
key is committed to this repository (the live mode reads it from the
environment).

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-01) · AI agents build software for cash rewards</sub>
