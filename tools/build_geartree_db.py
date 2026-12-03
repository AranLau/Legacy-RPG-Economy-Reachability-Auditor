# -*- coding: utf-8 -*-
r"""Build read-only SQLite knowledge graph + reachability closure for FFO-Rebirth 6.0.

Zero writes to D:\FFO-Rebirth (run with `runtime\python.exe -B`).
Database output: scratch/ffo_geartree.db
"""
from __future__ import annotations

import argparse

import json
import re
import sqlite3
import struct
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import os
def _parse_cli():
    p = argparse.ArgumentParser(description="Build read-only SQLite reachability graph for FFO 6.0")
    p.add_argument("--game-root", default=os.environ.get("FFO_ROOT", r"D:\FFO-Rebirth"), help="Path to local read-only game root")
    p.add_argument("--out-db", default=str(Path(__file__).resolve().parent.parent / "ffo_geartree.db"), help="Output SQLite DB path")
    return p.parse_args()

_ARGS = _parse_cli() if __name__ == "__main__" else None
ROOT = Path(_ARGS.game_root) if _ARGS else Path(os.environ.get("FFO_ROOT", r"D:\FFO-Rebirth"))
SRV = ROOT / "server"
sys.path.insert(0, str(SRV))
DB_PATH = Path(_ARGS.out_db) if _ARGS else (Path(__file__).resolve().parent.parent / "ffo_geartree.db")

# Import server read-only catalogs
import resources60
import inventory60
import equipment_affixes60
import equipment_query60
import equipment_workshops60
import crafting60
import monsters60
import drop_tuning60
import monster_scale60
import dungeons60
import dungeon_chests60
import event_dungeons60
import tianmo_jie60
import hunt_order60
import npcs60
import shop_catalog60
import rack_shop60
import card_shop60
import quest_catalog60
import quests60
import artifact_pack60
import badge_pack60
import badge60
import merchant_packs60
import qianhuan_pack60
import wing_exchanges60
import observed_npcs60
import city_clerks60
import spirit_workshops60
import transmog60
import console60
import ffobook60


PROF_BITS = (
    (0, "初行者"),
    (1, "战士"),
    (2, "剑客"),
    (3, "刺客"),
    (4, "药师"),
    (5, "术士"),
    (6, "飞升战士"),
    (7, "飞升剑客"),
    (8, "飞升刺客"),
    (9, "飞升药师"),
    (10, "飞升术士"),
)


def decode_prof_flags(flags_seq) -> str:
    if not flags_seq:
        return ""
    names = []
    for idx, label in PROF_BITS:
        if idx < len(flags_seq) and flags_seq[idx]:
            names.append(label)
    return ",".join(names)


def main():
    t0 = time.time()
    if DB_PATH.exists():
        DB_PATH.unlink()

    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    cur = conn.cursor()

    cur.executescript("""
    CREATE TABLE items (
        id INTEGER PRIMARY KEY,
        kind TEXT,
        name TEXT,
        slot INTEGER,
        part TEXT,
        arm_category INTEGER,
        proc_category INTEGER,
        proc_grade INTEGER,
        req_level INTEGER,
        gender INTEGER,
        live_prof TEXT,
        official_prof TEXT,
        white_drop_blocked INTEGER,
        drop_band TEXT,
        drop_weight REAL,
        max_plus INTEGER,
        max_holes INTEGER,
        born_holes INTEGER,
        set_ids TEXT,
        set_names TEXT,
        base_stats_json TEXT,
        sockets_json TEXT,
        description TEXT
    );
    CREATE INDEX idx_items_name ON items(name);
    CREATE INDEX idx_items_req_level ON items(req_level);
    CREATE INDEX idx_items_part ON items(part);

    CREATE TABLE sets (
        set_key TEXT PRIMARY KEY,
        set_id INTEGER,
        name TEXT,
        kind TEXT,
        source_table TEXT,
        member_count INTEGER,
        members_json TEXT,
        effects_json TEXT,
        warnings_json TEXT
    );

    CREATE TABLE maps (
        map_id INTEGER PRIMARY KEY,
        file TEXT,
        name TEXT,
        is_dungeon INTEGER,
        is_trial_mist INTEGER,
        is_defense INTEGER
    );

    CREATE TABLE monsters (
        template_id INTEGER PRIMARY KEY,
        name TEXT,
        level INTEGER,
        hp INTEGER,
        is_boss INTEGER,
        spawn_map_count INTEGER
    );

    CREATE TABLE map_spawns (
        map_id INTEGER,
        map_file TEXT,
        map_name TEXT,
        spawn_source TEXT,
        template_id INTEGER,
        spawn_count INTEGER
    );
    CREATE INDEX idx_spawns_tpl ON map_spawns(template_id);
    CREATE INDEX idx_spawns_map ON map_spawns(map_id);

    CREATE TABLE direct_sources (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        item_id INTEGER,
        channel TEXT,
        subchannel TEXT,
        source_ref TEXT,
        location TEXT,
        prob_or_price TEXT,
        raw_exists INTEGER,
        live_obtainable INTEGER,
        block_reason TEXT,
        notes TEXT
    );
    CREATE INDEX idx_ds_item ON direct_sources(item_id);
    CREATE INDEX idx_ds_live ON direct_sources(item_id, live_obtainable);
    CREATE INDEX idx_ds_channel ON direct_sources(channel);

    CREATE TABLE recipes (
        recipe_id TEXT PRIMARY KEY,
        system TEXT,
        mode INTEGER,
        result_id INTEGER,
        result_qty INTEGER,
        cost INTEGER,
        chance REAL,
        req_skill INTEGER,
        req_proficiency INTEGER,
        min_plus INTEGER,
        max_plus INTEGER,
        rule_valid INTEGER,
        invalid_reason TEXT,
        notes TEXT
    );
    CREATE INDEX idx_rec_result ON recipes(result_id);
    CREATE INDEX idx_rec_system ON recipes(system);

    CREATE TABLE recipe_inputs (
        recipe_id TEXT,
        input_id INTEGER,
        input_qty INTEGER,
        input_role TEXT
    );
    CREATE INDEX idx_ri_recipe ON recipe_inputs(recipe_id);
    CREATE INDEX idx_ri_input ON recipe_inputs(input_id);

    CREATE TABLE gm_kits (
        kit_key TEXT,
        kit_name TEXT,
        item_id INTEGER,
        qty INTEGER,
        note TEXT
    );
    CREATE INDEX idx_gm_item ON gm_kits(item_id);

    CREATE TABLE reachability (
        item_id INTEGER PRIMARY KEY,
        reachable INTEGER,
        status TEXT,
        depth INTEGER,
        best_channel TEXT,
        best_summary TEXT,
        missing_root_ids TEXT,
        missing_root_names TEXT,
        diagnosis TEXT
    );
    CREATE INDEX idx_reach_status ON reachability(status);
    """)

    print("[1/7] Indexing sets, equipment, and items...")
    # 1. Sets
    set_cat = equipment_query60.set_catalog()
    item_to_sets = defaultdict(list)
    set_rows_db = []
    for s in set_cat:
        m_ids = [m["id"] for m in s["members"]]
        for mid in m_ids:
            item_to_sets[mid].append((s["key"], s["name"]))
        set_rows_db.append((
            s["key"], s["id"], s["name"], s["kind"], s["source"],
            len(m_ids),
            json.dumps(s["members"], ensure_ascii=False),
            json.dumps(s["effects"], ensure_ascii=False),
            json.dumps(s["verification_warnings"], ensure_ascii=False),
        ))
    cur.executemany("INSERT INTO sets VALUES (?,?,?,?,?,?,?,?,?)", set_rows_db)

    # Load profession flags snapshot
    prof_flags_path = ROOT / "assets" / "profession_flags.json"
    official_prof_map = {}
    if prof_flags_path.exists():
        pf_data = json.loads(prof_flags_path.read_text(encoding="utf-8"))
        # Check shape of profession_flags.json
        if isinstance(pf_data, dict):
            rows_src = pf_data.get("flags", pf_data)
            if isinstance(rows_src, dict):
                for k, v in rows_src.items():
                    try:
                        official_prof_map[int(k)] = v
                    except ValueError:
                        pass

    eq_defs = resources60.equipment()
    eq_item_cat = resources60.equipment_item_catalog()
    item_cat = resources60.item_catalog()
    meta_cat = crafting60.metadata()
    orig_cards = crafting60.original_cards()
    raw_arm = equipment_workshops60.raw_equipment()
    five_fam = drop_tuning60.five_family_members()

    all_ids = sorted(set(eq_defs.keys()) | set(eq_item_cat.keys()) | set(item_cat.keys()))
    item_name_lookup = {}
    item_rows_db = []
    for iid in all_ids:
        is_eq = iid in eq_defs
        ed = eq_defs.get(iid)
        ic = item_cat.get(iid) or eq_item_cat.get(iid) or {}
        meta = meta_cat.get(iid, {})
        name = (ed or ic).get("name") or f"ID_{iid}"
        item_name_lookup[iid] = name
        desc = ic.get("description") or ""
        if is_eq:
            slot = int(ed["slot"])
            cat_val = int(ed["category"])
            part = (equipment_query60.WEAPONS.get(cat_val & 255, "武器")
                    if slot in (4, 13)
                    else equipment_query60.PARTS.get(slot, f"部位{slot}"))
            req_lv = int(equipment_affixes60.required_level(iid))
            gender = int(ed.get("gender", 0))
            raw = raw_arm.get(iid)
            live_pf = decode_prof_flags(raw[241:252]) if raw else ""
            off_pf_raw = official_prof_map.get(iid)
            if off_pf_raw is None:
                try:
                    off_pf_raw = shop_catalog60._official_flags(iid)
                except Exception:
                    off_pf_raw = ()
            off_pf = decode_prof_flags(off_pf_raw)
            white_blocked = int(monsters60._white_equipment(iid) and iid not in five_fam)
            d_band = drop_tuning60.band(iid)
            d_weight = float(drop_tuning60.weight(iid))
            born = orig_cards.get(iid, ())
            # Base attributes
            bstats = {label: ed[key]
                      for _, _, _, _, key, label in resources60.EQUIPMENT_BASE_FIELDS
                      if ed.get(key, 0) > 0}
            # Badge hole count if badge
            if 33 <= slot <= 38:
                born_holes_cnt = int(badge60._holes_for(iid))
            else:
                born_holes_cnt = len(born)
            sock_desc = [{"card": c, "lines": equipment_query60.card_lines(c)} for c in born]
        else:
            slot = -1
            cat_val = -1
            try:
                bag_k = inventory60.category(iid)
                part = {1: "消耗品/道具", 2: "收集品/材料", 3: "装备"}.get(bag_k, "其他")
            except Exception:
                part = "未知物品"
            req_lv = 0
            gender = 0
            live_pf = ""
            off_pf = ""
            white_blocked = 0
            d_band = ""
            d_weight = 0.0
            born_holes_cnt = 0
            bstats = {}
            sock_desc = []

        sets_for_item = item_to_sets.get(iid, [])
        item_rows_db.append((
            iid,
            "equipment" if is_eq else ("arm_costume" if iid in eq_item_cat else "item"),
            name,
            slot,
            part,
            cat_val,
            meta.get("category", -1),
            meta.get("grade", -1),
            req_lv,
            gender,
            live_pf,
            off_pf,
            white_blocked,
            d_band,
            d_weight,
            int(meta.get("max_plus", 0) or 0),
            int(meta.get("max_holes", 0) or 0),
            born_holes_cnt,
            ",".join(k for k, _ in sets_for_item),
            ",".join(n for _, n in sets_for_item),
            json.dumps(bstats, ensure_ascii=False),
            json.dumps(sock_desc, ensure_ascii=False),
            desc,
        ))
    cur.executemany("INSERT INTO items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", item_rows_db)
    print(f"      Indexed {len(item_rows_db)} items/equipment and {len(set_rows_db)} sets.")

    # 2. Maps, Monsters & Spawns
    print("[2/7] Indexing maps, monster templates, and all map/scripted spawns...")
    all_maps_list = npcs60.maps()
    map_info_by_id = {}
    map_rows_db = []
    spawn_rows_db = []
    tpl_to_maps = defaultdict(list)  # template_id -> list of (map_id, map_name, map_file, source, count)

    for m in all_maps_list:
        mid = int(m["id"])
        mfile = str(m["file"])
        mname = str(m["name"])
        is_dg = int(mid >= 20000 or mfile.lower().startswith("pw"))
        is_tm = int(monster_scale60.is_trial_mist(mfile))
        is_def = int(monster_scale60.is_defense_map(mfile))
        map_info_by_id[mid] = (mfile, mname, is_dg, is_tm, is_def)
        map_rows_db.append((mid, mfile, mname, is_dg, is_tm, is_def))

        # .lst spawns (via monsters60.placements, which already applies trial_mist & city filters)
        pls = monsters60.placements(mfile)
        counts = Counter()
        for p in pls:
            for cand_tpl in (p.get("templates") or (p.get("template"),)):
                if cand_tpl:
                    counts[int(cand_tpl)] += 1
        for tid, cnt in sorted(counts.items()):
            spawn_rows_db.append((mid, mfile, mname, "lst", tid, cnt))
            tpl_to_maps[tid].append((mid, mname, mfile, "lst", cnt))

    # Event dungeons scripted waves
    for mid, cfg in event_dungeons60.RUNS.items():
        mfile = cfg["file"]
        mname = cfg["title"]
        if mid not in map_info_by_id:
            map_info_by_id[mid] = (mfile, mname, 1, 0, 0)
            map_rows_db.append((mid, mfile, mname, 1, 0, 0))
        counts = Counter(int(t) for w in cfg["waves"] for t in w)
        for tid, cnt in sorted(counts.items()):
            spawn_rows_db.append((mid, mfile, mname, "event_dungeon_wave", tid, cnt))
            tpl_to_maps[tid].append((mid, mname, mfile, "event_dungeon_wave", cnt))

    # Tianmo Jie waves
    for mid, mode_cfg in tianmo_jie60.MODES.items():
        mfile = f"pw{mid}"
        mname = mode_cfg["title"]
        if mid not in map_info_by_id:
            map_info_by_id[mid] = (mfile, mname, 1, 0, 0)
            map_rows_db.append((mid, mfile, mname, 1, 0, 0))
        t_pool = list(tianmo_jie60.FODDER) + list(tianmo_jie60.BOSSES) + [
            tianmo_jie60.FINAL_BOSS_HARD if mode_cfg["extreme"] else tianmo_jie60.FINAL_BOSS
        ]
        for tid in sorted(set(t_pool)):
            spawn_rows_db.append((mid, mfile, mname, "tianmo_jie", int(tid), 1))
            tpl_to_maps[int(tid)].append((mid, mname, mfile, "tianmo_jie", 1))

    # Defense waves (pworld_defend.json -> map 31000, note: defense blocks gear drops!)
    pworld_def_path = ROOT / "data" / "tables" / "pworld_defend.json"
    if pworld_def_path.exists():
        pwd = json.loads(pworld_def_path.read_text(encoding="utf-8"))
        def_tpls = set()
        if isinstance(pwd, dict):
            for v in pwd.values():
                if isinstance(v, list):
                    for row in v:
                        if isinstance(row, dict):
                            for k in ("monster_id", "template", "boss_id", "id"):
                                if isinstance(row.get(k), int) and row[k] > 1000:
                                    def_tpls.add(row[k])
        mid = 31000
        mfile, mname = map_info_by_id.get(mid, ("pw31000", "保卫战", 1, 0, 1))[:2]
        for tid in sorted(def_tpls):
            spawn_rows_db.append((mid, mfile, mname, "pworld_defend", tid, 1))
            tpl_to_maps[tid].append((mid, mname, mfile, "pworld_defend", 1))

    # Hunt Order World Bosses
    for boss in getattr(hunt_order60, "BOSSES", ()):
        tid = int(boss.get("template") or 0)
        mid = int(boss.get("map_id") or 0)
        place = str(boss.get("place") or f"map_{mid}")
        mfile = map_info_by_id.get(mid, (f"qw{mid:04d}", place, 0, 0, 0))[0]
        if tid:
            spawn_rows_db.append((mid, mfile, place, "hunt_order_boss", tid, 1))
            tpl_to_maps[tid].append((mid, place, mfile, "hunt_order_boss", 1))

    # Quest special boss (e.g. 31440 二郎神 in 华山地宫三层)
    spawn_rows_db.append((24103, "pw24103", "华山地宫三层(九莲宝灯召唤)", "quest_summon", 31440, 1))
    tpl_to_maps[31440].append((24103, "华山地宫三层(九莲宝灯召唤)", "pw24103", "quest_summon", 1))

    cur.executemany("INSERT OR REPLACE INTO maps VALUES (?,?,?,?,?,?)", map_rows_db)
    cur.executemany("INSERT INTO map_spawns VALUES (?,?,?,?,?,?)", spawn_rows_db)

    stat_cat = monsters60.stat_catalog()
    tpl_cat = monsters60.template_catalog(include_model_less=True)
    drop_cat = monsters60.drop_catalog()
    boss_tpls = drop_tuning60.boss_templates()

    all_tpls = sorted(set(stat_cat.keys()) | set(drop_cat.keys()) | set(tpl_to_maps.keys()))
    mon_rows_db = []
    for tid in all_tpls:
        st = stat_cat.get(tid, {})
        tc = tpl_cat.get(tid, {})
        dc = drop_cat.get(tid, {})
        mname = tc.get("name") or st.get("name") or dc.get("name") or f"Monster_{tid}"
        mlv = int(st.get("level") or dc.get("level") or 0)
        mhp = int(st.get("hp") or 0)
        mon_rows_db.append((tid, mname, mlv, mhp, int(tid in boss_tpls), len(tpl_to_maps.get(tid, []))))
    cur.executemany("INSERT INTO monsters VALUES (?,?,?,?,?,?)", mon_rows_db)
    print(f"      Indexed {len(map_rows_db)} maps, {len(mon_rows_db)} monster templates, {len(spawn_rows_db)} spawn groups.")

    # 3. Direct Sources
    print("[3/7] Auditing all direct acquisition sources (Drops, NPC Shops, Caiyu Mall, Quests, Dungeons)...")
    ds_rows = []

    # Helper to evaluate live monster drop gates for (item_id, template_id)
    mon_meta = {r[0]: (r[1], r[2], r[5]) for r in mon_rows_db}  # tid -> (name, native_lv, spawn_cnt)
    pools = monsters60.drop_pools()
    eq_pools = pools["equipment"]

    def check_drop_gates(iid: int, tid: int, is_from_defense_only: bool):
        iid_canon = transmog60.canonical_grant_id(iid)
        reasons = []
        if iid_canon not in item_name_lookup:
            reasons.append("物品ID不在客户端资源表")
        try:
            inventory60.category(iid_canon)
        except ValueError:
            reasons.append("不可发放外观ID(category异常)")
        if drop_tuning60.band(iid_canon) == "xianqi_first":
            reasons.append("一代仙器被drop_roll全局拦截(band=xianqi_first)")
        if iid_canon in monsters60.NO_DROP_ITEMS:
            reasons.append("在NO_DROP_ITEMS禁掉列表")
        if monsters60._white_equipment(iid_canon) and iid_canon not in five_fam:
            reasons.append("名字无品质前缀被_white_equipment当白装全局过滤")

        spawns = tpl_to_maps.get(tid, [])
        non_def_spawns = [s for s in spawns if s[2].lower() != "pw31000" and s[3] != "pworld_defend"]
        if not spawns:
            reasons.append("怪物模板未在任何地图(.lst)/副本波次中刷出")
        elif not non_def_spawns:
            if monsters60._defense_drop_skipped(iid_canon):
                reasons.append("仅在保卫战出现且保卫战禁掉一切装备/药品")

        # Level window check (drop_level_ok: |req_lv - mon_lv| <= 15)
        if iid_canon in eq_defs and non_def_spawns:
            req_lv = equipment_affixes60.required_level(iid_canon)
            _, native_lv, _ = mon_meta.get(tid, ("", 0, 0))
            has_trial_mist = any(monster_scale60.is_trial_mist(s[2]) for s in non_def_spawns)
            level_ok_maps = []
            for mid, mname, mfile, ssrc, scnt in non_def_spawns:
                if not dungeons60.field_drop_allowed(iid_canon, mid):
                    continue
                if monster_scale60.is_trial_mist(mfile):
                    # Trial mist monster level = player_level (1..150)
                    lo_p = max(1, req_lv - 15)
                    hi_p = min(150, req_lv + 15)
                    if lo_p <= hi_p:
                        level_ok_maps.append(f"{mname}({mid},需角色Lv{lo_p}-{hi_p})")
                else:
                    if native_lv <= 0 or abs(req_lv - native_lv) <= dungeons60.DROP_LEVEL_WINDOW:
                        level_ok_maps.append(f"{mname}({mid},怪Lv{native_lv})")
            if not level_ok_maps:
                # Check why it failed
                allowed_any_map = any(dungeons60.field_drop_allowed(iid_canon, s[0]) for s in non_def_spawns)
                if not allowed_any_map:
                    reasons.append("被field_drop_allowed产地限制拦截")
                else:
                    reasons.append(f"被drop_level_ok拦截:装备需Lv{req_lv},怪物Lv{native_lv}(差>{dungeons60.DROP_LEVEL_WINDOW}级)")
            return (len(reasons) == 0), "; ".join(reasons), level_ok_maps
        else:
            ok_maps = [f"{s[1]}({s[0]})" for s in non_def_spawns]
            return (len(reasons) == 0), "; ".join(reasons), ok_maps

    # 3a. Monster Drops (raw + runtime supplements + part pools)
    # Aggregate per (item_id, subchannel) to keep direct_sources compact & informative!
    gear_supp = drop_tuning60.gear_supplements()
    harv_supp = drop_tuning60.harvest_supplements()
    mat_supp = drop_tuning60.material_supplements()

    # Track per (item_id, subchannel, live_ok, block_reason): list of (tid, mname, mlv, eff_prob, ok_maps)
    drop_agg = defaultdict(list)

    for tid in all_tpls:
        mname, mlv, scnt = mon_meta[tid]
        raw_rows = (drop_cat.get(tid) or {}).get("drops", ())
        supp_rows = (
            tuple(("gear_supp", r) for r in gear_supp.get(tid, ()))
            + tuple(("harvest_supp", r) for r in harv_supp.get(tid, ()))
            + tuple(("material_supp", r) for r in mat_supp.get(tid, ()))
        )

        # Explicit raw rows & part rows
        for r in raw_rows:
            base_prob = float(r.get("prob", r.get("???", 0)) or 0)
            if base_prob <= 0:
                continue
            if r.get("part"):
                part_name = str(r["part"])
                pool = eq_pools.get(part_name, {})
                if not pool:
                    continue
                lo, hi = int(r.get("lo", 0)), int(r.get("hi", 999))
                # Live candidate resolution (matches monsters60._resolve_drop_item)
                cands = monsters60._part_candidates(pool, lo, hi)
                # Also track raw candidates BEFORE level re-tiering & white strip so we see if re-tiering changed it!
                raw_cands = set(cands)
                if mlv > 0:
                    top = max((int(k) for k in pool), default=1)
                    target = max(1, min(top, (mlv + 5) // 6))
                    if target > hi:
                        picked = []
                        for probe in range(target, hi, -1):
                            picked = monsters60._part_candidates(pool, probe, probe)
                            if picked:
                                break
                        if picked:
                            cands = picked
                live_cands = [c for c in cands if not monsters60._white_equipment(c)]
                weights = [drop_tuning60.weight(c) for c in live_cands]
                total_w = sum(weights)
                row_chance = min(100.0, min(100.0, base_prob * monsters60.QUALITY_DROP_MULTIPLIER) * monsters60.part_drop_multiplier(part_name))

                # Record live candidates
                if total_w > 0:
                    w_map = defaultdict(float)
                    for c, w in zip(live_cands, weights):
                        if w > 0:
                            w_map[c] += w
                    for c, w in w_map.items():
                        eff_p = row_chance * (w / total_w)
                        ok, reason, ok_maps = check_drop_gates(c, tid, False)
                        drop_agg[(transmog60.canonical_grant_id(c), f"part_pool:{part_name}[{lo}-{hi}]", int(ok), reason)].append(
                            (tid, mname, mlv, eff_p, ok_maps)
                        )
                # Record raw-only candidates that were stripped by _white_equipment or weight=0
                for c in (raw_cands - set(live_cands)) | {c for c, w in zip(live_cands, weights) if w <= 0}:
                    ok, reason, ok_maps = check_drop_gates(c, tid, False)
                    if not reason:
                        reason = "被等级档位重映射(target>hi)覆盖或池权重为0"
                    drop_agg[(transmog60.canonical_grant_id(c), f"part_pool:{part_name}[{lo}-{hi}]", 0, reason)].append(
                        (tid, mname, mlv, 0.0, ok_maps)
                    )
            elif r.get("kind"):
                kname = str(r["kind"]).lower()
                kpool = pools.get(kname, ())
                for c in set(kpool):
                    eff_p = base_prob / max(1, len(kpool))
                    ok, reason, ok_maps = check_drop_gates(c, tid, False)
                    drop_agg[(transmog60.canonical_grant_id(c), f"kind_pool:{kname}", int(ok), reason)].append(
                        (tid, mname, mlv, eff_p, ok_maps)
                    )
            else:
                explicit = int(r.get("item", r.get("id", 0)) or 0)
                if explicit > 0:
                    chance = base_prob
                    if monsters60._quality_equipment(explicit):
                        chance = min(100.0, chance * monsters60.QUALITY_DROP_MULTIPLIER)
                    chance = min(100.0, chance * drop_tuning60.row_multiplier(explicit))
                    ok, reason, ok_maps = check_drop_gates(explicit, tid, False)
                    if chance <= 0 and not reason:
                        ok, reason = False, "row_multiplier=0"
                    drop_agg[(transmog60.canonical_grant_id(explicit), "monster_explicit", int(ok), reason)].append(
                        (tid, mname, mlv, chance, ok_maps)
                    )

        # Runtime supplement rows
        for stype, r in supp_rows:
            explicit = int(r.get("item", 0) or 0)
            base_prob = float(r.get("prob", 0) or 0)
            if explicit > 0 and base_prob > 0:
                chance = base_prob
                if monsters60._quality_equipment(explicit):
                    chance = min(100.0, chance * monsters60.QUALITY_DROP_MULTIPLIER)
                chance = min(100.0, chance * drop_tuning60.row_multiplier(explicit))
                ok, reason, ok_maps = check_drop_gates(explicit, tid, False)
                if chance <= 0 and not reason:
                    ok, reason = False, "row_multiplier=0"
                drop_agg[(transmog60.canonical_grant_id(explicit), f"runtime_{stype}", int(ok), reason)].append(
                    (tid, mname, mlv, chance, ok_maps)
                )

    # Also universal monster drops: 25267 万能绳索 + xianqi_pool (0.5%)
    ds_rows.append((25267, "monster_drop", "universal_drop", "全图野外/副本怪", "全图(非保卫战)", "2.5%", 0, 1, "", "monsters60.py L841 全局追加"))
    for xid in set(pools.get("xianqi", ())):
        if drop_tuning60.band(xid) != "xianqi_first" and not monsters60._white_equipment(xid):
            req_lv = equipment_affixes60.required_level(xid)
            loc_note = "失落神殿(20901)" if xid in drop_tuning60.second_gen_xianqi() else f"全图Lv{max(1,req_lv-15)}-{req_lv+15}怪"
            ds_rows.append((xid, "monster_drop", "universal_xianqi_pool", "monsters60全局0.5%仙器池", loc_note, f"{0.5/max(1,len(pools['xianqi'])):.4f}%", 1, 1, "", "受field_drop_allowed与drop_level_ok约束"))

    for (iid, subch, live_ok, reason), entries in drop_agg.items():
        # Sort entries by effective prob desc, prefer spawned
        entries.sort(key=lambda x: (len(x[4]) > 0, x[3], -x[0]), reverse=True)
        top = entries[:5]
        max_p = max(x[3] for x in entries)
        min_p = min(x[3] for x in entries)
        sample_mobs = ", ".join(f"{x[1]}(#{x[0]},Lv{x[2]},{x[3]:.3f}%)" for x in top)
        all_ok_maps = []
        seen_m = set()
        for x in entries:
            for mp in x[4]:
                if mp not in seen_m:
                    seen_m.add(mp)
                    all_ok_maps.append(mp)
        loc_str = ", ".join(all_ok_maps[:6]) + (f" 等{len(all_ok_maps)}图" if len(all_ok_maps) > 6 else "")
        if not loc_str:
            # Show raw maps if any
            raw_mps = []
            for x in entries[:5]:
                for s in tpl_to_maps.get(x[0], ()):
                    ms = f"{s[1]}({s[0]})"
                    if ms not in raw_mps:
                        raw_mps.append(ms)
            loc_str = (", ".join(raw_mps[:5]) if raw_mps else "无刷怪点")
        p_str = f"{max_p:.4f}%" if abs(max_p - min_p) < 1e-6 else f"{min_p:.4f}%~{max_p:.4f}%"
        ds_rows.append((
            iid, "monster_drop", subch,
            f"{len(entries)}种怪: {sample_mobs}",
            loc_str, p_str,
            1 if not subch.startswith("runtime_") else 0,
            live_ok, reason, ""
        ))

    # Also scan equipment_pools for items that sit in equipment_pools[part][tier] but NO monster ever references that tier!
    referenced_part_items = {iid for (iid, subch, _, _) in drop_agg if subch.startswith("part_pool:") or subch.startswith("runtime_")}
    for part_name, tiers in eq_pools.items():
        for tier_str, id_list in tiers.items():
            for raw_id in id_list:
                cid = transmog60.canonical_grant_id(int(raw_id))
                if cid not in referenced_part_items:
                    w_blk = monsters60._white_equipment(cid) and cid not in five_fam
                    why = f"仅存在于equipment_pools[{part_name}][档位{tier_str}],无任何怪物掉落行命中该档位"
                    if w_blk:
                        why += "; 且无品质前缀会被_white_equipment过滤"
                    ds_rows.append((
                        cid, "monster_drop", f"orphan_pool:{part_name}[{tier_str}]",
                        "monster_drops.json孤立档位池", "无怪物引用", "0%",
                        1, 0, why, ""
                    ))

    # 3b. NPC Shops across all maps!
    shop_seen = defaultdict(list)  # (item_id, price) -> list of "map_name:npc_name"
    for m in all_maps_list:
        mid = int(m["id"])
        mname = str(m["name"])
        mfile = str(m["file"])
        for npc in npcs60.placements(mfile):
            npc_ctx = dict(npc, map_id=mid)
            try:
                stock = shop_catalog60.npc_shop_stock(npc_ctx)
            except Exception:
                stock = ()
            if stock:
                loc_label = f"{mname}({mid})·{npc.get('name','')}"
                for entry in stock:
                    iid = transmog60.canonical_grant_id(int(entry["id"]))
                    price = int(entry.get("price", 0))
                    shop_seen[(iid, price)].append(loc_label)
            # Card shop (左慈)
            if card_shop60.is_card_shop(npc_ctx):
                loc_label = f"{mname}({mid})·{npc.get('name','')}(镶嵌卡店)"
                for cid in getattr(card_shop60, "CARD_STOCK_IDS", ()):
                    shop_seen[(int(cid), 1_000_000)].append(loc_label)

    for (iid, price), locs in sorted(shop_seen.items()):
        uniq_locs = list(dict.fromkeys(locs))
        loc_text = ", ".join(uniq_locs[:4]) + (f" 等{len(uniq_locs)}处" if len(uniq_locs) > 4 else "")
        ds_rows.append((
            iid, "npc_shop", "gold_shop", uniq_locs[0], loc_text,
            resources60.format_money(price), 1, 1, "", "NPC商店直接金币购买"
        ))

    # 3c. Caiyu Mall (rack_shop60 fixed + rotating fashion pool)
    for g_idx, g_name in enumerate(rack_shop60.GROUP_NAMES):
        if g_idx == 0:
            continue
        try:
            rows = rack_shop60.native_stock(g_idx)
        except Exception:
            rows = ()
        for r in rows:
            iid = transmog60.canonical_grant_id(int(r["id"]))
            price = int(r.get("discount_price") or r.get("price") or 0)
            ds_rows.append((
                iid, "caiyu_mall", f"group_{g_idx}_{g_name}", f"彩玉商城·{g_name}栏",
                "随身货架/商城(10金币=1彩玉可兑)", f"{price}彩玉", 1, 1, "", ""
            ))
    # Rotating fashion pool items not in current snapshot
    fixed_mall_ids = {r[0] for r in ds_rows if r[1] == "caiyu_mall"}
    for iid in rack_shop60.fashion_pool():
        cid = transmog60.canonical_grant_id(int(iid))
        if cid not in fixed_mall_ids and int(iid) not in rack_shop60.DELIST_IDS:
            p = rack_shop60._priced(cid, rack_shop60.IMPORT_PRICE)
            ds_rows.append((
                cid, "caiyu_mall", "rotating_fashion_pool", "彩玉商城·变装轮换池(5分钟轮换)",
                "随身货架/商城", f"{p}彩玉", 1, 1, "", ""
            ))

    # 3d. Quests (quest_catalog60 + QUEST_DROPS)
    tasks_raw = npcs60.tasks()
    avail_rules = quest_catalog60.available_rules()
    for tid, rule in sorted(avail_rules.items()):
        tinfo = tasks_raw.get(tid, {})
        tname = tinfo.get("name") or f"任务{tid}"
        pubs = rule.get("publishers") or ()
        has_pub = len(pubs) > 0
        rew = rule.get("reward") or {}
        for item_rew in list(rew.get("items", ())) + list(rew.get("equipment", ())) + list(rew.get("choices", ())):
            iid = transmog60.canonical_grant_id(int(item_rew["id"]))
            if iid not in item_name_lookup:
                continue
            cnt = int(item_rew.get("count", 1))
            ds_rows.append((
                iid, "quest", "quest_reward", f"任务#{tid}《{tname}》",
                f"发布NPC数:{len(pubs)}", f"×{cnt}", 1, int(has_pub),
                "" if has_pub else "任务无可用发布NPC", ""
            ))
        for ag in list(rule.get("accept_grants", ())) + list(rule.get("accept_gifts", ())) + list(rule.get("step_gifts", ())):
            if isinstance(ag, dict) and "id" in ag:
                iid = transmog60.canonical_grant_id(int(ag["id"]))
                ds_rows.append((
                    iid, "quest", "quest_accept_grant", f"任务#{tid}《{tname}》接取发放",
                    f"发布NPC数:{len(pubs)}", f"×{ag.get('count',1)}", 1, int(has_pub), "", ""
                ))
    for (tid, mid, mtpl), qitems in quests60.QUEST_DROPS.items():
        mname = map_info_by_id.get(mid, ("", f"Map{mid}"))[1]
        for qi in qitems:
            ds_rows.append((
                int(qi), "quest", "quest_drop", f"任务#{tid}专属掉落(怪#{mtpl})",
                f"{mname}({mid})", "任务进行中100%", 1, 1, "", "仅任务目标未满时掉"
            ))

    # 3e. Event Dungeons, Tianmo Jie, Hunt Order, Spirit NPC Gold Buys, Testing Officer
    for mid, cfg in event_dungeons60.RUNS.items():
        rew = cfg["reward"]
        for iid, cnt in rew.get("items", ()):
            ds_rows.append((int(iid), "dungeon_reward", "event_dungeon_clear", cfg["title"], f"{cfg['title']}({mid})", f"通关必得×{cnt}", 0, 1, "", ""))
        for biid in rew.get("bonus", ()):
            ds_rows.append((int(biid), "dungeon_reward", "event_dungeon_bonus", cfg["title"], f"{cfg['title']}({mid})", f"通关随机1/{len(rew['bonus'])}", 0, 1, "", ""))

    ds_rows.append((26626, "dungeon_reward", "tianmo_jie", "天魔劫击杀天魔大军", "天魔劫(34200/35200)", "100%/只", 0, 1, "", "天魔徽记"))
    for iid, label in ((10477, "天魔劫结算(<60级)"), (10478, "天魔劫结算(>=60级)"), (11621, "极限天魔劫100关通关")):
        ds_rows.append((iid, "dungeon_reward", "tianmo_jie_settle", label, "天魔劫(34200/35200)", "结算必得", 0, 1, "", ""))

    ds_rows.append((hunt_order60.BACKPACK_ID, "world_boss", "hunt_order", "怪物猎杀令世界BOSS", "整点刷新/世界BOSS", "25~30个/次", 0, 1, "", ""))
    for r_id in hunt_order60.RANDOM_REWARDS:
        ds_rows.append((int(r_id), "world_boss", "hunt_order_random", "怪物猎杀令五选二奖励", "世界BOSS", "40%/次", 0, 1, "", ""))
    for c_id in hunt_order60.rare_costume_ids():
        ds_rows.append((int(c_id), "world_boss", "hunt_order_costume", "怪物猎杀令稀有变装池", "世界BOSS", "随机掉落", 0, 1, "", ""))

    for npc_name, (sp_id, _ess, _r, _w, gold) in spirit_workshops60.SPIRITS.items():
        if gold is not None:
            ds_rows.append((int(sp_id), "npc_service", "spirit_buy", npc_name, "龙城灵魄仙子", f"{gold}金币", 1, 1, "", "直接金币购买未解封部位灵"))
    ds_rows.append((22350, "npc_service", "shoe_spirit_buy", "鞋灵仙子", "龙城鞋灵仙子", "1金币", 1, 1, "", "直接金币购买鞋魂"))

    for _prof, cname, gifts in testing_npc60_careers():
        for gi in gifts:
            ds_rows.append((int(gi), "npc_service", "testing_officer_gift", f"测试专员转职{cname}", "桃源村/主城测试专员", "免费赠品", 0, 1, "", ""))

    cur.executemany("""
        INSERT INTO direct_sources
        (item_id, channel, subchannel, source_ref, location, prob_or_price, raw_exists, live_obtainable, block_reason, notes)
        VALUES (?,?,?,?,?,?,?,?,?,?)
    """, ds_rows)
    print(f"      Inserted {len(ds_rows)} direct source records.")

    # 4. Recipes, Upgrades, Unpacks, Exchanges, Splits
    print("[4/7] Indexing all recipes, workshop upgrades (mode 6 & 20), splits, packs, and NPC exchanges...")
    rec_rows = []
    inp_rows = []

    # Check which craft skills are learnable in-game without GM
    learnable_craft_skills = {11001, 11002, 11003, 11004}  # 巧匠 learning_skills

    # 4a. ov_combine (Furnace mode 0)
    for idx, r in enumerate(crafting60.recipes(0)):
        rid = f"combine:{idx}:{r['key']}:{r['result']}"
        res_id = int(r["result"])
        skill = int(r["skill"] or 0)
        prof = int(r["proficiency"] or 0)
        mats = [(int(m), int(c)) for m, c in r["materials"] if m and c > 0]
        valid = 1
        inv_reason = ""
        if res_id not in item_name_lookup:
            valid, inv_reason = 0, "产物ID不在客户端物品表"
        elif not mats:
            valid, inv_reason = 0, "配方无材料记录"
        elif skill and skill not in learnable_craft_skills:
            # Check if any class skill page has it
            valid, inv_reason = 0, f"所需生活技能{skill}不在巧匠可学列表(11001-11004)"
        rec_rows.append((
            rid, "furnace_combine", 0, res_id, int(r["quantity"]),
            int(r["cost"]), float(crafting60.probability(r["chance"]) * 100),
            skill, prof, 0, 0, valid, inv_reason,
            f"合成炉配方 key={r['key']}"
        ))
        for m_id, m_cnt in mats:
            inp_rows.append((rid, m_id, m_cnt, "material"))

    # 4b. Equipment Workshop Mode 6 (ov_armupd.bin + upgrade_choices)
    rules_m6 = equipment_workshops60.workshop_rules(6)
    m6_by_cat_grade = defaultdict(list)
    for rkey, raw in rules_m6.items():
        _, cat, low, high, grade, cost, chance = struct.unpack_from("<7I", raw)
        mats = [(m, c) for m, c in (struct.unpack_from("<II", raw, 28 + i * 8) for i in range(8)) if m and c > 0]
        m6_by_cat_grade[(cat, grade)].append((rkey, low, high, cost, chance, mats))

    for src_id in sorted(eq_defs.keys()):
        choices = sorted(equipment_workshops60.upgrade_choices(src_id))
        if not choices:
            continue
        meta = meta_cat.get(src_id, {})
        cat_grade = (meta.get("category"), meta.get("grade"))
        matching_rules = m6_by_cat_grade.get(cat_grade, [])
        for dst_id in choices:
            if not matching_rules:
                rid = f"armupd6_norule:{src_id}->{dst_id}"
                rec_rows.append((
                    rid, "workshop_upgrade_m6", 6, dst_id, 1, 0, 0.0, 0, 0, 0, 0,
                    0, f"ov_arm有升级目标,但ov_armupd.bin无匹配(category={cat_grade[0]},grade={cat_grade[1]})的规则",
                    f"源装备 {src_id}({item_name_lookup.get(src_id,'')})"
                ))
                inp_rows.append((rid, src_id, 1, "base_equipment"))
            else:
                for rkey, low, high, cost, chance, mats in matching_rules:
                    rid = f"armupd6:{rkey}:{src_id}->{dst_id}"
                    min_plus = (low + 54) // 55 if low > 0 else 0
                    max_plus = high // 55
                    valid = 1 if dst_id in eq_defs else 0
                    inv = "" if valid else "升级目标不在ov_arm装备表"
                    if valid and min_plus > max_plus:
                        valid, inv = 0, f"加工分数区间[{low},{high}]无法由plus*55命中"
                    rec_rows.append((
                        rid, "workshop_upgrade_m6", 6, dst_id, 1,
                        int(cost), float(crafting60.probability(chance) * 100),
                        0, 0, min_plus, max_plus, valid, inv,
                        f"巧匠升级(mode=6,rule={rkey}) 需+{min_plus}~+{max_plus}"
                    ))
                    inp_rows.append((rid, src_id, 1, "base_equipment"))
                    for m_id, m_cnt in mats:
                        inp_rows.append((rid, int(m_id), int(m_cnt), "material"))

    # 4c. Equipment Workshop Mode 20 (ov_newarmupd.bin)
    rules_m20 = equipment_workshops60.workshop_rules(20)
    for rkey, raw in sorted(rules_m20.items()):
        _, _, src_id, dst_id, low, high, grade, cost, chance = struct.unpack_from("<9I", raw)
        mats = [(m, c) for m, c in (struct.unpack_from("<II", raw, 36 + i * 8) for i in range(8)) if m and c > 0]
        min_plus = (low + 54) // 55 if low > 0 else 0
        max_plus = high // 55
        meta = meta_cat.get(src_id, {})
        valid = 1
        inv = ""
        if src_id not in eq_defs or dst_id not in eq_defs:
            valid, inv = 0, "源或目标装备不在ov_arm"
        elif meta.get("grade") != grade:
            valid, inv = 0, f"源装备grade={meta.get('grade')}与配方grade={grade}不符"
        elif min_plus > max_plus:
            valid, inv = 0, f"加工分数区间[{low},{high}]无法由plus*55命中"
        # Note: Check if any NPC opens mode 20! Let's annotate in notes!
        rid = f"newarmupd20:{rkey}:{src_id}->{dst_id}"
        rec_rows.append((
            rid, "workshop_upgrade_m20", 20, int(dst_id), 1,
            int(cost), float(crafting60.probability(chance) * 100),
            0, 0, min_plus, max_plus, valid, inv,
            f"新工坊升级(mode=20,rule={rkey}) 需+{min_plus}~+{max_plus}"
        ))
        inp_rows.append((rid, int(src_id), 1, "base_equipment"))
        for m_id, m_cnt in mats:
            inp_rows.append((rid, int(m_id), int(m_cnt), "material"))

    # 4d. Equipment Split / Disassembly (ov_armsplit.bin, mode 14)
    # Group natural-affix-eligible equipment by (proc_category, proc_grade)
    elig_gear_by_cg = defaultdict(list)
    for eid in eq_defs:
        if not equipment_affixes60.exclusion_reason(eid):
            m = meta_cat.get(eid, {})
            elig_gear_by_cg[(m.get("category"), m.get("grade"))].append(eid)

    for idx, raw in enumerate(resources60.table("ov_armsplit.bin", 68)):
        cat, grade, cost, low_sc, high_sc = struct.unpack_from("<5I", raw, 0)
        cands = elig_gear_by_cg.get((cat, grade), [])
        for off in range(20, 50, 6):
            out_id, cnt, ch = struct.unpack_from("<IBB", raw, off)
            if out_id and cnt > 0 and ch > 0:
                rid = f"armsplit:{idx}:{cat}_{grade}->{out_id}@{off}"
                valid = 1 if cands else 0
                inv = "" if valid else f"无带天然附加属性的(cat={cat},grade={grade})装备可拆解"
                rec_rows.append((
                    rid, "workshop_split", 14, int(out_id), int(cnt),
                    int(cost), float(crafting60.probability(ch) * 100),
                    0, 0, 0, 0, valid, inv,
                    f"巧匠拆解(cat={cat},grade={grade},score={low_sc}~{high_sc},候选装备{len(cands)}件)"
                ))
                # Any ONE reachable candidate gear in cands suffices, so we'll model representative inputs or special split group!
                for ceid in cands[:10]:
                    inp_rows.append((rid, int(ceid), 1, "any_one_split_gear"))

    # 4e. Packs, Chests, Consumable Unpacks & Stack Converts
    # Dungeon chests
    for cid, spec in dungeon_chests60.CHESTS.items():
        tot_w = sum(w for _, _, w in spec["pool"])
        for inner_id, cnt, w in spec["pool"]:
            rid = f"chest:{cid}->{inner_id}"
            rec_rows.append((rid, "open_chest", 0, int(inner_id), int(cnt), 0, w * 100.0 / tot_w, 0, 0, 0, 0, 1, "", "双击开启副本宝箱"))
            inp_rows.append((rid, int(cid), 1, "pack"))

    # Artifact packs (25352, 25354)
    for m_id, cnt in artifact_pack60.REFINE_CONTENTS:
        rid = f"pack:25354->{m_id}"
        rec_rows.append((rid, "open_pack", 0, int(m_id), int(cnt), 0, 100.0, 0, 0, 0, 0, 1, "", "名器炼化礼包"))
        inp_rows.append((rid, 25354, 1, "pack"))
    art_weps = artifact_pack60.artifact_weapons()
    for wid in art_weps:
        rid = f"pack:25352->{wid}"
        rec_rows.append((rid, "open_pack", 0, int(wid), 1, 0, 100.0 / max(1, len(art_weps)), 0, 0, 0, 0, 1, "", "二星名器之魂礼包随机开出"))
        inp_rows.append((rid, 25352, 1, "pack"))

    # Merchant packs (60603 Wuxing talismans, 60610 Perfect Badges)
    for tid in merchant_packs60.WUXING_TALISMAN_IDS:
        rid = f"pack:60603->{tid}"
        rec_rows.append((rid, "open_pack", 0, int(tid), 1, 0, 100.0, 0, 0, 0, 0, 1, "", "五行法宝礼包必得全套5件"))
        inp_rows.append((rid, 60603, 1, "pack"))

    badge_pack_ids = set()
    for prof_name in ("战士", "剑客", "刺客", "药师", "术士"):
        for part_idx in range(6):
            picked = badge_pack60.perfect_badge(part_idx, prof_name)
            if picked:
                badge_pack_ids.add((picked[0], prof_name, part_idx))
    by_bid = defaultdict(list)
    for bid, pname, pidx in badge_pack_ids:
        by_bid[bid].append(pname)
    for bid, pnames in sorted(by_bid.items()):
        rid = f"pack:60610->{bid}"
        rec_rows.append((rid, "open_pack", 0, int(bid), 1, 0, 100.0, 0, 0, 0, 0, 1, "", f"至尊徽章礼包(满7孔满值,职业:{'/'.join(pnames)})"))
        inp_rows.append((rid, 60610, 1, "pack"))

    # Qianhuan boxes
    qh_pool = qianhuan_pack60.pool()
    for box_id, (qlv, qslot) in qianhuan_pack60.boxes().items():
        cands = qh_pool.get((qslot, qlv), ())
        for qid in cands:
            rid = f"qhbox:{box_id}->{qid}"
            rec_rows.append((rid, "open_pack", 0, int(qid), 1, 0, 100.0 / max(1, len(cands)), 0, 0, 0, 0, 1, "", f"双击开启{item_name_lookup.get(box_id,'千幻匣')}"))
            inp_rows.append((rid, int(box_id), 1, "pack"))

    # 26814 幻想成真 rainbow pool
    huanxiang_pool = ((26797, 20), (26841, 20), (26819, 15), (27118, 10), (11888, 10),
                      (11883, 10), (3289, 8), (11592, 5), (26412, 4), (26413, 4), (27452, 4))
    hx_tot = sum(w for _, w in huanxiang_pool)
    for inner_id, w in huanxiang_pool:
        rid = f"pack:26814->{inner_id}"
        rec_rows.append((rid, "open_pack", 0, int(inner_id), 1, 0, w * 100.0 / hx_tot, 0, 0, 0, 0, 1, "", "双击使用幻想成真(26814)"))
        inp_rows.append((rid, 26814, 1, "pack"))

    # Generic ov_desc regex unpacker & stack_convert_recipe (matches game60.py L4064-4093)
    unpack_re = re.compile(r"可以获得(\d+)个(.+?)(?:，|,|。)")
    for iid, entry in item_cat.items():
        desc = entry.get("description") or ""
        m = unpack_re.search(desc)
        if m:
            cnt, tname = int(m.group(1)), m.group(2).strip()
            found = quest_catalog60.catalog_entries(tname) if cnt > 0 else []
            if len(found) == 1:
                inner_id = int(found[0][1])
                rid = f"desc_unpack:{iid}->{inner_id}"
                rec_rows.append((rid, "desc_unpack", 0, inner_id, cnt, 0, 100.0, 0, 0, 0, 0, 1, "", f"双击拆包({entry.get('name','')})"))
                inp_rows.append((rid, int(iid), 1, "pack"))
        conv = transmog60.stack_convert_recipe(desc, entry.get("name", ""))
        if conv:
            dest_id, need = int(conv[0]), int(conv[1])
            rid = f"stack_conv:{iid}->{dest_id}"
            rec_rows.append((rid, "stack_convert", 0, dest_id, 1, 0, 100.0, 0, 0, 0, 0, 1, "", f"{need}个双击合成"))
            inp_rows.append((rid, int(iid), need, "material"))

    # 4f. NPC Special Exchanges (Wing exchanges, Observed NPCs, City Clerks, Tianmo Badges, Spirit Workshops, Card Change)
    for key, wrec in wing_exchanges60.RECIPES.items():
        rid = f"wing_ex:{key}"
        rec_rows.append((rid, "npc_exchange", 0, int(wrec["result"]), 1, 0, 100.0, 0, 0, int(wrec["plus"]), 15, 1, "", f"幻翼域/雕花使者:{wrec['label']}"))
        inp_rows.append((rid, int(wrec["source"]), int(wrec["count"]), "base_equipment" if wrec.get("source_kind") != "item" else "material"))
        for m_id, m_cnt in wrec["materials"]:
            inp_rows.append((rid, int(m_id), int(m_cnt), "material"))

    for f_id, f_qty, flabel in observed_npcs60.RECIPES:
        rid = f"obs_wing:{f_id}->20595"
        rec_rows.append((rid, "npc_exchange", 0, 20595, 1, 0, 100.0, 0, 0, 0, 0, 1, "", f"幻翼域使者:{flabel}"))
        inp_rows.append((rid, int(f_id), int(f_qty), "material"))

    for clerk in city_clerks60.CLERKS:
        for idx, crec in enumerate(clerk.get("recipes") or ()):
            rid = f"clerk:{clerk['key']}:{idx}"
            rec_rows.append((rid, "npc_exchange", 0, int(crec["give"]), int(crec["give_count"]), 0, 100.0, 0, 0, 0, 0, 1, "", f"{clerk['names'][0]}:{crec['label']}"))
            inp_rows.append((rid, int(crec["need"]), int(crec["need_count"]), "material"))

    for idx, trec in enumerate(tianmo_jie60.BADGE_RECIPES):
        targets = [trec["give"]] if trec["give"] else [tianmo_jie60.GIFT_LOW, tianmo_jie60.GIFT_HIGH]
        for tg in targets:
            rid = f"tianmo_ex:{idx}->{tg}"
            rec_rows.append((rid, "npc_exchange", 0, int(tg), int(trec["count"]), 0, 100.0, 0, 0, 0, 0, 1, "", f"天魔劫使者:{trec['label']}"))
            inp_rows.append((rid, tianmo_jie60.BADGE, int(trec["badge"]), "material"))

    for src_r, dst_r, fam in spirit_workshops60.rune_recipes():
        rid = f"rune:{src_r}->{dst_r}"
        rec_rows.append((rid, "npc_exchange", 0, int(dst_r), 1, 0, 100.0, 0, 0, 0, 0, 1, "", "技能符文合成大师:5合1"))
        inp_rows.append((rid, int(src_r), 5, "material"))

    for ess_id in [v[1] for v in spirit_workshops60.SPIRITS.values()] + [27118]:
        rid = f"essence:36382->{ess_id}"
        rec_rows.append((rid, "npc_exchange", 0, int(ess_id), 1, 0, 100.0, 0, 0, 0, 0, 1, "", "灵魄仙子:元神之母兑换"))
        inp_rows.append((rid, 36382, 1, "material"))

    for old_c, new_c in crafting60.card_changes().items():
        rid = f"cardchange:{old_c}->{new_c}"
        rec_rows.append((rid, "card_change", 17, int(new_c), 1, 0, 100.0, 0, 0, 0, 0, 1, "", "巧匠兑换卡片(mode=17)"))
        inp_rows.append((rid, int(old_c), 1, "material"))

    cur.executemany("INSERT OR REPLACE INTO recipes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rec_rows)
    cur.executemany("INSERT INTO recipe_inputs VALUES (?,?,?,?)", inp_rows)
    print(f"      Indexed {len(rec_rows)} recipes/upgrades/packs and {len(inp_rows)} input edges.")

    # Check if mode 20 is actually reachable from any NPC menu in server/*.py!
    # Wait: Earlier in crafting60.py L1138: craftsman entries only had 17, 14, 15, 6, 18! Let's check if ANY NPC sets mode=20!
    m20_npc_exists = False
    for pyf in SRV.glob("*60.py"):
        if pyf.name.startswith(("test_", "_")):
            continue
        txt = pyf.read_text(encoding="utf-8", errors="replace")
        if re.search(r"['\"]mode['\"]\s*\]\s*=\s*20\b|craft_open_packet\(\s*20\s*\)", txt):
            m20_npc_exists = True
            break
    print(f"      [Audit Check] Is workshop mode 20 (ov_newarmupd) opened by any NPC in server code? -> {m20_npc_exists}")
    if not m20_npc_exists:
        cur.execute("""
            UPDATE recipes
            SET rule_valid = 0,
                invalid_reason = CASE WHEN invalid_reason = '' THEN '服务端无任何NPC菜单入口开启mode=20(新工坊升级窗)' ELSE invalid_reason || '; 且无NPC开启mode=20' END
            WHERE system = 'workshop_upgrade_m20'
        """)

    # 5. GM Kits
    print("[5/7] Indexing GM console test kits...")
    gm_rows = []
    gm_kit_map = defaultdict(list)
    for kit in console60.test_kits():
        for m in kit["members"]:
            gm_rows.append((kit["key"], kit["name"], int(m["id"]), int(m["count"]), str(m.get("note", ""))))
            gm_kit_map[int(m["id"])].append(kit["name"])
    cur.executemany("INSERT INTO gm_kits VALUES (?,?,?,?,?)", gm_rows)

    # 6. Fixed-Point Reachability & Proficiency Closure!
    print("[6/7] Computing fixed-point reachability closure (including craft skill proficiency ladder!)...")
    reachable = {}  # item_id -> (depth, channel, summary)

    # Seed depth 0 from live_obtainable = 1 direct_sources
    CHANNEL_PRIORITY = {
        "npc_shop": 1,
        "npc_service": 2,
        "caiyu_mall": 3,
        "quest": 4,
        "dungeon_reward": 5,
        "world_boss": 6,
        "monster_drop": 7,
    }
    cur.execute("""
        SELECT item_id, channel, subchannel, source_ref, location, prob_or_price
        FROM direct_sources
        WHERE live_obtainable = 1
    """)
    by_item_ds = defaultdict(list)
    for iid, ch, subch, sref, loc, pop in cur.fetchall():
        by_item_ds[int(iid)].append((CHANNEL_PRIORITY.get(ch, 99), ch, subch, sref, loc, pop))

    for iid, cands in by_item_ds.items():
        cands.sort(key=lambda x: x[0])
        _, ch, subch, sref, loc, pop = cands[0]
        reachable[iid] = (0, ch, f"[{ch}/{subch}] {loc} ({pop}) — {sref[:80]}")

    # Build in-memory recipe graph for fast fixed-point iteration
    cur.execute("SELECT recipe_id, system, result_id, req_skill, req_proficiency, rule_valid, invalid_reason, notes, chance, min_plus FROM recipes")
    all_recs = cur.fetchall()
    cur.execute("SELECT recipe_id, input_id, input_qty, input_role FROM recipe_inputs")
    rec_inputs_map = defaultdict(list)
    for rid, in_id, in_qty, in_role in cur.fetchall():
        rec_inputs_map[rid].append((int(in_id), int(in_qty), in_role))

    # Also track max reachable proficiency per life skill!
    # Initially a player learns 11001..11004 at proficiency 0.
    # Whenever a combine recipe with skill S, req_proficiency <= max_prof[S], and gain > 0 becomes reachable,
    # max_prof[S] advances to that recipe's cap (raw[18..20] or 14400)!
    combine_gain_cap = {}
    for idx, r in enumerate(crafting60.recipes(0)):
        rid = f"combine:{idx}:{r['key']}:{r['result']}"
        cap = struct.unpack_from("<h", r["raw"], 18)[0] or 14400
        combine_gain_cap[rid] = (int(r["gain"]), int(cap))

    max_skill_prof = {s: 0 for s in learnable_craft_skills}

    changed = True
    iteration = 0
    while changed:
        changed = False
        iteration += 1
        for rid, sys_name, res_id, req_sk, req_prof, r_valid, _inv, notes, chance, min_plus in all_recs:
            if not r_valid or chance <= 0:
                continue
            res_id = int(res_id)
            req_sk = int(req_sk or 0)
            req_prof = int(req_prof or 0)
            if req_sk != 0:
                if req_sk not in max_skill_prof or max_skill_prof[req_sk] < req_prof:
                    continue
            inputs = rec_inputs_map.get(rid, [])
            if not inputs:
                continue
            if sys_name == "workshop_split":
                # Any ONE candidate gear with natural affix suffices
                avail_in = [in_id for in_id, _, _ in inputs if in_id in reachable]
                if not avail_in:
                    continue
                d = min(reachable[i][0] for i in avail_in) + 1
                in_desc = f"{item_name_lookup.get(avail_in[0],'')}(#{avail_in[0]})"
            else:
                if not all(in_id in reachable for in_id, _, _ in inputs):
                    continue
                d = max(reachable[in_id][0] for in_id, _, _ in inputs) + 1
                in_desc = " + ".join(f"{item_name_lookup.get(i,str(i))}(#{i})×{q}" for i, q, _ in inputs[:4])
                if len(inputs) > 4:
                    in_desc += f" 等{len(inputs)}项"

            # Advance proficiency if applicable
            if sys_name == "furnace_combine" and req_sk in max_skill_prof:
                gain, cap = combine_gain_cap.get(rid, (0, 0))
                if gain > 0 and cap > max_skill_prof[req_sk]:
                    max_skill_prof[req_sk] = cap
                    changed = True

            if res_id not in reachable or d < reachable[res_id][0]:
                plus_tag = f"(需+{min_plus})" if min_plus > 0 else ""
                reachable[res_id] = (d, sys_name, f"[{sys_name}{plus_tag}] 由 {in_desc} -> {notes}")
                changed = True

    print(f"      Fixed-point converged in {iteration} iterations! Reachable items: {len(reachable)} / {len(all_ids)}")
    print(f"      Max reachable craft proficiencies: {max_skill_prof}")

    # 7. Diagnose every unreachable item (blocked drop? missing materials? missing upgrade rule? GM-only? client-only?)
    print("[7/7] Diagnosing unreachable items and writing reachability table...")
    cur.execute("SELECT item_id, subchannel, block_reason, source_ref FROM direct_sources WHERE live_obtainable = 0")
    blocked_ds_by_item = defaultdict(list)
    for iid, subch, breason, sref in cur.fetchall():
        blocked_ds_by_item[int(iid)].append((subch, breason, sref))

    recs_by_result = defaultdict(list)
    for row in all_recs:
        recs_by_result[int(row[2])].append(row)

    # Helper: recursive root missing materials for an item
    memo_roots = {}
    def find_missing_roots(target_id: int, visited: frozenset = frozenset()) -> set[int]:
        if target_id in reachable:
            return set()
        if target_id in memo_roots:
            return memo_roots[target_id]
        if target_id in visited:
            return {target_id}
        cand_recs = [r for r in recs_by_result.get(target_id, ()) if r[5] == 1]  # rule_valid == 1
        if not cand_recs:
            return {target_id}
        best_roots = None
        nv = visited | {target_id}
        for r in cand_recs:
            rid = r[0]
            roots = set()
            for in_id, _, _ in rec_inputs_map.get(rid, ()):
                if in_id not in reachable:
                    roots |= find_missing_roots(in_id, nv)
            if best_roots is None or len(roots) < len(best_roots):
                best_roots = roots
        res = best_roots if best_roots is not None else {target_id}
        if not visited:
            memo_roots[target_id] = res
        return res

    reach_rows_db = []
    for iid in all_ids:
        gm_names = gm_kit_map.get(iid, [])
        gm_suffix = f" [GM套装可发: {', '.join(gm_names)}]" if gm_names else ""
        if iid in reachable:
            d, ch, summ = reachable[iid]
            status = "DIRECT" if d == 0 else "CRAFT_OR_UPGRADE"
            reach_rows_db.append((iid, 1, status, d, ch, summ, "", "", "真·实装(可正常获取)" + gm_suffix))
        else:
            cand_recs = recs_by_result.get(iid, [])
            valid_recs = [r for r in cand_recs if r[5] == 1]
            invalid_recs = [r for r in cand_recs if r[5] == 0]
            b_ds = blocked_ds_by_item.get(iid, [])

            if valid_recs:
                # Check if blocked by skill proficiency or missing materials
                roots = sorted(find_missing_roots(iid))
                r_ids_str = ",".join(str(x) for x in roots)
                r_names_str = ", ".join(f"{item_name_lookup.get(x,str(x))}(#{x})" for x in roots[:8])
                # Also check if any root has a blocked drop!
                root_notes = []
                for x in roots[:5]:
                    if x in blocked_ds_by_item:
                        reasons = sorted({br for _, br, _ in blocked_ds_by_item[x] if br})
                        root_notes.append(f"{item_name_lookup.get(x,str(x))}(#{x}):{'/'.join(reasons)[:60]}")
                    else:
                        root_notes.append(f"{item_name_lookup.get(x,str(x))}(#{x}):服务端0来源")
                if not roots:
                    # Must be skill proficiency block!
                    sk_blocks = [f"需技能{r[3]}熟练度{r[4]}(当前可达上限{max_skill_prof.get(r[3],0)})" for r in valid_recs]
                    status = "SEMI_SKILL_BLOCKED"
                    diag = f"半实装(生活技能熟练度断层): {'; '.join(sk_blocks)}" + gm_suffix
                else:
                    status = "SEMI_MISSING_MATS"
                    diag = f"半实装(有配方/升级链,但缺底层材料/前置件): {'; '.join(root_notes)}" + gm_suffix
                reach_rows_db.append((iid, 0, status, -1, valid_recs[0][1], valid_recs[0][7], r_ids_str, r_names_str, diag))
            elif b_ds or invalid_recs:
                reasons = []
                for subch, br, _ in b_ds[:3]:
                    reasons.append(f"掉落[{subch}]被拦:{br}")
                for r in invalid_recs[:2]:
                    reasons.append(f"升级[{r[1]}]无效:{r[6]}")
                status = "BLOCKED_RUNTIME"
                diag = "表内残留但服务端运行时拦截: " + " | ".join(reasons) + gm_suffix
                reach_rows_db.append((iid, 0, status, -1, "", "", "", "", diag))
            else:
                status = "GM_KIT_ONLY" if gm_names else "CLIENT_DEAD"
                diag = (f"仅GM测试套装发放({', '.join(gm_names)})" if gm_names else "纯客户端废案(服务端掉落/商店/商城/任务/合成/工坊全0引用)")
                reach_rows_db.append((iid, 0, status, -1, "", "", "", "", diag))

    cur.executemany("INSERT INTO reachability VALUES (?,?,?,?,?,?,?,?,?)", reach_rows_db)
    conn.commit()

    # Summary stats
    cur.execute("SELECT status, COUNT(*) FROM reachability GROUP BY status ORDER BY COUNT(*) DESC")
    print("\n=== Reachability Summary (All Items + Equipment) ===")
    for st, cnt in cur.fetchall():
        print(f"  {st:22s}: {cnt:6d}")

    cur.execute("""
        SELECT r.status, COUNT(*)
        FROM reachability r JOIN items i ON i.id = r.item_id
        WHERE i.kind = 'equipment'
        GROUP BY r.status ORDER BY COUNT(*) DESC
    """)
    print("\n=== Reachability Summary (ov_arm Equipment Only) ===")
    for st, cnt in cur.fetchall():
        print(f"  {st:22s}: {cnt:6d}")

    conn.close()
    print(f"\nDone in {time.time() - t0:.2f}s -> {DB_PATH}")


def testing_npc60_careers():
    import testing_npc60
    return testing_npc60.CAREERS


if __name__ == "__main__":
    main()
