# -*- coding: utf-8 -*-
"""
期貨會員持倉（多單、空單）彙總：交易所每天公布每個合約「前 20 名會員」的成交量、多單持倉、空單持倉。

注意：
  · 每個合約有 21 列，第 21 列 rank＝999 是「合計」，等於前 20 名的加總；彙總時只用 rank 1～20，不能把 999 一起加（會多算一倍）。
  · 多單排名和空單排名是各自獨立排的，同一列的多單會員和空單會員不是同一家。
  · 這是「前 20 名」的合計，不是全市場的多空：只看得到進入前 20 名的會員。
  · 會員名稱有 `(代客)`／`（代客）`／`(自营)` 等後綴，括號全形半形也不一致；比對時去掉後綴。
"""
import re
import time

import pandas as pd

PARTIES = ("中信期货", "国泰君安", "海通期货", "华泰期货", "银河期货")      # 常被盯的會員
CFFEX_VARIETIES = ("IF", "IH", "IC", "IM")
NEED_COLS = ("variety", "rank", "long_open_interest", "short_open_interest")


def base_name(x):
    """'中信期货(代客)' → '中信期货'；'国泰君安（代客）' → '国泰君安'"""
    return re.sub(r"[（(].*?[）)]", "", str(x)).strip()


def top20(df):
    """只留 rank 1～20 的列、數字欄轉數字（排除 999 的合計列）"""
    d = df.copy()
    r = pd.to_numeric(d["rank"], errors="coerce")
    d = d[(r >= 1) & (r <= 20)].copy()
    for c in ("long_open_interest", "short_open_interest", "vol"):
        if c in d.columns:
            d[c] = pd.to_numeric(d[c], errors="coerce")
    return d


def _ratio(a, b):
    return (a / b.where(b > 0)).round(4)


def aggregate(df):
    """一天的排名表（所有合約）→ 每個品種一列：多單合計、空單合計、淨多單、多空比、成交合計、合約數"""
    missing = [c for c in NEED_COLS if c not in df.columns]
    if missing:                                     # 欄位對不上要明確失敗，不要讓上層當成「這天沒資料」
        raise ValueError(f"排名表缺少欄位 {missing}，實際欄位：{list(df.columns)[:12]}")
    d = top20(df)
    if d.empty:
        return None
    g = d.groupby("variety")
    out = pd.DataFrame({
        "多单合计": g["long_open_interest"].sum(), "空单合计": g["short_open_interest"].sum(),
        "成交合计": g["vol"].sum() if "vol" in d.columns else float("nan"), "合约数": g["symbol"].nunique() if "symbol" in d.columns else float("nan"),
    })
    out["净多单"] = out["多单合计"] - out["空单合计"]
    out["多空比"] = _ratio(out["多单合计"], out["空单合计"])
    out = out.reset_index().rename(columns={"variety": "品種"})
    out["品種"] = out["品種"].astype(str).str.strip().str.upper()
    return out[["品種", "多单合计", "空单合计", "净多单", "多空比", "成交合计", "合约数"]]


def summarize_cffex(rank_df, parties=PARTIES, varieties=CFFEX_VARIETIES):
    """中金所歷史排名表（欄位 _期, variety, rank, long_party_name, long_open_interest, short_party_name, short_open_interest）
    → 每天一列的寬表：每個股指期貨品種的多單、空單、淨多單、多空比；以及幾個常被盯的會員在四個品種合計的淨多單"""
    d = top20(rank_df)
    d = d[d["variety"].isin(varieties)]
    g = d.groupby(["_期", "variety"])
    base = pd.DataFrame({"多单合计": g["long_open_interest"].sum(), "空单合计": g["short_open_interest"].sum()})
    base["净多单"] = base["多单合计"] - base["空单合计"]
    base["多空比"] = _ratio(base["多单合计"], base["空单合计"])
    wide = base.unstack("variety")
    wide.columns = [f"股指期货_{v}{m}" for m, v in wide.columns]
    wide = wide[[f"股指期货_{v}{m}" for v in varieties for m in ("多单合计", "空单合计", "净多单", "多空比") if f"股指期货_{v}{m}" in wide.columns]]
    lb, sb = d["long_party_name"].map(base_name), d["short_party_name"].map(base_name)
    for p in parties:
        long_p = d[lb == p].groupby("_期")["long_open_interest"].sum()
        short_p = d[sb == p].groupby("_期")["short_open_interest"].sum()
        wide[f"股指期货_{p}净多单"] = long_p.reindex(wide.index).fillna(0) - short_p.reindex(wide.index).fillna(0)
    wide.index.name = "期間"
    return wide.reset_index()


EXCHANGES = {"shfe": "futures_rank_table_shfe", "czce": "futures_rank_table_czce", "dce": "futures_rank_table_dce"}


def _retry(fn, tries=3):
    """交易所網站偶爾直接斷線：等一下重試，仍失敗才丟錯（逐期資料會記成失敗、下次再補）"""
    err = None
    for i in range(tries):
        try:
            return fn()
        except (ConnectionError, TimeoutError, OSError) as e:
            err = e
            time.sleep(3 * (i + 1))
    raise err


def fetch_rank(exchange, date):
    """某交易所某天（YYYY-MM-DD）的前 20 名會員持倉，彙總成每個品種一列；沒資料回傳 None"""
    import akshare as ak
    df = _retry(lambda: getattr(ak, EXCHANGES[exchange])(date=date.replace("-", "")))
    if df is None or len(df) == 0:
        return None
    return aggregate(df)


BOND_VARIETIES = ("T", "TF", "TS", "TL")


def fetch_cffex_bond(date):
    """中金所國債期貨（2 年 TS、5 年 TF、10 年 T、30 年 TL）某天前 20 名會員持倉彙總"""
    import akshare as ak
    df = _retry(lambda: ak.futures_rank_table_cffex(date=date.replace("-", "")))
    if df is None or len(df) == 0:
        return None
    return aggregate(df[df["variety"].isin(BOND_VARIETIES)])
