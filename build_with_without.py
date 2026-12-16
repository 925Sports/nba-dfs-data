#!/usr/bin/env python3
"""Game-level with / without teammate splits from nba_game_log.csv.

For every absent player A and teammate B on the same team this compares B's
games when A played against B's games when A did not, inside the window when
both were on that roster (trades and debuts are respected). The deltas are
shrunk toward zero by sample size, delta * n_without / (n_without + 4), so they
can move a projection up OR down.

Output: nba_with_without.csv, one row per (TEAM, ABSENT_PLAYER, TEAMMATE).

Usage:
  python build_with_without.py
  python build_with_without.py --min-absent 14 --min-mate-gp 3 --min-mate-min 6
"""
import argparse
import csv
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG = ROOT / "nba_game_log.csv"
OUT = ROOT / "nba_with_without.csv"
SHRINK_K = 4.0

ALIAS = {
    "GS": "GSW", "GOS": "GSW",
    "SA": "SAS", "SAN": "SAS",
    "NY": "NYK",
    "NO": "NOP", "NOR": "NOP",
    "UTAH": "UTA",
    "WSH": "WAS",
    "PHO": "PHX",
    "BRK": "BKN", "BK": "BKN",
    "CHO": "CHA",
}

FIELDS = [
    "TEAM", "ABSENT_PLAYER", "TEAMMATE",
    "ABSENT_GP", "ABSENT_AVG_MIN",
    "WITH_GP", "WITH_MIN", "WITH_FP", "WITH_FPPM", "WITH_USG40",
    "WITHOUT_GP", "WITHOUT_MIN", "WITHOUT_FP", "WITHOUT_FPPM", "WITHOUT_USG40",
    "BASE_GP", "BASE_MIN", "BASE_FP",
    "MIN_DELTA", "FP_DELTA", "MIN_DELTA_SHRUNK", "FP_DELTA_SHRUNK",
    "LAST_WITHOUT",
]


def canon(team):
    t = (team or "").strip().upper()
    return ALIAS.get(t, t)


def num(v):
    try:
        return float(str(v).replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def parse_date(text):
    try:
        return datetime.strptime(str(text).strip(), "%m/%d/%Y").date()
    except ValueError:
        return None


def season_start(latest):
    year = latest.year if latest.month >= 8 else latest.year - 1
    return date(year, 8, 1)


def load_games():
    games = []
    with LOG.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            d = parse_date(row.get("GAME DATE"))
            name = (row.get("PLAYER") or "").strip()
            mins = num(row.get("MIN"))
            if not d or not name or mins <= 0:
                continue
            games.append({
                "date": d,
                "team": canon(row.get("TEAM")),
                "name": name,
                "min": mins,
                "fp": num(row.get("FP")),
                "fga": num(row.get("FGA")),
                "fta": num(row.get("FTA")),
                "tov": num(row.get("TOV")),
            })
    return games


def summarize(rows):
    n = len(rows)
    if not n:
        return {"gp": 0, "min": 0.0, "fp": 0.0, "fppm": 0.0, "usg40": 0.0}
    mins = sum(r["min"] for r in rows)
    fp = sum(r["fp"] for r in rows)
    poss = sum(r["fga"] + 0.44 * r["fta"] + r["tov"] for r in rows)
    return {
        "gp": n,
        "min": mins / n,
        "fp": fp / n,
        "fppm": fp / mins if mins else 0.0,
        "usg40": poss / mins * 40 if mins else 0.0,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--min-absent", type=float, default=14.0, help="absent player's season minutes per game")
    parser.add_argument("--min-absent-gp", type=int, default=2, help="games the absent player played for the team")
    parser.add_argument("--min-mate-gp", type=int, default=3, help="games the teammate played inside the window")
    parser.add_argument("--min-mate-min", type=float, default=6.0, help="teammate's season minutes per game")
    args = parser.parse_args()

    games = load_games()
    if not games:
        raise SystemExit("nba_game_log.csv has no usable rows")
    latest = max(g["date"] for g in games)
    start = season_start(latest)
    cur = [g for g in games if g["date"] >= start]

    team_dates = defaultdict(set)
    by_player_team = defaultdict(dict)       # (name, team) -> {date: row}
    player_spans = defaultdict(list)          # name -> [(first, last, team)]
    for g in cur:
        team_dates[g["team"]].add(g["date"])
        by_player_team[(g["name"], g["team"])][g["date"]] = g
    for (name, team), rows in by_player_team.items():
        ds = sorted(rows)
        player_spans[name].append((ds[0], ds[-1], team))

    def roster_window(name, team):
        """Dates this player belonged to the team. Open ended unless another team bounds it."""
        mine = [s for s in player_spans[name] if s[2] == team]
        if not mine:
            return None
        first, last = mine[0][0], mine[0][1]
        lo = min(team_dates[team])
        hi = max(team_dates[team])
        for other_first, other_last, other_team in player_spans[name]:
            if other_team == team:
                continue
            if other_last < first:
                lo = max(lo, other_last)
            if other_first > last:
                hi = min(hi, other_first)
        return lo, hi

    out = []
    for team, dates in sorted(team_dates.items()):
        roster = [name for (name, t) in by_player_team if t == team]
        windows = {name: roster_window(name, team) for name in roster}
        for absent in roster:
            a_rows = by_player_team[(absent, team)]
            a_sum = summarize(list(a_rows.values()))
            if a_sum["gp"] < args.min_absent_gp or a_sum["min"] < args.min_absent:
                continue
            a_lo, a_hi = windows[absent]
            for mate in roster:
                if mate == absent:
                    continue
                m_rows = by_player_team[(mate, team)]
                m_lo, m_hi = windows[mate]
                lo, hi = max(a_lo, m_lo), min(a_hi, m_hi)
                if lo > hi:
                    continue
                inside = [d for d in sorted(m_rows) if lo <= d <= hi and d in dates]
                if len(inside) < args.min_mate_gp:
                    continue
                with_rows = [m_rows[d] for d in inside if d in a_rows]
                without_rows = [m_rows[d] for d in inside if d not in a_rows]
                w = summarize(with_rows)
                o = summarize(without_rows)
                base = summarize(list(m_rows.values()))
                if base["min"] < args.min_mate_min:
                    continue
                if w["gp"] and o["gp"]:
                    min_delta = o["min"] - w["min"]
                    fp_delta = o["fp"] - w["fp"]
                else:
                    min_delta = fp_delta = 0.0
                shrink = o["gp"] / (o["gp"] + SHRINK_K)
                last_without = max((d for d in inside if d not in a_rows), default=None)
                out.append({
                    "TEAM": team,
                    "ABSENT_PLAYER": absent,
                    "TEAMMATE": mate,
                    "ABSENT_GP": a_sum["gp"],
                    "ABSENT_AVG_MIN": round(a_sum["min"], 1),
                    "WITH_GP": w["gp"],
                    "WITH_MIN": round(w["min"], 1),
                    "WITH_FP": round(w["fp"], 2),
                    "WITH_FPPM": round(w["fppm"], 3),
                    "WITH_USG40": round(w["usg40"], 1),
                    "WITHOUT_GP": o["gp"],
                    "WITHOUT_MIN": round(o["min"], 1),
                    "WITHOUT_FP": round(o["fp"], 2),
                    "WITHOUT_FPPM": round(o["fppm"], 3),
                    "WITHOUT_USG40": round(o["usg40"], 1),
                    "BASE_GP": base["gp"],
                    "BASE_MIN": round(base["min"], 1),
                    "BASE_FP": round(base["fp"], 2),
                    "MIN_DELTA": round(min_delta, 2),
                    "FP_DELTA": round(fp_delta, 2),
                    "MIN_DELTA_SHRUNK": round(min_delta * shrink, 2),
                    "FP_DELTA_SHRUNK": round(fp_delta * shrink, 2),
                    "LAST_WITHOUT": last_without.isoformat() if last_without else "",
                })

    out.sort(key=lambda r: (r["TEAM"], -r["ABSENT_AVG_MIN"], r["ABSENT_PLAYER"], -abs(r["FP_DELTA_SHRUNK"]), r["TEAMMATE"]))
    tmp = OUT.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(out)
    if not out and OUT.exists():
        tmp.unlink()
        print("No rows built; kept the previous nba_with_without.csv")
        return
    tmp.replace(OUT)
    ups = sum(1 for r in out if r["FP_DELTA_SHRUNK"] > 0.05)
    downs = sum(1 for r in out if r["FP_DELTA_SHRUNK"] < -0.05)
    print("Season from %s to %s: %s rows, %s teams, %s absent players. FP delta up %s, down %s."
          % (start, latest, len(out), len({r["TEAM"] for r in out}),
             len({(r["TEAM"], r["ABSENT_PLAYER"]) for r in out}), ups, downs))


if __name__ == "__main__":
    main()
