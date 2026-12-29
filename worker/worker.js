// Cloudflare Worker: realtime ADS-B matching for TOUCHDOWN T4 (no secret needed).
// Sources, freshest fix wins per callsign:
//  1) adsb.lol point 250nm around Changi   2) OpenSky bbox around Singapore
//  3) adsb.lol per-callsign (still unmatched)  4) adsb.fi per-callsign (still unmatched)
// Bulk feeds first so per-callsign lookups stay inside the Workers free
// subrequest budget (~50/request); unmatched-only lookups match more flights
// per subrequest than querying every callsign on every source.
const CORS = { 'Access-Control-Allow-Origin': '*', 'Content-Type': 'application/json', 'Cache-Control': 'public, max-age=10' };
const CHANGI = [1.3644, 103.9915];
const MAX_SUBREQUESTS = 48; // stay under free-plan limit incl. the 2 bulk feeds
const MAX_SEEN_S = 1800;    // fix older than 30m is not live; drop it

// ICAO -> IATA designators seen at Changi T4: some aircraft broadcast the
// IATA form (CX759) instead of ICAO (CPA759); accept both as the same flight.
const ICAO2IATA = { CEB:'5J', JJA:'7C', JYH:'AQ', KAL:'KE', CPA:'CX', DKH:'HO', CHH:'HU',
  CQH:'9C', AXM:'AK', MXD:'OD', TNU:'8B', VJC:'VJ', BTK:'ID', AIQ:'FD', PAS:'IP',
  TLM:'SL', CDC:'GJ', AMU:'NX', CHB:'PN', SPQ:'9G', KME:'KR', MGL:'OM', WLC:'W2',
  UAE:'EK', AAL:'AA', QTR:'QR', GFA:'GF', CES:'MU', SIA:'SQ', TGW:'TR', MAS:'MH',
  GIA:'GA', LNI:'JT', AWQ:'QZ', XAX:'D7', SCO:'TZ', JSA:'3K', HVN:'VN', THA:'TG',
  PAL:'PR', RBA:'BI', VTI:'UK', AIC:'AI', IGO:'6E', ETD:'EY', THY:'TK' };

// VJC0811 / vjc 811 / VJC811 -> VJC811 (strip spaces, leading zeros in number)
function norm(cs) {
  const c = String(cs || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
  const m = /^([A-Z]{2,3})0*(\d+)([A-Z]?)$/.exec(c);
  return m ? m[1] + parseInt(m[2], 10) + m[3] : c;
}
// All broadcast forms of a requested callsign: ICAO + IATA equivalent.
function aliases(cs) {
  const n = norm(cs), out = [n];
  const m = /^([A-Z]{3})(\d+)([A-Z]?)$/.exec(n);
  if (m && ICAO2IATA[m[1]]) out.push(ICAO2IATA[m[1]] + m[2] + m[3]);
  return out;
}

async function getJson(url, ms = 3500) {
  const r = await fetch(url, { headers: { 'User-Agent': 'TOUCHDOWN-T4/1.0' }, signal: AbortSignal.timeout(ms) });
  if (!r.ok) throw new Error(r.status);
  return r.json();
}
function adsbFix(a, source) {
  return {
    lat: a.lat, lon: a.lon,
    alt: typeof a.alt_baro === 'number' ? a.alt_baro : null, // alt_baro can be "ground"
    speed: a.gs ?? null, heading: a.track ?? null,
    seen: a.seen_pos ?? a.seen ?? null,
    hex: a.hex ?? null, reg: a.r ?? null, source
  };
}

export default {
  async fetch(req, env) {
    const u = new URL(req.url);
    if (u.pathname === '/positions') {
      // Edge cache 10s keyed by sorted callsigns: many phones share one
      // upstream fan-out instead of each triggering up to ~42 subrequests.
      const cacheKey = new Request(u.origin + '/positions?callsigns=' +
        (u.searchParams.get('callsigns') || '').split(',').map(x => x.trim().toUpperCase()).filter(Boolean).sort().join(','));
      const hit = await caches.default.match(cacheKey);
      if (hit) return hit;
      // Requested callsigns: normalized, deduped, order kept (client sends
      // primary flights first, codeshares after; order = lookup priority).
      const want = [];
      for (const raw of (u.searchParams.get('callsigns') || '').split(',')) {
        const n = norm(raw);
        if (n && !want.includes(n) && want.length < 40) want.push(n);
      }
      // alias (broadcast form) -> requested callsign, so the response always
      // carries the exact callsign the client asked for.
      const aliasOf = {};
      for (const cs of want) for (const a of aliases(cs)) if (!(a in aliasOf)) aliasOf[a] = cs;

      const best = {}; // requested callsign -> freshest fix
      const sourcesOk = [], sourcesFailed = [];
      let subrequests = 0;
      const add = (broadcastCs, fix) => {
        const cs = aliasOf[norm(broadcastCs)];
        if (!cs || fix.lat == null || fix.lon == null) return;
        if (fix.seen == null || fix.seen > MAX_SEEN_S) return; // unknown-age fix is not live
        const dLat = (fix.lat - CHANGI[0]) * Math.PI / 180, dLon = (fix.lon - CHANGI[1]) * Math.PI / 180;
        const dist = 12742 * Math.asin(Math.sqrt(Math.sin(dLat/2)**2 +
          Math.cos(CHANGI[0]*Math.PI/180) * Math.cos(fix.lat*Math.PI/180) * Math.sin(dLon/2)**2));
        if (dist > 3500) return; // wrong-leg same-callsign fix
        const cur = best[cs];
        const seen = fix.seen ?? Infinity, curSeen = cur ? (cur.seen ?? Infinity) : Infinity;
        if (!cur || seen < curSeen) best[cs] = fix; // dedupe: freshest wins
      };

      // 1+2) Bulk feeds in parallel: adsb.lol 250nm point + OpenSky bbox.
      subrequests += 2;
      const [point, sky] = await Promise.allSettled([
        getJson(`https://api.adsb.lol/v2/point/${CHANGI[0]}/${CHANGI[1]}/250`, 6000),
        getJson('https://opensky-network.org/api/states/all?lamin=-10&lomin=90&lamax=42&lomax=142', 6000)
      ]);
      if (point.status === 'fulfilled') {
        for (const a of point.value.ac || []) add(a.flight, adsbFix(a, 'adsb.lol point'));
        sourcesOk.push('adsb.lol point');
      } else sourcesFailed.push('adsb.lol point');
      if (sky.status === 'fulfilled') {
        const nowS = Date.now() / 1000;
        for (const s of sky.value.states || []) {
          // icao24,callsign,country,time_pos,last_contact,lon,lat,baro_alt(m),on_ground,vel(m/s),track
          if (s[6] == null || s[5] == null || s[8]) continue; // on_ground
          add(s[1], {
            lat: s[6], lon: s[5],
            alt: s[7] != null ? Math.round(s[7] * 3.28084) : null,
            speed: s[9] != null ? Math.round(s[9] * 1.94384 * 10) / 10 : null,
            heading: s[10] ?? null,
            seen: s[3] ? Math.max(0, Math.round((nowS - s[3]) * 10) / 10) : null,
            hex: s[0] ?? null, reg: null, source: 'OpenSky'
          });
        }
        sourcesOk.push('OpenSky');
      } else sourcesFailed.push('OpenSky');

      // 3) adsb.lol per-callsign for still-unmatched (catches flights beyond
      //    250nm / outside OpenSky coverage), within subrequest budget.
      let missing = want.filter(cs => !best[cs]).slice(0, MAX_SUBREQUESTS - subrequests);
      if (missing.length) {
        subrequests += missing.length;
        const res = await Promise.allSettled(missing.map(cs =>
          getJson('https://api.adsb.lol/v2/callsign/' + cs).then(d => [cs, d.ac || []])));
        let any = false;
        for (const r of res) if (r.status === 'fulfilled') {
          any = true;
          for (const a of r.value[1]) add(a.flight || r.value[0], adsbFix(a, 'adsb.lol callsign'));
        }
        (any ? sourcesOk : sourcesFailed).push('adsb.lol callsign');
      }

      // 4) adsb.fi per-callsign for whatever is still unmatched.
      missing = want.filter(cs => !best[cs]).slice(0, MAX_SUBREQUESTS - subrequests);
      if (missing.length) {
        subrequests += missing.length;
        const res = await Promise.allSettled(missing.map(cs =>
          getJson('https://opendata.adsb.fi/api/v2/callsign/' + cs).then(d => [cs, d.ac || []])));
        let any = false;
        for (const r of res) if (r.status === 'fulfilled') {
          any = true;
          for (const a of r.value[1]) add(a.flight || r.value[0], adsbFix(a, 'adsb.fi callsign'));
        }
        (any ? sourcesOk : sourcesFailed).push('adsb.fi callsign');
      }

      const positions = want.filter(cs => best[cs]).map(cs => ({ callsign: cs, ...best[cs] }));
      const resp = new Response(JSON.stringify({
        generatedAt: new Date().toISOString(),
        requested: want.length, matched: positions.length,
        unmatched: want.filter(cs => !best[cs]),
        sourcesOk, sourcesFailed, positions
      }), { headers: CORS });
      if (sourcesOk.length) await caches.default.put(cacheKey, resp.clone());
      return resp;
    }
    return new Response(JSON.stringify({ error: 'not found' }), { status: 404, headers: CORS });
  }
};
