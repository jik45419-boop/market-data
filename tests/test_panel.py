#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""日資料合併寬表：對齊規則（當天／歐美往後挪／依可用日）、過舊留空、計算欄、多檔加總、來源失敗保留舊欄、刪除已併入的表"""
import sqlite3
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import panel as P  # noqa: E402

con = sqlite3.connect(":memory:")
con.execute("create table _datasets(id text primary key)")
# A 股交易日：2026-11-23(一)～11-27(五)，下週 11-30(一)
cal = ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30"]
pd.DataFrame({"期間": cal, "品種": "上证指数", "close": [1, 2, 3, 4, 5, 6.0]}).to_sql("cn_index_daily", con, index=False)
# 美股：週四(11-26)感恩節休市；11-25 收 300；11-27(五) 收 500
pd.DataFrame({"期間": ["2026-11-24", "2026-11-25", "2026-11-27"], "品種": "标普500", "close": [200.0, 300.0, 500.0]}).to_sql("global_index", con, index=False)
# 月資料：CPI 5 月的數字 11-25 才公布
pd.DataFrame({"期間": ["2026-09", "2026-10"], "可用日": ["2026-10-15", "2026-11-25"], "全国-同比增长": [0.5, 0.7]}).to_sql("cn_cpi", con, index=False)
# 停更的來源：最後一筆很久以前
pd.DataFrame({"期間": ["2026-10-01"], "close": [9.0]}).to_sql("dxy", con, index=False)
# 計算欄與多檔加總
pd.DataFrame({"期間": cal, "总市值": [50.0] * 6, "GDP": [100.0] * 6}).to_sql("buffett_index", con, index=False)
pd.DataFrame({"期間": ["2026-11-24"] * 3, "基金代码": ["510300", "510500", "159919  "], "估算净申购(亿元)": [10.0, 5.0, 1.0]}).to_sql("etf_flows", con, index=False)

specs = [
    P.S("上证", "cn_index_daily", "close", where={"品種": "上证指数"}),
    P.S("标普", "global_index", "close", mode="us", where={"品種": "标普500"}),
    P.S("CPI", "cn_cpi", "全国-同比增长", mode="avail", date="可用日", maxage=None),
    P.S("美元指数", "dxy", "close", mode="us"),
    P.S("巴菲特", "buffett_index", None, cols=["总市值", "GDP"], fn=lambda d: d["总市值"] / d["GDP"] * 100),
    P.S("ETF合计", "etf_flows", "估算净申购(亿元)", codes=None),
    P.S("ETF沪深300", "etf_flows", "估算净申购(亿元)", codes=("510300", "159919")),
    P.S("不存在的表", "nope", "x"),
]
df = P.build_panel(con, specs).set_index("期間")

# 1 當天可用
assert df.loc["2026-11-27", "上证"] == 5
# 2 歐美往後挪一天：11-24 的 200 要到 11-25 才能用；11-26(四) 用 11-25 的 300；11-27(五) 還是 300（11-26 休市、11-27 的 500 要到下週）；11-30(一) 用 11-27 的 500
assert pd.isna(df.loc["2026-11-23", "标普"]) and df.loc["2026-11-25", "标普"] == 200, df["标普"].tolist()
assert df.loc["2026-11-26", "标普"] == 300 and df.loc["2026-11-27", "标普"] == 300 and df.loc["2026-11-30", "标普"] == 500, df["标普"].tolist()
# 3 月資料：公布日當天起才看得到 10 月的數字，之前用 9 月的
assert df.loc["2026-11-24", "CPI"] == 0.5 and df.loc["2026-11-25", "CPI"] == 0.7 and df.loc["2026-11-30", "CPI"] == 0.7
# 4 停更來源：超過 10 天留空
assert df["美元指数"].isna().all()
# 5 計算欄、多檔加總（基金代碼帶空格的也要算進去前先去空格；沒指定代碼＝全部）
assert df["巴菲特"].iloc[0] == 50.0
assert df.loc["2026-11-24", "ETF合计"] == 16.0 and df.loc["2026-11-24", "ETF沪深300"] == 11.0, df[["ETF合计", "ETF沪深300"]]
# 6 不存在的表：沒有這一欄，也不報錯；有「落後欄位數」
assert "不存在的表" not in df.columns and "落后栏位数" in df.columns

# 7 來源這次抓失敗（表不見了）：保留上次那一欄，日期沿用
old = P.build_panel(con, specs)
con.execute("drop table global_index"); con.execute("drop table cn_index_daily")
df2 = P.build_panel(con, specs, old=old).set_index("期間")
assert list(df2.index) == cal and df2.loc["2026-11-30", "标普"] == 500 and df2.loc["2026-11-27", "上证"] == 5

# 7b 來源視窗往前滑（早期日期掉出來源）：保留上次面板的值；來源仍涵蓋的日期用新值（可以修正舊值）
con.execute("create table if not exists slide(期間 text, close real)")
con.executemany("insert into slide values(?,?)", [("2026-11-25", 30.0), ("2026-11-26", 40.0), ("2026-11-27", 50.5), ("2026-11-30", 60.0)])
con.execute("create table cn_index_daily(期間 text, 品種 text, close real)")
con.executemany("insert into cn_index_daily values(?,?,?)", [(d, "上证指数", float(i)) for i, d in enumerate(cal)])
sl = [P.S("滑動", "slide", "close")]
old2 = pd.DataFrame({"期間": cal, "滑動": [10.0, 20.0, 30.0, 40.0, 50.0, 60.0]})      # 上次：來源涵蓋 11-23 起
new2 = P.build_panel(con, sl, old=old2).set_index("期間")["滑動"]
assert new2["2026-11-23"] == 10.0 and new2["2026-11-24"] == 20.0, new2.tolist()        # 來源已不涵蓋：保留舊值
assert new2["2026-11-27"] == 50.5 and new2["2026-11-30"] == 60.0, new2.tolist()         # 來源涵蓋：用新值（11-27 修正為 50.5）

# 7c 政策新聞數：週末的算進下一個交易日；沒有新聞的日子是 0；第一則新聞之前是空
pd.DataFrame({"期間": ["2026-11-24", "2026-11-28", "2026-11-29", "2026-11-30"], "相关度": [2, 1, 2, 0]}).to_sql("policy_news", con, index=False)
cnt = P.build_panel(con, [P.S("新闻数", "policy_news", None, cols=["相关度"], fn=lambda d: pd.Series(1.0, index=d.index), agg="count", maxage=None),
                          P.S("高相关", "policy_news", None, cols=["相关度"], fn=lambda d: (d["相关度"] == 2).astype(float), agg="count", maxage=None)]).set_index("期間")
assert pd.isna(cnt.loc["2026-11-23", "新闻数"]) and cnt.loc["2026-11-24", "新闻数"] == 1 and cnt.loc["2026-11-25", "新闻数"] == 0, cnt
assert cnt.loc["2026-11-27", "新闻数"] == 0 and cnt.loc["2026-11-30", "新闻数"] == 3 and cnt.loc["2026-11-30", "高相关"] == 1, cnt   # 週六、日、一的 3 則都算 11-30

# 8 刪掉已併入的表：只刪清單裡有的，也清掉 _datasets
con.execute("create table qvix(x)"); con.execute("insert into _datasets values('qvix')"); con.execute("create table keep_me(x)")
assert P.drop_merged(con, ("qvix", "not_there")) == 1 and not P._has(con, "qvix") and P._has(con, "keep_me")
assert con.execute("select count(*) from _datasets where id='qvix'").fetchone()[0] == 0

# 9 說明表：每個欄位都有；清單裡沒有重複的欄名
doc = P.columns_doc()
names = [s["name"] for s in P.SPECS]
assert len(names) == len(set(names)), [n for n in names if names.count(n) > 1]
assert len(doc) == len(P.SPECS)
# 10 匯出 Excel：合併寬表排第一頁（前面是目錄）
import tempfile  # noqa: E402
import macro  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
tmp = Path(tempfile.mkdtemp())
m = macro.open_db(tmp / "m.db")
pd.DataFrame({"期間": ["2026-11-26", "2026-11-27"], "上证指数": [1.0, 2.0]}).to_sql("daily_panel", m, index=False)
pd.DataFrame({"期間": ["2026-11-27"], "x": [1]}).to_sql("cn_cpi", m, index=False)
P.columns_doc().to_sql("daily_panel_cols", m, index=False)
for i, n in (("daily_panel", "日资料合并宽表"), ("cn_cpi", "CPI")):
    macro.mark(m, i, n, "分类", "来源", "整张", "", True)
m.close()
path, _ = macro.export(tmp / "m.db", tmp / "out")
sheets = load_workbook(path, read_only=True).sheetnames
assert sheets[:3] == ["目录", "FRED代码对照", "面板欄位說明"] and sheets[3] == "daily_panel" and "cn_cpi" in sheets, sheets
# 11 Excel 不接受的控制字元（業績預告原因文字裡出現過 \x01）：匯出前拿掉，不然整個匯出崩潰
dirty = pd.DataFrame({"原因": ["受益于公司\x01增长\x0b预计", "正常文字", None], "數字": [1, 2, 3]})
clean = macro._xl_clean(dirty)
assert clean["原因"].tolist()[:2] == ["受益于公司增长预计", "正常文字"] and clean["數字"].tolist() == [1, 2, 3]
m2 = macro.open_db(tmp / "m2.db")
dirty.to_sql("fin_forecast", m2, index=False)
macro.mark(m2, "fin_forecast", "業績預告", "分类", "来源", "整张", "", True)
m2.close()
macro.export(tmp / "m2.db", tmp / "out2")            # 沒有拿掉控制字元的話這裡會丟 IllegalCharacterError
print(f"合併寬表測試通過：{len(P.SPECS)} 個指標")
