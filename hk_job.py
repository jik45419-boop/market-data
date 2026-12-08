# -*- coding: utf-8 -*-
"""港股分析數據每日更新：從 Yahoo Finance 抓日線、60 分鐘線、1 分鐘線，合併到 Drive 的「港股分析_全部股價_自動更新.csv」

欄位：時間_香港, 週期, 標的, 開市, 最高, 最低, 收市, 成交量
- 港股的時間是香港時間；美股、ADR、KWEB、匯率的日線用美國交易日期
- Yahoo 的 1 分鐘線只提供最近約 7 天，所以排程要每天跑，停太久中間會缺
- 第一次執行（Drive 上還沒有這個檔）會先從 Hugging Face 的 TroveLedger 數據集補 2025-11 起的 1 分鐘線
  （授權 CC BY-NC-SA，只限非商業用途；數據只存到 Drive，不放進倉庫）
本地測試：LOCAL_STORE=/tmp/x python hk_job.py
"""
import io
import os
import sys
import tempfile
import time

import pandas as pd
import requests

import hk_signal
from store import get_store

FILE = "港股分析_全部股價_自動更新.csv"
COLS = ["時間_香港", "週期", "標的", "開市", "最高", "最低", "收市", "成交量"]
DAILY = [("0700.HK", "騰訊 0700"), ("9988.HK", "阿里巴巴 9988"), ("7226.HK", "南方兩倍做多恒科 7226"),
         ("7552.HK", "南方兩倍做空恒科 7552"), ("3033.HK", "南方恒生科技ETF 3033"), ("^HSI", "恒生指數"),
         ("^NDX", "納斯達克100 (美國日期)"), ("TCEHY", "騰訊ADR TCEHY (美國日期)"),
         ("BABA", "阿里ADR BABA (美國日期,1股=8港股)"), ("KWEB", "KWEB 中概互聯網ETF (美國日期)"),
         ("HKD=X", "美元兌港元"), ("^VIX", "VIX 恐慌指數 (美國日期)")]
INTRA = [("0700.HK", "騰訊 0700"), ("9988.HK", "阿里巴巴 9988")]
HF = "https://huggingface.co/datasets/Traders-Lab/TroveLedger/resolve/main/Stock/{s}/{s}.minutes.valid.parquet"
UA = {"User-Agent": "Mozilla/5.0"}     # 完整的瀏覽器標頭反而會被 Yahoo 回 429


def yahoo(sym, rng, interval):
    """抓一個標的；失敗時換主機、等一下再試"""
    # range=max 時 Yahoo 會把日線降成月線，所以全歷史改用起訖時間
    params = {"interval": interval, "includePrePost": "false"}
    if rng == "max":
        params.update(period1=0, period2=int(time.time()) + 86400)
    else:
        params["range"] = rng
    err = None
    for i in range(6):
        host = ("query1", "query2")[i % 2]
        try:
            r = requests.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{sym}",
                             params=params, headers=UA, timeout=60)
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
            if "timestamp" not in res:
                return pd.DataFrame(columns=COLS)
            tz = res["meta"].get("exchangeTimezoneName") or "Asia/Hong_Kong"
            q = res["indicators"]["quote"][0]
            t = pd.to_datetime(res["timestamp"], unit="s", utc=True).tz_convert(tz).tz_localize(None)
            d = pd.DataFrame({"時間_香港": t, "開市": q["open"], "最高": q["high"], "最低": q["low"],
                              "收市": q["close"], "成交量": q["volume"]}).dropna(subset=["收市"])
            if interval == "1d":
                d["時間_香港"] = d["時間_香港"].dt.normalize()
            else:
                # 盤中抓時最後一根未完成，時間是最新成交時刻（秒數不是 0），不要存
                d = d[d["時間_香港"].dt.second == 0]
            return d
        except Exception as e:      # 限流、逾時、格式不對
            err = e
            print(f"    {sym} {interval} 第 {i + 1} 次失敗：{e}", flush=True)
            time.sleep(10 * (i + 1))
    raise RuntimeError(f"Yahoo {sym} {interval} 抓取失敗：{err}")


def troveledger(sym):
    """TroveLedger 1 分鐘線（只在第一次建檔時用）"""
    r = requests.get(HF.format(s=sym), timeout=300)
    r.raise_for_status()
    x = pd.read_parquet(io.BytesIO(r.content))
    t = pd.to_datetime(x["time"], unit="s", utc=True).dt.tz_convert("Asia/Hong_Kong").dt.tz_localize(None)
    # 2026 年中起來源把香港時間當成 UTC 存（K 線出現在 17:30–24:00），往回移 8 小時
    late = (t.dt.hour >= 17) | (t.dt.hour == 0)
    t = t.where(~late, t - pd.Timedelta(hours=8))
    return pd.DataFrame({"時間_香港": t, "開市": x["open"], "最高": x["high"], "最低": x["low"],
                         "收市": x["close"], "成交量": x["volume"]})


def main():
    st = get_store()
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, FILE)
    parts, fails = [], []
    if st.exists(FILE):
        st.download(FILE, path)
        old = pd.read_csv(path)
        old["時間_香港"] = pd.to_datetime(old["時間_香港"], format="mixed")
        print(f"Drive 上原有 {len(old):,} 行，最新到 {old['時間_香港'].max()}", flush=True)
        parts.append(old)
    else:
        print("Drive 上還沒有檔案，先從 TroveLedger 補 1 分鐘線歷史", flush=True)
        for sym, name in INTRA:
            try:
                d = troveledger(sym)
                d["週期"], d["標的"] = "1分鐘", name
                parts.append(d)
                print(f"  TroveLedger {name}: {len(d):,} 行", flush=True)
            except Exception as e:
                fails.append(f"TroveLedger {sym}: {e}")

    jobs = [(s, n, "max", "1d", "日線") for s, n in DAILY] + \
           [(s, n, "730d", "60m", "60分鐘") for s, n in INTRA] + \
           [(s, n, "7d", "1m", "1分鐘") for s, n in INTRA]
    for sym, name, rng, iv, label in jobs:
        try:
            d = yahoo(sym, rng, iv)
            d["週期"], d["標的"] = label, name
            parts.append(d)
            print(f"  Yahoo {name} {label}: {len(d):,} 行，最新 {d['時間_香港'].max()}", flush=True)
        except Exception as e:
            fails.append(str(e))
            print(f"  {e}", flush=True)
        time.sleep(1)

    all_ = pd.concat([p.reindex(columns=COLS) for p in parts], ignore_index=True)
    all_["時間_香港"] = pd.to_datetime(all_["時間_香港"])
    # 同一根 K 線以後抓的為準（Yahoo 盤中抓到的最後一根可能未完成）
    all_ = all_.drop_duplicates(["週期", "標的", "時間_香港"], keep="last")
    all_ = all_[(all_["週期"] == "日線") | (all_["時間_香港"].dt.second == 0)]
    all_ = all_.sort_values(["週期", "標的", "時間_香港"]).reset_index(drop=True)
    for c in ["開市", "最高", "最低", "收市"]:
        all_[c] = all_[c].round(4)
    all_["成交量"] = all_["成交量"].round().astype("Int64")
    all_.to_csv(path, index=False, encoding="utf-8-sig", date_format="%Y-%m-%d %H:%M:%S")
    st.upload(path, FILE, mimetype="text/csv")
    summary = all_.groupby(["週期", "標的"])["時間_香港"].agg(["size", "min", "max"])
    print(summary.to_string(), flush=True)
    print(f"已上傳 {FILE}：{len(all_):,} 行，{os.path.getsize(path) / 1e6:.1f} MB", flush=True)
    try:
        hk_signal.run(all_, st, tmp)
    except Exception as e:
        fails.append(f"B＋ADR 訊號：{e}")
        print(f"B＋ADR 訊號計算失敗：{e}", flush=True)
    if fails:
        print("以下項目這次沒有更新：\n" + "\n".join(fails), flush=True)
        if len(fails) == len(jobs):
            sys.exit(1)


if __name__ == "__main__":
    main()
