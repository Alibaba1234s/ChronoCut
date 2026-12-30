"""CS2 .dem parser powered by demoparser2 with highlight & clip moment extraction."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from demoparser2 import DemoParser

from .config import CACHE_DIR, UPLOADS_DIR, load_settings

CS2_TICKRATE = 64.0
PARSED_CACHE_DIR = CACHE_DIR / "parsed_demos"
PARSED_CACHE_DIR.mkdir(parents=True, exist_ok=True)


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        if val is None:
            return default
        if isinstance(val, float) and math.isnan(val):
            return default
        return int(val)
    except Exception:
        return default


def _safe_bool(val: Any) -> bool:
    try:
        if val is None:
            return False
        if isinstance(val, float) and math.isnan(val):
            return False
        return bool(val)
    except Exception:
        return False


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None:
            return default
        f = float(val)
        return default if math.isnan(f) else f
    except Exception:
        return default


def _safe_str(val: Any, default: str = "") -> str:
    if val is None:
        return default
    if isinstance(val, float) and math.isnan(val):
        return default
    s = str(val).strip()
    return s if s else default


def _team_label(val: Any) -> str:
    s = _safe_str(val).upper()
    if s in ("CT", "COUNTERTERRORIST", "COUNTER-TERRORIST", "3"):
        return "CT"
    if s in ("T", "TERRORIST", "2"):
        return "T"
    return s or "SPEC"


def _nice_weapon(raw: str) -> str:
    w = raw.lower().replace("weapon_", "").strip()
    mapping = {
        "ak47": "AK-47",
        "m4a1": "M4A4",
        "m4a1_silencer": "M4A1-S",
        "awp": "AWP",
        "deagle": "Desert Eagle",
        "usp_silencer": "USP-S",
        "glock": "Glock-18",
        "ssg08": "SSG 08",
        "famas": "FAMAS",
        "galilar": "Galil AR",
        "aug": "AUG",
        "sg556": "SG 553",
        "mac10": "MAC-10",
        "mp9": "MP9",
        "mp7": "MP7",
        "mp5sd": "MP5-SD",
        "ump45": "UMP-45",
        "p90": "P90",
        "p250": "P250",
        "fiveseven": "Five-SeveN",
        "tec9": "Tec-9",
        "cz75a": "CZ75-Auto",
        "elite": "Dual Berettas",
        "hkp2000": "P2000",
        "revolver": "R8 Revolver",
        "nova": "Nova",
        "xm1014": "XM1014",
        "mag7": "MAG-7",
        "sawedoff": "Sawed-Off",
        "m249": "M249",
        "negev": "Negev",
        "scar20": "SCAR-20",
        "g3sg1": "G3SG1",
        "hegrenade": "HE Grenade",
        "inferno": "Molotov/Incendiary",
        "molotov": "Molotov",
        "incgrenade": "Incendiary",
        "taser": "Zeus x27",
        "knife": "Knife",
        "knife_t": "Knife",
    }
    if w in mapping:
        return mapping[w]
    if w.startswith("knife") or "bayonet" in w or "karambit" in w:
        return "Knife"
    return raw.upper() if raw else "Unknown"


def _weapon_category(raw: str) -> str:
    w = raw.lower().replace("weapon_", "")
    if w in ("awp", "ssg08", "scar20", "g3sg1"):
        return "sniper"
    if w in ("deagle", "usp_silencer", "glock", "p250", "fiveseven", "tec9", "cz75a", "elite", "hkp2000", "revolver"):
        return "pistol"
    if w in ("ak47", "m4a1", "m4a1_silencer", "famas", "galilar", "aug", "sg556"):
        return "rifle"
    if w.startswith("knife") or "bayonet" in w or "karambit" in w or w == "taser":
        return "melee"
    if w in ("hegrenade", "inferno", "molotov", "incgrenade", "flashbang", "smokegrenade"):
        return "utility"
    return "smg_heavy"


def _cache_key(file_path: Path) -> str:
    st = file_path.stat()
    raw = f"{file_path.resolve()}|{st.st_size}|{int(st.st_mtime)}|v4"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _format_mmss(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    m, sec = divmod(s, 60)
    return f"{m:02d}:{sec:02d}"


def list_available_demos() -> list[dict[str, Any]]:
    """List demos from configured CS2 replays folder + uploaded demos."""
    settings = load_settings()
    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    def scan(directory: Path, source: str) -> None:
        if not directory.is_dir():
            return
        for p in sorted(directory.glob("*.dem"), key=lambda x: x.stat().st_mtime, reverse=True):
            rp = str(p.resolve())
            if rp in seen:
                continue
            seen.add(rp)
            st = p.stat()
            ck = _cache_key(p)
            cache_file = PARSED_CACHE_DIR / f"{ck}.json"
            cached_summary = None
            if cache_file.is_file():
                try:
                    data = json.loads(cache_file.read_text(encoding="utf-8"))
                    cached_summary = {
                        "map_name": data.get("match", {}).get("map_name", ""),
                        "rounds": data.get("match", {}).get("total_rounds", 0),
                        "score_ct": data.get("match", {}).get("score_ct", 0),
                        "score_t": data.get("match", {}).get("score_t", 0),
                        "players_count": len(data.get("players", [])),
                        "kills_count": data.get("match", {}).get("total_kills", 0),
                    }
                except Exception:
                    pass
            found.append({
                "id": ck,
                "filename": p.name,
                "path": rp,
                "size_mb": round(st.st_size / (1024 * 1024), 1),
                "modified_ts": int(st.st_mtime),
                "source": source,
                "cached": cache_file.is_file(),
                "summary": cached_summary,
            })

    scan(UPLOADS_DIR, "upload")
    if settings.get("replays_dir"):
        scan(Path(settings["replays_dir"]), "cs2_replays")
    return found


def resolve_demo_path(demo_id_or_path: str) -> Path:
    candidate = Path(demo_id_or_path)
    if candidate.is_file() and candidate.suffix.lower() == ".dem":
        return candidate.resolve()
    for item in list_available_demos():
        if item["id"] == demo_id_or_path or item["filename"] == demo_id_or_path:
            return Path(item["path"])
    raise FileNotFoundError(f"Demo dosyası bulunamadı: {demo_id_or_path}")


def _df_to_records(df: Any) -> list[dict[str, Any]]:
    if df is None:
        return []
    if hasattr(df, "to_dict"):
        try:
            return df.to_dict(orient="records")
        except Exception:
            pass
    if isinstance(df, list):
        return df
    return []


def _compute_tickrate(parser: DemoParser, deaths: list[dict[str, Any]]) -> float:
    try:
        header = parser.parse_header()
        if isinstance(header, dict):
            pt = _safe_float(header.get("playback_ticks", 0))
            ptime = _safe_float(header.get("playback_time", 0))
            if pt > 0 and ptime > 10:
                est = pt / ptime
                if 50 <= est <= 140:
                    return round(est, 1)
    except Exception:
        pass
    return CS2_TICKRATE


def parse_demo(demo_path: Path, force: bool = False) -> dict[str, Any]:
    """Parse a CS2 .dem file into structured players, kills, rounds, and highlight clips."""
    ck = _cache_key(demo_path)
    cache_file = PARSED_CACHE_DIR / f"{ck}.json"
    if not force and cache_file.is_file():
        try:
            return json.loads(cache_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    parser = DemoParser(str(demo_path))

    # Header
    header: dict[str, Any] = {}
    try:
        raw_h = parser.parse_header()
        if isinstance(raw_h, dict):
            header = {k: str(v) for k, v in raw_h.items()}
    except Exception:
        header = {}

    map_name = header.get("map_name") or "unknown"
    server_name = header.get("server_name") or "CS2 Match"

    # Parse round start/end events
    round_starts: list[dict[str, Any]] = []
    round_ends: list[dict[str, Any]] = []
    try:
        round_starts = _df_to_records(parser.parse_event("round_freeze_end"))
    except Exception:
        try:
            round_starts = _df_to_records(parser.parse_event("round_start"))
        except Exception:
            round_starts = []
    try:
        round_ends = _df_to_records(parser.parse_event("round_end", other=["total_rounds_played", "team_rounds_total"]))
    except Exception:
        try:
            round_ends = _df_to_records(parser.parse_event("round_end"))
        except Exception:
            round_ends = []

    # Sort ticks for accurate round assignment
    round_start_ticks = sorted(
        [_safe_int(r.get("tick")) for r in round_starts if _safe_int(r.get("tick")) > 0]
    )
    # Deduplicate close ticks (e.g. warmup/knife restart)
    dedup_starts: list[int] = []
    for t in round_start_ticks:
        if not dedup_starts or t - dedup_starts[-1] > 400:
            dedup_starts.append(t)

    # Parse deaths with rich player properties
    death_player_props = ["team_name", "team_num", "X", "Y", "Z", "is_airborne", "last_place_name"]
    deaths_raw: list[dict[str, Any]] = []
    try:
        deaths_raw = _df_to_records(
            parser.parse_event(
                "player_death",
                player=["team_name", "team_num", "user_id", "X", "Y", "Z"],
                other=["total_rounds_played", "is_warmup_period", "round_start_time", "game_time"],
            )
        )
    except Exception:
        try:
            deaths_raw = _df_to_records(
                parser.parse_event("player_death", player=["team_name", "team_num", "user_id"])
            )
        except Exception:
            deaths_raw = _df_to_records(parser.parse_event("player_death"))

    # Optional: damage events for ADR
    damage_by_steam: dict[str, int] = {}
    try:
        hurts = _df_to_records(
            parser.parse_event("player_hurt", other=["total_rounds_played", "is_warmup_period"])
        )
        for h in hurts:
            if _safe_bool(h.get("is_warmup_period")):
                continue
            atk_id = _safe_str(h.get("attacker_steamid"))
            vic_id = _safe_str(h.get("user_steamid"))
            if atk_id and atk_id != vic_id and atk_id != "0":
                dmg = min(100, max(0, _safe_int(h.get("dmg_health"))))
                damage_by_steam[atk_id] = damage_by_steam.get(atk_id, 0) + dmg
    except Exception:
        pass

    tickrate = _compute_tickrate(parser, deaths_raw)

    # Detect actual warmup cutoff from official round_end / total_rounds_played
    # Filter warmup kills cleanly
    clean_deaths: list[dict[str, Any]] = []
    max_round_num = 0
    for d in deaths_raw:
        if _safe_bool(d.get("is_warmup_period")):
            continue
        tick = _safe_int(d.get("tick"))
        if tick <= 0:
            continue
        # Determine round number (1-based)
        trp = d.get("total_rounds_played")
        if trp is not None and not (isinstance(trp, float) and math.isnan(trp)):
            rnum = _safe_int(trp) + 1
        else:
            # Binary fallback against dedup_starts
            rnum = 1
            for idx, st_tick in enumerate(dedup_starts, start=1):
                if tick >= st_tick - 128:
                    rnum = idx
                else:
                    break
        if rnum > max_round_num:
            max_round_num = rnum
        d["_round"] = rnum
        d["_tick"] = tick
        clean_deaths.append(d)

    clean_deaths.sort(key=lambda x: x["_tick"])

    # Determine final CT/T score from round_end events
    score_ct = 0
    score_t = 0
    round_winners: dict[int, str] = {}
    for re_idx, re_ev in enumerate(round_ends, start=1):
        winner_raw = re_ev.get("winner")
        w = _team_label(winner_raw)
        if w in ("CT", "T"):
            trp = re_ev.get("total_rounds_played")
            r_id = _safe_int(trp) if (trp is not None and not (isinstance(trp, float) and math.isnan(trp))) else re_idx
            round_winners[r_id] = w
            if w == "CT":
                score_ct += 1
            elif w == "T":
                score_t += 1

    total_rounds = max(max_round_num, score_ct + score_t, 1)

    # Also build player roster metadata from parse_ticks at latest kill or player_info
    player_stats: dict[str, dict[str, Any]] = {}

    def ensure_player(steamid: str, name: str, team_hint: str = "", user_id: int | None = None) -> dict[str, Any]:
        if not steamid or steamid == "0":
            steamid = f"name:{name or 'unknown'}"
        if steamid not in player_stats:
            player_stats[steamid] = {
                "steamid": steamid,
                "name": name or "Unknown",
                "team": team_hint if team_hint in ("CT", "T") else "T",
                "user_id": user_id,
                "kills": 0,
                "deaths": 0,
                "assists": 0,
                "headshots": 0,
                "damage": damage_by_steam.get(steamid, 0),
                "multi_kills": {"2k": 0, "3k": 0, "4k": 0, "5k": 0},
                "awp_kills": 0,
                "deagle_kills": 0,
                "wallbangs": 0,
                "noscopes": 0,
                "smoke_kills": 0,
                "blind_kills": 0,
                "round_kills": {},  # rnum -> list[kill_obj]
                "clips": [],
                "kills_list": [],
            }
        else:
            if name and (player_stats[steamid]["name"] == "Unknown" or len(name) >= len(player_stats[steamid]["name"])):
                player_stats[steamid]["name"] = name
            if team_hint in ("CT", "T"):
                player_stats[steamid]["team"] = team_hint
            if user_id is not None and player_stats[steamid].get("user_id") is None:
                player_stats[steamid]["user_id"] = user_id
        return player_stats[steamid]

    all_kills: list[dict[str, Any]] = []
    # Track round kill order & living counts for entry/clutch estimation
    round_kill_counter: dict[int, int] = {}

    for kill_idx, d in enumerate(clean_deaths, start=1):
        tick = d["_tick"]
        rnum = d["_round"]
        round_kill_counter[rnum] = round_kill_counter.get(rnum, 0) + 1
        is_first_kill = round_kill_counter[rnum] == 1

        atk_id = _safe_str(d.get("attacker_steamid"))
        atk_name = _safe_str(d.get("attacker_name"))
        atk_team = _team_label(d.get("attacker_team_name") or d.get("attacker_team_num"))

        vic_id = _safe_str(d.get("user_steamid"))
        vic_name = _safe_str(d.get("user_name"))
        vic_team = _team_label(d.get("user_team_name") or d.get("user_team_num"))

        ast_id = _safe_str(d.get("assister_steamid"))
        ast_name = _safe_str(d.get("assister_name"))

        weapon_raw = _safe_str(d.get("weapon"), "unknown")
        weapon = _nice_weapon(weapon_raw)
        wcat = _weapon_category(weapon_raw)

        hs = _safe_bool(d.get("headshot"))
        penetrated = _safe_int(d.get("penetrated")) > 0
        noscope = _safe_bool(d.get("noscope"))
        thrusmoke = _safe_bool(d.get("thrusmoke"))
        attackerblind = _safe_bool(d.get("attackerblind"))
        assistedflash = _safe_bool(d.get("assistedflash"))
        attacker_in_air = _safe_bool(d.get("attackerinair")) or _safe_bool(d.get("attacker_in_air"))

        # Distance calculation if coordinates exist
        ax = _safe_float(d.get("attacker_X"), float("nan"))
        ay = _safe_float(d.get("attacker_Y"), float("nan"))
        az = _safe_float(d.get("attacker_Z"), float("nan"))
        vx = _safe_float(d.get("user_X"), float("nan"))
        vy = _safe_float(d.get("user_Y"), float("nan"))
        vz = _safe_float(d.get("user_Z"), float("nan"))
        distance_m = 0.0
        if not any(math.isnan(v) for v in (ax, ay, az, vx, vy, vz)):
            units = math.sqrt((ax - vx) ** 2 + (ay - vy) ** 2 + (az - vz) ** 2)
            distance_m = round(units * 0.0254, 1)  # Source unit to meters approx

        atk_uid_raw = d.get("attacker_user_id")
        atk_uid = _safe_int(atk_uid_raw, -1) if atk_uid_raw is not None else -1
        vic_uid_raw = d.get("user_user_id")
        vic_uid = _safe_int(vic_uid_raw, -1) if vic_uid_raw is not None else -1

        if vic_name or vic_id:
            vp = ensure_player(vic_id, vic_name, vic_team, vic_uid if vic_uid >= 0 else None)
            vp["deaths"] += 1

        if ast_id and ast_id != "0" and ast_id != atk_id:
            ap = ensure_player(ast_id, ast_name, atk_team)
            ap["assists"] += 1

        is_teamkill = bool(atk_team in ("CT", "T") and vic_team in ("CT", "T") and atk_team == vic_team)
        is_suicide = (not atk_id or atk_id == "0" or atk_id == vic_id)

        if not is_suicide and not is_teamkill and (atk_name or atk_id):
            attacker = ensure_player(atk_id, atk_name, atk_team, atk_uid if atk_uid >= 0 else None)
            attacker["kills"] += 1
            if hs:
                attacker["headshots"] += 1
            if weapon == "AWP":
                attacker["awp_kills"] += 1
            if weapon == "Desert Eagle":
                attacker["deagle_kills"] += 1
            if penetrated:
                attacker["wallbangs"] += 1
            if noscope:
                attacker["noscopes"] += 1
            if thrusmoke:
                attacker["smoke_kills"] += 1
            if attackerblind:
                attacker["blind_kills"] += 1

            tags: list[str] = []
            if hs:
                tags.append("HS")
            if penetrated:
                tags.append("WALLBANG")
            if noscope:
                tags.append("NOSCOPE")
            if thrusmoke:
                tags.append("SMOKE")
            if attackerblind:
                tags.append("BLIND")
            if attacker_in_air:
                tags.append("AIR")
            if is_first_kill:
                tags.append("ENTRY")
            if wcat == "pistol":
                tags.append("PISTOL")
            if wcat == "melee":
                tags.append("MELEE")

            kill_obj = {
                "id": f"k{kill_idx}",
                "round": rnum,
                "tick": tick,
                "time_sec": round(tick / tickrate, 2),
                "time_fmt": _format_mmss(tick / tickrate),
                "attacker_steamid": attacker["steamid"],
                "attacker_name": attacker["name"],
                "attacker_team": attacker["team"],
                "victim_steamid": vic_id,
                "victim_name": vic_name or "Player",
                "victim_team": vic_team,
                "weapon": weapon,
                "weapon_raw": weapon_raw,
                "weapon_category": wcat,
                "headshot": hs,
                "wallbang": penetrated,
                "noscope": noscope,
                "thrusmoke": thrusmoke,
                "blind": attackerblind,
                "assisted_flash": assistedflash,
                "in_air": attacker_in_air,
                "entry": is_first_kill,
                "distance_m": distance_m,
                "tags": tags,
            }
            attacker["kills_list"].append(kill_obj)
            attacker["round_kills"].setdefault(rnum, []).append(kill_obj)
            all_kills.append(kill_obj)

    # Tight fragmovie timing (no 3-4s dead walking before the kill!)
    players_out: list[dict[str, Any]] = []
    pre_roll_sec = 1.05
    post_roll_sec = 0.75

    for sid, p in player_stats.items():
        kills = p["kills"]
        deaths = p["deaths"]
        assists = p["assists"]
        hs_pct = round((p["headshots"] / kills) * 100, 1) if kills > 0 else 0.0
        kd = round(kills / max(1, deaths), 2)
        adr = round(p["damage"] / max(1, total_rounds), 1) if p["damage"] > 0 else round(kd * 72, 1)

        # Build round-level highlight clips & single kill clips
        clips: list[dict[str, Any]] = []
        round_kills: dict[int, list[dict[str, Any]]] = p["round_kills"]
        for rnum in sorted(round_kills.keys()):
            rks = sorted(round_kills[rnum], key=lambda k: k["tick"])
            kc = len(rks)
            if kc >= 5:
                p["multi_kills"]["5k"] += 1
            elif kc == 4:
                p["multi_kills"]["4k"] += 1
            elif kc == 3:
                p["multi_kills"]["3k"] += 1
            elif kc == 2:
                p["multi_kills"]["2k"] += 1

            # Group kills in the same round into continuous sequences (gap <= 14s)
            groups: list[list[dict[str, Any]]] = []
            for k in rks:
                if not groups or (k["tick"] - groups[-1][-1]["tick"]) <= int(14 * tickrate):
                    groups.append([k]) if not groups else groups[-1].append(k)
                else:
                    groups.append([k])

            # If multiple groups exist in a 4K/5K round, keep full-round clip as hero + separate if needed
            target_groups = [rks] if (kc >= 3 and (rks[-1]["tick"] - rks[0]["tick"]) <= int(35 * tickrate)) else groups

            for gi, grp in enumerate(target_groups, start=1):
                gkc = len(grp)
                first_tick = grp[0]["tick"]
                last_tick = grp[-1]["tick"]
                start_tick = max(0, first_tick - int(pre_roll_sec * tickrate))
                end_tick = last_tick + int(post_roll_sec * tickrate)
                duration_sec = round((end_tick - start_tick) / tickrate, 2)

                # Collect tags & highlight score
                tag_set: list[str] = []
                score = gkc * 25
                if gkc >= 5:
                    tag_set.append("ACE")
                    score += 80
                elif gkc == 4:
                    tag_set.append("4K")
                    score += 55
                elif gkc == 3:
                    tag_set.append("3K")
                    score += 35
                elif gkc == 2:
                    tag_set.append("2K")
                    score += 18

                hs_count = sum(1 for k in grp if k["headshot"])
                wb_count = sum(1 for k in grp if k["wallbang"])
                ns_count = sum(1 for k in grp if k["noscope"])
                sm_count = sum(1 for k in grp if k["thrusmoke"])
                bl_count = sum(1 for k in grp if k["blind"])
                air_count = sum(1 for k in grp if k["in_air"])
                entry_count = sum(1 for k in grp if k["entry"])
                pistol_only = all(k["weapon_category"] == "pistol" for k in grp)
                awp_count = sum(1 for k in grp if k["weapon"] == "AWP")

                if hs_count == gkc and gkc >= 1:
                    tag_set.append("ALL_HS")
                    score += 15 * gkc
                elif hs_count > 0:
                    tag_set.append("HS")
                    score += 8 * hs_count
                if wb_count > 0:
                    tag_set.append("WALLBANG")
                    score += 22 * wb_count
                if ns_count > 0:
                    tag_set.append("NOSCOPE")
                    score += 28 * ns_count
                if sm_count > 0:
                    tag_set.append("SMOKE")
                    score += 18 * sm_count
                if bl_count > 0:
                    tag_set.append("BLIND")
                    score += 20 * bl_count
                if air_count > 0:
                    tag_set.append("AIR")
                    score += 24 * air_count
                if awp_count >= 2:
                    tag_set.append("AWP_SPREE")
                    score += 15
                elif awp_count == 1:
                    tag_set.append("AWP")
                if pistol_only and gkc >= 2:
                    tag_set.append("PISTOL")
                    score += 16
                if entry_count > 0:
                    tag_set.append("ENTRY")
                    score += 8

                weapons_used = list(dict.fromkeys(k["weapon"] for k in grp))
                if gkc >= 5:
                    title = f"Round {rnum} · ACE (5K)"
                elif gkc == 4:
                    title = f"Round {rnum} · Quadra Kill (4K)"
                elif gkc == 3:
                    title = f"Round {rnum} · Triple Kill (3K)"
                elif gkc == 2:
                    title = f"Round {rnum} · Double Kill (2K)"
                else:
                    extra = " · HS" if grp[0]["headshot"] else ""
                    if grp[0]["noscope"]:
                        extra = " · NoScope"
                    elif grp[0]["wallbang"]:
                        extra = " · Wallbang"
                    elif grp[0]["thrusmoke"]:
                        extra = " · Smoke"
                    title = f"Round {rnum} · {grp[0]['weapon']}{extra}"

                safe_name = p["name"].replace('"', "").replace(";", "")
                console_cmd = (
                    f'demo_gototick {start_tick}; spec_lock_to_accountid 0; '
                    f'spec_player "{safe_name}"; cl_draw_only_deathnotices 1; demo_resume'
                )

                clips.append({
                    "id": f"r{rnum}_g{gi}_{first_tick}",
                    "player_steamid": sid,
                    "player_name": p["name"],
                    "round": rnum,
                    "kill_count": gkc,
                    "start_tick": start_tick,
                    "end_tick": end_tick,
                    "first_kill_tick": first_tick,
                    "last_kill_tick": last_tick,
                    "duration_sec": duration_sec,
                    "start_time_fmt": _format_mmss(start_tick / tickrate),
                    "title": title,
                    "weapons": weapons_used,
                    "primary_weapon": weapons_used[0] if weapons_used else "Unknown",
                    "headshots": hs_count,
                    "tags": tag_set,
                    "score": score,
                    "victims": [k["victim_name"] for k in grp],
                    "kills": grp,
                    "kill_offsets_sec": [round((k["tick"] - start_tick) / tickrate, 2) for k in grp],
                    "console_cmd": console_cmd,
                })

        clips.sort(key=lambda c: (c["score"], c["kill_count"], -c["round"]), reverse=True)

        # CS2-inspired composite rating
        mk_bonus = (
            p["multi_kills"]["2k"] * 0.04
            + p["multi_kills"]["3k"] * 0.11
            + p["multi_kills"]["4k"] * 0.22
            + p["multi_kills"]["5k"] * 0.38
        )
        rating = round(max(0.25, 0.35 + (kills / max(1, total_rounds)) * 0.65 + (adr / 100.0) * 0.28 + mk_bonus - (deaths / max(1, total_rounds)) * 0.25), 2)

        players_out.append({
            "steamid": sid,
            "name": p["name"],
            "team": p["team"],
            "user_id": p.get("user_id"),
            "kills": kills,
            "deaths": deaths,
            "assists": assists,
            "kd": kd,
            "headshots": p["headshots"],
            "hs_pct": hs_pct,
            "damage": p["damage"],
            "adr": adr,
            "rating": rating,
            "multi_kills": p["multi_kills"],
            "highlight_score": sum(c["score"] for c in clips[:5]),
            "awp_kills": p["awp_kills"],
            "deagle_kills": p["deagle_kills"],
            "wallbangs": p["wallbangs"],
            "noscopes": p["noscopes"],
            "smoke_kills": p["smoke_kills"],
            "blind_kills": p["blind_kills"],
            "clips_count": len(clips),
            "clips": clips,
            "kills_list": p["kills_list"],
        })

    # Sort players by rating desc, then kills desc
    players_out.sort(key=lambda x: (x["rating"], x["kills"]), reverse=True)

    # Compute match duration
    max_tick = max((k["tick"] for k in all_kills), default=0)
    duration_sec = round(max_tick / tickrate, 1)

    result = {
        "id": ck,
        "filename": demo_path.name,
        "path": str(demo_path.resolve()),
        "match": {
            "map_name": map_name,
            "server_name": server_name,
            "tickrate": tickrate,
            "total_rounds": total_rounds,
            "score_ct": score_ct,
            "score_t": score_t,
            "total_kills": len(all_kills),
            "total_headshots": sum(1 for k in all_kills if k["headshot"]),
            "duration_sec": duration_sec,
            "duration_fmt": _format_mmss(duration_sec),
            "max_tick": max_tick,
            "size_mb": round(demo_path.stat().st_size / (1024 * 1024), 1),
        },
        "players": players_out,
        "all_kills": all_kills,
    }

    try:
        cache_file.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass

    return result
