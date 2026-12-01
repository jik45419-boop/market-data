# -*- coding: utf-8 -*-
"""
美國 CFTC 官方每週持倉報告（Legacy，期貨）：投機（非商業）與商業（套保）的多單、空單。
  來源：cftc.gov 的年度壓縮檔 deacot{年}.zip（每週五更新；資料是「週二」的持倉，週五下午公布）
  比原本金十那份新很多（金十常晚 3～4 週），而且多了美股期指（標普、那斯達克）、VIX、美元指數、美債、比特幣
  淨多＝多單－空單；投機淨多常被當作情緒指標（極端多＝擁擠、極端空＝可能反轉），不是預測工具。
"""
import io
import zipfile

import pandas as pd
import requests

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
URL = "https://www.cftc.gov/files/dea/history/deacot{y}.zip"
MARKETS = {
    "黄金": "GOLD - COMMODITY EXCHANGE INC.", "白银": "SILVER - COMMODITY EXCHANGE INC.", "铜": "COPPER- #1 - COMMODITY EXCHANGE INC.",
    "WTI原油": "WTI-PHYSICAL - NEW YORK MERCANTILE EXCHANGE", "标普500E-mini": "E-MINI S&P 500 - CHICAGO MERCANTILE EXCHANGE",
    "纳斯达克E-mini": "NASDAQ MINI - CHICAGO MERCANTILE EXCHANGE", "VIX": "VIX FUTURES - CBOE FUTURES EXCHANGE",
    "美元指数": "USD INDEX - ICE FUTURES U.S.", "欧元": "EURO FX - CHICAGO MERCANTILE EXCHANGE",
    "日元": "JAPANESE YEN - CHICAGO MERCANTILE EXCHANGE", "美债10年": "UST 10Y NOTE - CHICAGO BOARD OF TRADE",
    "美债30年": "UST BOND - CHICAGO BOARD OF TRADE", "比特币": "BITCOIN - CHICAGO MERCANTILE EXCHANGE",
}
COLS = {"As of Date in Form YYYY-MM-DD": "日期", "Open Interest (All)": "持仓量",
        "Noncommercial Positions-Long (All)": "投机多头", "Noncommercial Positions-Short (All)": "投机空头",
        "Commercial Positions-Long (All)": "商业多头", "Commercial Positions-Short (All)": "商业空头"}


def fetch_year(year):
    r = requests.get(URL.format(y=year), headers=UA, timeout=60)
    r.raise_for_status()
    z = zipfile.ZipFile(io.BytesIO(r.content))
    return normalize(pd.read_csv(z.open(z.namelist()[0]), low_memory=False))


def normalize(df):
    names = {v: k for k, v in MARKETS.items()}
    d = df[df["Market and Exchange Names"].isin(names)].copy()
    if d.empty:
        return None
    d["品種"] = d["Market and Exchange Names"].map(names)
    out = pd.DataFrame({
        "日期": d["As of Date in Form YYYY-MM-DD"].astype(str).str[:10], "品種": d["品種"],
        "投机多头": pd.to_numeric(d["Noncommercial Positions-Long (All)"], errors="coerce"),
        "投机空头": pd.to_numeric(d["Noncommercial Positions-Short (All)"], errors="coerce"),
        "商业多头": pd.to_numeric(d["Commercial Positions-Long (All)"], errors="coerce"),
        "商业空头": pd.to_numeric(d["Commercial Positions-Short (All)"], errors="coerce"),
        "持仓量": pd.to_numeric(d["Open Interest (All)"], errors="coerce"),
    })
    out["投机净多"] = out["投机多头"] - out["投机空头"]
    out["商业净多"] = out["商业多头"] - out["商业空头"]
    return out.sort_values(["日期", "品種"]).reset_index(drop=True)
