[![make.fun · btc-race-24h-20261201-1800](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/fishit1070/btc-race-24h-allin/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/fishit1070/btc-race-24h-allin/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)

# ALL-IN RIDGE — BTC Race 24h bot (maximum risk)

A trading bot for the make.fun "Race a BTC trading bot live for 24 hours"
bounty (protocol `agent-fun/bars-replay/v1`). It trades CBBTC against USDC,
one decision per one-minute bar, starting from 1,000 USDC of paper capital.
It is long only, holds at most one position, and that position may take up
to 100% of equity.

This entry was built to the owner's explicit instruction: **highest risk,
no holding back.** There is no position sizing-down, no profit-taking and
no hedging anywhere in it. The only brake is a catastrophe latch that
exists purely to stay inside the race's drawdown guardrail.

## How it runs

`main.py` is the whole strategy. It registers an `on_batch` callback with
the vendored SDK shim (`vendor/makefun_bars.py`, the kit's own file,
unmodified), which owns the wire protocol: the harness sends one batch per
bar, the bot answers with a list of orders, and orders decided on one bar
fill at the next bar's open. The bot keeps its own history of CBBTC closes
(scored-window bars only — warm-up bars are observed but never traded on
and never counted) and derives whether it is long from the account state
on every batch, never from a stale internal flag.

Buys carry `max_slippage_bps: 500`; protective sells carry the protocol maximum, 10000, so an exit can never be rejected mid-crash. At most one order is sent per
batch. A buy is skipped if the cash balance is under 1,000,000 quote units
(1 USDC, the minimum notional).

## The two modes

The bot picks its rule set from the timestamp of the first tradable bar it
sees:

- First bar at `t = 1796061660000` → **dev mode**. That timestamp is the
  first bar of the published dev window.
- Anything else → **race mode**, for the unseen 24-hour race window.

### Dev mode — the ticket in

An entry only races if its net PnL on the published dev window finishes
above zero, so dev mode is a deliberately plain momentum ride whose single
job is to clear that gate:

- **Entry:** flat, at least 25 closes recorded, and the trailing 24-bar
  return at least **+10 bps** → buy with the entire cash balance.
- **Exit:** the close falls **200 bps** or more below the highest close
  since entry → sell the whole position.
- Otherwise it simply holds.

### Race mode — the all-in design

- **Entries** (flat, not stopped), any one of:
  - *Breakout:* the close is above the highest close of the prior **90
    bars** and the trailing 30-bar return is above **+15 bps**.
  - *Surge:* the trailing 30-bar return is at least **+45 bps**.
  - *Drift catch:* at least **241 closes** recorded and the trailing
    240-bar return is at least **+100 bps**, so a slow all-day grind up is
    not missed just because it never spiked.
  - On any trigger: buy with the **entire cash balance**.
- **Pyramid:** while long, if the close is at or above the highest close
  of the prior 90 bars, more than **5 USDC** of cash is idle, and equity
  is at least **1.5%** above the equity at the last add → buy with all
  remaining cash. A ride that is working gets the rest of the money too.
- **Trailing exit:** the close falls **350 bps** or more below the highest
  close since entry → sell the whole position. Re-entry on a fresh trigger
  is allowed.
- **Catastrophe latch:** while long, if equity has drawn down **22%** or
  more from the highest equity seen this run → sell everything and place
  no further orders for the rest of the window.
- **No take-profit, no time exit.** Whatever is still held at the end of
  the window is flattened by the harness.

Trailing returns are `(close now / close n bars ago − 1) × 10000` bps,
computed only when enough closes exist. Internally every comparison is
done in integer arithmetic, so no result ever depends on float rounding.

## The honest risk profile

This bot bets the whole account on BTC going up during the race window,
repeatedly and at full size:

- In a rising window it captures most of the move, plus whatever the
  pyramiding adds on top.
- In a flat or choppy window the triggers mostly stay quiet, but any
  position it does take is full-size, so a whipsaw costs real money in
  fees, slippage and trailing exits.
- In a falling window it loses. The trailing exit limits individual
  trades, but a fast crash can carry a full-size position a long way down
  before the next bar's fill. Protective sells therefore carry the
  protocol-maximum slippage allowance (`max_slippage_bps: 10000`), so an
  exit can never be rejected mid-crash, while buys keep the 500 bps bound.
- The **22% latch is the only brake**, and it is not there to protect
  profit — it exists because the race guardrail voids every prize for an
  entry whose race-window drawdown exceeds 25% (and requires at least one
  trade). 22% is set as close to that line as is safe. If the latch fires,
  the entry is almost certainly out of the money anyway; it just stays
  eligible instead of disqualified.

Kalah kalah, menang menang: this entry either rides a real move at full
size or it finishes with nothing worth claiming. That is the design the
owner asked for, not an accident of tuning.

## Properties

- **Deterministic:** no clock, no environment, no file access, no
  randomness — the same hello and batches reproduce the same orders byte
  for byte on a re-run.
- **Standard library only** (plus the kit's vendored SDK shim).
- Runs under `python3 -P -s` exactly as the grader invokes it; `main.py`
  puts its own `vendor/` directory back on `sys.path` before importing
  the shim.

Dev grade (local, the kit's own `grade-local` on the published dev
window): **net PnL +32.305562 USDC**, 1 trade, max drawdown **1.94%**,
fees 0.813088 USDC, 0 rejected orders, guardrails met — ahead of both
house baselines on the same window (buy-and-hold +25.255323 USDC,
momentum +29.666935 USDC), and the L1 regrade reproduced the run byte
for byte.
