#!/usr/bin/env python3
"""Match live ADS-B positions to T4 arrivals. Honest: unmatched = no live fix found."""
import concurrent.futures, datetime, json, pathlib, re, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
CENTER = (1.3644, 103.9915)
# IATA -> ICAO airline designators seen at Changi T4 (+ codeshare partners)
MAP = {'5J':'CEB','7C':'JJA','AQ':'JYH','KE':'KAL','CX':'CPA','HO':'DKH','HU':'CHH',
 '9C':'CQH','AK':'AXM','OD':'MXD','8B':'TNU','VJ':'VJC','ID':'BTK','FD':'AIQ','IP':'PAS',
 'SL':'TLM','GJ':'CDC','NX':'AMU','PN':'CHB','9G':'SPQ','KR':'KME','OM':'MGL',
 'W2':'WLC','EK':'UAE','AA':'AAL','QR':'QTR','GF':'GFA','MU':'CES','SQ':'SIA','TR':'TGW',
 'MH':'MAS','GA':'GIA','JT':'LNI','QZ':'AWQ','D7':'XAX','TZ':'SCO','3K':'JSA','VN':'HVN',
 'TG':'THA','PR':'PAL','BI':'RBA','UK':'VTI','AI':'AIC','6E':'IGO','EY':'ETD','TK':'THY',
 'AS':'ASA','AY':'FIN','BA':'BAW','DL':'DAL','FJ':'FJI','OZ':'AAR','UL':'ALK','WS':'WJA',
 'ZE':'ESR','TW':'TWB','LJ':'JNA','BX':'ABL','RS':'ASV','RF':'EOK','YP':'APZ','3U':'CSC',
 'ZH':'CSZ','MF':'CXA','CZ':'CSN','CA':'CCA','FM':'CSH','SC':'CDG','GS':'GCR','KY':'KNA',
 '8L':'LKE','JD':'CBJ','8G':'DTL','W2':'WLC','9G':'SPQ'}
ICAO = set(MAP.values())
now = datetime.datetime.now(datetime.timezone.utc)

def parse(t):
    try: return datetime.datetime.fromisoformat((t or '').replace('Z', '+00:00'))
    except Exception: return None

def norm_callsign(cs):
    """VJC0811 / VJC811 / vjc 811 -> VJC811 (strip leading zeros in number)."""
    cs = re.sub(r'[^A-Z0-9]', '', (cs or '').upper())
    m = re.match(r'^([A-Z]{2,3})0*(\d+)([A-Z]?)$', cs)
    return (m.group(1) + str(int(m.group(2))) + m.group(3)) if m else cs

def variants(flight):
    """All plausible ADS-B callsigns for an IATA flight number, incl. raw IATA form."""
    flight = (flight or '').upper().replace(' ', '')
    m = re.match(r'^([A-Z0-9]{2})0*(\d+)([A-Z]?)$', flight)
    if not m: return {norm_callsign(flight)} if flight else set()
    iata, num, suf = m.group(1), str(int(m.group(2))), m.group(3)
    out = {norm_callsign(iata + num + suf)}
    if iata in MAP: out.add(MAP[iata] + num + suf)
    if iata in ICAO: out.add(iata + num + suf)
    return out

data = json.load(open(ROOT / 'data.json'))
board_age_min = round((now - parse(data.get('generatedAt'))).total_seconds() / 60) if parse(data.get('generatedAt')) else None

# Target flights: en-route/delayed due within 12h (incl. recently due, board may be stale)
targets, want = [], {}
for f in data['flights']:
    if f.get('cancelled') or f.get('diverted'): continue
    eta, st = parse(f.get('est') or f.get('sched')), (f.get('status') or '')
    # 'Delayed' alone = not yet departed (verified VJ811 2026-12-29); a flight
    # is live only if FlightAware says En Route or it actually departed.
    enroute = 'En Route' in st or bool(f.get('departedAt'))
    if not eta or not enroute or f.get('landedAt'): continue
    if not (-45 * 60 < (eta - now).total_seconds() < 12 * 3600): continue
    targets.append(f)
    cs_all = variants(f['flight']) | set().union(*[variants(c) for c in f.get('codeshares') or []])
    if f.get('callsign'): cs_all.add(norm_callsign(f['callsign']))
    for cs in cs_all:
        want.setdefault(cs, []).append(f)

def get(url, timeout=25):
    req = urllib.request.Request(url, headers={'User-Agent': 'TOUCHDOWN-T4/1.0'})
    return json.load(urllib.request.urlopen(req, timeout=timeout))

# Collect candidate aircraft: dict callsign -> list of fixes
fixes, sources_ok, sources_failed = {}, [], []
import math
def add(cs, fix):
    cs = norm_callsign(cs)
    if cs not in want or fix.get('lat') is None or fix.get('lon') is None: return
    if fix.get('seen') is None or fix['seen'] > 1800: return  # unknown/old fix is not live
    # Reject wrong-leg same-callsign fixes far from Changi (>~3500km).
    dlat, dlon = math.radians(fix['lat'] - CENTER[0]), math.radians(fix['lon'] - CENTER[1])
    dist = 6371 * 2 * math.asin(math.sqrt(math.sin(dlat/2)**2 +
        math.cos(math.radians(CENTER[0])) * math.cos(math.radians(fix['lat'])) * math.sin(dlon/2)**2))
    if dist > 3500: return
    fixes.setdefault(cs, []).append(fix)

def adsb_ac(a, source):
    return dict(lat=a.get('lat'), lon=a.get('lon'), alt=a.get('alt_baro') if isinstance(a.get('alt_baro'), (int, float)) else None,
                speed=a.get('gs'), heading=a.get('track'), seen=a.get('seen_pos', a.get('seen')),
                hex=a.get('hex'), reg=a.get('r'), source=source)

# 1) adsb.lol point 250nm
try:
    feed = get(f'https://api.adsb.lol/v2/point/{CENTER[0]}/{CENTER[1]}/250')
    for a in feed.get('ac', []): add(a.get('flight'), adsb_ac(a, 'adsb.lol'))
    sources_ok.append('adsb.lol point')
except Exception as e: sources_failed.append(f'adsb.lol point: {e}')

# 2) OpenSky states, wide bbox around Singapore (covers far en-route origins side)
try:
    d = get('https://opensky-network.org/api/states/all?lamin=-10&lomin=90&lamax=42&lomax=142')
    for s in d.get('states') or []:
        # icao24,callsign,country,time_pos,last_contact,lon,lat,baro_alt,on_ground,vel m/s,track
        if s[6] is None or s[5] is None or s[8]: continue  # on_ground: not en-route
        seen = max(0, now.timestamp() - s[3]) if s[3] else None
        add(s[1], dict(lat=s[6], lon=s[5], alt=round(s[7] * 3.28084) if s[7] else None,
                       speed=round(s[9] * 1.94384, 1) if s[9] else None, heading=s[10],
                       seen=round(seen, 1) if seen is not None else None, hex=s[0], reg=None, source='OpenSky'))
    sources_ok.append('OpenSky')
except Exception as e: sources_failed.append(f'OpenSky: {e}')

# 3) airplanes.live point (often 403 for datacenter IPs; use if accessible)
try:
    feed = get(f'https://api.airplanes.live/v2/point/{CENTER[0]}/{CENTER[1]}/250', 15)
    for a in feed.get('ac', []): add(a.get('flight'), adsb_ac(a, 'airplanes.live'))
    sources_ok.append('airplanes.live')
except Exception as e: sources_failed.append(f'airplanes.live: {e}')

# 4) adsb.lol direct callsign for still-unmatched targets (primary ICAO callsign only)
def all_variants(f):
    out = variants(f['flight']) | set().union(*[variants(c) for c in f.get('codeshares') or []])
    if f.get('callsign'): out.add(norm_callsign(f['callsign']))
    return out
missing = []
for f in targets:
    cs = all_variants(f)
    if not any(c in fixes for c in cs):
        primary = [c for c in cs if re.match(r'^[A-Z]{3}\d', c)]
        missing += primary or list(cs)
def lookup(cs):
    try: return cs, get(f'https://api.adsb.lol/v2/callsign/{cs}', 15).get('ac', []), None
    except Exception as e: return cs, [], e
if missing:
    ok = 0
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        for cs, acs, err in ex.map(lookup, sorted(set(missing))):
            if err is None: ok += 1
            else: sources_failed.append(f'adsb.lol callsign {cs}: {err}')
            for a in acs: add(a.get('flight') or cs, adsb_ac(a, 'adsb.lol callsign'))
    if ok: sources_ok.append('adsb.lol callsign')

# 5) adsb.fi direct callsign for still-unmatched (sequential, rate-limit friendly)
import time
still = []
for f in targets:
    if not any(c in fixes for c in all_variants(f)):
        still += [c for c in all_variants(f) if re.match(r'^[A-Z]{3}\d', c)]
deadline = now + datetime.timedelta(seconds=150)
fi_ok = 0
for cs in sorted(set(still)):
    if datetime.datetime.now(datetime.timezone.utc) > deadline: break
    try:
        for a in get(f'https://opendata.adsb.fi/api/v2/callsign/{cs}', 15).get('ac', []):
            add(a.get('flight') or cs, adsb_ac(a, 'adsb.fi callsign'))
        fi_ok += 1
    except Exception as e:
        sources_failed.append(f'adsb.fi {cs}: {e}')
    time.sleep(1.1)
if fi_ok: sources_ok.append('adsb.fi callsign')

# Dedupe per flight: freshest fix (lowest seen), prefer airborne
out, matched_ids = [], set()
for f in sorted(targets, key=lambda x: x.get('est') or ''):
    cands = []
    for cs in all_variants(f):
        cands += [(cs, fix) for fix in fixes.get(cs, [])]
    if not cands: continue
    cs, fix = min(cands, key=lambda x: (x[1]['seen'] if x[1]['seen'] is not None else 9e9))
    if fix['seen'] is not None and fix['seen'] > 1800: continue  # >30m old fix = not live
    matched_ids.add(id(f))
    out.append(dict(flight=f['flight'], callsign=cs, gate=f.get('gate'), eta=f.get('est'),
                    sched=f.get('sched'), origin=f.get('origin'), originCode=f.get('originCode'),
                    status=f.get('status'), lat=fix['lat'], lon=fix['lon'], alt=fix['alt'],
                    speed=fix['speed'], heading=fix['heading'], seen=fix['seen'],
                    hex=fix['hex'], reg=fix['reg'], source=fix['source']))

unmatched = []
for f in targets:
    if id(f) in matched_ids: continue
    eta = parse(f.get('est'))
    if eta and eta < now:
        reason = f"ETA already passed ({eta.strftime('%H:%M')}Z) — likely landed; board snapshot {board_age_min}m old, status not yet updated"
    else:
        reason = 'No ADS-B fix in responding sources — outside free receiver coverage / callsign not broadcast yet'
        if sources_failed:
            reason += f"; {len(sources_failed)} source check(s) failed (see sourcesFailed), so coverage is not proven absent"
    unmatched.append(dict(flight=f['flight'], eta=f.get('est'), status=f.get('status'), reason=reason))

doc = dict(generatedAt=datetime.datetime.now(datetime.timezone.utc).isoformat(), source='Multi-source ADS-B matched to Terminal 4 arrivals',
           sourcesOk=sources_ok, sourcesFailed=sources_failed, boardGeneratedAt=data.get('generatedAt'),
           boardAgeMin=board_age_min, center=list(CENTER), radiusNm=250,
           enrouteTotal=len(targets), count=len(out), positions=out, unmatched=unmatched)
json.dump(doc, open(ROOT / 'positions.json', 'w'), indent=1)
print(f"matched {len(out)}/{len(targets)} en-route", [x['flight'] for x in out])
print('sources ok:', sources_ok, '| failed:', sources_failed)
for u in unmatched: print('unmatched', u['flight'], u['eta'], '-', u['reason'])
