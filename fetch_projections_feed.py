#!/usr/bin/env python3
"""Build projections_feed.json (and the legacy stat_api_nba.json) from the projections API.

Every value is scoped to the slate it came from: (date, site, game_type, slate_id).
Ownership is never mixed across dates, sites, game types or slates, so a showdown or
another slate's ownership can not land on a classic row.

Output (projections_feed.json, schema 2):
  updated, schema, dates, slates[...]
  players: { "<date>|<base name>": {
      name, key, base, team, position, opponent, slate_date,
      minutes, minutes_p10, minutes_p90, play_probability, start_probability,
      fantasy_pts, floor, ceiling, pts, reb, ast, stl, blk, tov, fg3m, dd_prob, td_prob,
      usage_rate, status, zero_reason,
      dk: {classic: {...}, showdown: {...}}, fd: {classic: {...}, showdown: {...}},
      slates: {"<slate_id>": {...}},
      ownership_gpp_dk ... ownership_flex_cash_fd   (flat copies, scoped)
  } }
  index: { "<base name>": ["<date>|<base name>", ...] }

stat_api_nba.json keeps the old flat layout (one record per player name, earliest
upcoming date) so anything outside the builder that reads it keeps working.

Usage:
  python fetch_projections_feed.py                 # pull from the API (needs STAT_API_KEY)
  python fetch_projections_feed.py --migrate FILE  # convert an old flat file, no API calls
"""
import json
import os
import re
import sys
import unicodedata
import urllib.request
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    EAST = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    EAST = timezone(timedelta(hours=-5))

API = "https://api.stat-api.com/api/v1/dfs"
FEED = "projections_feed.json"
LEGACY = "stat_api_nba.json"
SITES = ("dk", "fd")
SKIP_SLATE = re.compile(r"in.?game|2nd half|second half|4th quarter|fourth quarter|1st half|first half|tiers", re.I)
SUFFIX = re.compile(r"\b(jr|sr|ii|iii|iv|v)\b")
OWN_FIELDS = [
    "ownership_gpp_dk", "ownership_cash_dk", "ownership_gpp_fd", "ownership_cash_fd",
    "ownership_cpt_gpp_dk", "ownership_flex_gpp_dk", "ownership_cpt_cash_dk", "ownership_flex_cash_dk",
    "ownership_cpt_gpp_fd", "ownership_flex_gpp_fd", "ownership_cpt_cash_fd", "ownership_flex_cash_fd",
]
PROJ_FIELDS = [
    "minutes", "minutes_p10", "minutes_p90", "play_probability", "start_probability",
    "fantasy_pts", "floor", "ceiling", "pts", "reb", "ast", "stl", "blk", "tov", "fg3m",
    "dd_prob", "td_prob", "usage_rate",
]


# ---------------------------------------------------------------- names

def norm_key(name):
    """Same key the builder uses: lower case, no periods/apostrophes, hyphen -> space."""
    text = str(name or "").lower()
    text = re.sub(r"[.'\u2019]", "", text).replace("-", " ")
    return re.sub(r"\s+", " ", text).strip()


def base_key(name):
    """Suffix and accent free key so 'Jr' / 'III' / accented spellings join."""
    text = unicodedata.normalize("NFD", norm_key(name))
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = SUFFIX.sub(" ", text)
    text = re.sub(r"[^a-z ]", "", text)
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------- helpers

def num(val, default=0.0):
    if val is None or val == "":
        return default
    try:
        out = float(val)
    except (TypeError, ValueError):
        return default
    return out if out == out else default


def raw_own(val):
    """Raw ownership number exactly as the API sent it (units decided per slate + field)."""
    return num(val, 0.0)


def field_is_fraction(values):
    """Decide the unit of one ownership field for one slate.

    Classic ownership arrives as a percent (0.97 means 0.97%), showdown ownership as a
    fraction (0.15 means 15%). Looking at a single value can not tell 0.97% from 97%, so
    the whole field is inspected: only when every positive value is <= 1.0 is the field a
    fraction that needs * 100. Otherwise the values are already percents.
    """
    pos = [num(v, 0.0) for v in values if num(v, 0.0) > 0]
    return bool(pos) and max(pos) <= 1.0


def to_pct(val, fraction=False):
    v = num(val, 0.0)
    if v <= 0:
        return 0.0
    return round(v * 100.0 if fraction else v, 2)


def site_of(slate):
    op = slate.get("operator_id")
    if op in (1, "1"):
        return "dk"
    if op in (2, "2"):
        return "fd"
    text = str(slate.get("operator") or slate.get("operator_name") or "").lower()
    if "draft" in text:
        return "dk"
    if "fan" in text:
        return "fd"
    return ""


def type_of(slate):
    gt = str(slate.get("game_type") or "").lower()
    if gt == "classic":
        return "classic"
    if gt in ("showdown", "single_game"):
        return "showdown"
    return ""


def first(*vals):
    for v in vals:
        if v not in (None, ""):
            return v
    return None


def seat_of(row):
    proj = row.get("projection") or {}
    pl = row.get("player") or {}
    mult = num(first(proj.get("seat_multiplier"), row.get("seat_multiplier"), pl.get("seat_multiplier")), 1.0)
    roster = str(first(pl.get("roster_position"), row.get("roster_position"), pl.get("slot")) or "").upper()
    if mult > 1.01 or roster in ("CPT", "MVP", "CAPTAIN"):
        return "cpt"
    return "flex"


def east_parts(iso):
    """'2026-12-17T00:30:00Z' -> ('12/16/2026', '07:30PM')."""
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(EAST)
    except Exception:
        return "", ""
    return dt.strftime("%m/%d/%Y"), dt.strftime("%I:%M%p")


# ---------------------------------------------------------------- API pull

class Client:
    def __init__(self, key):
        self.key = key
        self.calls = 0

    def get(self, path):
        self.calls += 1
        url = path if path.startswith("http") else API + path
        req = urllib.request.Request(url, headers={
            "Authorization": "Bearer " + self.key,
            "Accept": "application/json",
            "User-Agent": "925Sports/1.0",
        })
        with urllib.request.urlopen(req, timeout=60) as res:
            return json.loads(res.read().decode("utf-8", "replace"))


def rows_of(payload, *keys):
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for k in keys:
        if isinstance(payload.get(k), list):
            return payload[k]
    return []


def slate_games(client, slate_id):
    try:
        data = client.get("/slate_games?slate_id=%s&limit=50" % slate_id)
    except Exception as exc:
        print("  slate_games failed:", exc)
        return []
    out = []
    for g in rows_of(data, "slate_games", "games", "data"):
        info = g.get("data") or {}
        away = str(info.get("awayTeam") or g.get("away_team") or "").upper()
        home = str(info.get("homeTeam") or g.get("home_team") or "").upper()
        start = info.get("startTime") or g.get("start_time") or ""
        if away and home:
            out.append({"away": away, "home": home, "start": start})
    return out


def contest_ownership(client, slate_id):
    """{base: {'gpp': {'own','cpt','flex'}, 'cash': {...}}} from the biggest contest of each kind.

    Values are raw (not converted); build() decides the unit per slate and field."""
    try:
        resp = client.get("/contests?slate_id=%s&limit=50" % slate_id)
    except Exception as exc:
        print("  contests failed:", exc)
        return {}
    contests = rows_of(resp, "contests", "data")
    contests.sort(key=lambda c: num(c.get("prize_pool")), reverse=True)
    found = {}
    out = {}
    tried = 0
    for contest in contests:
        ct = contest.get("contest_type")
        kind = "gpp" if ct in (0, "0") else "cash" if ct in (1, "1") else None
        if not kind or kind in found:
            continue
        if tried >= 8:
            break
        tried += 1
        cid = contest.get("id")
        try:
            cproj = client.get("/contests/%s/projections?limit=400" % cid)
        except Exception as exc:
            print("  contest", cid, "failed:", exc)
            continue
        if not isinstance(cproj, dict) or cproj.get("projection_status") == "none_by_design":
            continue
        rows = rows_of(cproj, "projections")
        got = 0
        for cp in rows:
            if not isinstance(cp, dict):
                continue
            pl = cp.get("player") or {}
            name = str(pl.get("name") or cp.get("name") or "").strip()
            own = cp.get("ownership") or {}
            if not name or not isinstance(own, dict):
                continue
            seat = seat_of(cp)
            pct = raw_own(first(own.get("ownership_pct"), own.get("projected_ownership")))
            cpt = raw_own(own.get("captain_ownership"))
            flex = raw_own(own.get("flex_ownership"))
            if seat == "cpt" and not cpt:
                cpt = pct
            if seat == "flex" and not flex:
                flex = pct
            slot = out.setdefault(base_key(name), {}).setdefault(kind, {"own": 0.0, "cpt": 0.0, "flex": 0.0})
            if seat == "flex":
                slot["own"] = max(slot["own"], pct)
            slot["cpt"] = max(slot["cpt"], cpt)
            slot["flex"] = max(slot["flex"], flex)
            if pct or cpt or flex:
                got += 1
        if got:
            found[kind] = cid
            print("  ownership %s from contest %s (%d players)" % (kind, cid, got))
        if "gpp" in found and "cash" in found:
            break
    return out


def pull(client):
    now = datetime.now(timezone.utc)
    today = now.astimezone(EAST).date()
    dates = [today.isoformat(), (today + timedelta(days=1)).isoformat()]
    slates_out = []
    raw = []  # (slate_meta, rows, ownership)
    for d in dates:
        try:
            data = client.get("/slates?league=NBA&date=%s&limit=100" % d)
        except Exception as exc:
            print("slates", d, "failed:", exc)
            continue
        for slate in rows_of(data, "slates", "data"):
            site = site_of(slate)
            gt = type_of(slate)
            name = str(slate.get("name") or "")
            if not site or not gt or SKIP_SLATE.search(name):
                continue
            part = str(slate.get("part_of_game") or "full").lower()
            if part not in ("", "full", "none"):
                continue
            sid = slate.get("id")
            meta = {
                "id": str(sid),
                "site": site,
                "game_type": gt,
                "raw_game_type": str(slate.get("game_type") or "").lower(),
                "date": str(slate.get("date") or d),
                "name": name,
                "main": bool(slate.get("main")),
                "start_time": slate.get("start_time") or "",
                "game_count": int(num(slate.get("game_count"), 0)),
                "operator_slate_id": str(first(slate.get("operator_slate_id"), slate.get("external_id")) or ""),
                "status": str(slate.get("status") or ""),
            }
            print("Slate %s | %s %s | %s | %s" % (sid, site, gt, meta["date"], name))
            try:
                proj = client.get("/slates/%s/projections?limit=600" % sid)
            except Exception as exc:
                print("  projections failed:", exc)
                continue
            rows = rows_of(proj, "projections", "player_stats", "data")
            if not rows:
                continue
            meta["games"] = slate_games(client, sid)
            if not meta["game_count"] and meta["games"]:
                meta["game_count"] = len(meta["games"])
            owns = contest_ownership(client, sid)
            slates_out.append(meta)
            raw.append((meta, rows, owns))
    return dates, slates_out, raw


# ---------------------------------------------------------------- build

def site_block_from_row(row, meta, owns_for_player, units=None):
    pl = row.get("player") or {}
    proj = row.get("projection") or {}
    seat = seat_of(row)
    units = units or {}
    blk = {"slate_id": meta["id"]}
    salary = int(num(first(pl.get("salary"), row.get("salary")), 0))
    export_id = str(first(pl.get("operator_player_export_id"), row.get("operator_player_export_id"), pl.get("export_id")) or "")
    fp = num(proj.get("fantasy_pts"))
    pos = str(first(pl.get("position"), row.get("position")) or "")
    if seat == "cpt":
        blk.update({"cpt_salary": salary, "cpt_export_id": export_id, "cpt_fantasy_pts": round(fp, 3)})
    else:
        blk.update({"salary": salary, "export_id": export_id, "fantasy_pts": round(fp, 3), "position": pos})
    own_row = row.get("ownership") or {}
    slate_pct = raw_own(first(own_row.get("ownership_pct"), own_row.get("projected_ownership"))) if isinstance(own_row, dict) else 0.0
    slate_pct = to_pct(slate_pct, units.get("slate_" + seat, False))
    if meta["game_type"] == "classic":
        g = (owns_for_player.get("gpp") or {}).get("own") or slate_pct
        c = (owns_for_player.get("cash") or {}).get("own") or 0.0
        blk.update({"own_gpp": round(g, 2), "own_cash": round(c, 2)})
    else:
        for kind in ("gpp", "cash"):
            o = owns_for_player.get(kind) or {}
            cpt = o.get("cpt") or 0.0
            flex = o.get("flex") or 0.0
            if kind == "gpp":
                if seat == "cpt" and not cpt:
                    cpt = slate_pct
                if seat == "flex" and not flex:
                    flex = slate_pct
            blk["own_cpt_" + kind] = round(cpt, 2)
            blk["own_flex_" + kind] = round(flex, 2)
    return seat, blk


def merge_block(dst, src):
    for k, v in src.items():
        if k == "slate_id":
            dst[k] = v
            continue
        if isinstance(v, (int, float)):
            if v and (not dst.get(k) or k.startswith("own_")):
                dst[k] = max(dst.get(k) or 0, v) if k.startswith("own_") else v
            else:
                dst.setdefault(k, v)
        elif v:
            dst[k] = v
        else:
            dst.setdefault(k, v)


def pick_slate(metas):
    """Representative slate for (date, site, game_type): main, then most games, then earliest."""
    return sorted(metas, key=lambda m: (not m.get("main"), -int(m.get("game_count") or 0), m.get("start_time") or ""))[0]


def slate_own_units(meta, rows, owns):
    """Per slate + field fraction flags: contest gpp/cash own, cpt, flex, and slate-level pct by seat."""
    vals = {}
    def add(field, v):
        vals.setdefault(field, []).append(num(v, 0.0))
    for kinds in (owns or {}).values():
        for kind in ("gpp", "cash"):
            o = kinds.get(kind) or {}
            for f in ("own", "cpt", "flex"):
                if f in o:
                    add(kind + "_" + f, o.get(f))
    for row in rows:
        if not isinstance(row, dict):
            continue
        own_row = row.get("ownership") or {}
        if isinstance(own_row, dict):
            add("slate_" + seat_of(row), raw_own(first(own_row.get("ownership_pct"), own_row.get("projected_ownership"))))
    units = {f: field_is_fraction(v) for f, v in vals.items()}
    frac = sorted(f for f, is_frac in units.items() if is_frac)
    if frac:
        print("  ownership units: fraction (x100) for %s" % ", ".join(frac))
    return units


def scale_contest_ownership(owns, units):
    """Convert raw contest ownership to percents using the slate + field units."""
    out = {}
    for base, kinds in (owns or {}).items():
        dst = out.setdefault(base, {})
        for kind, o in kinds.items():
            dst[kind] = {f: to_pct(v, units.get(kind + "_" + f, False)) for f, v in (o or {}).items()}
    return out


def build(dates, slates, raw):
    players = {}
    for meta, rows, owns in raw:
        units = slate_own_units(meta, rows, owns)
        owns = scale_contest_ownership(owns, units)
        for row in rows:
            if not isinstance(row, dict):
                continue
            pl = row.get("player") or {}
            name = str(pl.get("name") or row.get("name") or "").strip()
            if not name:
                continue
            base = base_key(name)
            pid = meta["date"] + "|" + base
            opp = row.get("opportunity") or {}
            proj = row.get("projection") or {}
            br = row.get("breakdown") or {}
            seat = seat_of(row)
            entry = players.setdefault(pid, {
                "name": name, "key": norm_key(name), "base": base,
                "team": str(pl.get("team") or "").upper(), "position": "", "opponent": str(pl.get("opponent") or "").upper(),
                "slate_date": meta["date"], "status": "", "zero_reason": "",
                "dk": {}, "fd": {}, "slates": {},
            })
            # projection fields: one value per date. DK classic flex rows win, then anything non-zero.
            prio = (meta["site"] == "dk") * 2 + (meta["game_type"] == "classic") + (seat == "flex") * 4
            vals = {
                "minutes": num(opp.get("minutes_mean")),
                "minutes_p10": num(opp.get("minutes_p10")),
                "minutes_p90": num(opp.get("minutes_p90")),
                "play_probability": num(opp.get("play_probability")),
                "start_probability": num(opp.get("start_probability")),
                "usage_rate": num(first(opp.get("usage_rate"), opp.get("usage"), br.get("usage_rate"), proj.get("usage_rate"))),
                "fantasy_pts": num(proj.get("fantasy_pts")) / (1.5 if seat == "cpt" else 1.0),
                "floor": num(proj.get("floor")) / (1.5 if seat == "cpt" else 1.0),
                "ceiling": num(proj.get("ceiling")) / (1.5 if seat == "cpt" else 1.0),
                "pts": num(br.get("pts")), "reb": num(br.get("reb")), "ast": num(br.get("ast")),
                "stl": num(br.get("stl")), "blk": num(br.get("blk")), "tov": num(br.get("tov")),
                "fg3m": num(br.get("fg3m")),
                "dd_prob": num(br.get("double_double_probability")),
                "td_prob": num(br.get("triple_double_probability")),
            }
            if prio >= entry.get("_prio", -1):
                for k, v in vals.items():
                    if v or k not in entry:
                        entry[k] = round(v, 4)
                entry["_prio"] = prio
            else:
                for k, v in vals.items():
                    if v and not entry.get(k):
                        entry[k] = round(v, 4)
            status = str(first(pl.get("status"), pl.get("injury_status"), opp.get("status"), row.get("status"), proj.get("status")) or "").strip()
            zero = str(first(proj.get("zero_reason"), opp.get("zero_reason"), row.get("zero_reason"), pl.get("zero_reason")) or "").strip()
            injury = str(first(pl.get("injury"), pl.get("injury_description"), pl.get("injury_body_part")) or "").strip()
            if status and not entry["status"]:
                entry["status"] = status
            if injury and not entry.get("injury"):
                entry["injury"] = injury
            if zero and not entry["zero_reason"]:
                entry["zero_reason"] = zero
            if not entry["team"] and pl.get("team"):
                entry["team"] = str(pl.get("team")).upper()
            _, blk = site_block_from_row(row, meta, owns.get(base, {}), units)
            merge_block(entry["slates"].setdefault(meta["id"], {}), blk)
            if blk.get("position") and (meta["site"] == "dk" or not entry["position"]):
                if meta["game_type"] == "classic" or not entry["position"]:
                    entry["position"] = blk["position"]

    by_scope = {}
    for m in slates:
        by_scope.setdefault((m["date"], m["site"], m["game_type"]), []).append(m)
    rep = {scope: pick_slate(ms)["id"] for scope, ms in by_scope.items()}
    slate_by_id = {m["id"]: m for m in slates}

    for pid, e in players.items():
        e.pop("_prio", None)
        for site in SITES:
            for gt in ("classic", "showdown"):
                ids = [sid for sid in e["slates"] if slate_by_id.get(sid, {}).get("site") == site and slate_by_id[sid]["game_type"] == gt]
                if not ids:
                    continue
                want = rep.get((e["slate_date"], site, gt))
                sid = want if want in ids else sorted(ids, key=lambda s: (not slate_by_id[s].get("main"), -int(slate_by_id[s].get("game_count") or 0)))[0]
                e[site][gt] = dict(e["slates"][sid], slate_id=sid)
        flatten(e)
    return finish(dates, slates, players)


def flatten(e):
    """Flat, scoped copies for older readers. Classic ownership only from classic; CPT/FLEX only from showdown."""
    for site in SITES:
        cl = e.get(site, {}).get("classic") or {}
        sd = e.get(site, {}).get("showdown") or {}
        e["ownership_gpp_" + site] = cl.get("own_gpp", 0) or 0
        e["ownership_cash_" + site] = cl.get("own_cash", 0) or 0
        for kind in ("gpp", "cash"):
            e["ownership_cpt_%s_%s" % (kind, site)] = sd.get("own_cpt_" + kind, 0) or 0
            e["ownership_flex_%s_%s" % (kind, site)] = sd.get("own_flex_" + kind, 0) or 0
        e[site + "_salary"] = cl.get("salary") or sd.get("salary") or 0
        e[site + "_export_id"] = cl.get("export_id") or sd.get("export_id") or ""
    dk_cl = e.get("dk", {}).get("classic") or {}
    e["salary"] = e.get("dk_salary") or e.get("fd_salary") or 0
    e["export_id"] = e.get("dk_export_id") or e.get("fd_export_id") or ""
    e["game_type"] = "classic" if dk_cl or (e.get("fd", {}).get("classic")) else "showdown"


def expected_own_total(site, gt, field):
    if gt == "classic":
        return 900.0 if site == "fd" else 800.0
    return 100.0 if "_cpt_" in field else 500.0


def check_slate_totals(feed):
    """Log each slate's ownership sums and warn (never fail) when they are far from expected."""
    players = feed.get("players") or {}
    print("Ownership totals by slate:")
    for s in feed.get("slates") or []:
        sid = s["id"]
        blocks = [e["slates"][sid] for e in players.values() if sid in (e.get("slates") or {})]
        if not blocks:
            continue
        fields = ["own_gpp", "own_cash"] if s["game_type"] == "classic" else ["own_cpt_gpp", "own_flex_gpp", "own_cpt_cash", "own_flex_cash"]
        parts = []
        for f in fields:
            total = sum(num(b.get(f)) for b in blocks)
            exp = expected_own_total(s["site"], s["game_type"], f)
            parts.append("%s %.1f" % (f, total))
            if total > 0 and abs(total - exp) > 0.2 * exp:
                print("::warning::Ownership total off for slate %s (%s %s %s): %s sums to %.1f%%, expected about %.0f%%" % (
                    sid, s.get("site"), s.get("game_type"), s.get("name"), f, total, exp))
        print("  %s | %s %s | %s | %s" % (sid, s.get("site"), s.get("game_type"), s.get("name"), ", ".join(parts)))


def finish(dates, slates, players):
    index = {}
    for pid, e in players.items():
        index.setdefault(e["base"], []).append(pid)
    return {
        "schema": 2,
        "updated": datetime.now(timezone.utc).isoformat(),
        "dates": sorted({e["slate_date"] for e in players.values()} | set(dates or [])),
        "slates": slates,
        "players": players,
        "index": index,
    }


def legacy_view(feed):
    """Old flat layout: one record per normalized name, earliest date first, scoped fields only."""
    out = {"updated": feed.get("updated"), "players": {}}
    for pid in sorted(feed["players"], key=lambda k: feed["players"][k]["slate_date"]):
        e = feed["players"][pid]
        key = e.get("key") or norm_key(e["name"])
        if key in out["players"]:
            continue
        rec = {k: e.get(k) for k in ["name", "team", "position", "opponent", "slate_date", "game_type"]}
        for k in PROJ_FIELDS:
            rec[k] = e.get(k, 0)
        rec["salary"] = e.get("salary", 0)
        rec["export_id"] = e.get("export_id", "")
        rec["status"] = e.get("status", "")
        rec["zero_reason"] = e.get("zero_reason", "")
        for k in OWN_FIELDS:
            rec[k] = e.get(k, 0)
        out["players"][key] = rec
    return out


# ---------------------------------------------------------------- migrate old flat file

def migrate(path):
    with open(path, encoding="utf-8") as f:
        old = json.load(f)
    players = {}
    slates = {}
    for key, r in (old.get("players") or {}).items():
        if not isinstance(r, dict) or not r.get("name"):
            continue
        date = r.get("slate_date") or ""
        base = base_key(r["name"])
        pid = date + "|" + base
        gt = "showdown" if str(r.get("game_type") or "").lower() in ("showdown", "single_game") else "classic"
        e = players.get(pid)
        if e is None:
            e = players[pid] = {
                "name": r["name"], "key": norm_key(r["name"]), "base": base,
                "team": str(r.get("team") or "").upper(), "position": r.get("position") or "",
                "opponent": str(r.get("opponent") or "").upper(), "slate_date": date,
                "status": r.get("status") or "", "zero_reason": r.get("zero_reason") or "",
                "dk": {}, "fd": {}, "slates": {},
            }
        for k in PROJ_FIELDS:
            v = num(r.get(k))
            if v and not e.get(k):
                e[k] = round(v, 4)
            e.setdefault(k, 0)
        exp = str(r.get("export_id") or "")
        sal = int(num(r.get("salary")))
        exp_site = "fd" if "-" in exp else ("dk" if exp else "")
        for site in SITES:
            sid = "legacy-%s-%s-%s" % (date, site, gt)
            slates.setdefault(sid, {"id": sid, "site": site, "game_type": gt, "raw_game_type": gt, "date": date,
                                     "name": "", "main": True, "start_time": "", "game_count": 0,
                                     "operator_slate_id": "", "status": "", "games": []})
            blk = {"slate_id": sid}
            if exp_site == site:
                blk.update({"salary": sal, "export_id": exp, "position": r.get("position") or ""})
            if gt == "classic":
                blk.update({"own_gpp": num(r.get("ownership_gpp_" + site)), "own_cash": num(r.get("ownership_cash_" + site))})
            else:
                for kind in ("gpp", "cash"):
                    blk["own_cpt_" + kind] = num(r.get("ownership_cpt_%s_%s" % (kind, site)))
                    blk["own_flex_" + kind] = num(r.get("ownership_flex_%s_%s" % (kind, site)))
            has = any(v for k, v in blk.items() if k != "slate_id")
            if not has:
                continue
            cur = e["slates"].setdefault(sid, {})
            merge_block(cur, blk)
            e[site][gt] = dict(cur, slate_id=sid)
    for e in players.values():
        flatten(e)
    used = {sid for e in players.values() for sid in e["slates"]}
    feed = finish(sorted({e["slate_date"] for e in players.values()}), [s for s in slates.values() if s["id"] in used], players)
    feed["updated"] = old.get("updated") or feed["updated"]
    feed["migrated"] = True
    return feed


# ---------------------------------------------------------------- write

def write_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def main(argv):
    if len(argv) > 2 and argv[1] == "--migrate":
        feed = migrate(argv[2])
    else:
        key = os.environ.get("STAT_API_KEY")
        if not key:
            print("No API key. Keeping the existing files.")
            return 0
        client = Client(key)
        dates, slates, raw = pull(client)
        print("API calls:", client.calls)
        if not raw:
            print("No slates with projections. Keeping the existing files.")
            return 0
        feed = build(dates, slates, raw)
    check_slate_totals(feed)
    if not feed["players"]:
        print("0 players. Keeping the existing files.")
        return 0
    write_atomic(FEED, feed)
    if not feed.get("migrated"):
        write_atomic(LEGACY, legacy_view(feed))
    n_sl = len(feed["slates"])
    print("Wrote %d player-dates across %d slates to %s%s" % (len(feed["players"]), n_sl, FEED, "" if feed.get("migrated") else " and " + LEGACY))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
