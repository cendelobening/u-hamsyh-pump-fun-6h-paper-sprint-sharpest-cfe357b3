"""Sharpest sprint bot: selective bonding-curve momentum with disciplined exits.

Idea in one line: most fresh pump.fun coins die quietly, so only pay the
~125 bps each-way toll on mid-depth curves (10-45 SOL of real reserves) that
are already proving broad, sustained demand -- real reserves climbing over a
300-slot window, trade count climbing with them, price up but not vertical
and not collapsed from its peak -- then scalp the continuation: bank half
quickly, cut losers fast, and never let a position go stale. Entries are
paced by a cooldown, because churn is what the fee toll eats.

Everything is decided from slot numbers and reserve snapshots the bot records
itself (no clock, no randomness), so two executions agree byte for byte.
Pure standard library; the vendored makefun_bot shim owns the wire.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry shape -----------------------------------------------------------
MIN_REAL = int(10.0 * SOL)         # deep curve, plausibly heading to graduation
MAX_REAL = int(45.0 * SOL)         # past this the easy multiple is gone
MIN_AGE_SLOTS = 200                # let the launch bundle churn settle
MAX_AGE_SLOTS = 30000              # established coins can still graduate
WINDOW_SLOTS = 300                 # momentum lookback, sustained
MIN_INFLOW = int(1.5 * SOL)        # net real SOL added inside the window
MIN_INFLOW_FRAC = 0.05             # ... and at least this fraction of depth
MIN_PRICE_RISE = 0.04              # price must confirm the inflow
MAX_PRICE_RISE = 0.50              # vertical candles get dumped on; skip
MIN_TRADE_BURST = 15               # breadth: many trades, not one whale
PEAK_GIVEBACK_OK = 0.94            # real reserves near their observed peak
BASE_STAKE = int(0.12 * SOL)
STRONG_STAKE = int(0.18 * SOL)     # only for top-scored, deeper curves
BUY_COOLDOWN_SLOTS = 250           # pace entries; churn is the fee killer
ADDON_RATIO = 1.28                 # proven winner may get one extra tranche
MIN_STAKE = int(0.013 * SOL)       # above the 0.01 SOL round-trip guardrail
BUY_SLIPPAGE_BPS = 900
SELL_SLIPPAGE_BPS = 1200

# --- exit shape ------------------------------------------------------------
STOP_RATIO = 0.89                  # estimated value / cost: cut here
TAKE_HALF_RATIO = 1.12             # bank half, trail the remainder
TAKE_ALL_RATIO = 1.25
TRAIL_GIVEBACK = 0.08              # from peak estimated ratio, after banking
RESERVE_DROP_EXIT = 0.92           # real reserves vs peak since entry
STALE_SLOTS = 500                  # no reserve growth: leave
TIME_STOP_SLOTS = 1800              # hard stop unless well in profit
GRADUATION_REAL = int(80.0 * SOL)  # sell before the curve completes


class Coin:
    """What we remember about one mint: reserve/price snapshots over slots."""

    __slots__ = ("snaps", "peak_real", "peak_price", "last_slot", "last_growth_slot")

    def __init__(self, slot, real, price, trades):
        self.snaps = [(slot, real, price, trades)]
        self.peak_real = real
        self.peak_price = price
        self.last_slot = slot
        self.last_growth_slot = slot

    def observe(self, slot, real, price, trades):
        if price > self.peak_price:
            self.peak_price = price
        if real > self.peak_real:
            self.peak_real = real
            self.last_growth_slot = slot
        self.last_slot = slot
        last = self.snaps[-1]
        if slot == last[0]:
            self.snaps[-1] = (slot, real, price, trades)
        elif slot - last[0] >= 6:
            self.snaps.append((slot, real, price, trades))
            if len(self.snaps) > 120:
                del self.snaps[: len(self.snaps) - 120]

    def window_base(self, slot, window):
        """Oldest snapshot at or before slot-window (nearest available)."""
        target = slot - window
        base = None
        for snap in self.snaps:
            if snap[0] <= target:
                base = snap
            else:
                break
        if base is None and self.snaps and slot - self.snaps[0][0] >= window // 2:
            base = self.snaps[0]
        return base


class Trader:
    def __init__(self):
        self.coins = {}            # mint -> Coin
        self.entries = {}          # mint -> dict(slot, peak_ratio, banked, peak_real)
        self.bought = set()        # distinct mints ever bought >= guardrail size
        self.first_slot = None
        self.last_buy_slot = None
        self.batches = 0
        self.recent = {}           # mint -> last slot it traded (entry scan set)

    # -- bookkeeping --------------------------------------------------------
    def observe_batch(self, state, batch):
        slot = state.slot
        if self.first_slot is None:
            self.first_slot = slot
            self.last_buy_slot = slot
        seen = []
        for msg in batch.get("events", []):
            mint = msg.get("mint")
            if mint:
                seen.append(mint)
        for msg in batch.get("marks", []):
            mint = msg.get("mint")
            if mint:
                seen.append(mint)
        for mint in dict.fromkeys(seen):
            curve = state.curves.get(mint)
            if curve is None or curve.virtual_token_reserves <= 0:
                continue
            price = curve.virtual_quote_reserves / curve.virtual_token_reserves
            coin = self.coins.get(mint)
            if coin is None:
                self.coins[mint] = Coin(slot, curve.real_quote_reserves, price, curve.trades)
            else:
                coin.observe(slot, curve.real_quote_reserves, price, curve.trades)
            self.recent[mint] = slot
        self.batches += 1
        if self.batches % 500 == 0:
            stale = [m for m, s in self.recent.items() if slot - s > 240]
            for mint in stale:
                del self.recent[mint]
        if self.batches % 3000 == 0:
            self.prune(state)

    def prune(self, state):
        cutoff = state.slot - 6000
        dead = [m for m, c in self.coins.items()
                if c.last_slot < cutoff and m not in state.positions and m not in self.entries]
        for mint in dead:
            del self.coins[mint]

    def pending_mints(self, state):
        return {p.order["mint"] for p in state.pending.values()}

    # -- valuation ----------------------------------------------------------
    @staticmethod
    def estimated_ratio(state, mint, holding):
        """Bonding-curve sell proceeds (before fees) over recorded cost."""
        curve = state.curves.get(mint)
        if curve is None or holding.cost_lamports <= 0:
            return None
        vt = curve.virtual_token_reserves
        vq = curve.virtual_quote_reserves
        tokens = holding.token_amount
        if vt <= 0 or vq <= 0 or tokens <= 0:
            return None
        proceeds = vq * tokens / (vt + tokens)
        return proceeds / holding.cost_lamports

    # -- exits --------------------------------------------------------------
    def exit_orders(self, state, budget):
        orders = []
        pending = self.pending_mints(state)
        for mint in sorted(state.positions):
            if len(orders) >= budget:
                break
            if mint in pending:
                continue
            holding = state.positions[mint]
            curve = state.curves.get(mint)
            entry = self.entries.get(mint)
            if entry is None:
                entry = {"slot": state.slot, "peak_ratio": 1.0, "banked": False,
                         "peak_real": curve.real_quote_reserves if curve else 0}
                self.entries[mint] = entry
            ratio = self.estimated_ratio(state, mint, holding)
            if ratio is not None and ratio > entry["peak_ratio"]:
                entry["peak_ratio"] = ratio
            if curve is not None and curve.real_quote_reserves > entry["peak_real"]:
                entry["peak_real"] = curve.real_quote_reserves
            held = state.slot - entry["slot"]
            coin = self.coins.get(mint)
            sell_all = False
            sell_half = False
            if curve is not None and (curve.complete or curve.real_quote_reserves >= GRADUATION_REAL):
                sell_all = True
            elif ratio is not None and ratio <= STOP_RATIO:
                sell_all = True
            elif ratio is not None and ratio >= TAKE_ALL_RATIO:
                sell_all = True
            elif (entry["banked"] and ratio is not None
                  and ratio <= entry["peak_ratio"] * (1.0 - TRAIL_GIVEBACK)):
                sell_all = True
            elif (curve is not None and entry["peak_real"] > 0
                  and curve.real_quote_reserves <= entry["peak_real"] * RESERVE_DROP_EXIT
                  and held >= 40):
                sell_all = True
            elif coin is not None and held >= 200 and state.slot - coin.last_growth_slot >= STALE_SLOTS:
                sell_all = True
            elif held >= TIME_STOP_SLOTS and (ratio is None or ratio < 1.25):
                sell_all = True
            elif held >= TIME_STOP_SLOTS * 2:
                sell_all = True
            elif ratio is not None and ratio >= TAKE_HALF_RATIO and not entry["banked"]:
                sell_half = True
            if sell_all:
                orders.append({"side": "sell", "mint": mint,
                               "token_amount": holding.token_amount,
                               "max_slippage_bps": SELL_SLIPPAGE_BPS})
                entry["exiting"] = True
            elif sell_half:
                half = holding.token_amount // 2
                if half > 0:
                    orders.append({"side": "sell", "mint": mint, "token_amount": half,
                                   "max_slippage_bps": SELL_SLIPPAGE_BPS})
                    entry["banked"] = True
        # forget entries whose position is gone and nothing is in flight
        for mint in list(self.entries):
            if mint not in state.positions and mint not in pending:
                del self.entries[mint]
        return orders

    # -- entries ------------------------------------------------------------
    def looseness(self, state):
        """0 = strict. Rises if the 20-coin guardrail is at risk or we sit idle."""
        elapsed = state.slot - (self.first_slot or state.slot)
        distinct = len(self.bought)
        idle = state.slot - (self.last_buy_slot or state.slot)
        level = 0
        expected = elapsed * 28 // 54000
        if idle > 7000 or distinct + 5 < expected:
            level = max(level, 1)
        if elapsed > 37000 and distinct < 17:
            level = max(level, 2)
        if elapsed > 47000 and distinct < 23:
            level = max(level, 3)
        if elapsed > 51500 and distinct < 23:
            level = max(level, 4)
        return level

    def candidate_score(self, state, mint, level):
        curve = state.curves.get(mint)
        coin = self.coins.get(mint)
        if curve is None or coin is None or curve.complete:
            return None
        if curve.created_slot is None:
            return None
        age = state.slot - curve.created_slot
        min_real = MIN_REAL if level < 2 else int(16.0 * SOL)
        if level >= 4:
            min_real = int(6.0 * SOL)
        max_age = MAX_AGE_SLOTS
        if not (MIN_AGE_SLOTS <= age <= max_age):
            return None
        real = curve.real_quote_reserves
        if real < min_real or real > MAX_REAL:
            return None
        if coin.peak_real > 0 and real < coin.peak_real * (PEAK_GIVEBACK_OK if level < 3 else 0.78):
            return None
        base = coin.window_base(state.slot, WINDOW_SLOTS)
        if base is None:
            return None
        _, base_real, base_price, base_trades = base
        if base_price <= 0:
            return None
        price = curve.virtual_quote_reserves / curve.virtual_token_reserves
        inflow = real - base_real
        rise = price / base_price - 1.0
        burst = curve.trades - base_trades
        need_inflow = MIN_INFLOW if level == 0 else int(1.2 * SOL) if level == 1 else int(0.6 * SOL)
        need_frac = MIN_INFLOW_FRAC if level == 0 else 0.03 if level == 1 else 0.02
        need_rise = MIN_PRICE_RISE if level == 0 else 0.03 if level == 1 else 0.015
        need_burst = MIN_TRADE_BURST if level == 0 else 10 if level < 3 else 6
        if level >= 4:
            need_inflow, need_frac, need_rise, need_burst = int(0.05 * SOL), 0.01, 0.0, 1
        if inflow < need_inflow or inflow < real * need_frac:
            return None
        if rise < need_rise or rise > MAX_PRICE_RISE:
            return None
        if burst < need_burst:
            return None
        if level < 2 and coin.peak_price > 0 and price < coin.peak_price * 0.45:
            return None  # collapsed from its peak: demand left, do not catch it
        # score: inflow velocity and breadth, mildly penalising late depth
        score = (inflow / SOL) * 1.6 + burst * 0.05 + rise * 1.2 - (real / SOL) * 0.012
        return score

    def addon_orders(self, state, budget):
        """One extra tranche into a position already proving itself.

        The per-batch cap (1% of real reserves) keeps a first stake small on a
        young curve; a coin up ~30% with reserves still growing has earned a
        second, similarly capped tranche. Never average down.
        """
        orders = []
        pending = self.pending_mints(state)
        free = state.free_cash_lamports()
        tx = state.tx_fee_lamports()
        for mint in sorted(state.positions):
            if len(orders) >= budget:
                break
            entry = self.entries.get(mint)
            if entry is None or entry.get("addon") or entry.get("banked"):
                continue
            if mint in pending:
                continue
            ratio = self.estimated_ratio(state, mint, state.positions[mint])
            coin = self.coins.get(mint)
            if ratio is None or ratio < ADDON_RATIO or ratio >= TAKE_HALF_RATIO:
                continue
            if coin is None or state.slot - coin.last_growth_slot > 160:
                continue
            stake = min(int(0.06 * SOL), state.max_buy_lamports(mint) * 95 // 100)
            if stake < MIN_STAKE or free < stake + tx + int(0.2 * SOL):
                continue
            orders.append({"side": "buy", "mint": mint, "quote_lamports": stake,
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})
            entry["addon"] = True
            free -= stake + tx
        return orders

    def entry_orders(self, state, budget, already_selling):
        orders = []
        if budget <= 0:
            return orders
        caps = state.hello["caps"]
        room = caps["max_open_positions"] - state.committed_position_count() + already_selling
        # a sell decided this batch frees its slot only after it fills, so do
        # not count it: keep room conservative
        room = caps["max_open_positions"] - state.committed_position_count()
        if room <= 0:
            return orders
        level = self.looseness(state)
        if (level < 3 and self.last_buy_slot is not None
                and state.slot - self.last_buy_slot < BUY_COOLDOWN_SLOTS
                and len(self.bought) > 0):
            return orders
        pending = self.pending_mints(state)
        scored = []
        for mint, touched in self.recent.items():
            if state.slot - touched > 240:
                continue
            if mint in state.positions or mint in pending or mint in self.entries:
                continue
            if mint in self.bought:
                continue  # never re-enter a coin: fresh mints feed the guardrail
            score = self.candidate_score(state, mint, level)
            if score is not None:
                scored.append((-score, mint))
        scored.sort()
        free = state.free_cash_lamports()
        tx = state.tx_fee_lamports()
        per_batch = 1 if level < 2 else 2
        for neg_score, mint in scored:
            if len(orders) >= min(budget, room, per_batch):
                break
            cap = state.max_buy_lamports(mint)
            wanted = STRONG_STAKE if -neg_score >= 2.6 else BASE_STAKE
            stake = min(wanted, cap * 95 // 100)
            if stake < MIN_STAKE:
                continue
            if free < stake + tx + int(0.2 * SOL):
                break
            orders.append({"side": "buy", "mint": mint, "quote_lamports": stake,
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})
            free -= stake + tx
            if stake >= int(0.01 * SOL):
                self.bought.add(mint)
            self.entries[mint] = {"slot": state.slot, "peak_ratio": 1.0,
                                  "banked": False,
                                  "peak_real": state.curves[mint].real_quote_reserves}
            self.last_buy_slot = state.slot
        return orders

    def on_batch(self, state, batch):
        self.observe_batch(state, batch)
        cap = state.hello["caps"]["max_orders_per_batch"]
        exits = self.exit_orders(state, cap)
        addons = self.addon_orders(state, cap - len(exits))
        entries = self.entry_orders(state, cap - len(exits) - len(addons), len(exits))
        return exits + addons + entries


TRADER = Trader()


def on_batch(state, batch):
    return TRADER.on_batch(state, batch)


if __name__ == "__main__":
    makefun_bot.run(on_batch)
