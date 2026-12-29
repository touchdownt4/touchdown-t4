# Realtime proxy (Cloudflare Worker)
Deployed: touchdown-t4-api workers.dev, route GET /positions?callsigns=CPA691,VJC813
Multi-source free ADS-B (adsb.lol point/callsign, OpenSky, adsb.fi), freshest fix wins, unknown-age/>30m fixes and >3500km wrong-leg fixes rejected, 10s edge cache per sorted callsign set.
worker.js in this repo is the source of truth; redeploy after changes (Cloudflare dashboard paste or wrangler). No secrets needed. There is no /board proxy.
