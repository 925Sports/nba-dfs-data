#!/usr/bin/env python3
"""Build nba_dvp.csv from the game log.

Reads nba_game_log.csv, tags each player with a primary position from
Basketball Reference (falling back to players.csv, projections_feed.json and
nba_stats.csv when that page is blocked or rate-limited), and writes what
every defense has allowed.

Positions:
  PG, SG, SF, PF, C     the player's primary spot
  G                     point guards and shooting guards, added together
  F                     small forwards and power forwards, added together
  C                     centers (same as the C row above)
  GF                    shooting guards and small forwards, added together
  CF                    power forwards and centers, added together

Windows:
  season                every 2026-27 game in the log
  l10                   that defense's last 10 team games (by date, across
                        every position), not the last 10 games a spot appeared

Averages in the tool are per team game, not per player. A row's GP is how
many team games in the window that defense faced the spot, APP is how many
player games went into it. The other columns are window totals, and the page
divides by GP.

Usage:
  python build_dvp.py
  python build_dvp.py --log nba_game_log.csv --out nba_dvp.csv
"""
import argparse
import csv
import json
import sys
import re
import unicodedata
import urllib.request
from collections import defaultdict
from datetime import date
from html import unescape
from pathlib import Path

HEADERS = {"User-Agent": "Mozilla/5.0"}
SEASON_START = date(2026, 10, 1)
ALIAS = {
    "NY": "NYK", "NYK": "NYK",
    "SA": "SAS", "SAS": "SAS", "SAN": "SAS",
    "GS": "GSW", "GSW": "GSW", "GOS": "GSW",
    "UTAH": "UTA", "UTA": "UTA",
    "NO": "NOP", "NOR": "NOP", "NOP": "NOP",
    "WSH": "WAS", "WAS": "WAS",
    "PHO": "PHX", "PHX": "PHX",
    "CHO": "CHA", "CHA": "CHA",
    "BRK": "BKN", "BK": "BKN", "BKN": "BKN",
}
PRIMARY = ("PG", "SG", "SF", "PF", "C")
FIELDS = [
    "TEAM", "POS", "WINDOW", "GP", "APP", "MIN", "FPTS", "PTS", "OREB", "DREB", "REB",
    "AST", "STL", "BLK", "TOV", "PF", "FGM", "FGA", "FG3M", "FG3A", "FTM", "FTA", "PM",
]
STAT_KEYS = ["MIN", "FPTS", "PTS", "OREB", "DREB", "REB", "AST", "STL", "BLK", "TOV", "PF", "FGM", "FGA", "FG3M", "FG3A", "FTM", "FTA", "PM"]


def canon(team):
    team = (team or "").upper().strip()
    return ALIAS.get(team, team)


def fold(name):
    text = unicodedata.normalize("NFD", name or "")
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", " ", text, flags=re.I)
    return re.sub(r"[^a-z]", "", text.lower())


def num(value):
    try:
        return float(str(value).replace("%", "") or 0)
    except ValueError:
        return 0.0


def parse_date(value):
    match = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", str(value or ""))
    if not match:
        return None
    month, day, year = (int(part) for part in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def opponent(team, match):
    found = re.search(r"([A-Z]{2,4})\s*(?:@|VS\.?)\s*([A-Z]{2,4})", str(match or "").upper())
    if not found:
        return ""
    left, right = canon(found.group(1)), canon(found.group(2))
    side = canon(team)
    if side == left:
        return right
    if side == right:
        return left
    return ""


def slots_for(pos):
    slots = [pos]
    if pos in ("PG", "SG"):
        slots.append("G")
    if pos in ("SF", "PF"):
        slots.append("F")
    if pos in ("SG", "SF"):
        slots.append("GF")
    if pos in ("PF", "C"):
        slots.append("CF")
    return slots


def cell(row, stat):
    match = re.search(rf'data-stat="{stat}"[^>]*>(.*?)</t[dh]>', row, re.S)
    if not match:
        return ""
    return unescape(re.sub(r"<[^>]+>", "", match.group(1))).strip()


def positions_from_reference():
    url = "https://www.basketball-reference.com/leagues/NBA_2027_per_game.html"
    request = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=40) as response:
        html = response.read().decode("utf-8", "replace").replace("<!--", "").replace("-->", "")
    found = {}
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        name = cell(row, "name_display")
        pos = cell(row, "pos").upper()
        team = cell(row, "team_name_abbr").upper()
        if not name or name == "Player" or pos not in PRIMARY:
            continue
        key = fold(name)
        if team in ("TOT", "2TM"):
            found.setdefault(key, pos)
        else:
            found[key] = pos
    return found


def first_primary(raw):
    for part in re.split(r"[/,\s]+", (raw or "").upper()):
        part = part.strip()
        if part in PRIMARY:
            return part
        if part == "G":
            return "SG"
        if part == "F":
            return "PF"
    return ""


def positions_from_csv(path, found, name_keys=("Player Name", "Player"), pos_keys=("Position",)):
    file = Path(path)
    if not file.exists():
        return 0
    added = 0
    try:
        with file.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                name = next((row.get(k) for k in name_keys if row.get(k)), "")
                raw = next((row.get(k) for k in pos_keys if row.get(k)), "")
                pos = first_primary(raw)
                key = fold(name)
                if key and pos and key not in found:
                    found[key] = pos
                    added += 1
    except (OSError, csv.Error, UnicodeDecodeError) as exc:
        print(f"Could not read positions from {path}: {exc}")
    return added


def positions_from_players(path, found):
    return positions_from_csv(path, found)


def positions_from_feed(path, found):
    file = Path(path)
    if not file.exists():
        return 0
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"Could not read positions from {path}: {exc}")
        return 0
    added = 0
    players = data.get("players") if isinstance(data, dict) else None
    for entry in (players or {}).values():
        if not isinstance(entry, dict):
            continue
        pos = first_primary(entry.get("position"))
        key = fold(entry.get("name") or "")
        if key and pos and key not in found:
            found[key] = pos
            added += 1
    return added


def blank():
    row = {key: 0.0 for key in STAT_KEYS}
    row["APP"] = 0
    return row


def add(bucket, row):
    bucket["APP"] += 1
    bucket["MIN"] += num(row.get("MIN"))
    bucket["FPTS"] += num(row.get("FP"))
    bucket["PTS"] += num(row.get("PTS"))
    bucket["OREB"] += num(row.get("OREB"))
    bucket["DREB"] += num(row.get("DREB"))
    bucket["REB"] += num(row.get("REB"))
    bucket["AST"] += num(row.get("AST"))
    bucket["STL"] += num(row.get("STL"))
    bucket["BLK"] += num(row.get("BLK"))
    bucket["TOV"] += num(row.get("TOV"))
    bucket["PF"] += num(row.get("PF"))
    bucket["FGM"] += num(row.get("FGM"))
    bucket["FGA"] += num(row.get("FGA"))
    bucket["FG3M"] += num(row.get("3sPM"))
    bucket["FG3A"] += num(row.get("3PA"))
    bucket["FTM"] += num(row.get("FTM"))
    bucket["FTA"] += num(row.get("FTA"))
    bucket["PM"] += num(row.get("Plus/Minus"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", default="nba_game_log.csv")
    parser.add_argument("--players", default="players.csv")
    parser.add_argument("--out", default="nba_dvp.csv")
    parser.add_argument("--feed", default="projections_feed.json")
    parser.add_argument("--stats", default="nba_stats.csv")
    args = parser.parse_args()
    try:
        pos_map = positions_from_reference()
        print(f"Reference positions: {len(pos_map)}.")
    except Exception as exc:  # blocked, rate-limited, timeout, layout change
        print(f"Reference positions unavailable ({exc.__class__.__name__}: {exc}). Using local fallbacks.")
        pos_map = {}
    extra = positions_from_players(args.players, pos_map)
    extra += positions_from_feed(args.feed, pos_map)
    extra += positions_from_csv(args.stats, pos_map)
    print(f"Positions for {len(pos_map)} players ({extra} from local fallbacks).")
    if len(pos_map) < 150:
        print("Position list is too short to build DVP. Keeping the existing file.")
        sys.exit(0)

    games = defaultdict(blank)
    team_dates = defaultdict(set)
    used = skipped = 0
    with open(args.log, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            played = parse_date(row.get("GAME DATE"))
            if not played or played < SEASON_START or num(row.get("MIN")) <= 0:
                continue
            team = canon(row.get("TEAM"))
            defense = opponent(team, row.get("MATCH UP"))
            if team:
                team_dates[team].add(played)
            if defense:
                team_dates[defense].add(played)
            pos = pos_map.get(fold(row.get("PLAYER")))
            if not defense or not pos:
                skipped += 1
                continue
            for slot in slots_for(pos):
                add(games[(defense, slot, played)], row)
            used += 1
    print(f"Used {used} player games, skipped {skipped}.")
    if used < 200:
        raise SystemExit("Not enough 2026-27 games in the log to build DVP.")

    by_slot = defaultdict(list)
    for (defense, slot, played), stats in games.items():
        by_slot[(defense, slot)].append((played, stats))

    # The defense's own last 10 team games, by date, across every position.
    last10 = {team: set(sorted(dates)[-10:]) for team, dates in team_dates.items()}

    rows = []
    for (defense, slot), samples in sorted(by_slot.items()):
        samples.sort(key=lambda item: item[0])
        recent = last10.get(defense, set())
        windows = {"season": samples, "l10": [item for item in samples if item[0] in recent]}
        for window, picked in windows.items():
            if not picked:
                continue
            total = blank()
            for _, stats in picked:
                total["APP"] += stats["APP"]
                for key in STAT_KEYS:
                    total[key] += stats[key]
            out = {
                "TEAM": defense,
                "POS": slot,
                "WINDOW": window,
                "GP": len(picked),
                "APP": int(total["APP"]),
            }
            for key in STAT_KEYS:
                out[key] = round(total[key], 2)
            rows.append(out)

    with open(args.out, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} rows to {args.out}.")


if __name__ == "__main__":
    main()
