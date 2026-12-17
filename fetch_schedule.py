#!/usr/bin/env python3
"""Write nba_schedule.json: which teams play on each day from yesterday to two days out.

The builder reads it for back-to-back flags. An empty read keeps the existing file.
"""
import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    EAST = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    EAST = timezone(timedelta(hours=-5))

OUT = "nba_schedule.json"
URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=%s"
ALIAS = {"SA": "SAS", "GS": "GSW", "NY": "NYK", "NO": "NOP", "WSH": "WAS", "UTAH": "UTA",
         "PHO": "PHX", "CHO": "CHA", "BRK": "BKN", "BK": "BKN"}


def teams_on(day):
    req = urllib.request.Request(URL % day.strftime("%Y%m%d"), headers={"User-Agent": "925Sports/1.0"})
    with urllib.request.urlopen(req, timeout=30) as res:
        data = json.loads(res.read().decode("utf-8", "replace"))
    teams = set()
    for ev in data.get("events") or []:
        comp = (ev.get("competitions") or [{}])[0]
        for c in comp.get("competitors") or []:
            abbr = str((c.get("team") or {}).get("abbreviation") or "").upper()
            if abbr:
                teams.add(ALIAS.get(abbr, abbr))
    return sorted(teams)


def main():
    old = {}
    if os.path.exists(OUT):
        try:
            with open(OUT, encoding="utf-8") as f:
                old = json.load(f).get("days") or {}
        except Exception:
            old = {}
    today = datetime.now(timezone.utc).astimezone(EAST).date()
    days = {}
    for n in range(-2, 4):
        d = today + timedelta(days=n)
        try:
            days[d.isoformat()] = teams_on(d)
        except Exception as exc:
            print("schedule", d, "failed:", exc)
            if d.isoformat() in old:
                days[d.isoformat()] = old[d.isoformat()]
    if not any(days.values()):
        print("Empty schedule read. Keeping", OUT)
        return
    keep = {k: v for k, v in old.items() if k >= (today - timedelta(days=7)).isoformat() and k not in days}
    keep.update(days)
    out = {"updated": datetime.now(timezone.utc).isoformat(), "days": dict(sorted(keep.items()))}
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    os.replace(tmp, OUT)
    print("Wrote", OUT, ", ".join("%s:%d" % (k, len(v)) for k, v in days.items()))


if __name__ == "__main__":
    main()
