#!/usr/bin/env python3
"""
Cloud version of live_planes_logger.py, run by GitHub Actions.

Watches the sky around a point through OpenSky for RUN_MINUTES, then saves
every plane that passed within RADIUS_KM to data/planes.csv.

Settings come from repository secrets (Settings > Secrets and variables > Actions):
  OPENSKY_CLIENT_ID, OPENSKY_CLIENT_SECRET, HOME_LAT, HOME_LON
"""

import csv
import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

def _clean(v):
    # secrets pasted with spaces, line breaks or quotes still work
    return v.strip().strip('"').strip("'").strip()


HOME_LAT = float(_clean(os.environ["HOME_LAT"]))
HOME_LON = float(_clean(os.environ["HOME_LON"]))
CID = _clean(os.environ["OPENSKY_CLIENT_ID"])
SECRET = _clean(os.environ["OPENSKY_CLIENT_SECRET"])
RADIUS_KM = float(os.environ.get("RADIUS_KM", "4"))
RUN_MINUTES = float(os.environ.get("RUN_MINUTES", "55"))
EVERY_S = 30
ISRAEL = timezone(timedelta(hours=2))
TOKEN_URL = ("https://auth.opensky-network.org/auth/realms/opensky-network/"
             "protocol/openid-connect/token")
API = "https://opensky-network.org/api/states/all"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "planes.csv")
FIELDS = ["date", "time_israel", "callsign", "icao24", "closest_km",
          "altitude_m", "heading_deg", "seen_times"]
BOX = {"lamin": HOME_LAT - 0.045, "lamax": HOME_LAT + 0.045,
       "lomin": HOME_LON - 0.054, "lomax": HOME_LON + 0.054}


def km(a, b, c, d):
    p1, p2 = math.radians(a), math.radians(c)
    x = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(d - b) / 2) ** 2)
    return 12742 * math.asin(math.sqrt(x))


class Token:
    tok, exp = None, 0

    def get(self):
        if self.tok and time.time() < self.exp:
            return self.tok
        data = urllib.parse.urlencode({"grant_type": "client_credentials",
                                       "client_id": CID, "client_secret": SECRET}).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(TOKEN_URL, data=data), timeout=30) as r:
                j = json.load(r)
        except urllib.error.HTTPError as e:
            raise SystemExit(
                f"LOGIN FAILED ({e.code}): OpenSky did not accept the client id or secret. "
                f"Check the secrets OPENSKY_CLIENT_ID (now {len(CID)} characters) and "
                f"OPENSKY_CLIENT_SECRET (now {len(SECRET)} characters).")
        self.tok, self.exp = j["access_token"], time.time() + int(j.get("expires_in", 1800)) - 120
        return self.tok


def save(a, icao):
    d, t, alt, hdg = a["best"]
    local = datetime.fromtimestamp(t, timezone.utc).astimezone(ISRAEL)
    new = not os.path.exists(OUT)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow({"date": local.strftime("%Y-%m-%d"), "time_israel": local.strftime("%H:%M:%S"),
                    "callsign": a["call"], "icao24": icao, "closest_km": round(d, 2),
                    "altitude_m": round(alt) if alt is not None else "",
                    "heading_deg": round(hdg) if hdg is not None else "",
                    "seen_times": a["n"]})
    print(f"{local:%d/%m %H:%M} {a['call'] or icao}: {d:.1f} km, {alt} m")


def main():
    tok, active, polls = Token(), {}, 0
    stop_at = time.time() + RUN_MINUTES * 60
    while time.time() < stop_at:
        t0 = time.time()
        try:
            req = urllib.request.Request(f"{API}?{urllib.parse.urlencode(BOX)}",
                                         headers={"Authorization": f"Bearer {tok.get()}"})
            with urllib.request.urlopen(req, timeout=30) as r:
                states = json.load(r).get("states") or []
            polls += 1
        except urllib.error.HTTPError as e:
            print(f"OpenSky error {e.code}")
            if e.code == 429:
                break                      # out of daily credits: stop this run
            if e.code == 401:
                tok.tok = None
            time.sleep(60)
            continue
        except Exception as e:
            print(f"network problem: {e.__class__.__name__}")
            time.sleep(60)
            continue

        now = time.time()
        seen = set()
        for s in states:
            icao, call, lon, lat = s[0], (s[1] or "").strip(), s[5], s[6]
            alt = s[13] if s[13] is not None else s[7]
            if lat is None or lon is None or s[8]:
                continue
            d = km(HOME_LAT, HOME_LON, lat, lon)
            if d > RADIUS_KM:
                continue
            seen.add(icao)
            a = active.setdefault(icao, {"best": None, "n": 0, "last": now, "call": call})
            a["n"] += 1
            a["last"] = now
            a["call"] = a["call"] or call
            if a["best"] is None or d < a["best"][0]:
                a["best"] = (d, s[3] or now, alt, s[10])
        for icao in [i for i, a in active.items() if i not in seen and now - a["last"] > 180]:
            save(active.pop(icao), icao)
        time.sleep(max(1, EVERY_S - (time.time() - t0)))

    for icao, a in active.items():          # planes still around when the run ends
        save(a, icao)
    print(f"done: {polls} checks")


if __name__ == "__main__":
    main()
