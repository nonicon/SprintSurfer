"""SprintSurfer: a momentum scalper built for the pump.fun bonding-curve replay.

The replay gives the bot 10 SOL, at most 5 open positions, a per-reply buy cap
of 1% of a coin's real SOL reserve, two slots of latency, and about 1.25% of
curve fees on each side. Most new coins die within minutes, so the strategy is
built around turnover rather than holding:

* Entry only on a young coin whose real reserve has already reached a few SOL
  and whose last ~30 slots show broad, buy-dominated flow (several distinct
  buyers, no single wallet dominating, the creator not selling) while the
  price is flat to slightly down across that window: buyers are absorbing a
  dip rather than chasing a vertical print. Chasing strength on this curve
  systematically buys the local top two slots before the dump; buying the
  first stabilisation after a pullback, with flow already turned back to
  buys, is where the replay's edge sits.
* One buy per coin, sized at the reply cap (1% of the real reserve) up to a
  fixed SOL target. Topping up into strength only averages the entry toward
  the top, so it is deliberately not done. Five coins at that target still
  leave most of the 10 SOL in cash, which keeps drawdown far from the 50%
  guardrail.
* Exits are mechanical: a hard take-profit, a trailing stop once a position
  is meaningfully in profit, a stop-loss, a flow-reversal exit when sellers
  take over, and a time stop so a slot is never parked in a stalled coin.
  Fast exits also produce the round trips on at least 20 distinct coins the
  guardrails ask for.

Everything is deterministic: no clock, no environment, no randomness, and
iteration order follows insertion order or an explicit sort. The words hello,
batch, orders and slot appear throughout because those are the protocol's own
terms for the messages this bot answers.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script dir off sys.path)

SOL = makefun_bot.LAMPORTS_PER_SOL

# Entry gates.
MIN_RESERVE = 2 * SOL               # real SOL reserve at entry, lower bound
MAX_RESERVE = 30 * SOL              # past this the easy part of the curve is gone
MIN_AGE_SLOTS = 3                   # skip the creation-slot sniper scramble
MAX_AGE_SLOTS = 600                 # about four minutes; older coins are stale
FLOW_WINDOW = 30                    # slots of flow history judged at entry
MIN_BUY_VOLUME = int(0.6 * SOL)     # buy volume inside the flow window
MIN_BUY_SHARE = 0.72                # buys as a share of window volume
MIN_UNIQUE_BUYERS = 4               # distinct buying wallets in the window
MIN_WINDOW_TRADES = 6               # trades inside the flow window
MAX_WALLET_SHARE = 0.60             # one wallet may not dominate window buys
MIN_PRICE_RISE = -0.30              # dip band: price change across the window
MAX_PRICE_RISE = 0.05               # must not already be running away upward

# Sizing.
TARGET_STAKE = int(0.30 * SOL)      # most SOL spent on one coin
MIN_SLICE = int(0.01 * SOL)         # never send a dust buy

# Exits, as ratios of estimated sell proceeds to position cost.
TAKE_PROFIT = 1.50
TRAIL_ACTIVATE = 1.20               # trailing stop arms above this ratio
TRAIL_GIVEBACK = 0.10               # sell after giving back this share of peak
STOP_LOSS = 0.85
TIME_STOP_SLOTS = 150               # flat or down after this long: leave
TIME_STOP_RATIO = 1.08
HARD_TIME_SLOTS = 600               # about four minutes: always leave
COMPLETE_RESERVE = 62 * SOL         # near curve completion: lock the gain in

BUY_SLIPPAGE_BPS = 700
SELL_SLIPPAGE_BPS = 2500            # exits must fill even in a fast dump


class Coin:
    """Per-mint memory: creation, recent flow, and our own trading state."""

    __slots__ = (
        "created_slot", "creator", "creator_sold", "flow", "prices",
        "entered", "entry_slot", "buys_sent", "peak_ratio", "exit_sent_slot",
    )

    def __init__(self, slot):
        self.created_slot = slot
        self.creator = None
        self.creator_sold = False
        self.flow = deque()         # (slot, is_buy, sol_amount, user)
        self.prices = deque()       # (slot, price as float, SOL per token unit)
        self.entered = False
        self.entry_slot = None
        self.buys_sent = 0
        self.peak_ratio = 0.0
        self.exit_sent_slot = None


coins = {}


def coin_for(mint, slot):
    coin = coins.get(mint)
    if coin is None:
        coin = Coin(slot)
        coins[mint] = coin
    return coin


def observe(batch):
    """Fold this batch's events into per-coin flow and price history."""
    slot = batch["slot"]
    touched = []
    for event in batch["events"]:
        mint = event["mint"]
        coin = coin_for(mint, event["slot"])
        kind = event["event"]
        if kind == "CreateEvent":
            coin.created_slot = event["slot"]
            coin.creator = event.get("creator") or event.get("user")
        elif kind == "TradeEvent":
            amount = int(event["sol_amount"])
            coin.flow.append((event["slot"], bool(event["is_buy"]), amount, event["user"]))
            if coin.creator is None:
                coin.creator = event.get("creator")
            if not event["is_buy"] and event["user"] == coin.creator and amount > SOL // 20:
                coin.creator_sold = True
            vq = int(event["virtual_quote_reserves"])
            vt = int(event["virtual_token_reserves"])
            if vt > 0:
                coin.prices.append((event["slot"], vq / vt))
            touched.append(mint)
        # Prune history older than the windows we ever look back over.
        cutoff = slot - 400
        while coin.flow and coin.flow[0][0] < cutoff:
            coin.flow.popleft()
        while coin.prices and coin.prices[0][0] < cutoff:
            coin.prices.popleft()
    return touched


def flow_stats(coin, slot, window):
    """Buy/sell volume, trade count, distinct buyers and wallet dominance."""
    buy_vol = 0
    sell_vol = 0
    trades = 0
    buyers = set()
    per_wallet = {}
    for trade_slot, is_buy, amount, user in coin.flow:
        if trade_slot <= slot - window:
            continue
        trades += 1
        if is_buy:
            buy_vol += amount
            buyers.add(user)
            per_wallet[user] = per_wallet.get(user, 0) + amount
        else:
            sell_vol += amount
    top_share = (max(per_wallet.values()) / buy_vol) if buy_vol else 1.0
    return buy_vol, sell_vol, trades, len(buyers), top_share


def price_rise(coin, slot, window):
    """Relative price change from the oldest in-window print to the latest."""
    if len(coin.prices) < 2:
        return 0.0
    latest = coin.prices[-1][1]
    base = None
    for price_slot, price in coin.prices:
        if price_slot > slot - window:
            base = price
            break
    if base is None or base <= 0:
        return 0.0
    return latest / base - 1.0


def entry_score(state, mint, slot):
    """A ranking score for a fresh entry, or None when any gate fails."""
    coin = coins[mint]
    curve = state.curves.get(mint)
    if curve is None or curve.complete or coin.entered or coin.creator_sold:
        return None
    age = slot - coin.created_slot
    if age < MIN_AGE_SLOTS or age > MAX_AGE_SLOTS:
        return None
    reserve = curve.real_quote_reserves
    if reserve < MIN_RESERVE or reserve > MAX_RESERVE:
        return None
    buy_vol, sell_vol, trades, buyers, top_share = flow_stats(coin, slot, FLOW_WINDOW)
    if buy_vol < MIN_BUY_VOLUME or trades < MIN_WINDOW_TRADES:
        return None
    if buyers < MIN_UNIQUE_BUYERS or top_share > MAX_WALLET_SHARE:
        return None
    total = buy_vol + sell_vol
    if total <= 0 or buy_vol / total < MIN_BUY_SHARE:
        return None
    rise = price_rise(coin, slot, FLOW_WINDOW)
    if rise < MIN_PRICE_RISE or rise > MAX_PRICE_RISE:
        return None
    # Prefer strong flow and a healthy reserve; a deeper dip within the band
    # ranks slightly higher, since the entry price is that much better.
    return (buy_vol / SOL) * (0.6 - rise) * (1.0 + reserve / (20 * SOL))


def value_ratio(state, mint):
    """Estimated net sell proceeds over cost for the open position, or None."""
    holding = state.positions.get(mint)
    curve = state.curves.get(mint)
    if holding is None or curve is None or holding.cost_lamports <= 0:
        return None
    tokens = holding.token_amount
    gross = tokens * curve.virtual_quote_reserves // (curve.virtual_token_reserves + tokens)
    net = gross * 9875 // 10000 - state.tx_fee_lamports()
    return net / holding.cost_lamports


def pending_sides(state):
    """Mints with a buy or a sell already in flight."""
    buys = set()
    sells = set()
    for pending in state.pending.values():
        if pending.order["side"] == "buy":
            buys.add(pending.order["mint"])
        else:
            sells.add(pending.order["mint"])
    return buys, sells


def exit_orders(state, slot, pending_buys, pending_sells):
    """Sell orders for positions that hit a take-profit, stop or time rule."""
    orders = []
    for mint in list(state.positions):
        if mint in pending_sells:
            continue
        coin = coin_for(mint, slot)
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        ratio = value_ratio(state, mint)
        if ratio is None:
            continue
        if ratio > coin.peak_ratio:
            coin.peak_ratio = ratio
        age = slot - coin.entry_slot if coin.entry_slot is not None else 0
        reason = None
        if ratio >= TAKE_PROFIT:
            reason = "take profit"
        elif coin.peak_ratio >= TRAIL_ACTIVATE and ratio <= coin.peak_ratio * (1.0 - TRAIL_GIVEBACK):
            reason = "trailing stop"
        elif ratio <= STOP_LOSS:
            reason = "stop loss"
        elif curve.real_quote_reserves >= COMPLETE_RESERVE:
            reason = "near completion"
        elif age >= HARD_TIME_SLOTS:
            reason = "hard time stop"
        elif age >= TIME_STOP_SLOTS and ratio < TIME_STOP_RATIO:
            reason = "time stop"
        else:
            buy_vol, sell_vol, _, _, _ = flow_stats(coin, slot, 15)
            if sell_vol > int(0.35 * SOL) and sell_vol > buy_vol * 1.6 and ratio < coin.peak_ratio * 0.96:
                reason = "flow reversal"
        if reason is None:
            continue
        # A top-up buy still in flight would land after this sell and reopen
        # the coin; only a hard stop is worth that churn.
        if mint in pending_buys and reason not in ("stop loss", "flow reversal"):
            continue
        orders.append({
            "side": "sell",
            "mint": mint,
            "token_amount": state.positions[mint].token_amount,
            "max_slippage_bps": SELL_SLIPPAGE_BPS,
        })
        coin.exit_sent_slot = slot
    return orders


def on_batch(state, batch):
    """Answer one batch: exits first, then fresh entries for the free slots."""
    slot = batch["slot"]
    touched = observe(batch)
    caps = state.hello["caps"]
    order_cap = caps["max_orders_per_batch"]
    tx = state.tx_fee_lamports()
    pending_buys, pending_sells = pending_sides(state)

    orders = exit_orders(state, slot, pending_buys, pending_sells)

    # Fresh entries compete for the free position slots by score.
    free_slots = caps["max_open_positions"] - state.committed_position_count()
    free_cash = state.free_cash_lamports()
    for order in orders:
        free_cash -= tx
        if order["side"] == "buy":
            free_cash -= order["quote_lamports"]
    if free_slots > 0 and len(orders) < order_cap:
        scored = []
        for mint in dict.fromkeys(touched):
            if mint in state.positions or mint in pending_buys:
                continue
            score = entry_score(state, mint, slot)
            if score is not None:
                scored.append((score, mint))
        scored.sort(key=lambda item: (-item[0], item[1]))
        for _score, mint in scored:
            if free_slots <= 0 or len(orders) >= order_cap:
                break
            amount = min(state.max_buy_lamports(mint), TARGET_STAKE)
            if amount < MIN_SLICE or free_cash < amount + tx:
                continue
            orders.append({
                "side": "buy",
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            })
            coin = coins[mint]
            coin.entered = True
            coin.entry_slot = slot
            coin.buys_sent = 1
            coin.peak_ratio = 0.0
            free_slots -= 1
            free_cash -= amount + tx
    return orders[:order_cap]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
