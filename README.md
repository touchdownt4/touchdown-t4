# TOUCHDOWN T4
Own HTTPS PWA for Changi Terminal 4 arrivals, officers/public work use. TOC Wallboard password-protected (client-side hash only — convenience lock, not server security).
Data: data.json snapshot from FlightAware; live positions attempted from OpenSky/adsb.lol client-side (CORS/rate limits may block). Add repo secret FLIGHTAWARE_API_KEY to enable scheduled data refresh via GitHub Actions; without it data goes stale and site marks STALE honestly.
