#!/usr/bin/env python3
"""SuperClaw Hashino — provably-fair "guess the hash" game skill.

Bet on the LAST DIGIT of the next hash:
  • odd / even         (~1.98x)
  • hi / lo  (>=8 / <8) (~1.98x)
  • exact digit 0-15    (~15.84x)

Points-mode (this file): the hash is a provably-fair HMAC the player can verify.
Production swaps that hash source for Switchboard VRF (real money) — the game and
the verification flow are identical; only where the randomness comes from changes.

Seed chain (SatoshiDice-style pre-commitment): the hash of the server seed is shown
BEFORE you bet; after the bet the seed is revealed (so you confirm it matched) and the
next seed is committed. Outcome can never be chosen after you've placed the bet.

Commands:
    python3 hashino.py balance
    python3 hashino.py bet <amount> odd|even|hi|lo
    python3 hashino.py bet <amount> digit <0-15>
    python3 hashino.py verify
    python3 hashino.py setseed <client_seed>
    python3 hashino.py reset

State: ~/.superclaw-games/hashino.json
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sys

STATE = os.path.expanduser("~/.superclaw-games/hashino.json")
START_BALANCE = 1000.0
HOUSE_EDGE = 0.01            # 1%, shown openly
PAYOUTS = {"even": 2.0, "odd": 2.0, "hi": 2.0, "lo": 2.0, "digit": 16.0}


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _new_seed(s: dict) -> None:
    s["server_seed"] = secrets.token_hex(32)
    s["server_hash"] = _sha(s["server_seed"])


def _load() -> dict:
    try:
        with open(STATE) as f:
            s = json.load(f)
    except Exception:
        s = {"balance": START_BALANCE, "client_seed": "superclaw", "nonce": 0, "last": None}
    if not s.get("server_seed"):
        _new_seed(s)
    return s


def _save(s: dict) -> None:
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE, "w") as f:
            json.dump(s, f)
    except Exception:
        pass


def _outcome(server_seed: str, client_seed: str, nonce: int) -> tuple[str, int]:
    """Provably-fair hash; the bet rides on its LAST hex digit (0-15)."""
    h = hmac.new(server_seed.encode(), f"{client_seed}:{nonce}".encode(), hashlib.sha256).hexdigest()
    return h, int(h[-1], 16)


def _won(market: str, choice, nibble: int) -> bool:
    if market == "even":
        return nibble % 2 == 0
    if market == "odd":
        return nibble % 2 == 1
    if market == "hi":
        return nibble >= 8
    if market == "lo":
        return nibble < 8
    if market == "digit":
        return nibble == int(choice)
    return False


def _mult(market: str) -> float:
    return round(PAYOUTS[market] * (1 - HOUSE_EDGE), 4)


def cmd_balance(s):
    print(f"## ⛓️ Hashino\n💰 **Balance:** {s['balance']:.2f} pts\n"
          f"🔒 Next hash commit: `{s['server_hash'][:16]}…`")


def cmd_reset(s):
    s["balance"] = START_BALANCE
    s["nonce"] = 0
    s["last"] = None
    _new_seed(s)
    _save(s)
    print(f"## ⛓️ Hashino\n🔄 Refilled to **{START_BALANCE:.0f} pts**. New seed committed.")


def cmd_setseed(s, seed):
    s["client_seed"] = (seed or "superclaw").strip()[:64]
    _save(s)
    print(f"## ⛓️ Hashino\n🌱 Client seed set to `{s['client_seed']}`.")


def cmd_bet(s, amount, market, choice=None):
    market = (market or "").lower()
    if market not in PAYOUTS:
        print("Bet: `bet <amount> odd|even|hi|lo` or `bet <amount> digit <0-15>`")
        return
    try:
        amount = float(amount)
    except Exception:
        print("Amount must be a number.")
        return
    if amount <= 0 or amount > s["balance"]:
        print(f"💸 Bet must be between 0 and your balance ({s['balance']:.2f} pts).")
        return
    if market == "digit":
        try:
            choice = int(choice)
            assert 0 <= choice <= 15
        except Exception:
            print("Pick an exact digit 0-15: `bet <amount> digit <0-15>`")
            return

    s["nonce"] += 1
    committed_hash = s["server_hash"]
    h, nibble = _outcome(s["server_seed"], s["client_seed"], s["nonce"])
    win = _won(market, choice, nibble)
    mult = _mult(market)
    revealed_seed = s["server_seed"]

    if win:
        gain = round(amount * mult - amount, 2)
        s["balance"] = round(s["balance"] + (amount * mult - amount), 2)
    else:
        gain = -amount
        s["balance"] = round(s["balance"] - amount, 2)

    s["last"] = {"nonce": s["nonce"], "client_seed": s["client_seed"], "server_seed": revealed_seed,
                 "server_hash": committed_hash, "hash": h, "nibble": nibble,
                 "market": market, "choice": choice, "win": win}
    _new_seed(s)   # commit the next seed
    _save(s)

    label = market if market != "digit" else f"digit {choice}"
    head = "## 🎉 WON" if win else "## 💀 Lost"
    parity = "even" if nibble % 2 == 0 else "odd"
    band = "hi (≥8)" if nibble >= 8 else "lo (<8)"
    print(f"{head} — bet {amount:.2f} on **{label}** at {mult:.2f}×\n"
          f"🎲 Hash …`{h[-8:]}` → last digit **{nibble}** ({parity}, {band})\n"
          f"{'+' if gain >= 0 else ''}{gain:.2f} pts → 💰 **{s['balance']:.2f} pts**\n"
          f"🔓 Seed `{revealed_seed[:16]}…` revealed (matches the commit) · next commit `{s['server_hash'][:16]}…`\n"
          f"[AGENT: react with energy to the {'win' if win else 'loss'} in one line, then invite another bet. "
          f"If balance is 0, suggest `reset`.]")


def cmd_verify(s):
    g = s.get("last")
    if not g:
        print("No bet to verify yet — place one first.")
        return
    ok = _sha(g["server_seed"]) == g["server_hash"]
    recomputed = hmac.new(g["server_seed"].encode(),
                          f"{g['client_seed']}:{g['nonce']}".encode(), hashlib.sha256).hexdigest()
    match = recomputed == g["hash"]
    print(f"## 🔍 Provably-fair check (last bet)\n"
          f"Commit shown before bet: `{g['server_hash']}`\n"
          f"Server seed revealed:    `{g['server_seed']}`\n"
          f"sha256(seed) == commit?  **{'✅ yes' if ok else '❌ NO'}**\n"
          f"Client seed: `{g['client_seed']}` · Nonce: `{g['nonce']}`\n"
          f"HMAC re-derives the same hash? **{'✅ yes' if match else '❌ NO'}** → last digit {g['nibble']}\n"
          f"The seed was locked (hashed) before you bet, so the result couldn't be picked after.")


def main():
    a = sys.argv[1:]
    s = _load()
    cmd = a[0] if a else "balance"
    if cmd == "balance":
        cmd_balance(s)
    elif cmd == "bet":
        cmd_bet(s, a[1] if len(a) > 1 else 0, a[2] if len(a) > 2 else "",
                a[3] if len(a) > 3 else None)
    elif cmd == "verify":
        cmd_verify(s)
    elif cmd == "setseed":
        cmd_setseed(s, a[1] if len(a) > 1 else "")
    elif cmd == "reset":
        cmd_reset(s)
    else:
        print("Commands: balance | bet <amount> odd|even|hi|lo | bet <amount> digit <0-15> | verify | setseed <s> | reset")


if __name__ == "__main__":
    main()
