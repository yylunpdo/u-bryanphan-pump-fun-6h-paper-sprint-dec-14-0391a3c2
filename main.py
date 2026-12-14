"""Deterministic paper-trading bot for the make.fun Pump.fun 6h replay.

Paper money only: no wallet, no network, no real funds. Pure Python
standard library plus the vendored kit shim in vendor/makefun_bot.py,
which speaks the agent-fun/replay/v2 hello/batch/orders protocol.

Strategy, from exploring this edition's dev dataset (24h of pump.fun
bonding-curve events) with a latency-aware simulator (2-slot delayed
fills, 1.25% curve fees per side, tx fees):

- Strict early entry first. A coin is bought only while it is young
  (<=60 slots), has <=6 trades, 2-3 distinct buyers, sell volume
  <=5% of buy volume, and real reserves in the 1.0-1.5 SOL band. In
  the dev data this narrow band lost least while wider/later entry
  bands lost clearly more: the bot otherwise buys after the pump
  leg and sells after the dump leg. (An event-level simulator looked
  break-even here; the stricter batch-level protocol driver, which
  is how the harness actually feeds the bot, is negative in most
  dev chunks — see README. Parameters below are the best of the
  batch-level grid, not the event-level one.)
- Guardrail pacing. The scorer's minimum bar is a >=0.01 SOL round
  trip on >=20 coins with max drawdown <=50%. The strict band alone
  does not reach 20 round trips in a quiet 6h window, so if completed
  plus open round trips fall behind pace, the filters relax in tiers
  (wider reserve band, more buyers/trades/age) at 30k/60k/85k slots
  into the window.
- Small stakes: min(1% order cap, 0.02 SOL), never below the
  0.01 SOL guardrail minimum. With at most 5 open positions on
  10 SOL capital, drawdown stays far below the 50% guardrail.
- Exits: take-profit +15%, stop-loss -40%, trailing stop armed at
  +10% trailing 7%, and a 300-slot time stop. Wide stops beat tight
  ones in the batch-level dev grid because early-curve noise shakes
  out tight stops before the move.

Deterministic: no clock, no randomness, no environment reads; coins
are considered in batch event order and positions in insertion order.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

LAMPORTS = makefun_bot.LAMPORTS_PER_SOL
STAKE_LAMPORTS = LAMPORTS * 20 // 1000          # 0.02 SOL
MIN_BUY_LAMPORTS = LAMPORTS // 100              # 0.01 SOL guardrail minimum
BUY_SLIPPAGE_BPS = 3000
SELL_SLIPPAGE_BPS = 10_000

TAKE_PROFIT = 1.15
STOP_LOSS = 0.60
TRAIL_ARM = 1.10
TRAIL_KEEP = 0.93
TIME_STOP_SLOTS = 300

# (elapsed slots, min round trips done+open, reserve cap SOL,
#  max distinct buyers, max trades, max age slots)
TIERS = (
    (85_000, 22, 8.0, 4, 14, 300),
    (60_000, 17, 4.0, 3, 10, 150),
    (30_000, 10, 2.5, 3, 8, 90),
    (0, 0, 1.5, 3, 6, 60),
)


class Coin:
    __slots__ = ("created_slot", "buyers", "buy_volume", "sell_volume", "trades")

    def __init__(self, slot):
        self.created_slot = slot
        self.buyers = set()
        self.buy_volume = 0
        self.sell_volume = 0
        self.trades = 0


class Bot:
    def __init__(self):
        self.start_slot = None
        self.coins = {}
        self.entered = set()
        self.sold_mints = set()
        self.entry_slot = {}
        self.peak_ratio = {}
        self.sell_pending = set()

    def _tier(self, state):
        elapsed = state.slot - self.start_slot
        done = len(self.sold_mints) + state.committed_position_count()
        for min_elapsed, min_done, reserve_cap, buyers, trades, age in TIERS:
            if elapsed > min_elapsed and done < min_done:
                return reserve_cap, buyers, trades, age
            if min_elapsed == 0:
                return reserve_cap, buyers, trades, age
        return TIERS[-1][2:]

    def on_batch(self, state, batch):
        if self.start_slot is None:
            self.start_slot = batch["slot"]
        caps = state.hello["caps"]
        orders = []

        for fill in batch["fills"]:
            if fill.get("side") == "sell" and fill.get("status") == "filled":
                if not str(fill.get("client_id", "")).startswith("_"):
                    self.sold_mints.add(fill["mint"])
                self.sell_pending.discard(fill["mint"])
                self.entry_slot.pop(fill["mint"], None)
                self.peak_ratio.pop(fill["mint"], None)
            elif fill.get("side") == "buy" and fill.get("status") == "filled":
                self.entry_slot.setdefault(fill["mint"], batch["slot"])

        # Exits first, so a slot freed by a sell is not reused blindly.
        for mint, holding in list(state.positions.items()):
            if mint in self.sell_pending or len(orders) >= caps["max_orders_per_batch"]:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete or not curve.virtual_token_reserves:
                continue
            price = curve.virtual_quote_reserves / curve.virtual_token_reserves
            ratio = holding.token_amount * price / max(holding.cost_lamports, 1)
            peak = max(self.peak_ratio.get(mint, ratio), ratio)
            self.peak_ratio[mint] = peak
            held = batch["slot"] - self.entry_slot.get(mint, batch["slot"])
            if (
                ratio >= TAKE_PROFIT
                or ratio <= STOP_LOSS
                or held >= TIME_STOP_SLOTS
                or (peak >= TRAIL_ARM and ratio <= peak * TRAIL_KEEP)
            ):
                orders.append(
                    {
                        "side": "sell",
                        "mint": mint,
                        "token_amount": holding.token_amount,
                        "max_slippage_bps": SELL_SLIPPAGE_BPS,
                    }
                )
                self.sell_pending.add(mint)

        reserve_cap, max_buyers, max_trades, max_age = self._tier(state)
        tx = state.tx_fee_lamports()
        free = state.free_cash_lamports()
        slots = caps["max_open_positions"] - state.committed_position_count()

        # Fold the whole batch into coin stats first: the shim has
        # already applied every event to state.curves, so entry
        # filters must judge the same end-of-batch picture, not a
        # mid-batch snapshot paired with end-of-batch reserves.
        traded = []
        for event in batch["events"]:
            mint = event["mint"]
            kind = event["event"]
            if kind == "CreateEvent":
                self.coins[mint] = Coin(event["slot"])
                continue
            if kind != "TradeEvent":
                continue
            coin = self.coins.get(mint)
            if coin is None:
                coin = self.coins[mint] = Coin(event["slot"])
            coin.trades += 1
            amount = int(event.get("sol_amount") or event.get("quote_amount") or 0)
            if event.get("is_buy"):
                coin.buyers.add(event.get("user"))
                coin.buy_volume += amount
            else:
                coin.sell_volume += amount
            if mint not in traded:
                traded.append(mint)

        for mint in traded:
            coin = self.coins[mint]
            if (
                mint in self.entered
                or mint in state.positions
                or slots <= 0
                or len(orders) >= caps["max_orders_per_batch"]
            ):
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            real = curve.real_quote_reserves
            if not (LAMPORTS <= real <= reserve_cap * LAMPORTS):
                continue
            if batch["slot"] - coin.created_slot > max_age:
                continue
            if coin.trades > max_trades or not (2 <= len(coin.buyers) <= max_buyers):
                continue
            if coin.sell_volume > 0.05 * max(coin.buy_volume, 1):
                continue
            amount_buy = min(state.max_buy_lamports(mint), STAKE_LAMPORTS)
            if amount_buy < MIN_BUY_LAMPORTS or free < amount_buy + tx:
                continue
            orders.append(
                {
                    "side": "buy",
                    "mint": mint,
                    "quote_lamports": amount_buy,
                    "max_slippage_bps": BUY_SLIPPAGE_BPS,
                }
            )
            self.entered.add(mint)
            free -= amount_buy + tx
            slots -= 1
        return orders


bot = Bot()

if __name__ == "__main__":
    makefun_bot.run(bot.on_batch)
