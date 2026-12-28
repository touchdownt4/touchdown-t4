#!/usr/bin/env python3
import json,urllib.request,datetime,re,pathlib
ROOT=pathlib.Path(__file__).resolve().parent.parent
MAP={'5J':'CEB','7C':'JJA','AQ':'JYH','KE':'KAL','CX':'CPA','HO':'DKH','HU':'CHH','9C':'CQH','AK':'AXM','OD':'MXD','8B':'TNU','VJ':'VJC','ID':'BTK','FD':'AIQ','IP':'PAS','SL':'TLM','GJ':'CDC','NX':'AMU','PN':'CHB','9G':'SPQ','KR':'KME','OM':'MGL'}
data=json.load(open(ROOT/'data.json'))
# callsign -> flight (prefer not yet arrived / nearest ETA)
want={}
for f in data['flights']:
    if f.get('cancelled'): continue
    num=re.search(r'(\d+)$',f['flight'] or '').group(1)
    cs=(MAP.get(f['airline'],'')+num).upper()
    if cs: want.setdefault(cs,[]).append(f)
req=urllib.request.Request('https://api.adsb.lol/v2/point/1.3644/103.9915/250',headers={'User-Agent':'TOUCHDOWN-T4/1.0'})
feed=json.load(urllib.request.urlopen(req,timeout=30))
# Fallback: direct callsign lookup for T4 flights due within 6h (better coverage)
import concurrent.futures
now=datetime.datetime.now(datetime.timezone.utc); todo=[]
for cs,fs in want.items():
    for f in fs:
        try:
            eta=datetime.datetime.fromisoformat(f['est'].replace('Z','+00:00'))
            if -3600 < (eta-now).total_seconds() < 6*3600: todo.append(cs); break
        except: pass
def lookup(cs):
    try:
        r=urllib.request.Request(f'https://api.adsb.lol/v2/callsign/{cs}',headers={'User-Agent':'TOUCHDOWN-T4/1.0'})
        return json.load(urllib.request.urlopen(r,timeout=15)).get('ac',[])
    except Exception: return []
seen_cs={(a.get('flight') or '').strip().upper() for a in feed.get('ac',[])}
with concurrent.futures.ThreadPoolExecutor(8) as ex:
    for acs in ex.map(lookup,[c for c in todo if c not in seen_cs]): feed.setdefault('ac',[]).extend(acs)
out=[]; done=set()
for a in feed.get('ac',[]):
    cs=(a.get('flight') or '').strip().upper()
    if cs not in want or a.get('lat') is None or cs in done: continue
    done.add(cs)
    # choose flight whose ETA closest to now, not long arrived
    now=datetime.datetime.now(datetime.timezone.utc)
    def score(f):
        try: return abs((datetime.datetime.fromisoformat(f['est'].replace('Z','+00:00'))-now).total_seconds())
        except: return 9e18
    f=min(want[cs],key=score)
    if score(f)>12*3600: continue
    out.append(dict(flight=f['flight'],callsign=cs,gate=f.get('gate'),eta=f.get('est'),sched=f.get('sched'),origin=f.get('origin'),originCode=f.get('originCode'),status=f.get('status'),lat=a['lat'],lon=a['lon'],alt=a.get('alt_baro'),speed=a.get('gs'),heading=a.get('track'),seen=a.get('seen')))
out.sort(key=lambda x:x['eta'] or '')
doc=dict(generatedAt=datetime.datetime.now(datetime.timezone.utc).isoformat(),source='adsb.lol matched to Terminal 4 arrivals',center=[1.3644,103.9915],radiusNm=250,count=len(out),positions=out)
json.dump(doc,open(ROOT/'positions.json','w'),indent=1)
print('matched',len(out),[x['flight'] for x in out])
