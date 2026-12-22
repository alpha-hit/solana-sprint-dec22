#!/usr/bin/env python3
"""Harbour-Light rotation for hourly Solana-universe paper bars.

Protocol (bars-replay/v1): NDJSON on stdin/stdout. One ``hello``
message names the symbols and scales, each ``batch`` carries one new
hourly bar per symbol plus the paper account, and the bot answers
each batch with one ``reply`` holding its orders. ``done`` ends it.
Paper money only: no network, no wallet, no real orders anywhere.

Why this shape, for a 72-hour forward window scored on net PnL
against an equal-weight buy-and-hold baseline, with at least eight
trades and a 25% drawdown ceiling:

* Sitting in cash loses to the baseline in any rising tape, and
  chasing one-hour spikes pays fees and one-bar fill latency. So the
  bot starts invested in a broad basket, then *tilts* rather than
  flips: capital migrates toward names whose multi-horizon drift is
  strong relative to their own noise and to the rest of the basket.
* Three horizons (3h, 8h, 20h) are blended so a single loud hour
  cannot dominate, and each horizon is divided by realised hourly
  volatility, so a quiet climber outranks a violent coin-flip.
* Breadth sets the throttle. When most names drift up together the
  bot is essentially fully invested; when breadth collapses it
  throttles toward roughly one-third exposure, because in a falling
  tape the cheapest way to beat buy-and-hold is simply to hold less
  of it. The throttle is smooth, not a cliff, to avoid whipsaw.
* Turnover is rationed: scheduled rebalances every twelve bars, a
  no-trade band, and a minimum order size. Emergency exits (a sharp
  fall from the holding's peak, or a deeply negative score) are the
  only unscheduled trades, plus a portfolio drawdown brake well
  inside the 25% ceiling.
* Everything is deterministic: fixed constants, sorted iteration,
  no randomness, no clock, no lookahead (only closes already seen).
"""
import json
import math
import sys

HORIZONS = ((3, 0.30), (8, 0.45), (20, 0.25))
REBALANCE_EVERY = 12
MAX_NAMES = 5
MAX_WEIGHT = 0.30
NO_TRADE_BAND = 0.09
MIN_ORDER_FRAC = 0.035
MIN_NOTIONAL = 5_000_000          # quote units (micro-USDC): $5
MAX_SLIPPAGE_BPS = 120
MAX_ORDERS = 16
DEPTH_FRACTION = 0.02
# Calmer anchors get a small head start when scores are near-tied;
# memecoins must earn their place with genuinely stronger drift.
ANCHOR_BONUS = {"SOL": 0.05, "JITOSOL": 0.04, "WETH": 0.04}


def log_returns(closes):
    out = []
    for prev, cur in zip(closes, closes[1:]):
        if prev > 0 and cur > 0:
            out.append(math.log(cur / prev))
    return out


def hourly_vol(closes, window=16):
    rets = log_returns(closes)[-window:]
    if len(rets) < 2:
        return 0.012
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return min(0.09, max(0.0025, math.sqrt(var)))


def drift_score(closes):
    """Volatility-normalised multi-horizon drift; None if too short."""
    if len(closes) < 4:
        return None
    vol = hourly_vol(closes)
    total = 0.0
    weight_seen = 0.0
    for horizon, weight in HORIZONS:
        span = min(horizon, len(closes) - 1)
        if span < 2:
            continue
        move = math.log(closes[-1] / closes[-1 - span])
        total += weight * move / (vol * math.sqrt(span))
        weight_seen += weight
    if weight_seen == 0:
        return None
    score = total / weight_seen
    # Exhaustion guard: a name stretched far above its 20-bar mean is
    # more likely to give back than to keep climbing this hour.
    tail = closes[-20:]
    mean_price = sum(tail) / len(tail)
    if mean_price > 0:
        stretch = math.log(closes[-1] / mean_price) / (vol * math.sqrt(10))
        if stretch > 2.0:
            score -= 0.30 * (stretch - 2.0)
    return score


def median(values):
    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return 0.5 * (ordered[mid - 1] + ordered[mid])


class HarbourLight:
    def __init__(self):
        self.symbols = []
        self.price_scale = {}
        self.qty_scale = {}
        self.quote_scale = 6
        self.closes = {}
        self.depth = {}
        self.peak_equity = None
        self.holding_peak = {}
        self.cooldown_until = -1
        self.counter = 0
        self.orders_issued = 0

    # -- bookkeeping -------------------------------------------------
    def next_id(self, seq):
        self.counter += 1
        return "hl%d-%d" % (seq, self.counter)

    def position_value(self, pos):
        sym = pos["symbol"]
        hist = self.closes.get(sym) or []
        if not hist or hist[-1] <= 0:
            return float(pos.get("cost_quote_units", 0))
        qty = int(pos["qty"]) / (10 ** self.qty_scale.get(sym, 0))
        price = hist[-1] / (10 ** self.price_scale.get(sym, 0))
        return qty * price * (10 ** self.quote_scale)

    # -- signal ------------------------------------------------------
    def scores(self):
        out = {}
        for sym in self.symbols:
            value = drift_score(self.closes.get(sym, []))
            if value is not None:
                out[sym] = value + ANCHOR_BONUS.get(sym, 0.0)
        if out:
            centre = median(list(out.values()))
            # Relative strength: half the signal is beating the basket,
            # not merely rising with it.
            for sym in out:
                out[sym] = 0.5 * out[sym] + 0.5 * (out[sym] - centre)
        return out

    def exposure(self, scores):
        """Breadth throttle: full in a rising tape, light in a falling one."""
        moves = []
        for sym in self.symbols:
            hist = self.closes.get(sym, [])
            if len(hist) >= 5:
                span = min(8, len(hist) - 1)
                moves.append(math.log(hist[-1] / hist[-1 - span]))
        if not moves:
            return 0.88
        breadth = sum(1 for m in moves if m > 0) / len(moves)
        centre = median(moves)
        level = 0.68 + 0.55 * (breadth - 0.5) + 6.0 * centre
        if scores and median(list(scores.values())) > 0.4:
            level += 0.08
        if breadth >= 4.0 / 7.0:
            level = max(level, 0.97)
        vols = [hourly_vol(self.closes[s]) for s in self.symbols
                if len(self.closes.get(s, [])) >= 5]
        if vols and median(vols) > 0.018:
            level *= 0.82
        return max(0.36, min(1.0, level))

    def target_weights(self, seq):
        scores = self.scores()
        if not scores:
            names = [s for s in self.symbols if self.closes.get(s)]
            if not names:
                return {}, scores
            each = min(0.16, 0.98 / len(names))
            return {s: each for s in names}, scores
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        chosen = [(s, v) for s, v in ranked[:MAX_NAMES] if v > -0.85]
        if len(chosen) < 2:
            chosen = ranked[:2]
        exposure = self.exposure(scores)
        if seq < 3:
            exposure = max(exposure, 0.80)
        raw = {}
        for sym, value in chosen:
            vol = hourly_vol(self.closes[sym])
            raw[sym] = math.exp(0.60 * max(-1.5, min(1.5, value))) / (vol ** 0.25)
        # Water-fill under the per-name cap so capping a favourite
        # redistributes to the rest instead of stranding cash.
        weights = {}
        remaining = exposure
        pool = dict(raw)
        while pool and remaining > 1e-9:
            total = sum(pool.values())
            capped = [s for s, w in pool.items()
                      if remaining * w / total > MAX_WEIGHT]
            if not capped:
                for s, w in pool.items():
                    weights[s] = remaining * w / total
                break
            for s in capped:
                weights[s] = MAX_WEIGHT
                remaining -= MAX_WEIGHT
                del pool[s]
        return weights, scores

    # -- decision ----------------------------------------------------
    def decide(self, batch):
        seq = int(batch.get("seq", 0))
        account = batch.get("account", {})
        equity = float(account.get("equity_quote_units", 0))
        cash = float(account.get("cash_quote_units", 0))
        positions = {p["symbol"]: p for p in account.get("positions", [])}
        if equity <= 0:
            return []
        if self.peak_equity is None or equity > self.peak_equity:
            self.peak_equity = equity
        drawdown = 1.0 - equity / self.peak_equity if self.peak_equity else 0.0

        orders = []

        def sell(sym, fraction=1.0):
            pos = positions.get(sym)
            if not pos:
                return
            qty = int(pos["qty"])
            sell_qty = qty if fraction >= 1.0 else int(qty * fraction)
            if sell_qty <= 0:
                return
            orders.append({
                "side": "sell",
                "client_id": self.next_id(seq),
                "symbol": sym,
                "qty": str(sell_qty),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
            if fraction >= 1.0:
                positions.pop(sym, None)
                self.holding_peak.pop(sym, None)

        # Hard brake, far inside the 25% drawdown ceiling.
        if drawdown >= 0.17 and positions:
            for sym in sorted(list(positions)):
                sell(sym)
            self.cooldown_until = seq + 6
            self.peak_equity = equity
            self.orders_issued += len(orders)
            return orders[:MAX_ORDERS]
        if seq <= self.cooldown_until:
            return []

        targets, scores = self.target_weights(seq)
        if drawdown >= 0.11:
            targets = {s: w * 0.55 for s, w in targets.items()}

        # Unscheduled exits, checked every bar.
        for sym in sorted(list(positions)):
            hist = self.closes.get(sym) or []
            if hist:
                peak = max(self.holding_peak.get(sym, hist[-1]), hist[-1])
                self.holding_peak[sym] = peak
                if hist[-1] < 0.87 * peak:
                    sell(sym)
                    continue
            if scores.get(sym, 0.0) < -2.6:
                sell(sym)

        # The eight-trade minimum must never be at risk: late in the
        # window, a thin order count forces a scheduled-style pass.
        late_shortfall = seq >= 48 and self.orders_issued < 10
        if positions and seq % REBALANCE_EVERY != 0 and not late_shortfall:
            self.orders_issued += len(orders)
            return orders[:MAX_ORDERS]
        if not targets:
            self.orders_issued += len(orders)
            return orders[:MAX_ORDERS]

        band = 0.02 if late_shortfall else NO_TRADE_BAND
        for sym in sorted(list(positions)):
            current = self.position_value(positions[sym]) / equity
            goal = targets.get(sym, 0.0)
            if goal <= 0.001:
                sell(sym)
            elif current - goal > band and current > 0:
                sell(sym, fraction=min(1.0, (current - goal) / current))

        spent = 0.0
        for sym in sorted(targets, key=lambda s: (-targets[s], s)):
            if len(orders) >= MAX_ORDERS - 2:
                break
            pos = positions.get(sym)
            current = self.position_value(pos) / equity if pos else 0.0
            gap = targets[sym] - current
            if gap <= 0 or (pos and gap < band):
                continue
            notional = gap * equity
            if notional < MIN_ORDER_FRAC * equity:
                continue
            depth = self.depth.get(sym)
            if depth:
                notional = min(notional, DEPTH_FRACTION * depth)
            notional = min(notional, max(0.0, cash - spent) * 0.995)
            if notional < MIN_NOTIONAL:
                continue
            spent += notional
            orders.append({
                "side": "buy",
                "client_id": self.next_id(seq),
                "symbol": sym,
                "notional_quote_units": str(int(notional)),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
        self.orders_issued += len(orders)
        return orders[:MAX_ORDERS]

    # -- protocol ----------------------------------------------------
    def handle(self, msg):
        kind = msg.get("type")
        if kind == "hello":
            self.quote_scale = int(msg.get("capital", {}).get("quote_scale", 6))
            for entry in msg.get("symbols", []):
                sym = entry["symbol"]
                if sym not in self.symbols:
                    self.symbols.append(sym)
                self.price_scale[sym] = int(entry.get("price_scale", 0))
                self.qty_scale[sym] = int(entry.get("qty_scale", 0))
                self.closes.setdefault(sym, [])
            return None
        if kind == "batch":
            for bar in msg.get("bars", []):
                sym = bar["symbol"]
                if sym not in self.closes:
                    self.closes[sym] = []
                    self.symbols.append(sym)
                self.closes[sym].append(float(int(bar["c"])))
                depths = bar.get("c_depth") or []
                if depths:
                    self.depth[sym] = float(int(depths[0]))
            return {"type": "reply", "seq": int(msg.get("seq", 0)),
                    "orders": self.decide(msg)}
        return None


def main():
    bot = HarbourLight()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        reply = bot.handle(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        if msg.get("type") == "done":
            break


if __name__ == "__main__":
    main()
