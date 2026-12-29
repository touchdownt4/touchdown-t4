#!/usr/bin/env python3
"""GitHub Actions board refresh via FlightAware AeroAPI (needs FA_KEY secret).

Mirrors scripts/refresh_board.py mapping. Without a key this is a no-op in
the workflow; the recurring TOUCHDOWN T4 audit cron refreshes the board via
the managed FlightAware CLI instead. Refuses empty/truncated boards.
"""
import datetime, json, os, pathlib, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
SGT = datetime.timezone(datetime.timedelta(hours=8))
UTC = datetime.timezone.utc
key = os.environ["FA_KEY"]
now = datetime.datetime.now(SGT)
today = now.replace(hour=0, minute=0, second=0, microsecond=0)
days = {today.date().isoformat(),
        (today + datetime.timedelta(days=1)).date().isoformat()}


def z(d):
    return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(t):
    try:
        return datetime.datetime.fromisoformat((t or "").replace("Z", "+00:00"))
    except Exception:
        return None


def sgt_date(t):
    d = parse(t)
    return d.astimezone(SGT).date().isoformat() if d else None


flights = {}
windows = [("arrivals", today - datetime.timedelta(hours=12),
            now + datetime.timedelta(hours=2)),
           ("scheduled_arrivals", now - datetime.timedelta(hours=2),
            today + datetime.timedelta(hours=48))]
for kind, start, end in windows:
    url = (f"https://aeroapi.flightaware.com/aeroapi/airports/WSSS/flights/{kind}"
           f"?max_pages=10&start={z(start)}&end={z(end)}")
    while url:
        req = urllib.request.Request(url, headers={"x-apikey": key})
        d = json.load(urllib.request.urlopen(req, timeout=30))
        for f in d.get(kind, []):
            _t = f.get("terminal_destination")
            if _t == "4" or (not _t and (f.get("operator_iata") or "") in {"AK","OD","ID","8B","VJ","5J","CX","HU","SL","FD","HO","9C","GJ","NX","KR","KE","QZ","8G","DV","MY","9G","IP","OM"}):
                flights[f["fa_flight_id"]] = f
        nxt = (d.get("links") or {}).get("next")
        url = nxt if (nxt or "").startswith("http") else \
            ("https://aeroapi.flightaware.com" + nxt if nxt else None)

out = []
for f in flights.values():
    if not ({sgt_date(f.get("scheduled_in")), sgt_date(f.get("estimated_in")),
             sgt_date(f.get("actual_in")), sgt_date(f.get("actual_on"))} & days):
        continue
    o = f.get("origin") or {}
    status = f.get("status") or "Scheduled"
    cancelled = bool(f.get("cancelled")) and "cancel" in status.lower()
    if f.get("cancelled") and not cancelled:
        status += " (cancellation unconfirmed)"
    out.append(dict(
        id=f["fa_flight_id"], flight=f.get("ident_iata") or f.get("ident"),
        callsign=f.get("ident"), airline=f.get("operator_iata"),
        origin=o.get("city"), originCode=o.get("code_iata"),
        sched=f.get("scheduled_in"), est=f.get("estimated_in"),
        actual=f.get("actual_in") or f.get("actual_on"),
        landedAt=f.get("actual_on"),
        departedAt=f.get("actual_out") or f.get("actual_off"),
        status=status, gate=f.get("gate_destination"),
        aircraft=f.get("aircraft_type"), cancelled=cancelled,
        diverted=bool(f.get("diverted")), delay=f.get("arrival_delay"),
        codeshares=f.get("codeshares_iata") or []))
out.sort(key=lambda x: x["sched"] or "")
if len(out) < 50:
    raise SystemExit(f"refusing to overwrite board: only {len(out)} T4 flights")
json.dump(dict(generatedAt=datetime.datetime.now(UTC).isoformat(),
               source="FlightAware AeroAPI via GitHub Actions",
               coverage=dict(today=sorted(days)[0], tomorrow=sorted(days)[1]),
               flights=out),
          open(ROOT / "data.json", "w"), separators=(",", ":"))
print(len(out))
