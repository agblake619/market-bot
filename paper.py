"""
Paper-trading log for trending_bot.py. No real money, no orders.

When a market's Yes price jumps by the alert threshold between runs, it logs two
hypothetical $10 trades side by side:
  momentum - buy the side that just moved (bet the move continues)
  fade     - buy the opposite side (bet the move reverses)
After 24h each trade is closed at the market's current price and P&L is recorded.
Trades are stored in paper_trades.json.

Limits: ignores fees, spreads and slippage; exits at last price, not a price you
could necessarily trade at; a trade can only be closed while its market is still
in the bot's top-N list (trades unpriced after 72h are voided).
"""
import json
import time
from pathlib import Path

TRADES_FILE = Path("paper_trades.json")
STAKE = 10.0
HOLD_SECONDS = 24 * 3600
VOID_SECONDS = 72 * 3600
MIN_P, MAX_P = 0.05, 0.95  # skip near-resolved markets


def _load():
    return json.loads(TRADES_FILE.read_text()) if TRADES_FILE.exists() else []


def _side_price(yes_price, side):
    return yes_price if side == "YES" else 1 - yes_price


def summary(trades):
    lines = ["Paper trading (hypothetical, $%d per trade)" % STAKE]
    for strat in ("momentum", "fade"):
        closed = [t for t in trades if t["strategy"] == strat and t["status"] == "closed"]
        n_open = sum(1 for t in trades if t["strategy"] == strat and t["status"] == "open")
        if closed:
            total = sum(t["pnl"] for t in closed)
            wins = sum(1 for t in closed if t["pnl"] > 0)
            lines.append(f"{strat}: {len(closed)} closed, {wins / len(closed):.0%} win rate, "
                         f"total {total:+.2f}, avg {total / len(closed):+.2f} | {n_open} open")
        else:
            lines.append(f"{strat}: no closed trades yet | {n_open} open")
    return "\n".join(lines)


def update(groups, prev, threshold, now=None):
    now = now or time.time()
    current = {m["key"]: m for _, ms in groups for m in ms}
    trades = _load()

    # Close or void trades that have been open long enough
    for t in trades:
        if t["status"] != "open":
            continue
        age = now - t["opened"]
        m = current.get(t["key"])
        if age >= HOLD_SECONDS and m:
            exit_p = _side_price(m["price"], t["side"])
            t.update(status="closed", exit=round(exit_p, 4), closed=now,
                     pnl=round(t["stake"] / t["entry"] * exit_p - t["stake"], 2))
        elif age >= VOID_SECONDS:
            t["status"] = "void"

    # Open new trades on big moves
    open_pairs = {(t["key"], t["strategy"]) for t in trades if t["status"] == "open"}
    for key, m in current.items():
        if key not in prev or not (MIN_P <= m["price"] <= MAX_P):
            continue
        d = m["price"] - prev[key]
        if abs(d) < threshold:
            continue
        moved, other = ("YES", "NO") if d > 0 else ("NO", "YES")
        for strat, side in (("momentum", moved), ("fade", other)):
            if (key, strat) in open_pairs:
                continue
            trades.append({"key": key, "title": m["title"], "source": m["source"],
                           "strategy": strat, "side": side,
                           "entry": round(_side_price(m["price"], side), 4),
                           "stake": STAKE, "opened": now, "status": "open"})

    TRADES_FILE.write_text(json.dumps(trades, indent=1))
    return summary(trades)
