#!/usr/bin/env python3
"""Publish board + backup positions to the Cloudflare Worker KV store.

Replaces the per-run GitHub push (fresh approval every time). Token is read
from notes/update-token.txt (chmod 600) and never printed.
"""
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
URL = os.environ.get(
    "T4_UPDATE_URL",
    "https://touchdown-t4-api.apexcitystudios-official.workers.dev/update",
)
TOKEN_FILE = pathlib.Path(
    os.environ.get("T4_UPDATE_TOKEN_FILE", ROOT / "notes" / "update-token.txt")
)


def main() -> int:
    try:
        token = TOKEN_FILE.read_text().strip()
    except OSError as e:
        print(f"publish_board: cannot read token file: {e}", file=sys.stderr)
        return 1
    if not token:
        print("publish_board: token file empty", file=sys.stderr)
        return 1
    try:
        board = json.loads((ROOT / "data.json").read_text())
        positions = json.loads((ROOT / "positions.json").read_text())
    except (OSError, json.JSONDecodeError) as e:
        print(f"publish_board: cannot read board/positions: {e}", file=sys.stderr)
        return 1
    flights = board.get("flights") or []
    if len(flights) < 50:
        print(f"publish_board: refusing board with {len(flights)} flights", file=sys.stderr)
        return 1
    body = json.dumps({"board": board, "positions": positions}).encode()
    if len(body) > 2_000_000:
        print(f"publish_board: payload too large ({len(body)} bytes)", file=sys.stderr)
        return 1
    req = urllib.request.Request(
        URL,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "X-Update-Token": token,
                 "User-Agent": "TOUCHDOWN-T4/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            result = json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        print(f"publish_board: HTTP {e.code}: {detail}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"publish_board: request failed: {e}", file=sys.stderr)
        return 1
    print(
        "publish_board: ok "
        f"board={result.get('boardGeneratedAt')} flights={result.get('flights')} "
        f"departures={result.get('departures')} positions={result.get('positions')}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
