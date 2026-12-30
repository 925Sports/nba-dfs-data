#!/usr/bin/env python3
"""Build white-label per-game detail JSON files for completed NBA games.

Outputs (relative to repo root):
  games/<YYYYMMDD>_<AWAY>_<HOME>.json   compact game detail (box score, stints, subs, fouls, 5-man lineups)
  games_index.json                      index of available completed games

Usage:
  python fetch_game_details.py                       # incremental (last 3 days)
  python fetch_game_details.py --start 2026-10-20    # backfill from date
  python fetch_game_details.py --days 45             # last N days + prune older
"""
import argparse
import concurrent.futures
import csv
import json
import re
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path

HEADERS = {"User-Agent": "Mozilla/5.0"}
GAMES_DIR = Path("games")
INDEX_FILE = Path("games_index.json")
PBP_DONE_FILE = Path("nba_pbp_done.csv")

ALIAS = {
    "NY": "NYK", "SA": "SAS", "SAN": "SAS",
    "GS": "GSW", "GOS": "GSW",
    "UTAH": "UTA", "NO": "NOP", "NOR": "NOP",
    "WSH": "WAS", "PHO": "PHX", "CHO": "CHA",
    "BRK": "BKN", "BK": "BKN",
}

API_BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"


def canon(team):
    text = (team or "").strip().upper()
    return ALIAS.get(text, text)


def get_json(url, retries=2):
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=35) as res:
                return json.load(res)
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(0.6 * (attempt + 1))
    raise last_err


def clock_seconds(display):
    text = str(display or "0:00").strip()
    if ":" not in text:
        try:
            return float(text)
        except ValueError:
            return 0.0
    mins, secs = text.split(":", 1)
    try:
        return int(mins) * 60 + float(secs)
    except ValueError:
        return 0.0


def period_length(period):
    return 5 * 60 if period > 4 else 12 * 60


def period_start_sec(period):
    done = 0
    for p in range(1, period):
        done += period_length(p)
    return done


def elapsed_sec(period, display):
    rem = min(period_length(period), max(0.0, clock_seconds(display)))
    return period_start_sec(period) + (period_length(period) - rem)


def fmt_clock(rem_sec):
    rem = max(0.0, rem_sec)
    m = int(rem // 60)
    s = int(round(rem - m * 60))
    if s == 60:
        m += 1
        s = 0
    return f"{m}:{s:02d}"


def box_minutes(cell):
    text = str(cell or "").strip()
    if not text or text in {"--", "DNP", "NA"}:
        return 0.0
    if ":" in text:
        mins, secs = text.split(":", 1)
        try:
            return round(int(mins) + float(secs) / 60.0, 1)
        except ValueError:
            return 0.0
    try:
        return round(float(text), 1)
    except ValueError:
        return 0.0


def parse_made_att(cell):
    text = str(cell or "0-0").strip()
    if "-" not in text:
        return 0, 0
    m, a = text.split("-", 1)
    try:
        return int(m), int(a)
    except ValueError:
        return 0, 0


def dk_fp(pts, tpm, reb, ast, stl, blk, tov):
    tens = sum(1 for n in (pts, reb, ast, stl, blk) if n >= 10)
    bonus = 3.0 if tens >= 3 else (1.5 if tens >= 2 else 0.0)
    return round(pts + 0.5 * tpm + 1.25 * reb + 1.5 * ast + 2.0 * stl + 2.0 * blk - 0.5 * tov + bonus, 1)


def fd_fp(pts, reb, ast, stl, blk, tov):
    return round(pts + 1.2 * reb + 1.5 * ast + 3.0 * stl + 3.0 * blk - 1.0 * tov, 1)


def short_name(full):
    parts = (full or "").strip().split()
    if len(parts) <= 1:
        return full or ""
    return f"{parts[0][0]}. {' '.join(parts[1:])}"


def scoreboard_games(day):
    data = get_json(f"{API_BASE}/scoreboard?dates={day:%Y%m%d}")
    out = []
    for event in data.get("events") or []:
        comp = (event.get("competitions") or [{}])[0]
        if not comp.get("status", {}).get("type", {}).get("completed"):
            continue
        teams = comp.get("competitors") or []
        by_ha = {t.get("homeAway"): t for t in teams}
        home, away = by_ha.get("home"), by_ha.get("away")
        if not home or not away:
            continue
        out.append({
            "id": str(event["id"]),
            "date": day.isoformat(),
            "home": canon(home["team"]["abbreviation"]),
            "away": canon(away["team"]["abbreviation"]),
        })
    return out


def build_game_detail(game_id, game_date, fallback_away="", fallback_home=""):
    summary = get_json(f"{API_BASE}/summary?event={game_id}")
    header_comp = ((summary.get("header") or {}).get("competitions") or [{}])[0]
    competitors = header_comp.get("competitors") or []
    by_ha = {c.get("homeAway"): c for c in competitors}
    home_c = by_ha.get("home") or {}
    away_c = by_ha.get("away") or {}

    away_id = str((away_c.get("team") or {}).get("id") or "")
    home_id = str((home_c.get("team") or {}).get("id") or "")
    away_abbr = canon((away_c.get("team") or {}).get("abbreviation") or fallback_away)
    home_abbr = canon((home_c.get("team") or {}).get("abbreviation") or fallback_home)
    away_score = int(away_c.get("score") or 0)
    home_score = int(home_c.get("score") or 0)

    def linescores(comp_team):
        vals = []
        for ls in comp_team.get("linescores") or []:
            v = ls.get("displayValue") if ls.get("displayValue") is not None else ls.get("value")
            try:
                vals.append(int(float(v)))
            except (TypeError, ValueError):
                vals.append(0)
        return vals

    away_q = linescores(away_c)
    home_q = linescores(home_c)
    num_periods = max(4, len(away_q), len(home_q))

    # Parse box score
    box_players = (summary.get("boxscore") or {}).get("players") or []
    by_id = {}
    side_by_team_id = {away_id: "a", home_id: "h"}
    team_players = {"a": [], "h": []}

    for block in box_players:
        t = block.get("team") or {}
        tid = str(t.get("id") or "")
        tabbr = canon(t.get("abbreviation") or "")
        side = side_by_team_id.get(tid)
        if not side:
            if tabbr == away_abbr:
                side = "a"
                away_id = tid
                side_by_team_id[tid] = "a"
            elif tabbr == home_abbr:
                side = "h"
                home_id = tid
                side_by_team_id[tid] = "h"
            else:
                continue

        stat_block = (block.get("statistics") or [{}])[0]
        labels = stat_block.get("labels") or []
        idx = {name: i for i, name in enumerate(labels)}

        for a in stat_block.get("athletes") or []:
            ath = a.get("athlete") or {}
            pid = str(ath.get("id") or "")
            if not pid:
                continue
            name = (ath.get("displayName") or ath.get("shortName") or "").strip()
            pos = ((ath.get("position") or {}).get("abbreviation") or "").strip()
            st = a.get("stats") or []
            dnp = bool(a.get("didNotPlay")) or not st

            def cell(label, default="0"):
                i = idx.get(label)
                return st[i] if i is not None and i < len(st) else default

            if dnp:
                rec = {
                    "id": pid,
                    "side": side,
                    "n": name,
                    "pos": pos,
                    "s": 1 if a.get("starter") else 0,
                    "dnp": 1,
                    "m": 0.0,
                }
            else:
                m_val = box_minutes(cell("MIN", "0"))
                fg_str = cell("FG", "0-0")
                tp_str = cell("3PT", "0-0")
                ft_str = cell("FT", "0-0")
                _fgm, _fga = parse_made_att(fg_str)
                tpm, _tpa = parse_made_att(tp_str)
                pts = int(float(cell("PTS", "0") or 0))
                reb = int(float(cell("REB", "0") or 0))
                ast = int(float(cell("AST", "0") or 0))
                stl = int(float(cell("STL", "0") or 0))
                blk = int(float(cell("BLK", "0") or 0))
                tov = int(float(cell("TO", "0") or 0))
                pf = int(float(cell("PF", "0") or 0))
                pm_raw = str(cell("+/-", "0") or "0").replace("+", "").strip()
                try:
                    pm = int(float(pm_raw))
                except ValueError:
                    pm = 0

                rec = {
                    "id": pid,
                    "side": side,
                    "n": name,
                    "pos": pos,
                    "s": 1 if a.get("starter") else 0,
                    "m": m_val,
                    "pts": pts,
                    "reb": reb,
                    "ast": ast,
                    "stl": stl,
                    "blk": blk,
                    "to": tov,
                    "tpm": tpm,
                    "fg": fg_str,
                    "tp": tp_str,
                    "ft": ft_str,
                    "pf": pf,
                    "pm": pm,
                    "dk": dk_fp(pts, tpm, reb, ast, stl, blk, tov),
                    "fd": fd_fp(pts, reb, ast, stl, blk, tov),
                }
            by_id[pid] = rec
            team_players[side].append(rec)

    if not team_players["a"] or not team_players["h"]:
        return None

    # Walk play-by-play for stints, substitution feed, fouls, and 5-man lineups
    plays = summary.get("plays") or []
    plays = sorted(plays, key=lambda p: int(p.get("sequenceNumber") or 0))

    on_court = {
        "a": set(p["id"] for p in team_players["a"] if p.get("s") and not p.get("dnp")),
        "h": set(p["id"] for p in team_players["h"] if p.get("s") and not p.get("dnp")),
    }
    # Fallback if starters count != 5
    for side in ("a", "h"):
        if len(on_court[side]) != 5:
            starters = [p["id"] for p in team_players[side] if p.get("s")]
            if len(starters) == 5:
                on_court[side] = set(starters)

    # Track per-player open stint: pid -> {p, in_sec, in_clk, sf, sa}
    open_stint = {}
    player_stints = {pid: [] for pid in by_id}
    player_fouls = {pid: [] for pid in by_id}
    sub_feed = []

    # 5-man lineup tracking per side
    lineup_state = {
        "a": {"start_sec": 0.0, "sf": 0, "sa": 0, "units": {}},
        "h": {"start_sec": 0.0, "sf": 0, "sa": 0, "units": {}},
    }

    def scores_for_side(side, a_sc, h_sc):
        return (a_sc, h_sc) if side == "a" else (h_sc, a_sc)

    def start_player_stint(pid, period, now_sec, clk_str, a_sc, h_sc):
        rec = by_id.get(pid)
        if not rec:
            return
        sf, sa = scores_for_side(rec["side"], a_sc, h_sc)
        open_stint[pid] = {
            "p": period,
            "in_sec": now_sec,
            "in_clk": clk_str,
            "sf": sf,
            "sa": sa,
        }

    def close_player_stint(pid, period, now_sec, clk_str, a_sc, h_sc):
        st = open_stint.pop(pid, None)
        if not st:
            return
        rec = by_id.get(pid)
        if not rec:
            return
        dur = max(0.0, now_sec - st["in_sec"])
        sf, sa = scores_for_side(rec["side"], a_sc, h_sc)
        pm_delta = (sf - st["sf"]) - (sa - st["sa"])
        if dur >= 1.0:
            player_stints[pid].append([
                st["p"],
                st["in_clk"],
                clk_str,
                round(dur / 60.0, 1),
                pm_delta,
            ])

    def close_lineup_segment(side, now_sec, a_sc, h_sc):
        ls = lineup_state[side]
        dt = max(0.0, now_sec - ls["start_sec"])
        sf, sa = scores_for_side(side, a_sc, h_sc)
        d_for = sf - ls["sf"]
        d_ag = sa - ls["sa"]
        ids = sorted(on_court[side])
        if (dt > 0 or d_for != 0 or d_ag != 0) and len(ids) == 5:
            key = tuple(ids)
            cur = ls["units"].get(key)
            if cur is None:
                cur = {"sec": 0.0, "pf": 0, "pa": 0, "pm": 0, "n": 0}
                ls["units"][key] = cur
            cur["sec"] += dt
            cur["pf"] += d_for
            cur["pa"] += d_ag
            cur["pm"] += (d_for - d_ag)
            cur["n"] += 1
        ls["start_sec"] = now_sec
        ls["sf"] = sf
        ls["sa"] = sa

    # Initialize Q1 starters
    for side in ("a", "h"):
        for pid in on_court[side]:
            start_player_stint(pid, 1, 0.0, "12:00", 0, 0)

    cur_period = 1
    last_a = 0
    last_h = 0
    last_t = 0.0

    for play in plays:
        period = int((play.get("period") or {}).get("number") or 0)
        if period <= 0:
            continue
        if period > num_periods:
            num_periods = period

        clk_raw = str((play.get("clock") or {}).get("displayValue") or "0:00").strip()
        now = elapsed_sec(period, clk_raw)

        # Handle period transition: close all open stints at end of previous period(s), reopen at start of new period
        if period > cur_period:
            for p_done in range(cur_period, period):
                p_end = period_start_sec(p_done) + period_length(p_done)
                for side in ("a", "h"):
                    close_lineup_segment(side, p_end, last_a, last_h)
                    for pid in list(on_court[side]):
                        close_player_stint(pid, p_done, p_end, "0:00", last_a, last_h)
                next_p = p_done + 1
                next_start = period_start_sec(next_p)
                next_clk = fmt_clock(period_length(next_p))
                for side in ("a", "h"):
                    lineup_state[side]["start_sec"] = next_start
                    lineup_state[side]["sf"], lineup_state[side]["sa"] = scores_for_side(side, last_a, last_h)
                    for pid in on_court[side]:
                        start_player_stint(pid, next_p, next_start, next_clk, last_a, last_h)
                last_t = next_start
            cur_period = period

        if now + 0.4 < last_t:
            now = last_t
        last_t = now

        a_sc = int(play["awayScore"]) if play.get("awayScore") is not None else last_a
        h_sc = int(play["homeScore"]) if play.get("homeScore") is not None else last_h
        last_a, last_h = a_sc, h_sc

        ptype = ((play.get("type") or {}).get("text") or "").strip()
        text = (play.get("text") or "").strip()

        # Personal fouls (exclude technical/delay/team/defense 3-second)
        if re.search(r"foul", ptype, re.I) and not re.search(r"technical|delay|3-second|team|turnover", ptype, re.I):
            parts = play.get("participants") or []
            pid = str(((parts[0].get("athlete") or {}).get("id")) or "") if parts else ""
            if pid and pid in player_fouls:
                player_fouls[pid].append([period, clk_raw])

        # Substitutions
        is_sub = (ptype == "Substitution") or bool(re.search(r"enters the game for", text, re.I))
        if is_sub:
            parts = play.get("participants") or []
            in_id = str(((parts[0].get("athlete") or {}).get("id")) or "") if len(parts) > 0 else ""
            out_id = str(((parts[1].get("athlete") or {}).get("id")) or "") if len(parts) > 1 else ""
            tid = str((play.get("team") or {}).get("id") or "")
            side = (by_id.get(in_id) or {}).get("side") or (by_id.get(out_id) or {}).get("side") or side_by_team_id.get(tid)
            if side and (in_id or out_id):
                close_lineup_segment(side, now, a_sc, h_sc)
                if out_id:
                    close_player_stint(out_id, period, now, clk_raw, a_sc, h_sc)
                    on_court[side].discard(out_id)
                if in_id:
                    if in_id not in on_court[side]:
                        on_court[side].add(in_id)
                        start_player_stint(in_id, period, now, clk_raw, a_sc, h_sc)
                in_name = by_id[in_id]["n"] if in_id in by_id else ""
                out_name = by_id[out_id]["n"] if out_id in by_id else ""
                if in_name or out_name:
                    sub_feed.append([side, period, clk_raw, in_name, out_name, f"{a_sc}-{h_sc}"])

    # Close final period
    final_end = period_start_sec(num_periods) + period_length(num_periods)
    final_t = max(last_t, final_end)
    for side in ("a", "h"):
        close_lineup_segment(side, final_t, away_score, home_score)
        for pid in list(on_court[side]):
            close_player_stint(pid, cur_period, final_t, "0:00", away_score, home_score)

    # Assemble compact output
    def pack_box(side):
        rows = []
        for p in team_players[side]:
            pid = p["id"]
            if p.get("dnp"):
                rows.append({"n": p["n"], "pos": p["pos"], "dnp": 1})
                continue
            fl = player_fouls.get(pid) or []
            row = {
                "n": p["n"],
                "pos": p["pos"],
                "s": p["s"],
                "m": p["m"],
                "pts": p["pts"],
                "reb": p["reb"],
                "ast": p["ast"],
                "stl": p["stl"],
                "blk": p["blk"],
                "to": p["to"],
                "tpm": p["tpm"],
                "fg": p["fg"],
                "tp": p["tp"],
                "ft": p["ft"],
                "pf": p["pf"],
                "pm": p["pm"],
                "dk": p["dk"],
                "fd": p["fd"],
                "st": player_stints.get(pid) or [],
                "fl": fl,
            }
            rows.append(row)
        return rows

    def pack_lineups(side):
        units = lineup_state[side]["units"]
        ranked = sorted(units.items(), key=lambda kv: kv[1]["sec"], reverse=True)
        out = []
        for key, u in ranked:
            if u["sec"] < 20:
                continue
            names = [short_name(by_id[pid]["n"]) if pid in by_id else pid for pid in key]
            out.append([
                names,
                round(u["sec"] / 60.0, 1),
                u["pm"],
                u["pf"],
                u["pa"],
                u["n"],
            ])
            if len(out) >= 10:
                break
        return out

    return {
        "d": game_date,
        "a": away_abbr,
        "h": home_abbr,
        "as": away_score,
        "hs": home_score,
        "q": [away_q, home_q],
        "p": num_periods,
        "b": {
            "a": pack_box("a"),
            "h": pack_box("h"),
        },
        "sub": sub_feed,
        "lu": {
            "a": pack_lineups("a"),
            "h": pack_lineups("h"),
        },
    }


def load_index():
    if not INDEX_FILE.exists():
        return []
    try:
        data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_index(entries):
    entries = sorted(entries, key=lambda e: (e["d"], e["f"]), reverse=True)
    INDEX_FILE.write_text(json.dumps(entries, separators=(",", ":")), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", help="Start date YYYY-MM-DD")
    ap.add_argument("--end", help="End date YYYY-MM-DD (default: today)")
    ap.add_argument("--days", type=int, default=3, help="Lookback days when --start is omitted (default: 3)")
    ap.add_argument("--prune-days", type=int, default=0, help="If >0, remove game files older than N days")
    ap.add_argument("--workers", type=int, default=8, help="Concurrent fetch workers")
    ap.add_argument("--from-pbp-done", action="store_true", help="Also backfill all game IDs listed in nba_pbp_done.csv")
    ap.add_argument("--force", action="store_true", help="Re-fetch existing game files")
    args = ap.parse_args()

    GAMES_DIR.mkdir(exist_ok=True)
    today = date.today()
    end_d = date.fromisoformat(args.end) if args.end else today
    start_d = date.fromisoformat(args.start) if args.start else (end_d - timedelta(days=args.days))

    index_list = load_index()
    by_file = {e["f"]: e for e in index_list}

    # Collect target games: list of (game_id, date_str, away, home)
    targets = {}

    if args.from_pbp_done and PBP_DONE_FILE.exists():
        with PBP_DONE_FILE.open("r", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                gid = (row.get("GAME_ID") or "").strip()
                d_str = (row.get("DATE") or "").strip()
                home = canon(row.get("HOME") or "")
                away = canon(row.get("AWAY") or "")
                if not gid or not d_str or not home or not away:
                    continue
                if args.start and d_str < args.start:
                    continue
                if args.end and d_str > args.end:
                    continue
                fname = f"{d_str.replace('-', '')}_{away}_{home}.json"
                if not args.force and (GAMES_DIR / fname).exists() and fname in by_file:
                    continue
                targets[gid] = (gid, d_str, away, home)

    # Scan scoreboard for date range
    day = start_d
    while day <= end_d:
        try:
            for g in scoreboard_games(day):
                fname = f"{g['date'].replace('-', '')}_{g['away']}_{g['home']}.json"
                if not args.force and (GAMES_DIR / fname).exists() and fname in by_file:
                    continue
                targets[g["id"]] = (g["id"], g["date"], g["away"], g["home"])
        except Exception as exc:
            print(f"scoreboard skip {day}: {exc}")
        day += timedelta(days=1)

    print(f"Targets to fetch: {len(targets)}")

    fetched = 0
    errors = 0

    def work(item):
        gid, d_str, away, home = item
        detail = build_game_detail(gid, d_str, away, home)
        if not detail:
            return None
        fname = f"{detail['d'].replace('-', '')}_{detail['a']}_{detail['h']}.json"
        return fname, detail

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = [pool.submit(work, item) for item in targets.values()]
        for fut in concurrent.futures.as_completed(futs):
            try:
                res = fut.result()
                if not res:
                    errors += 1
                    continue
                fname, detail = res
                (GAMES_DIR / fname).write_text(json.dumps(detail, separators=(",", ":")), encoding="utf-8")
                by_file[fname] = {
                    "d": detail["d"],
                    "a": detail["a"],
                    "h": detail["h"],
                    "as": detail["as"],
                    "hs": detail["hs"],
                    "f": fname,
                }
                fetched += 1
                if fetched % 50 == 0:
                    print(f"  fetched {fetched}/{len(targets)}...")
            except Exception as exc:
                errors += 1
                print(f"  error: {exc}")

    # Optional pruning
    pruned = 0
    if args.prune_days > 0:
        cutoff = (end_d - timedelta(days=args.prune_days)).isoformat()
        for fname in list(by_file.keys()):
            if by_file[fname]["d"] < cutoff:
                p = GAMES_DIR / fname
                if p.exists():
                    p.unlink()
                del by_file[fname]
                pruned += 1

    # Sync index with actual files on disk
    for fname in list(by_file.keys()):
        if not (GAMES_DIR / fname).exists():
            del by_file[fname]

    save_index(list(by_file.values()))
    total_bytes = sum(p.stat().st_size for p in GAMES_DIR.glob("*.json"))
    print(f"Done: fetched={fetched}, errors={errors}, pruned={pruned}, total_games={len(by_file)}, total_size={total_bytes/1024/1024:.2f} MB")


if __name__ == "__main__":
    main()
