# Realtime proxy + board hosting (Cloudflare Worker)
Deployed: touchdown-t4-api.apexcitystudios-official.workers.dev
- GET /positions?callsigns=CPA691,VJC813 — multi-source free ADS-B
  (adsb.lol point/callsign, OpenSky, adsb.fi), freshest fix wins,
  unknown-age/>30m fixes and >3500km wrong-leg fixes rejected,
  10s edge cache per sorted callsign set.
- GET /board — latest published flight board JSON from KV (404 until first publish).
- GET /backup-positions — latest published backup positions JSON from KV.
- POST /update — header X-Update-Token must match secret UPDATE_TOKEN;
  body {"board": {...}, "positions": {...}} (max 2MB, validated,
  stale board refused). Stores KV keys `board` and `backup-positions`.
  Cron publishes via scripts/publish_board.py instead of pushing GitHub
  every run (connector push needs fresh approval each time).
  Site fetches Worker /board + static data.json and uses the freshest,
  same for backup positions, so either source can lag safely.

Cloudflare setup (one time, dashboard):
1. Workers & Pages → KV → Create namespace, name: touchdown-t4-board
2. Worker touchdown-t4-api → Settings → Bindings → Add KV namespace:
   Variable name BOARD_KV → namespace touchdown-t4-board
3. Worker → Settings → Variables and Secrets → Add secret:
   Name UPDATE_TOKEN → value from notes/update-token.txt (never commit/print it)
4. Deploy worker.js (dashboard paste or wrangler), then run
   scripts/publish_board.py once and verify GET /board is fresh.

worker.js in this repo is the source of truth; redeploy after changes.
