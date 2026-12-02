#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""資料品質：完全重複列、預告列、波指非交易日、公布日（來源可信才用、日頻產業指標當天可用）、自動品質檢查"""
import sqlite3
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import macro  # noqa: E402

tmp = Path(tempfile.mkdtemp())
con = macro.open_db(tmp / "m.db")

# 1 完全重複列只留一筆
macro.write_full(con, "buffett_index", pd.DataFrame({"日期": ["2019-05-09"] * 3 + ["2019-05-10"], "收盘价": [1, 1, 1, 2]}))
assert con.execute("select count(*) from buffett_index").fetchone()[0] == 2

# 2 預告列（現值空）不收
macro.write_full(con, "japan_cpi", pd.DataFrame({"时间": ["2026年10月", "2026年11月"], "前值": [1.0, 1.1],
                                                "现值": [1.1, None], "发布日期": ["2026-11-20", "2026-12-18"]}))
assert [r[0] for r in con.execute("select 期間 from japan_cpi")] == ["2026-10"]
# 來源公布日合理（期間後 200 天內）→ 直接採用；日期 2026-11-20 不是規則估的 2026-11-25
assert con.execute('select "公布日(估)" from japan_cpi').fetchone()[0] == "2026-11-20"

# 3 來源公布日不合理（整欄同一天）→ 退回規則估計
macro.write_full(con, "us_cpi_yoy", pd.DataFrame({"时间": ["2008-04-01", "2008-05-01"], "前值": [1, 1], "现值": [1, 2],
                                                 "发布日期": ["2025-06-17", "2025-06-17"]}))
assert [r[0] for r in con.execute('select "公布日(估)" from us_cpi_yoy order by 期間')] == ["2008-05-15", "2008-06-15"], \
    con.execute('select * from us_cpi_yoy').fetchall()

# 4 產業指標：日頻當天可用、月頻套規則
days = [(date(2026, 11, 26) - timedelta(days=i)).isoformat() for i in range(300)]
d = pd.DataFrame({"日期": days, "指标": "波罗的海干散货指数", "数值": 1.0})
m = pd.DataFrame({"日期": ["2026-09-01", "2026-10-01"], "指标": "铁路货运量:当月值", "数值": 2.0})
macro.write_full(con, "industry_indicators", pd.concat([d, m], ignore_index=True))
r = dict(con.execute('select 期間, "可用日" from industry_indicators where 指标 in ("波罗的海干散货指数") limit 3').fetchall())
assert all(k == v for k, v in r.items()), r
assert con.execute('select "可用日" from industry_indicators where 指标="铁路货运量:当月值" and 期間="2026-10-01"').fetchone()[0] == "2026-11-25"

# 5 波指：去非交易日、同日只留最後一筆
q = pd.DataFrame({"品種": ["50ETF"] * 4, "date": ["2026-10-30", "2026-11-01", "2026-11-02", "2026-11-02"],
                  "close": [1.0, 2.0, 3.0, 4.0]})
out = macro.clean_qvix(q, ["2026-10-30", "2026-11-02"])
assert out["date"].tolist() == ["2026-10-30", "2026-11-02"] and out["close"].tolist() == [1.0, 4.0]

# 6 品質檢查：能抓到重複列與未來期間
con.execute("create table bad(期間 text, v real)")
con.executemany("insert into bad values(?,?)", [("2026-01-01", 1), ("2026-01-01", 1), ("2099-01-01", 2), ("2099-01", 3)])
con.commit()
rep = {(t, i): n for t, i, n in macro.quality_report(con)}
assert rep.get(("bad", "完全重複的列")) == 1 and rep.get(("bad", "期間在未來")) == 2, rep
assert not [k for k in rep if k[0] in ("buffett_index", "japan_cpi", "industry_indicators")], rep
# 7 季度寫法「2008第1季度」（沒有「年」）要認得；期間是空的要被品質檢查抓到
assert macro.norm_period("2008第1季度") == "2008Q1" and macro.norm_period("2026年第1-3季度") == "2026Q3"
con.execute("create table bad2(期間 text, v real)")
con.executemany("insert into bad2 values(?,?)", [(None, 1), ("2026-01-01", 2)])
con.commit()
assert ("bad2", "期間是空的（日期格式沒認出來）", 1) in macro.quality_report(con)
# 8 逐期資料：來源沒資料的年份（akshare 丟 TypeError）要當成空的、標成完成，不要永遠重試
def _src(y):
    if int(y) < 2010:
        raise TypeError("no data")
    return pd.DataFrame({"日期": [f"{y}-06-01"], "v": [1]})


ds = ("t_year", "測試", "分類", "來源", ("year", "2008", _src, 1), "")
macro.run_periodic(con, ds)
done = {r[0] for r in con.execute("select period from _progress where id='t_year'")}
assert {"2008", "2009", "2010"} <= done, done
# 9 ETF：份額折算日不算淨申購；價格與淨值差距過大的溢價率不採用
macro.trade_days = lambda start: ["2024-11-25", "2024-11-26", "2024-11-27", "2024-11-28", "2024-11-29"]
c2 = sqlite3.connect(tmp / "etf.db")
c2.execute("create table etf_shares_sse(统计日期 text, 基金代码 text, 基金份额 real)")
c2.executemany("insert into etf_shares_sse values(?,?,?)", [("2024-11-25", "510500", 100e8), ("2024-11-26", "510500", 110e8),
                                                           ("2024-11-27", "510500", 28e8), ("2024-11-28", "510500", 28e8)])
c2.execute("create table etf_premium(日期 text, 基金代码 text, 品種 text, 单位净值 real)")
c2.executemany("insert into etf_premium values(?,?,?,?)", [("2024-11-25", "510500", "x", 2.0), ("2024-11-26", "510500", "x", 2.0),
                                                           ("2024-11-27", "510500", "x", 2.0 * 3.5714), ("2024-11-28", "510500", "x", 2.0 * 3.5714)])
c2.commit(); c2.close()
macro.DB = tmp / "etf.db"
fl = macro.etf_flows().set_index("日期")
assert fl.loc["2024-11-26", "估算净申购(亿元)"] == 20.0, fl            # 份額 +10 億份 × 淨值 2
assert pd.isna(fl.loc["2024-11-27", "估算净申购(亿元)"]) and bool(fl.loc["2024-11-27", "份额折算"]), fl   # 折算日
assert abs(fl.loc["2024-11-28", "估算净申购(亿元)"]) < 1e-6                                              # 折算後正常
# 10 資料摘要：筆數、起訖、最新數值、品種數、空值過半的欄位
con.execute("create table sm(期間 text, 品種 text, close real, extra real)")
con.executemany("insert into sm values(?,?,?,?)", [("2026-11-25", "A", 1.5, None), ("2026-11-26", "A", 2.5, None), ("2026-11-26", "B", 3.5, None)])
con.commit()
line = next(x for x in macro.data_summary(con) if x.startswith("摘要 sm:"))
assert "3 筆" in line and "2026-11-25～2026-11-26" in line and "2 個品種，最新日有 2 個" in line and "extra(100%)" in line, line
assert any(x.startswith("摘要 buffett_index:") for x in macro.data_summary(con))
# 11 當季也要抓：季末日清單含當季；季度查詢窗口
macro.today = lambda: date(2026, 11, 28)
qe = macro.quarter_ends_cur("2026-01-01")
assert qe == ["2026-03-31", "2026-06-30", "2026-09-30", "2026-12-31"], qe
assert macro.quarter_window("2026-12-31") == ("2026-10-01", "2026-11-28")
assert macro.quarter_window("2026-09-30") == ("2026-07-01", "2026-09-30")
macro.today = lambda: date(2026, 12, 31)
assert macro.quarter_ends_cur("2026-10-01") == ["2026-12-31"]
# 12 中證指數公司的列：週末、休市日要去掉
cs = pd.DataFrame({"日期": ["2005-01-01", "2005-01-04", "2018-06-18", "2018-06-19"], "收盘": [1, 2, 3, 4]})
assert macro.trading_only(cs, "日期", ["2005-01-04", "2018-06-19"])["收盘"].tolist() == [2, 4]
# 13 深交所最新一天的基金代碼帶空格：去掉；來源沒資料丟 KeyError 也當成空的；etf_flows 讀到舊的帶空格資料也能對上
rows = macro.szse_rows([{"size_date": "2026-11-27", "fund_code": "159915  ", "security_short_name": "创业板ETF ", "current_size": "5,774,745.49"}])
assert rows[0]["基金代码"] == "159915" and rows[0]["基金简称"] == "创业板ETF" and abs(rows[0]["基金份额"] - 5774745.49e4) < 1, rows


def _src2(y):
    if int(y) < 2013:
        raise KeyError("no columns")
    return pd.DataFrame({"日期": [f"{y}-06-01"], "v": [1]})


macro.run_periodic(con, ("t_key", "測試", "分類", "來源", ("year", "2011", _src2, 1), ""))
assert {"2011", "2012"} <= {r[0] for r in con.execute("select period from _progress where id='t_key'")}
macro.today = lambda: date(2026, 11, 28)
macro.trade_days = lambda start: ["2024-11-26", "2024-11-27"]
c3 = sqlite3.connect(tmp / "etf2.db")
c3.execute("create table etf_shares_szse(日期 text, 基金代码 text, 基金份额 real)")
c3.executemany("insert into etf_shares_szse values(?,?,?)", [("2024-11-26", "159915", 100e8), ("2024-11-27", "159915  ", 110e8)])
c3.execute("create table etf_premium(日期 text, 基金代码 text, 品種 text, 单位净值 real)")
c3.executemany("insert into etf_premium values(?,?,?,?)", [("2024-11-26", "159915", "x", 2.0), ("2024-11-27", "159915", "x", 2.0)])
c3.commit(); c3.close()
macro.DB = tmp / "etf2.db"
f2 = macro.etf_flows().set_index("日期")
assert f2.loc["2024-11-27", "估算净申购(亿元)"] == 20.0, f2
# 14 每次執行最多補幾期（cap）：慢的來源不能吃光時間；沒補完的下次接著補
macro.today = lambda: date(2026, 11, 28)
calls = []


def _src3(y):
    calls.append(y)
    return pd.DataFrame({"日期": [f"{y}-06-01"], "v": [1]})


macro.run_periodic(con, ("t_cap", "測試", "分類", "來源", ("year", "2015", _src3, 1, 3), ""))
assert len(calls) == 3, calls                                   # 2026 年（重抓最近 1 期）＋ 2 期歷史，到 3 期就停
macro.run_periodic(con, ("t_cap", "測試", "分類", "來源", ("year", "2015", _src3, 1, 3), ""))
assert len(set(calls)) >= 5, calls                              # 第二次接著往前補，不是重複抓同樣的
# 15 今天（交易所還沒公布）失敗的那一期不算失敗；其他日子的失敗照算
macro.today = lambda: date(2026, 12, 2)
def _src_today(d):
    if d >= "2026-12-02":
        raise ValueError("今天還沒公布")
    if d == "2026-12-01":
        raise ConnectionError("連線被中斷")
    return pd.DataFrame({"日期": [d], "v": [1]})
macro.trade_days = lambda start: ["2026-11-30", "2026-12-01", "2026-12-02"]
macro.run_periodic(con, ("t_today", "測試", "分类", "来源", ("day", "2026-11-30", _src_today, 0), ""))
r = con.execute("select last_error from _datasets where id='t_today'").fetchone()[0]
assert r and "2026-12-01" in r and "2026-12-02" not in r, r
print("資料品質測試通過")

# 已移除的數據（大商所持倉）：舊的 _datasets 紀錄執行時會被清掉，不再出現在「這次有錯誤」
import tempfile as _tf
from pathlib import Path as _P
_p = _P(_tf.mkdtemp()) / "r.db"
_c = macro.open_db(_p)
macro.mark(_c, "commodity_rank_dce", "x", "c", "s", "k", "", False, "err")
_c.commit()
_c.close()
macro.run(only={"nonexistent"}, db=_p)
_c = sqlite3.connect(_p)
assert _c.execute("select count(*) from _datasets where id='commodity_rank_dce'").fetchone()[0] == 0
print("已移除數據的紀錄清除：通過")
