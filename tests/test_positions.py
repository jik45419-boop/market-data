#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""期貨會員多空持倉：彙總排除「合計」列(rank=999)、品種與合約加總、多空比、會員名稱後綴（半形、全形括號）、
欄位對不上要失敗（不能當成沒資料）、面板欄位名稱和彙總出來的欄位一致"""
import sqlite3
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import panel as P  # noqa: E402
import positions as pos  # noqa: E402


def rows(sym, var, data, date=None):
    """data: [(rank, long_party, long_oi, short_party, short_oi, vol)]"""
    out = []
    for r, lp, lo, sp, so, v in data:
        d = {"symbol": sym, "variety": var, "rank": r, "long_party_name": lp, "long_open_interest": lo,
             "short_party_name": sp, "short_open_interest": so, "vol": v}
        if date:
            d["_期"] = date
        out.append(d)
    return out


# 1 彙總：排除 rank=999 的合計列；兩個合約加總；多空比；淨多單
df = pd.DataFrame(rows("AU2612", "AU", [(1, "中信期货（代客）", 100, "国泰君安(代客)", 60, 50), (2, "国泰君安(代客)", 50, "中信期货（代客）", 40, 30), (999, None, 150, None, 100, 80)])
                  + rows("AU2701", "AU", [(1, "海通期货", 20, "海通期货", 40, 10), (999, None, 20, None, 40, 10)]))
a = pos.aggregate(df).set_index("品種").loc["AU"]
assert (a["多单合计"], a["空单合计"], a["净多单"], a["成交合计"], a["合约数"]) == (170, 140, 30, 90, 2), a
assert a["多空比"] == round(170 / 140, 4)
# 2 欄位對不上：丟 ValueError（不是 KeyError，否則逐期資料會把它當成「這天沒資料」）
try:
    pos.aggregate(df.drop(columns=["long_open_interest"]))
    raise SystemExit("應該要失敗")
except ValueError:
    pass
assert pos.aggregate(df[df["rank"] == 999]) is None                     # 只有合計列：沒有可彙總的資料
# 3 空單為 0：多空比留空，不是無限大
z = pos.aggregate(pd.DataFrame(rows("CU2612", "CU", [(1, "a", 10, "b", 0, 1)])))
assert pd.isna(z.loc[0, "多空比"]) and z.loc[0, "净多单"] == 10
# 4 會員名稱
assert pos.base_name("中信期货(代客)") == pos.base_name("中信期货（代客）") == pos.base_name("中信期货（自营）") == "中信期货"

# 5 股指期貨：每天、每品種的多空與會員淨多單
cf = pd.DataFrame(
    rows("IF2612", "IF", [(1, "中信期货(代客)", 100, "国泰君安(代客)", 80, 5), (2, "国泰君安(代客)", 60, "中信期货(代客)", 30, 5), (999, None, 160, None, 110, 10)], "2026-11-26")
    + rows("IC2612", "IC", [(1, "中信期货(代客)", 10, "海通期货(代客)", 40, 1)], "2026-11-26")
    + rows("IF2612", "IF", [(1, "中信期货(代客)", 90, "国泰君安(代客)", 80, 5), (999, None, 90, None, 80, 5)], "2026-11-27"))
w = pos.summarize_cffex(cf).set_index("期間")
assert w.loc["2026-11-26", "股指期货_IF多单合计"] == 160 and w.loc["2026-11-26", "股指期货_IF空单合计"] == 110       # 沒有把 999 再加一次
assert w.loc["2026-11-26", "股指期货_IF净多单"] == 50 and w.loc["2026-11-27", "股指期货_IF净多单"] == 10
assert w.loc["2026-11-26", "股指期货_IC净多单"] == -30 and pd.isna(w.loc["2026-11-27", "股指期货_IC多单合计"])
# 中信：26 日 多 100+10、空 30 → 80；27 日 多 90、空 0 → 90；國泰君安：26 日 多 60、空 80 → -20；海通：26 日 空 40 → -40
assert w.loc["2026-11-26", "股指期货_中信期货净多单"] == 80 and w.loc["2026-11-27", "股指期货_中信期货净多单"] == 90
assert w.loc["2026-11-26", "股指期货_国泰君安净多单"] == -20 and w.loc["2026-11-26", "股指期货_海通期货净多单"] == -40

# 6 面板欄位名稱要對得上彙總出來的欄位（對不上整欄會悄悄變空）
full = pd.DataFrame([r for v in pos.CFFEX_VARIETIES for r in rows(f"{v}2612", v, [(1, "中信期货(代客)", 10, "国泰君安(代客)", 5, 1)], "2026-11-27")])
cols = set(pos.summarize_cffex(full).columns)
for sp in P.SPECS:
    if sp["table"] == "cffex_summary":
        assert sp["val"] in cols, (sp["name"], sp["val"])
agg_cols = set(pos.aggregate(df).columns)
for sp in P.SPECS:
    if sp["table"].startswith("commodity_rank_"):
        assert sp["val"] in agg_cols and "品種" in agg_cols and sp["date"] == "_期", sp["name"]

# 7 面板端到端：商品持倉表用 _期 當日期；CFTC 往後加 4 天（週二的持倉要到週六才公布）
con = sqlite3.connect(":memory:")
con.execute("create table _datasets(id text primary key)")
cal = ["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30"]
pd.DataFrame({"期間": cal, "品種": "上证指数", "close": [1.0, 2, 3, 4, 5]}).to_sql("cn_index_daily", con, index=False)
pd.DataFrame({"_期": ["2026-11-26", "2026-11-27"], "品種": ["AU", "AU"], "净多单": [30.0, 50.0]}).to_sql("commodity_rank_shfe", con, index=False)
pd.DataFrame({"期間": ["2026-11-17", "2026-11-24"], "黄金-净仓位": [100.0, 200.0]}).to_sql("cftc_commodity_nc", con, index=False)
specs = [P.S("上期所_AU净多单", "commodity_rank_shfe", "净多单", date="_期", where={"品種": "AU"}),
         P.S("CFTC黄金", "cftc_commodity_nc", "黄金-净仓位", lag=4, maxage=21)]
df2 = P.build_panel(con, specs).set_index("期間")
assert df2.loc["2026-11-27", "上期所_AU净多单"] == 50 and pd.isna(df2.loc["2026-11-25", "上期所_AU净多单"])
# 11-24（週二）的 200 要到 11-28（週六）才公布 → 11-30（週一）才用得到；之前用 11-17 的 100（11-21 公布）
assert df2.loc["2026-11-27", "CFTC黄金"] == 100 and df2.loc["2026-11-30", "CFTC黄金"] == 200, df2["CFTC黄金"].tolist()
# 8 CFTC 官方年度檔：只留要的市場、算淨多、日期是週二；名稱對不上的忽略
import cftc_official as cf  # noqa: E402
raw = pd.DataFrame({"Market and Exchange Names": ["GOLD - COMMODITY EXCHANGE INC.", "MICRO GOLD - COMMODITY EXCHANGE INC.", "VIX FUTURES - CBOE FUTURES EXCHANGE"],
                    "As of Date in Form YYYY-MM-DD": ["2026-11-24", "2026-11-24", "2026-11-24"], "Open Interest (All)": [373563, 5, 100],
                    "Noncommercial Positions-Long (All)": [202707, 1, 10], "Noncommercial Positions-Short (All)": [45358, 1, 40],
                    "Commercial Positions-Long (All)": [64935, 1, 50], "Commercial Positions-Short (All)": [245735, 1, 20]})
o = cf.normalize(raw).set_index("品種")
assert set(o.index) == {"黄金", "VIX"} and o.loc["黄金", "投机净多"] == 157349 and o.loc["黄金", "商业净多"] == -180800 and o.loc["VIX", "投机净多"] == -30
assert cf.normalize(raw.iloc[[1]]) is None                       # 只有 MICRO GOLD：不算黃金
for sp in P.SPECS:                                               # 面板用到的品種都在 CFTC 市場清單裡
    if sp["table"] == "cftc_official":
        assert sp["where"]["品種"] in cf.MARKETS and sp["val"] in o.columns, sp["name"]
    if sp["table"] == "cffex_bond_rank":
        assert sp["where"]["品種"] in pos.BOND_VARIETIES and sp["val"] in agg_cols, sp["name"]
print(f"期貨持倉測試通過：面板共 {len(P.SPECS)} 個指標")
