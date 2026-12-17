#!/usr/bin/env python3
"""DraftKings slate fallback.

When fetch_draftkings.py can not reach DraftKings (403 from GitHub Actions IPs), this
builds drafttable.csv and players.csv from the DraftKings slates in projections_feed.json
(written by fetch_projections_feed.py from the projections API): classic and showdown
slates, salaries, positions and the DraftKings upload ids (draftable ids, CPT rows have
their own id).

It never clobbers good files: nothing is written unless the feed has at least one
upcoming DraftKings slate with priced players, and it is skipped when the committed
drafttable.csv already covers the newest feed date.
"""
import csv
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    EAST = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    EAST = timezone(timedelta(hours=-5))

FEED = "projections_feed.json"
DRAFT = "drafttable.csv"
PLAYERS = "players.csv"
DRAFT_HEADERS = [
    "Player Name - Slate Type", "Contest IDs", "Player ID", "Draftable ID",
    "Player Name", "First Name", "Last Name", "Salary", "Position", "Team",
    "Game", "Game Start Time", "Player Image", "Tournament", "Slate Type",
    "Game Type", "Date", "Role", "Contest Names", "Contest IDs (Full)", "Slate Header",
    "Status", "News Status", "Injury Description",
]
PLAYER_HEADERS = [
    "Player Name", "Position", "Team", "Opponent", "Slate", "Slate Type",
    "Salary", "Draftable ID", "Game", "Game Start Time", "Player Image",
]
OUT_WORDS = re.compile(r"^(o|out|ofs|inj|ir|suspended|susp)$", re.I)


def east(iso):
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(EAST)
    except Exception:
        return None


def stamp(dt):
    """'12/16/2026 07:30PM' (DraftKings Game Info style)."""
    return dt.strftime("%m/%d/%Y %I:%M%p") if dt else ""


def short_clock(dt):
    return re.sub(r"^0(\d:)", r"\1", dt.strftime("%I:%M%p")) if dt else ""


def status_code(text):
    t = str(text or "").strip()
    if not t or t.lower() in ("active", "healthy", "available", "none", "probable"):
        return ""
    if OUT_WORDS.match(t):
        return "OUT"
    low = t.lower()
    if low.startswith("quest") or low == "q":
        return "Q"
    if low.startswith("doubt") or low == "d":
        return "D"
    if "game" in low and "time" in low or low == "gtd":
        return "GTD"
    return t.upper()[:6]


def known_positions():
    """Multi-position eligibility from the last DraftKings files (e.g. PG/SG)."""
    out = {}
    for path in (DRAFT, PLAYERS):
        if not os.path.exists(path):
            continue
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                name = (r.get("Player Name") or "").strip()
                pos = (r.get("Position") or "").strip().upper()
                if name and pos and pos not in ("CPT", "UTIL"):
                    if "/" in pos or name not in out:
                        out[name] = pos
    return out


def committed_dates():
    dates = set()
    if not os.path.exists(DRAFT):
        return dates
    with open(DRAFT, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            m = re.match(r"(\d{2})/(\d{2})/(\d{4})", r.get("Game Start Time") or "")
            if m:
                dates.add("%s-%s-%s" % (m.group(3), m.group(1), m.group(2)))
    return dates


def derive_games(players, sid, start):
    """Matchups from the players' team/opponent when the feed has no game list.
    Home/away is unknown there, so the pair is written in a stable order."""
    seen = set()
    games = []
    for e in players.values():
        if sid not in (e.get("slates") or {}):
            continue
        team = str(e.get("team") or "").upper()
        opp = str(e.get("opponent") or "").upper()
        if not team or not opp:
            continue
        pair = tuple(sorted((team, opp)))
        if pair in seen:
            continue
        seen.add(pair)
        games.append({"away": pair[0], "home": pair[1], "start": start or ""})
    return games


def build(feed, now=None):
    now = now or datetime.now(timezone.utc)
    slates = [s for s in feed.get("slates") or [] if s.get("site") == "dk" and s.get("game_type") in ("classic", "showdown")]
    upcoming = []
    for s in slates:
        lock = east(s.get("start_time"))
        if lock is not None and lock.astimezone(timezone.utc) <= now:
            continue
        upcoming.append(s)
    if not upcoming:
        return [], [], set()
    pos_hint = known_positions()
    players = feed.get("players") or {}
    draft_rows, player_rows, dates = [], [], set()
    seen_roles = set()
    for s in sorted(upcoming, key=lambda s: (s.get("date") or "", s["game_type"] != "classic", s.get("start_time") or "")):
        sid = str(s["id"])
        games = s.get("games") or derive_games(players, sid, s.get("start_time"))
        by_team = {}
        for g in games:
            dt = east(g.get("start"))
            matchup = "%s@%s" % (g["away"], g["home"])
            by_team[g["away"]] = (matchup, g["home"], dt)
            by_team[g["home"]] = (matchup, g["away"], dt)
        lock = east(s.get("start_time"))
        n_games = int(s.get("game_count") or len(games) or 0)
        slate_type = "Classic" if s["game_type"] == "classic" else "Showdown Captain Mode"
        if slate_type == "Classic":
            role = "Classic %s %s, %d Games" % (lock.strftime("%m/%d") if lock else "", short_clock(lock), n_games)
        else:
            mu = games[0] if games else None
            role = "Showdown Captain Mode %s %s %s" % ("%s@%s" % (mu["away"], mu["home"]) if mu else "", lock.strftime("%m/%d") if lock else "", short_clock(lock))
        role = re.sub(r"\s+", " ", role).strip()
        if role in seen_roles:
            role = role + " #" + sid
        seen_roles.add(role)
        rows_here = 0
        for e in players.values():
            blk = (e.get("slates") or {}).get(sid)
            if not blk:
                continue
            name = e.get("name") or ""
            team = str(e.get("team") or "").upper()
            matchup, opp, gdt = by_team.get(team, ("", str(e.get("opponent") or "").upper(), lock))
            game = matchup.replace("@", " @ ") if matchup else ""
            start = stamp(gdt or lock)
            status = status_code(e.get("status"))
            injury = str(e.get("injury") or "")
            parts = name.split()
            first_n, last_n = (parts[0] if parts else ""), (" ".join(parts[1:]) if len(parts) > 1 else "")
            seats = []
            if slate_type == "Classic":
                pos = pos_hint.get(name) or str(blk.get("position") or e.get("position") or "").upper()
                seats.append((pos, blk.get("salary"), blk.get("export_id")))
            else:
                seats.append(("CPT", blk.get("cpt_salary"), blk.get("cpt_export_id")))
                seats.append(("UTIL", blk.get("salary"), blk.get("export_id")))
            for pos, sal, did in seats:
                sal = int(float(sal or 0))
                did = str(did or "").strip()
                if sal <= 0 or not did or not pos:
                    continue
                draft_rows.append([
                    "%s - %s" % (name, slate_type), "", "%s|%s" % (name, team), did,
                    name, first_n, last_n, sal, pos, team, game, start, "", game,
                    slate_type, "NBA", start[:5], role, "", "", role,
                    status, "", injury,
                ])
                player_rows.append([name, pos, team, opp, role, slate_type, sal, did, game, start, ""])
                rows_here += 1
        if rows_here:
            dates.add(s.get("date") or "")
            print("  %s: %d rows" % (role, rows_here))
    return draft_rows, player_rows, dates


def main():
    if not os.path.exists(FEED):
        print("No feed file. Keeping the existing DraftKings files.")
        return 0
    with open(FEED, encoding="utf-8") as f:
        feed = json.load(f)
    now = None
    if "--now" in sys.argv:
        now = datetime.fromisoformat(sys.argv[sys.argv.index("--now") + 1].replace("Z", "+00:00"))
    draft_rows, player_rows, dates = build(feed, now)
    if not draft_rows:
        print("Feed has no upcoming priced DraftKings slate. Keeping the existing DraftKings files.")
        return 0
    have = committed_dates()
    if dates and dates.issubset(have) and "--force" not in sys.argv:
        print("Committed drafttable.csv already covers", ", ".join(sorted(dates)), "- keeping it.")
        return 0
    for path, headers, rows in ((DRAFT, DRAFT_HEADERS, draft_rows), (PLAYERS, PLAYER_HEADERS, player_rows)):
        tmp = path + ".tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(headers)
            w.writerows(rows)
        os.replace(tmp, path)
    print("Fallback wrote %d drafttable rows and %d players rows for %s" % (len(draft_rows), len(player_rows), ", ".join(sorted(dates))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
