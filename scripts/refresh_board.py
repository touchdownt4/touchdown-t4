#!/usr/bin/env python3
"""Refresh public data.json: Changi Terminal 4 arrivals + separate departures, Today+Tomorrow (SGT).

Uses the managed FlightAware CLI (no API key). Same windows/mapping rules as
the TOUCHDOWN T4 Space refresh: terminal_destination == "4" only, dedupe by
fa_flight_id preferring arrivals, keep sched/est/actual SGT date in
{Today, Tomorrow} (midnight spillover both ways), cancelled only when the
flag and status text agree. Refuses to overwrite a good board with an
empty/truncated one. Run: python3 scripts/refresh_board.py
"""
import datetime, json, pathlib, subprocess, sys, time

ROOT = pathlib.Path(__file__).resolve().parent.parent
SGT = datetime.timezone(datetime.timedelta(hours=8))
UTC = datetime.timezone.utc
CLI = "/opt/hatch/bin/flightaware"
CALLS = {"airport-flights":0,"position":0,"weather":0,"rows":0}
STATE = ROOT / "notes" / "refresh-state.json"


def z(d):
    return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch(kind, start, end, pages):
    for attempt in range(2):
        out = subprocess.run(
            [CLI, "airport-flights", "WSSS", kind, "--start", z(start),
             "--end", z(end), "--max-pages", str(pages)],
            capture_output=True, text=True, timeout=300)
        if out.returncode != 0:
            raise SystemExit(f"flightaware {kind} failed: {out.stderr[:400]}")
        CALLS["airport-flights"] += 1
        body = json.loads(out.stdout).get("body") or {}
        rows = body.get(kind.replace("-", "_")) or []
        CALLS["rows"] += len(rows)
        if not (body.get("links") or {}).get("next"):
            return rows, True
        pages += 40  # window truncated: widen once, never save silently
    return rows, False


def parse(t):
    try:
        return datetime.datetime.fromisoformat((t or "").replace("Z", "+00:00"))
    except Exception:
        return None


def sgt_date(t):
    d = parse(t)
    return d.astimezone(SGT).date().isoformat() if d else None


# People search by city, not airport district (mirrors Space ORIGIN_CITY).
CITY = {"KUL": "Kuala Lumpur", "CGK": "Jakarta", "MNL": "Manila",
        "DPS": "Bali (Denpasar)", "DMK": "Bangkok", "BKK": "Bangkok",
        "PEN": "Penang", "SGN": "Ho Chi Minh City", "HAN": "Hanoi",
        "HKG": "Hong Kong", "ICN": "Seoul (Incheon)", "NRT": "Tokyo (Narita)",
        "HND": "Tokyo (Haneda)", "PVG": "Shanghai", "PEK": "Beijing",
        "PKX": "Beijing", "CAN": "Guangzhou", "SZX": "Shenzhen",
        "TPE": "Taipei", "SUB": "Surabaya", "KNO": "Medan", "BTH": "Batam",
        "JHB": "Johor Bahru", "LGK": "Langkawi", "KCH": "Kuching",
        "BKI": "Kota Kinabalu", "PQC": "Phu Quoc", "CXR": "Nha Trang",
        "DAD": "Da Nang", "HAK": "Haikou", "WNZ": "Wenzhou", "CEB": "Cebu",
        "CRK": "Clark (Angeles)", "ILO": "Iloilo", "DVO": "Davao",
        "SZB": "Kuala Lumpur (Subang)"}


def main():
    now = datetime.datetime.now(SGT)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow_end = today + datetime.timedelta(hours=48)
    days = {today.date().isoformat(),
            (today + datetime.timedelta(days=1)).date().isoformat()}
    # Tiered refresh (CEO 2026-12-29: 10m too long for ETA/gate monitoring;
    # full board every run hit FlightAware 429). FAST every run: arrivals
    # near-term windows only (ETA/gate priority), merged over previous board
    # for earlier-today + tomorrow. Departures ~15m, weather ~30m, full
    # reconcile ~60m / day change. Target safe 5-minute cron.
    try:
        state = json.loads(STATE.read_text())
    except Exception:
        state = {}
    def age_min(key):
        t = parse(state.get(key))
        return (now - t).total_seconds() / 60 if t else 9999
    try:
        prev_doc = json.loads((ROOT / "data.json").read_text())
    except Exception:
        prev_doc = {}
    prev_days = {prev_doc.get("coverage", {}).get("today"),
                 prev_doc.get("coverage", {}).get("tomorrow")}
    full = age_min("fullAt") >= 55 or prev_days != days or not prev_doc.get("flights")
    do_dep = full or age_min("depAt") >= 12
    do_weather = full or age_min("weatherAt") >= 25
    mode = "full" if full else ("medium" if do_dep else "fast")
    if full:
        arrivals, arr_ok = fetch("arrivals", today - datetime.timedelta(hours=12),
                                 now + datetime.timedelta(hours=2), 70)
        scheduled, sch_ok = fetch("scheduled-arrivals",
                                  now - datetime.timedelta(hours=2), tomorrow_end, 85)
    else:
        arrivals, arr_ok = fetch("arrivals", now - datetime.timedelta(hours=3),
                                 now + datetime.timedelta(hours=2), 30)
        scheduled, sch_ok = fetch("scheduled-arrivals",
                                  now - datetime.timedelta(hours=1),
                                  now + datetime.timedelta(hours=7), 45)
    if do_dep:
        if full:
            dep_rows, dep_ok = fetch("departures", today - datetime.timedelta(hours=12),
                                     now + datetime.timedelta(hours=2), 70)
            sched_dep, sdep_ok = fetch("scheduled-departures",
                                       now - datetime.timedelta(hours=2), tomorrow_end, 85)
        else:
            dep_rows, dep_ok = fetch("departures", now - datetime.timedelta(hours=3),
                                     now + datetime.timedelta(hours=2), 30)
            sched_dep, sdep_ok = fetch("scheduled-departures",
                                       now - datetime.timedelta(hours=1),
                                       now + datetime.timedelta(hours=7), 45)
    else:
        dep_rows, sched_dep, dep_ok, sdep_ok = [], [], True, True
    by_id = {}
    # FlightAware sometimes leaves terminal blank for T4-only operators
    # (e.g. AK707, ID7157, VJ889, 8B141 on 2026-12-29) — include those,
    # never flights explicitly assigned another terminal.
    T4_OPERATORS = {"AK","OD","ID","8B","VJ","5J","CX","HU","SL","FD","HO",
                    "9C","GJ","NX","KR","KE","QZ","8G","DV","MY","9G","IP","OM"}
    for r in scheduled + arrivals:  # arrivals record wins on dedupe
        term = r.get("terminal_destination")
        if term != "4" and not (not term and (r.get("operator_iata") or "") in T4_OPERATORS):
            continue
        key = r.get("fa_flight_id") or f"{r.get('ident_iata')}_{r.get('scheduled_in')}"
        by_id[key] = r
    flights = []
    for r in by_id.values():
        if not ({sgt_date(r.get("scheduled_in")), sgt_date(r.get("estimated_in")),
                 sgt_date(r.get("actual_in")), sgt_date(r.get("actual_on"))} & days):
            continue
        o = r.get("origin") or {}
        status = r.get("status") or "Scheduled"
        cancelled = bool(r.get("cancelled")) and "cancel" in status.lower()
        if r.get("cancelled") and not cancelled:
            status += " (cancellation unconfirmed)"
        flights.append(dict(
            id=r.get("fa_flight_id") or f"{r.get('ident_iata')}_{r.get('scheduled_in')}",
            flight=r.get("ident_iata") or r.get("ident"),
            callsign=r.get("ident"),  # ICAO broadcast callsign, e.g. CPA691
            airline=r.get("operator_iata") or r.get("operator"),
            origin=CITY.get(o.get("code_iata")) or o.get("city"),
            originCode=o.get("code_iata"),
            sched=r.get("scheduled_in"), est=r.get("estimated_in"),
            actual=r.get("actual_in") or r.get("actual_on"),
            landedAt=r.get("actual_on"),
            departedAt=r.get("actual_out") or r.get("actual_off"),
            status=status, gate=r.get("gate_destination"),
            aircraft=r.get("aircraft_type"), runway=r.get("actual_runway_on"), cancelled=cancelled,
            diverted=bool(r.get("diverted")), delay=r.get("arrival_delay"),
            codeshares=r.get("codeshares_iata") or []))

    # Departures: separate array, never mixed into arrivals/TOC/sheet.
    dep_by_id = {}
    for r in sched_dep + dep_rows:  # departures record wins on dedupe
        term = r.get("terminal_origin")
        if term != "4" and not (not term and (r.get("operator_iata") or "") in T4_OPERATORS):
            continue
        key = r.get("fa_flight_id") or f"{r.get('ident_iata')}_{r.get('scheduled_out')}"
        dep_by_id[key] = r
    departures = []
    for r in dep_by_id.values():
        if not ({sgt_date(r.get("scheduled_out")), sgt_date(r.get("estimated_out")),
                 sgt_date(r.get("actual_out")), sgt_date(r.get("actual_off"))} & days):
            continue
        dest = r.get("destination") or {}
        status = r.get("status") or "Scheduled"
        cancelled = bool(r.get("cancelled")) and "cancel" in status.lower()
        if r.get("cancelled") and not cancelled:
            status += " (cancellation unconfirmed)"
        departures.append(dict(
            id=r.get("fa_flight_id") or f"{r.get('ident_iata')}_{r.get('scheduled_out')}",
            flight=r.get("ident_iata") or r.get("ident"),
            callsign=r.get("ident"),
            airline=r.get("operator_iata") or r.get("operator"),
            dest=CITY.get(dest.get("code_iata")) or dest.get("city"),
            destCode=dest.get("code_iata"),
            sched=r.get("scheduled_out"), est=r.get("estimated_out"),
            actual=r.get("actual_out"),
            status=status, gate=r.get("gate_origin"),
            aircraft=(r.get("aircraft_type") or "").strip() or None,
            cancelled=cancelled, delay=r.get("departure_delay"),
            codeshares=r.get("codeshares_iata") or []))
    departures.sort(key=lambda f: f["sched"] or "")

    if not full:
        # Merge previous board: fresh near-term records win; earlier-today
        # and tomorrow flights carry over until next full reconcile.
        fresh_ids = {f["id"] for f in flights}
        for pf in prev_doc.get("flights") or []:
            if pf["id"] not in fresh_ids and ({sgt_date(pf.get(k)) for k in ("sched","est","actual","landedAt")} & days):
                flights.append(pf)
        flights.sort(key=lambda f: f["sched"] or "")
    if not do_dep:
        departures = [d for d in (prev_doc.get("departures") or [])
                      if {sgt_date(d.get(k)) for k in ("sched","est","actual")} & days]
    elif not full:
        fresh_dep = {d["id"] for d in departures}
        for pd_ in prev_doc.get("departures") or []:
            if pd_["id"] not in fresh_dep and ({sgt_date(pd_.get(k)) for k in ("sched","est","actual")} & days):
                departures.append(pd_)
        departures.sort(key=lambda f: f["sched"] or "")
    # Supplement from TOC source sheet (CEO Fazil 2026-12-29): flights
    # FlightAware misses entirely (e.g. cancelled ID7147, MY385) are added
    # from the TOC sheet tabs with STA/From/Gate/Remarks, clearly sourced.
    SRC_SHEET = "1dBjcBIaKiRZ7HWKpKXNZnK_-EmykhV5_e8rD2Za5HNg"
    have = {(sgt_date(f["sched"]), f["flight"]) for f in flights}
    for day in (sorted(days) if do_dep else []):
        dobj = datetime.date.fromisoformat(day)
        tab = dobj.strftime("%dth %b")
        try:
            out = subprocess.run(["/opt/hatch/bin/hatch_gws_cli", "sheets",
                "spreadsheets", "values", "get", "--params",
                json.dumps({"spreadsheetId": SRC_SHEET, "range": f"'{tab}'!A4:J120"})],
                capture_output=True, text=True, timeout=60)
            rows = json.loads(out.stdout).get("values", [])
        except Exception as e:
            print("source sheet supplement unavailable:", e); continue
        for r in rows:
            if len(r) < 5 or not r[4] or r[4].isdigit() or r[4] in ("Time", "TOTAL"):
                continue
            flight, sta = r[4].strip(), (r[3] or "").strip()
            if (day, flight) in have or len(sta) != 4 or not sta.isdigit():
                continue
            sched = datetime.datetime.combine(dobj, datetime.time(int(sta[:2]), int(sta[2:])), SGT)
            remark = r[9] if len(r) > 9 else ""
            flights.append(dict(
                id=f"tocsheet-{day}-{flight}", flight=flight, callsign=None,
                airline=flight[:2], origin=CITY.get(r[7]) or r[7], originCode=r[7] or None,
                sched=z(sched), est=z(sched), actual=None, landedAt=None, departedAt=None,
                status=remark or "Scheduled (TOC sheet)", gate=(r[8] or None) if len(r) > 8 else None,
                aircraft=None, runway=None, cancelled="cancel" in remark.lower(),
                diverted=False, delay=0, codeshares=[], source="TOC sheet"))
            have.add((day, flight))
            print("supplemented from TOC sheet:", day, flight, sta, remark)
    flights.sort(key=lambda f: f["sched"] or "")
    # Real FlightAware positions for en-route flights (nearest ETA first,
    # cap 15, spaced calls; stop on 429). Free ADS-B has no receiver
    # coverage far from Singapore, so this is what puts distant T4 flights
    # on the map honestly, with the fix timestamp carried through.
    horizon = now + datetime.timedelta(hours=3)
    enroute = sorted([f for f in flights
                      if ("En Route" in f["status"] or f.get("departedAt"))
                      and not f.get("landedAt")
                      and parse(f.get("est") or f.get("sched"))
                      and parse(f.get("est") or f.get("sched")) <= horizon],
                     key=lambda f: f["est"] or "")[:8]
    for f in enroute:
        CALLS["position"] += 1
        out = subprocess.run([CLI, "position", f["id"]],
                             capture_output=True, text=True, timeout=60)
        if "429" in (out.stdout + out.stderr):
            print("position rate-limited; keeping gathered positions")
            break
        try:
            lp = (json.loads(out.stdout).get("body") or {}).get("last_position") or {}
        except Exception:
            lp = {}
        fix = parse(lp.get("timestamp"))
        if lp.get("latitude") is not None and fix and \
                (datetime.datetime.now(UTC) - fix).total_seconds() <= 1800:
            f["pos"] = dict(lat=lp["latitude"], lon=lp["longitude"],
                            alt=(lp.get("altitude") or 0) * 100 or None,
                            speed=lp.get("groundspeed"), heading=lp.get("heading"),
                            fixAt=lp["timestamp"], source="FlightAware")
        time.sleep(0.5)
    if len(flights) < 50:
        raise SystemExit(f"refusing to overwrite board: only {len(flights)} T4 flights")
    # Last-good guard (Claude review): sharp count drop = partial fetch;
    # keep previous board, never blank-over-known gate/ETA.
    try:
        prev = json.loads((ROOT / "data.json").read_text())
        prev_flights = prev.get("flights") or []
        if len(prev_flights) >= 50 and len(flights) < 0.7 * len(prev_flights):
            raise SystemExit(f"refusing partial board: {len(flights)} vs previous {len(prev_flights)}")
        prev_dep = prev.get("departures") or []
        if len(prev_dep) >= 50 and len(departures) < 0.7 * len(prev_dep):
            print(f"departures partial ({len(departures)} new); keeping previous {len(prev_dep)}")
            departures = prev_dep
        else:
            pd = {f["id"]: f for f in prev_dep}
            for f in departures:
                p = pd.get(f["id"]) or {}
                if not f.get("gate") and p.get("gate"):
                    f["gate"] = p["gate"]
                if not f.get("est") and p.get("est"):
                    f["est"] = p["est"]
        prev_by_id = {f["id"]: f for f in prev_flights}
        for f in flights:
            p = prev_by_id.get(f["id"]) or {}
            if not f.get("gate") and p.get("gate"):
                f["gate"] = p["gate"]
            if not f.get("est") and p.get("est"):
                f["est"] = p["est"]
    except SystemExit:
        raise
    except Exception:
        pass
    weather = prev_doc.get("weather") if not do_weather else None
    try:
        if not do_weather:
            raise RuntimeError("weather cached")
        CALLS["weather"] += 2
        out = subprocess.run([CLI, "airport-weather", "WSSS"],
                             capture_output=True, text=True, timeout=60)
        obs = ((json.loads(out.stdout).get("body") or {}).get("observations") or [{}])[0]
        out = subprocess.run([CLI, "airport-delays", "WSSS"],
                             capture_output=True, text=True, timeout=60)
        delays = json.loads(out.stdout).get("body") or {}
        if obs.get("time"):
            weather = dict(conditions=obs.get("cloud_friendly") or obs.get("conditions"),
                           tempC=obs.get("temp_air"), wind=obs.get("wind_friendly"),
                           windKt=obs.get("wind_speed"), windDir=obs.get("wind_direction"),
                           visibilityM=obs.get("visibility"), observedAt=obs.get("time"),
                           raw=obs.get("raw_data"), source="FlightAware airport weather",
                           delayCategory=delays.get("category"),
                           delayColor=delays.get("color"),
                           delayReasons=delays.get("reasons") or [])
    except Exception as e:
        if do_weather:
            print("weather unavailable:", e)
    doc = dict(weather=weather, generatedAt=datetime.datetime.now(UTC).isoformat().replace("+00:00", "Z"),
               source="FlightAware via TOUCHDOWN T4",
               coverage=dict(today=sorted(days)[0], tomorrow=sorted(days)[1],
                             arrivalsComplete=arr_ok, scheduledComplete=sch_ok,
                             departuresComplete=dep_ok, scheduledDeparturesComplete=sdep_ok, refreshMode=mode),
               flights=flights, departures=departures)
    (ROOT / "data.json").write_text(json.dumps(doc, separators=(",", ":")))
    stamp = now.isoformat()
    state["lastAt"] = stamp
    if full: state["fullAt"] = stamp
    if do_dep: state["depAt"] = stamp
    if do_weather and weather: state["weatherAt"] = stamp
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(state))
    print(f"mode={mode} flightaware calls={CALLS} total={sum(v for k,v in CALLS.items() if k!='rows')}")
    enroute = [f["flight"] for f in flights if "En Route" in f["status"]]
    print(f"board {len(flights)} T4 flights {sorted(days)} complete arr={arr_ok} sch={sch_ok}")
    print("enroute", len(enroute), enroute)
    for day in sorted(days):
        print("departures", day, sum(1 for f in departures if sgt_date(f["sched"]) == day))
    print(f"departures total {len(departures)} complete dep={dep_ok} sdep={sdep_ok}")


if __name__ == "__main__":
    main()
