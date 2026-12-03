# -*- coding: utf-8 -*-
r"""Fast read-only CLI query tool over ffo_geartree.db.

Usage examples:
  D:\FFO-Rebirth\runtime\python.exe -B query_gear.py item 15011 15012 32517
  D:\FFO-Rebirth\runtime\python.exe -B query_gear.py search 醉月
  D:\FFO-Rebirth\runtime\python.exe -B query_gear.py set 剑客
  D:\FFO-Rebirth\runtime\python.exe -B query_gear.py tree 15011
  D:\FFO-Rebirth\runtime\python.exe -B query_gear.py sql "SELECT id, name, req_level FROM items LIMIT 10"
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DB_PATH = Path(__file__).resolve().parent.parent / "ffo_geartree.db"


def connect_ro() -> sqlite3.Connection:
    uri = f"file:{DB_PATH.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def cmd_item(conn: sqlite3.Connection, ids: list[int]):
    for iid in ids:
        row = conn.execute("""
            SELECT i.*, r.reachable, r.status, r.depth, r.best_channel, r.best_summary,
                   r.missing_root_ids, r.missing_root_names, r.diagnosis
            FROM items i LEFT JOIN reachability r ON r.item_id = i.id
            WHERE i.id = ?
        """, (iid,)).fetchone()
        if not row:
            print(f"=== Item #{iid}: NOT FOUND in DB ===")
            continue
        print(f"============================================================")
        print(f"#{row['id']} 【{row['name']}】 ({row['kind']} / {row['part']} / slot={row['slot']})")
        print(f"  需求等级: {row['req_level']} | 职业(官/现): {row['official_prof'] or '通用'} / {row['live_prof'] or '通用'} | 性别: {row['gender']}")
        print(f"  加工(cat/grade/max+): {row['proc_category']}/{row['proc_grade']}/+{row['max_plus']} | 孔(天生/上限): {row['born_holes']}/{row['max_holes']}")
        print(f"  掉落分档: band={row['drop_band']} weight={row['drop_weight']} white_blocked={row['white_drop_blocked']}")
        if row["set_names"]:
            print(f"  所属套装: {row['set_names']} ({row['set_ids']})")
        if row["base_stats_json"] and row["base_stats_json"] != "{}":
            print(f"  基础属性: {row['base_stats_json']}")
        if row["sockets_json"] and row["sockets_json"] != "[]":
            print(f"  天生孔卡: {row['sockets_json']}")
        print(f"  ▶ 可达状态: [{row['status']}] reachable={row['reachable']} depth={row['depth']}")
        if row["best_summary"]:
            print(f"  ▶ 最优路径: {row['best_summary']}")
        print(f"  ▶ 诊断结论: {row['diagnosis']}")
        if row["missing_root_names"]:
            print(f"  ▶ 缺失根材料: {row['missing_root_names']}")

        ds = conn.execute("""
            SELECT channel, subchannel, live_obtainable, prob_or_price, location, source_ref, block_reason
            FROM direct_sources WHERE item_id = ? ORDER BY live_obtainable DESC, id ASC
        """, (iid,)).fetchall()
        if ds:
            print(f"  [直接来源记录 ({len(ds)}条)]:")
            for d in ds[:12]:
                tag = "✅实装" if d["live_obtainable"] else "❌被拦"
                br = f" | 原因: {d['block_reason']}" if d["block_reason"] else ""
                print(f"    {tag} [{d['channel']}/{d['subchannel']}] {d['prob_or_price']} @ {d['location']} — {d['source_ref']}{br}")

        recs_out = conn.execute("""
            SELECT * FROM recipes WHERE result_id = ?
        """, (iid,)).fetchall()
        if recs_out:
            print(f"  [产出此物品的配方/升级 ({len(recs_out)}条)]:")
            for rc in recs_out[:10]:
                ins = conn.execute("""
                    SELECT ri.input_id, ri.input_qty, ri.input_role, i.name, r.status
                    FROM recipe_inputs ri
                    LEFT JOIN items i ON i.id = ri.input_id
                    LEFT JOIN reachability r ON r.item_id = ri.input_id
                    WHERE ri.recipe_id = ?
                """, (rc["recipe_id"],)).fetchall()
                in_str = " + ".join(f"{x['name'] or x['input_id']}(#{x['input_id']},×{x['input_qty']},{x['status']})" for x in ins[:8])
                vtag = "有效" if rc["rule_valid"] else f"无效({rc['invalid_reason']})"
                print(f"    - [{rc['system']}] {vtag} 成功率={rc['chance']}% 费用={rc['cost']} 技能={rc['req_skill']}/{rc['req_proficiency']} 需+{rc['min_plus']}~+{rc['max_plus']} | 输入: {in_str}")

        recs_in = conn.execute("""
            SELECT rc.recipe_id, rc.system, rc.result_id, i.name AS res_name, rc.rule_valid, rc.invalid_reason, rc.min_plus
            FROM recipe_inputs ri
            JOIN recipes rc ON rc.recipe_id = ri.recipe_id
            LEFT JOIN items i ON i.id = rc.result_id
            WHERE ri.input_id = ?
        """, (iid,)).fetchall()
        if recs_in:
            print(f"  [作为材料/基底可升级/合成 ({len(recs_in)}条)]:")
            for rc in recs_in[:15]:
                vtag = "规则有效" if rc["rule_valid"] else f"规则无效:{rc['invalid_reason']}"
                print(f"    -> #{rc['result_id']} {rc['res_name']} [{rc['system']} +{rc['min_plus']}] ({vtag})")


def cmd_search(conn: sqlite3.Connection, kw: str):
    rows = conn.execute("""
        SELECT i.id, i.name, i.kind, i.part, i.req_level, i.official_prof, r.status, r.best_channel, r.diagnosis
        FROM items i LEFT JOIN reachability r ON r.item_id = i.id
        WHERE i.name LIKE ? OR i.set_names LIKE ?
        ORDER BY i.req_level DESC, i.id ASC LIMIT 120
    """, (f"%{kw}%", f"%{kw}%")).fetchall()
    for r in rows:
        print(f"#{r['id']:<6d} Lv{r['req_level']:<3d} [{r['part']:<6s}] {r['name']:<20s} 职:{(r['official_prof'] or '-'):<12s} | {r['status']:<18s} | {r['diagnosis'][:70]}")


def cmd_sql(conn: sqlite3.Connection, query: str):
    rows = conn.execute(query).fetchall()
    if not rows:
        print("(0 rows)")
        return
    keys = rows[0].keys()
    print("\t".join(keys))
    for r in rows:
        print("\t".join(str(r[k]) for k in keys))


def main():
    global DB_PATH
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(DB_PATH), help="Path to ffo_geartree.db")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_item = sub.add_parser("item")
    p_item.add_argument("ids", nargs="+", type=int)
    p_search = sub.add_parser("search")
    p_search.add_argument("keyword")
    p_sql = sub.add_parser("sql")
    p_sql.add_argument("query")
    args = parser.parse_args()

    DB_PATH = Path(args.db)
    conn = connect_ro()
    if args.cmd == "item":
        cmd_item(conn, args.ids)
    elif args.cmd == "search":
        cmd_search(conn, args.keyword)
    elif args.cmd == "sql":
        cmd_sql(conn, args.query)
    conn.close()


if __name__ == "__main__":
    main()
