#!/usr/bin/env python3
"""Write projected_starters.csv.

Primary source is STAT-API start probability on DraftKings classic slates
for every game that has not tipped yet, today and tomorrow (US Eastern).
RotoWire fills any team the API did not return, and it is the whole file
if the API key is missing or the request fails.

A one-game slate is written. An empty read does not overwrite the file.
"""
import csv
import json
import os
import re
import urllib.request
from datetime import datetime, timedelta, timezone

OUT = "projected_starters.csv"
FIELDS = ["Team", "Position", "Player Name", "Source"]
API = "https://api.stat-api.com/api/v1/dfs/slates"
ROTO = "https://www.rotowire.com/basketball/nba-lineups.php"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; 925Sports/1.0)"}
EAST = timezone(timedelta(hours=-5))
SLOTS = ["PG", "SG", "SF", "PF", "C"]
ALIAS = {
    "SA": "SAS", "SAN": "SAS",
    "GS": "GSW", "GOS": "GSW",
    "NY": "NYK",
    "NO": "NOP", "NOR": "NOP",
    "WSH": "WAS",
    "UTAH": "UTA",
    "PHO": "PHX",
    "CHO": "CHA",
    "BRK": "BKN", "BK": "BKN",
}


def canon(team):
    text = (team or "").strip().upper()
    return ALIAS.get(text, text)


def get_json(url, key):
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + key,
        "Accept": "application/json",
        "User-Agent": "925Sports/1.0",
    })
    with urllib.request.urlopen(req, timeout=60) as res:
        return json.loads(res.read().decode("utf-8", "replace"))


def eligible(pos):
    text = (pos or "").upper().replace("-", "/")
    found = [slot for slot in SLOTS if re.search(r"\b" + slot + r"\b", text)]
    return found or ["SF"]


def assign_slots(players):
    """players: list of (start_probability, name, position). One of each slot."""
    ranked = sorted(players, key=lambda row: row[0], reverse=True)[:8]
    if len(ranked) < 5 or ranked[4][0] < 0.35:
        return []
    chosen = ranked[:5]
    options = [(name, eligible(pos)) for _, name, pos in chosen]
    assigned = {}
    used = set()
    for name, slots in sorted(options, key=lambda item: len(item[1])):
        for slot in slots:
            if slot not in used:
                assigned[name] = slot
                used.add(slot)
                break
    for name, slots in options:
        if name in assigned:
            continue
        for slot in SLOTS:
            if slot not in used:
                assigned[name] = slot
                used.add(slot)
                break
    return [(assigned[name], name) for name, _ in options if name in assigned]


def stat_api_starters(key, now):
    eastern = now.astimezone(EAST)
    today = eastern.date()
    end = today + timedelta(days=1)
    url = (
        API
        + "?league=NBA&operator=draftkings&limit=100"
        + "&date__between=%s,%s" % (today.isoformat(), end.isoformat())
    )
    payload = get_json(url, key)
    slates = []
    for slate in payload.get("slates") or []:
        if "in-game" in (slate.get("name") or "").lower():
            continue
        start = slate.get("start_time") or ""
        try:
            tip = datetime.fromisoformat(start.replace("Z", "+00:00"))
        except ValueError:
            continue
        if tip <= now:
            continue
        slates.append(slate)
    if not slates:
        print("STAT-API: no upcoming slate today or tomorrow Eastern.")
        return {}
    dates = sorted({s.get("date") for s in slates})
    print("STAT-API upcoming dates:", ", ".join(dates))
    by_team = {}
    for slate in slates:
        data = get_json(API + "/%s/projections" % slate["id"], key)
        print("STAT-API slate", slate.get("id"), slate.get("date"), slate.get("game_type"), slate.get("name"))
        for row in data.get("projections") or []:
            mult = str((row.get("projection") or {}).get("seat_multiplier") or "1")
            if mult not in ("1", "1.0"):
                continue
            player = row.get("player") or {}
            chance = float((row.get("opportunity") or {}).get("start_probability") or 0)
            team = canon(player.get("team"))
            name = (player.get("name") or "").strip()
            if not team or not name or chance <= 0:
                continue
            bucket = by_team.setdefault(team, {})
            prev = bucket.get(name)
            if prev is None or chance > prev[0]:
                bucket[name] = (chance, name, player.get("position") or "")
    fives = {}
    for team, players in by_team.items():
        five = assign_slots(list(players.values()))
        if len(five) == 5:
            fives[team] = five
            print(team, "STAT-API", [name for _, name in five])
        else:
            print(team, "STAT-API incomplete, leaving it for RotoWire")
    return fives


def rotowire_starters():
    fives = {}
    for label, url in (("today", ROTO), ("tomorrow", ROTO + "?date=tomorrow")):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=40) as res:
                html = res.read().decode("utf-8", "replace")
        except Exception as exc:
            print("RotoWire %s failed: %s" % (label, exc))
            continue
        found = 0
        for part in re.split(r'class="lineup is-nba"', html)[1:]:
            teams = re.findall(r'class="lineup__abbr">([A-Z]{2,4})', part)
            lists = re.findall(r'lineup__list is-(visit|home)">([\s\S]*?)</ul>', part)
            for side, block in lists:
                players = re.findall(
                    r'lineup__pos"\s*>([A-Z]{1,3})</div>\s*<a title="([^"]+)"',
                    block,
                )
                idx = 0 if side == "visit" else 1
                if idx >= len(teams) or len(players) < 5:
                    continue
                team = canon(teams[idx])
                five = [(pos, name.strip()) for pos, name in players[:5] if pos in SLOTS and name.strip()]
                if team and len(five) == 5 and team not in fives:
                    fives[team] = five
                    found += 1
                    print(team, "RotoWire", [name for _, name in five])
        print("RotoWire %s: %s teams" % (label, found))
    return fives


def main():
    now = datetime.now(timezone.utc)
    fives = {}
    source = {}
    key = (os.environ.get("STAT_API_KEY") or "").strip()
    if not key:
        print("No STAT_API_KEY. Using RotoWire only.")
    else:
        try:
            fives = stat_api_starters(key, now)
            source = {team: "STAT-API" for team in fives}
        except Exception as exc:
            print("STAT-API failed:", exc)
            fives = {}
            source = {}
    for team, five in rotowire_starters().items():
        if team not in fives:
            fives[team] = five
            source[team] = "RotoWire"
    if not fives:
        raise SystemExit("No complete lineups from STAT-API or RotoWire. Not overwriting.")
    rows = []
    for team in sorted(fives):
        for pos, name in fives[team]:
            rows.append({
                "Team": team,
                "Position": pos,
                "Player Name": name,
                "Source": source.get(team, "RotoWire"),
            })
    with open(OUT, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    api_teams = sum(1 for team in fives if source.get(team) == "STAT-API")
    print("Wrote %s rows for %s teams (%s STAT-API, %s RotoWire) to %s" % (
        len(rows), len(fives), api_teams, len(fives) - api_teams, OUT
    ))


if __name__ == "__main__":
    main()
