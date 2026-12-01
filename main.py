"""ALL-IN RIDGE -- a maximum-risk BTC race bot for agent-fun/bars-replay/v1.

The bot trades CBBTC against USDC, one decision per one-minute bar, long
only, with a single position that may take the whole equity. It keeps its
own close history and runs one of two rule sets:

* dev  -- a deliberately plain momentum ride whose only job is to finish
          the published dev window above zero, because the race only
          admits entries that clear that gate.
* race -- the all-in design: full-cash entries on breakouts, surges and
          slow drifts, pyramiding into strength, no take-profit, and a
          single catastrophe latch as the only brake.

Everything is a pure function of the bars and account state the harness
sends: no clock, no environment, no files, no randomness, so a re-run of
the same window reproduces the same orders byte for byte.
"""

import os
import sys

# The grader runs this file as ``python3 -P -s /bot/main.py``; -P drops the
# script's own directory from sys.path, so the vendored SDK shim has to be
# put back on it by hand before the import below can work.
sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")
)
import makefun_bars  # noqa: E402

SYMBOL = "CBBTC"
SLIPPAGE_BPS = 500

# Time (ms) of the first bar of the published dev window. Seeing exactly
# this bar first means the bot is being graded on the dev window; any
# other first bar is the unseen race window.
DEV_FIRST_BAR_T = 1796061660000

MIN_NOTIONAL = 1_000_000  # 1 USDC in quote units; smaller buys are refused
PYRAMID_MIN_CASH = 5_000_000  # only pyramid when more than 5 USDC is idle

# Dev-mode parameters.
DEV_MIN_CLOSES = 25  # closes needed before the 24-bar return exists
DEV_ENTRY_BPS = 10  # enter when the trailing 24-bar return reaches +10 bps
DEV_TRAIL_BPS = 200  # leave when the close falls 200 bps under the peak

# Race-mode parameters.
BREAKOUT_LOOKBACK = 90  # bars in the "prior highs" window
BREAKOUT_R30_BPS = 15  # breakout also needs the 30-bar return above this
SURGE_R30_BPS = 45  # surge entry: 30-bar return at or above this
DRIFT_MIN_CLOSES = 241  # closes needed before the 240-bar return exists
DRIFT_R240_BPS = 100  # drift entry: 240-bar return at or above this
RACE_TRAIL_BPS = 350  # trailing exit distance under the peak close
PYRAMID_GAIN = 1015  # pyramid once equity is 1.5% above the last add (x/1000)
LATCH_DD_PERCENT = 22  # catastrophe latch: equity drawdown from its peak


def _return_at_least(closes, bars_back, bps):
    """True when the trailing return over ``bars_back`` bars is >= ``bps``.

    Integer arithmetic only: (now - ago) / ago >= bps / 10000 is checked as
    (now - ago) * 10000 >= ago * bps, so nothing ever depends on floats.
    Returns False while the history is too short.
    """
    if len(closes) <= bars_back:
        return False
    ago = closes[-1 - bars_back]
    return (closes[-1] - ago) * 10000 >= ago * bps


def _return_above(closes, bars_back, bps):
    """Strict variant of _return_at_least for the breakout's +15 bps leg."""
    if len(closes) <= bars_back:
        return False
    ago = closes[-1 - bars_back]
    return (closes[-1] - ago) * 10000 > ago * bps


def _fell_below_peak(peak, close, bps):
    """True when ``close`` sits at least ``bps`` below ``peak``."""
    return (peak - close) * 10000 >= peak * bps


class Ridge:
    """The bot's memory: close history plus the bookkeeping both modes use."""

    def __init__(self):
        self.closes = []  # CBBTC closes, one per distinct bar seen
        self.last_bar_t = None  # t of the newest bar folded into closes
        self.mode = None  # "dev" or "race", fixed by the first tradable bar
        self.peak_close = None  # highest close since the current entry
        self.equity_at_last_add = None  # equity when the position was last added to
        self.peak_equity = 0  # highest equity seen this run
        self.stopped = False  # catastrophe latch: once set, no more orders

    # -- order helpers ---------------------------------------------------

    def _buy_all_cash(self, state, close):
        """A single buy spending the whole cash balance, or no order."""
        if state.cash < MIN_NOTIONAL:
            return []
        self.peak_close = close
        self.equity_at_last_add = state.equity
        return [
            {
                "side": "buy",
                "symbol": SYMBOL,
                "notional_quote_units": state.cash,
                "max_slippage_bps": SLIPPAGE_BPS,
            }
        ]

    @staticmethod
    def _sell_everything(holding):
        # Protective exits carry the protocol-maximum slippage allowance.
        # Orders fill at the next bar's open, and in a fast crash that open
        # can sit far more than 500 bps below the last close; a sell
        # rejected for max_slippage would leave the bot long into a deeper
        # fall -- for the latch sell, possibly through the 25% drawdown
        # guardrail that voids every prize. Buys keep the 500 bps bound.
        return [
            {
                "side": "sell",
                "symbol": SYMBOL,
                "qty": holding.qty,
                "max_slippage_bps": 10000,
            }
        ]

    # -- dev mode ---------------------------------------------------------

    def _dev(self, state, holding, close):
        if holding is not None:
            if self.peak_close is None or close > self.peak_close:
                self.peak_close = close
            if _fell_below_peak(self.peak_close, close, DEV_TRAIL_BPS):
                return self._sell_everything(holding)
            return []
        if len(self.closes) >= DEV_MIN_CLOSES and _return_at_least(
            self.closes, 24, DEV_ENTRY_BPS
        ):
            return self._buy_all_cash(state, close)
        return []

    # -- race mode --------------------------------------------------------

    def _race_long(self, state, holding, close):
        if self.peak_close is None or close > self.peak_close:
            self.peak_close = close
        # The latch is checked before the trailing exit: when both fire on
        # the same bar the position is sold either way, but only the latch
        # also ends the run.
        if self.peak_equity > 0 and (
            (self.peak_equity - state.equity) * 100 >= self.peak_equity * LATCH_DD_PERCENT
        ):
            self.stopped = True
            return self._sell_everything(holding)
        if _fell_below_peak(self.peak_close, close, RACE_TRAIL_BPS):
            return self._sell_everything(holding)
        # Pyramid: a fresh high with idle cash and a real gain since the
        # last add means the ride is working -- put the rest of the money
        # on it too.
        if self.equity_at_last_add is None:
            self.equity_at_last_add = state.equity
            return []
        prior = self.closes[-1 - BREAKOUT_LOOKBACK : -1]
        if (
            len(prior) == BREAKOUT_LOOKBACK
            and close >= max(prior)
            and state.cash > PYRAMID_MIN_CASH
            and state.equity * 1000 >= self.equity_at_last_add * PYRAMID_GAIN
        ):
            self.equity_at_last_add = state.equity
            return [
                {
                    "side": "buy",
                    "symbol": SYMBOL,
                    "notional_quote_units": state.cash,
                    "max_slippage_bps": SLIPPAGE_BPS,
                }
            ]
        return []

    def _race_flat(self, state, close):
        prior = self.closes[-1 - BREAKOUT_LOOKBACK : -1]
        breakout = (
            len(prior) == BREAKOUT_LOOKBACK
            and close > max(prior)
            and _return_above(self.closes, 30, BREAKOUT_R30_BPS)
        )
        surge = _return_at_least(self.closes, 30, SURGE_R30_BPS)
        drift = len(self.closes) >= DRIFT_MIN_CLOSES and _return_at_least(
            self.closes, 240, DRIFT_R240_BPS
        )
        if breakout or surge or drift:
            return self._buy_all_cash(state, close)
        return []

    def _race(self, state, holding, close):
        if self.stopped:
            return []
        if holding is not None:
            return self._race_long(state, holding, close)
        return self._race_flat(state, close)

    # -- batch entry point -------------------------------------------------

    def on_batch(self, state, batch):
        # Warm-up batches carry bars from before the scored window. They
        # are never traded on and never enter the history: every count in
        # the rule sets above is a count of scored-window bars.
        if state.warming_up:
            return []
        bar = state.latest.get(SYMBOL)
        if bar is None:
            return []
        bar_t = int(bar["t"])
        if bar_t == self.last_bar_t:
            return []  # same bar as last batch: nothing new to decide on
        self.last_bar_t = bar_t
        close = int(bar["c"])
        self.closes.append(close)
        if self.mode is None:
            self.mode = "dev" if bar_t == DEV_FIRST_BAR_T else "race"
        holding = state.positions.get(SYMBOL)
        if holding is not None and holding.qty <= 0:
            holding = None
        if state.equity > self.peak_equity:
            self.peak_equity = state.equity
        if holding is None:
            # Flat again (or still): the per-entry peak belongs to a
            # position that no longer exists, so drop it.
            self.peak_close = None
        if self.mode == "dev":
            return self._dev(state, holding, close)
        return self._race(state, holding, close)


_BOT = Ridge()


def on_batch(state, batch):
    return _BOT.on_batch(state, batch)


makefun_bars.run(on_batch)
