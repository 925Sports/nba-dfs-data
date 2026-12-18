#!/usr/bin/env python3
"""DraftKings slate fallback.

When fetch_draftkings.py can not reach DraftKings (403 from GitHub Actions IPs), this
builds drafttable.csv and players.csv from the DraftKings slates in projections_feed.json
(written by fetch_projections_feed.py from the projections API): classic and showdown
slates, salaries, positions and the DraftKings upload ids (draftable ids, CPT rows have
their own id).

It never clobbers good files: nothing is written unless the feed has at least one
upcoming DraftKings slate with priced players.

The new feed build is merged with the committed files slate by slate:
  * an upcoming slate from the feed replaces the committed copy only when the committed
    copy is missing or has fewer rows (a partial early snapshot is refreshed once more
    players are priced), and
  * committed slates dated today (Eastern) or later that the feed build does not carry
    (for example today's slates after they lock, kept for late swap) are preserved.
Slates dated before today (Eastern) are dropped. drafttable.csv and players.csv are
always written together with the same slates and rows.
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


def read_committed(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8-sig") as f:
        return [dict(r) for r in csv.DictReader(f)]


def row_date(start):
    """'12/18/2026 07:00PM' -> '2026-12-18' ('' when unknown)."""
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", str(start or "").strip())
    if not m:
        return ""
    return "%s-%02d-%02d" % (m.group(3), int(m.group(1)), int(m.group(2)))


def group_slates(rows, slate_col):
    groups, order = {}, []
    for r in rows:
        key = (r.get(slate_col) or r.get("Role") or "").strip()
        if not key:
            continue
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(r)
    return groups, order


def slate_day(rows):
    days = sorted(d for d in (row_date(r.get("Game Start Time")) for r in rows) if d)
    return days[0] if days else ""


def slate_lock(rows):
    """Earliest game start in the slate, as a sortable 'YYYYMMDDHHMM' string."""
    best = ""
    for r in rows:
        s = str(r.get("Game Start Time") or "").strip()
        m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})\s*([AP]M)", s, re.I)
        if not m:
            continue
        hh = int(m.group(4)) % 12 + (12 if m.group(6).upper() == "PM" else 0)
        key = "%s%02d%02d%02d%s" % (m.group(3), int(m.group(1)), int(m.group(2)), hh, m.group(5))
        if not best or key < best:
            best = key
    return best


def as_lists(rows, headers):
    return [["" if r.get(h) is None else str(r.get(h)) for h in headers] for r in rows]


def merge_files(new_draft, new_players, today):
    """Merge the feed build with the committed files. Returns (draft_rows, player_rows, notes)."""
    nd = [dict(zip(DRAFT_HEADERS, r)) for r in new_draft]
    np_ = [dict(zip(PLAYER_HEADERS, r)) for r in new_players]
    new_d, new_order = group_slates(nd, "Slate Header")
    new_p, _ = group_slates(np_, "Slate")
    old_d, old_order = group_slates(read_committed(DRAFT), "Slate Header")
    old_p, _ = group_slates(read_committed(PLAYERS), "Slate")
    notes = []
    chosen = {}  # slate -> (draft rows, player rows)
    for slate in new_order:
        fd, fp = new_d.get(slate, []), new_p.get(slate, [])
        if not fd or len(fd) != len(fp):
            continue
        od, op = old_d.get(slate), old_p.get(slate)
        if od and op and len(od) == len(op) and len(od) >= len(fd) and "--force" not in sys.argv:
            chosen[slate] = (od, op)
            notes.append("keep %s (%d rows, feed has %d)" % (slate, len(od), len(fd)))
        else:
            chosen[slate] = (fd, fp)
            notes.append("%s %s (%d rows%s)" % ("refresh" if od else "add", slate, len(fd),
                                              ", was %d" % len(od) if od else ""))
    for slate in old_order:
        if slate in chosen or slate in new_d:
            continue
        od, op = old_d.get(slate, []), old_p.get(slate, [])
        day = slate_day(od)
        if not od or not op:
            notes.append("drop %s (missing from one of the two files)" % slate)
            continue
        if len(od) != len(op):
            ids = {r.get("Draftable ID") for r in od} & {r.get("Draftable ID") for r in op}
            od = [r for r in od if r.get("Draftable ID") in ids]
            op = [r for r in op if r.get("Draftable ID") in ids]
            notes.append("trim %s to rows present in both files (%d)" % (slate, len(od)))
            if not od:
                continue
        if day and day < today:
            notes.append("drop %s (dated %s, before today %s ET)" % (slate, day, today))
            continue
        chosen[slate] = (od, op)
        notes.append("preserve %s (%d rows, not in the upcoming feed build)" % (slate, len(od)))

    def sort_key(slate):
        d = chosen[slate][0]
        return (slate_day(d) or "9999", 0 if slate.startswith("Classic") else 1, slate_lock(d), slate)

    draft_out, player_out = [], []
    for slate in sorted(chosen, key=sort_key):
        d, p = chosen[slate]
        draft_out.extend(as_lists(d, DRAFT_HEADERS))
        player_out.extend(as_lists(p, PLAYER_HEADERS))
    return draft_out, player_out, notes


def current_lists(path, headers):
    return as_lists(read_committed(path), headers) if os.path.exists(path) else None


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
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    today = ref.astimezone(EAST).strftime("%Y-%m-%d")
    draft_rows, player_rows, notes = merge_files(draft_rows, player_rows, today)
    for n in notes:
        print("  " + n)
    if (current_lists(DRAFT, DRAFT_HEADERS) == draft_rows
            and current_lists(PLAYERS, PLAYER_HEADERS) == player_rows):
        print("Committed DraftKings files are already up to date. Nothing to write.")
        return 0
    for path, headers, rows in ((DRAFT, DRAFT_HEADERS, draft_rows), (PLAYERS, PLAYER_HEADERS, player_rows)):
        tmp = path + ".tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(headers)
            w.writerows(rows)
        os.replace(tmp, path)
    out_dates = sorted({row_date(r[DRAFT_HEADERS.index("Game Start Time")]) for r in draft_rows} - {""})
    print("Fallback wrote %d drafttable rows and %d players rows for %s" % (len(draft_rows), len(player_rows), ", ".join(out_dates)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
