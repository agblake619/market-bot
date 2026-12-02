"""
Trending prediction market bot (read-only).

Sources: Polymarket (Gamma API) and Kalshi (public market data, no key needed)
Output:  console digest + optional Telegram channel post + optional Discord webhook
Flags:   markets whose Yes price moved 5+ points since the previous run

Setup:  pip install requests
Run:    python trending_bot.py                 # one-off
        python trending_bot.py --loop 900      # every 15 min

Telegram (optional):
  1. Create a bot with @BotFather, copy the token
  2. Create a channel, add the bot as an admin
  3. export TELEGRAM_BOT_TOKEN="123:abc"
     export TELEGRAM_CHAT_ID="@your_channel_name"
Discord (optional): export DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/..."
"""
import argparse
import json
import os
import time
from pathlib import Path

import requests

import paper

POLY_API = "https://gamma-api.polymarket.com/markets"
KALSHI_API = "https://api.elections.kalshi.com/trade-api/v2/markets"
STATE_FILE = Path("last_prices.json")
TOP_N = 8
MOVE_THRESHOLD = 0.05  # 5 percentage points
MIN_SHOW, MAX_SHOW = 0.05, 0.95  # hide near-certain markets
# Skip noisy markets (player props etc). Edit this list to taste.
SKIP_WORDS = ("O/U", "threes", "rebounds", "assists", "points", "Full Game")


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def keep(m):
    if not (MIN_SHOW <= m["price"] <= MAX_SHOW):
        return False
    return not any(w.lower() in m["title"].lower() for w in SKIP_WORDS)


def pick(markets, limit):
    """Top markets by volume, one per event, noise filtered out."""
    seen, out = set(), []
    for m in sorted(markets, key=lambda x: x["volume"], reverse=True):
        if m["group"] in seen or not keep(m):
            continue
        seen.add(m["group"])
        out.append(m)
        if len(out) == limit:
            break
    return out


def fetch_polymarket(limit=TOP_N):
    params = {"active": "true", "closed": "false", "order": "volume24hr",
              "ascending": "false", "limit": 60}
    r = requests.get(POLY_API, params=params, timeout=15)
    r.raise_for_status()
    out = []
    for m in r.json():
        try:
            price = float(json.loads(m["outcomePrices"])[0])
            label = json.loads(m["outcomes"])[0]
        except (KeyError, ValueError, TypeError, IndexError):
            continue
        events = m.get("events") or [{}]
        out.append({"key": f"pm:{m.get('id')}", "source": "Polymarket",
                    "group": str(events[0].get("id") or m.get("id")),
                    "title": m.get("question", "?"), "price": price, "label": label,
                    "volume": num(m.get("volume24hr")) or 0, "unit": "$"})
    return pick(out, limit)


def fetch_kalshi(limit=TOP_N):
    # Kalshi can't sort by volume server-side, so pull a page and sort here.
    params = {"status": "open", "limit": 1000, "mve_filter": "exclude"}
    r = requests.get(KALSHI_API, params=params, timeout=20)
    r.raise_for_status()
    out = []
    for m in r.json().get("markets", []):
        cents = num(m.get("last_price"))
        price = cents / 100 if cents is not None else num(m.get("last_price_dollars"))
        contracts = num(m.get("volume_24h")) or num(m.get("volume_24h_fp")) or 0
        if not price or not contracts:
            continue
        out.append({"key": f"kx:{m.get('ticker')}", "source": "Kalshi",
                    "group": str(m.get("event_ticker") or m.get("ticker")),
                    "title": m.get("title", m.get("ticker", "?")), "price": price,
                    "label": "Yes", "volume": contracts * price,  # approx dollars
                    "unit": "~$"})
    return pick(out, limit)


def load_state():
    return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}


def build_digest(groups, prev):
    lines, new_state = ["Trending prediction markets", ""], {}
    for name, markets in groups:
        lines.append(f"-- {name} --")
        for i, m in enumerate(markets, 1):
            new_state[m["key"]] = m["price"]
            vol = f"{m['unit']}{m['volume']:,.0f}"
            line = f"{i}. {m['title']}\n   {m['label']} {m['price']:.0%} | 24h vol {vol}"
            if m["key"] in prev:
                d = m["price"] - prev[m["key"]]
                if abs(d) >= MOVE_THRESHOLD:
                    line += f" | {'UP' if d > 0 else 'DOWN'} {abs(d) * 100:.1f} pts"
            lines.append(line)
        lines.append("")
    return "\n".join(lines).strip(), new_state


def notify(text):
    print(text)
    if os.getenv("POST_HOURLY") and time.gmtime().tm_min >= 15:
        return  # scheduled runs are every 15 min; only post once an hour
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if token and chat:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": text[:4000],
                                "disable_web_page_preview": True}, timeout=15)
        if not r.ok:
            print(f"Telegram error: {r.text}")
    hook = os.getenv("DISCORD_WEBHOOK_URL")
    if hook:
        requests.post(hook, json={"content": text[:1900]}, timeout=15)


def run_once():
    groups = []
    for name, fn in (("Polymarket", fetch_polymarket), ("Kalshi", fetch_kalshi)):
        try:
            groups.append((name, fn()))
        except Exception as e:  # one source failing shouldn't kill the digest
            print(f"{name} fetch failed: {e}")
    if not groups:
        return
    prev = load_state()
    digest, new_state = build_digest(groups, prev)
    notify(digest)
    print("\n" + paper.update(groups, prev, MOVE_THRESHOLD))
    STATE_FILE.write_text(json.dumps({**prev, **new_state}))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--loop", type=int, help="repeat every N seconds")
    args = ap.parse_args()
    while True:
        run_once()
        if not args.loop:
            break
        time.sleep(args.loop)
