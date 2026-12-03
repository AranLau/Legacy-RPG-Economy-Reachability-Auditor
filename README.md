# Legacy RPG Economy Reachability Auditor · FFO 6.0 装备树死锁取证录

> **一句话简介**：为什么拿大模型“肉身撞库”逆向老网游数值表会烧光你的 Token？以及当一个遗留系统经历“无服务端原表 + 脚本错位烤表 + 多窗口 AI 局部打补丁”后，如何用一个 **9.6 秒的只读 SQLite 不动点可达性闭包引擎（Fixed-Point Reachability Closure）** 对 `33,021` 个物品节点与 `52,686` 条配方边做全量法医尸检，一次性揪出所有隐式数学死锁。

> [!IMPORTANT]
> **版权与合规声明（Zero Proprietary Assets）**
> 本仓库**不包含**任何游戏客户端二进制文件（`.bin` / `.pkg`）、服务端源码、地图资源或受版权保护的原始数据表。仓库仅收录**静态图谱可达性审计工具代码、Schema 建模方法论与脱敏后的死锁取证案例分析**。

---

## 一、问题起源：为什么“肉身撞库”是 Token 焚化炉？

在面对缺乏文档的经典 MMORPG 离线重建端（以《QQ自由幻想 6.0》单机重制版为例：`11,895` 件装备、`33,021` 件物品、`18,200` 条合成配方、`4.6MB` 掉落表、`758` 条任务、`727` 张地图）时，如果直接让 Agent 对着原始文件反复提问“某件终局装备怎么拿”，会立刻撞上五堵墙：

1. **无 Schema 定长二进制**：`ov_arm.bin` 414 字节/行（需求等级藏在 `+139`），`ov_armupd.bin` 92 字节/行，`ov_newarmupd.bin` 100 字节/行。每次靠猜偏移写脚本，猜错一次重烧一轮上下文。
2. **多跳异构 Join 与命名空间碰撞**：判断一件装备能否获取，必须横跨 `装备表 → 部位/档位掉落池 → 怪物模板 → 地图刷怪表(.lst) → 副本波次脚本 → 合成/工坊升级表 → NPC 金币店 → 商城轮换池`。中间任意一层 ID 混用（例如 `32505` 在装备表是战士 102 面具，在怪物表是怪物模板），结论直接反转。
3. **证明“不存在”远比证明“存在”昂贵**：找到一条掉落只需命中一次；但要实锤某个高阶材料是“死胡同”，必须穷举并排除全部 **14 条服务端产出通道**。90% 的 Token 都烧在了重复的全表排除上。
4. **静态表撒谎，运行时拦截才是真凶**：`monster_drops.json` 里写着掉率 `6%` 甚至 `50%`，但服务端 Python 运行时在内存里挂了三道不落盘的过滤闸门（白装前缀剔除、`±15` 级等级窗、产地收口），导致静态扫描满屏假阳性。
5. **多窗口局部修补引发的“隐式死锁（Silent Deadlocks）”**：详见专文 [《四重隐式死锁尸检录》](docs/01_case_study_vibe_deadlocks.md)。

---

## 二、解法架构：9.6 秒只读 SQLite 图谱 + 不动点闭包 + 分域并发对账

我们不再每次重新读表，而是把 **“服务端真实运行时逻辑 + 全部静态资源表”** 一次性编译进单文件只读 SQLite 图谱（`ffo_geartree.db`），在图上跑完**不动点可达性闭包（含生活技能熟练度阶梯演进）**，再按职业与系统分派并行审计：

```mermaid
flowchart LR
    subgraph S["只读数据源 (--game-root, -B 零写入)"]
        A1["定长二进制 zipbin<br/>ov_arm / ov_combine / ov_armupd ..."]
        A2["静态配置表<br/>monster_drops / maps / rack60 ..."]
        A3["运行时内存规则<br/>_white_equipment / drop_level_ok / 分店补货"]
    end

    S --> B["tools/build_geartree_db.py<br/>(9.6s 构建 33,021 节点 / 52,686 配方边)"]
    B --> C[("ffo_geartree.db<br/>不动点可达性闭包")]

    C --> D1["DIRECT (1,246 装备)<br/>商店/商城/实装真掉"]
    C --> D2["CRAFT_OR_UPGRADE (664 装备)<br/>材料链与工坊规则全通"]
    C --> D3["SEMI_MISSING_MATS (683 装备)<br/>精确追溯缺失根材料 ID"]
    C --> D4["BLOCKED_RUNTIME (620 装备)<br/>白装过滤 / ±15级窗 / m20无NPC"]
    C --> D5["CLIENT_DEAD (8,674 装备)<br/>全渠道 0 引用客户端废案"]
```

### 全库 `ov_arm` 装备（11,895 件）尸检总览

| 可达性分类 (`status`) | 全部物品 (`33,021`) | 仅装备 (`11,895`) | 含义说明 |
|---|---:|---:|---|
| `DIRECT` | 3,771 | **1,246** | 零门槛直得：NPC 金币店、彩玉商城、任务奖励、或通过全部运行时闸门的真实掉落 |
| `CRAFT_OR_UPGRADE` | 1,206 | **664** | 合成炉 / 巧匠 `mode=6` / 拆包 / 使者兑换全链路材料可达 |
| `SEMI_MISSING_MATS` | 8,933 | **683** | 存在有效配方，但底层根材料在全服 14 个渠道均无产出 |
| `BLOCKED_RUNTIME` | 865 | **620** | 静态表有记录，但被服务端运行时闸门（白装过滤 / 等级窗 / 缺工坊规则 / 无 NPC 入口）100% 拦截 |
| `GM_KIT_ONLY` | 18 | **8** | 仅存在于 GM 控制台 `/kit` 测试礼包 |
| `CLIENT_DEAD` | 18,228 | **8,674** | 纯客户端孤岛数据，服务端全渠道 0 引用 |

---

## 三、最精彩的三个法医级发现

1. **数学交集挤出来的全服孤品——`#15018 真·逆鳞喉` 的 3 级窄缝**：
   - 全服 `15003–15055` 共 52 件终局武器/盾牌中，`equipment_pools` 因历史脚本错位一格，把单手长剑 `#15018` 塞进了 `双手剑[21]` 档。
   - 运行时动态重算档位要求 `(怪物等级 + 5) // 6 == 21` ⇒ 怪物需 **`Lv121–126`**；而 `drop_level_ok` 要求 `|108 - 怪物等级| <= 15` ⇒ 怪物需 **`Lv93–123`**。
   - 两个区间的数学交集只剩 **`Lv121、Lv122、Lv123`** 三级！全服唯有按玩家等级动态缩放的「试炼迷雾之原(`31300`)」在角色卡死 121–123 级时能以 `0.00514%/只` 掉出这把剑；升到 124 级瞬间永久绝版，而 `T22–T25` 档的 9 把同系真武器因为要求 `Lv127+` 与 `<=123` 交集为空，掉率恒等于 **`0.0000%`**。
2. **文件锁引发的跨模块左右互搏（一代仙器 `0%` 惨案）**：
   - 多窗口协作开发时，`drop_tuning60.py` 因 `monsters60.py` 被另一窗口文件锁占用，选择在外层追加 53 件一代仙器的虚空之境/天之峰产地掉落，却未能移除 `monsters60.py` 内部的 `band == 'xianqi_first'` 硬拦截与 `0.0` 倍率——外层刚发奖，内层立刻没收。
3. **“打不过就绕过去”的商店捷径颠覆整棵成长树**：
   - 49 种终局合成/升级图谱材料中有 **47 种** 全服零产出；后续修补者没有去补副本掉落，而是直接把 40 件 Lv102 套装塞进五职分店卖 200 银币，把 107 件去重法宝（含顶级五行法宝与加强版玄光虎）塞进荣光使者卖 **1 金币**，再导入 1.6 金币的 `700–900` 攻跨端神兵，直接对原版 108 武器形成 2~6 倍降维打击。

---

## 四、仓库结构与快速复现

```text
game-economy-reachability-auditor/
├─ tools/
│  ├─ build_geartree_db.py                   # 只读 SQLite 图谱构建器与不动点闭包引擎
│  └─ query_gear.py                          # 0.1s 命令行全链路秒查工具
├─ docs/
│  ├─ 00_master_audit_report.md              # 全职业装备体系与终局实装总核查报告
│  ├─ 01_case_study_vibe_deadlocks.md        # 深度复盘：多窗口局部修补如何制造四重隐式死锁
│  ├─ professions/                           # 五大职业独立全量装备树与双毕业配装报告
│  │  ├─ warrior.md                          #   战士（长枪/双手剑/万仞崩嶂/浴血鏖锋）
│  │  ├─ swordsman.md                        #   剑客（长剑/盾牌/千影刃华/醉月倾云/面板实测）
│  │  ├─ assassin.md                         #   刺客（双刃/暗器/无渊劫影/血棠绯狱）
│  │  ├─ priest.md                           #   药师（15048-55法杖线/枯荣轮转/灵蛊渡厄）
│  │  └─ mage.md                             #   术士（15040-47法杖线/九曜星枢/星谶逆轮）
│  └─ systems/
│     ├─ universal_slots_and_12_systems.md   # 全槽位高阶散件与 12 大养成体系闭环审计
│     └─ dead_materials_and_endgame_maps.md  # 49 种断头材料法医取证与 Lv75–150 刷图/卡级指南
└─ init_and_push.ps1                         # 本地一键初始化 Git 并推送到远端脚本
```

### 在本地对自有游戏目录重建索引并查询

> 全程使用 `-B`（`PYTHONDONTWRITEBYTECODE=1`）并以 URI `mode=ro` 读取 SQLite，对游戏目录 **100% 零写入**。

```powershell
# 1. 构建只读图谱数据库（约 9~10 秒）
D:\FFO-Rebirth\runtime\python.exe -B tools\build_geartree_db.py --game-root "D:\FFO-Rebirth" --out-db "ffo_geartree.db"

# 2. 按物品/装备 ID 查完整获取路径、工坊升级链与拦截死因
D:\FFO-Rebirth\runtime\python.exe -B tools\query_gear.py --db "ffo_geartree.db" item 15018 32517 26277

# 3. 按名称或套装名模糊检索
D:\FFO-Rebirth\runtime\python.exe -B tools\query_gear.py --db "ffo_geartree.db" search 醉月

# 4. 直接跑任意自定义 SQL
D:\FFO-Rebirth\runtime\python.exe -B tools\query_gear.py --db "ffo_geartree.db" sql "SELECT status, COUNT(*) AS cnt FROM reachability GROUP BY status ORDER BY cnt DESC"
```

---

## License

[MIT](LICENSE)
