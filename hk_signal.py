# -*- coding: utf-8 -*-
"""每日開市前訊號：策略 B ＋ ADR 隔夜篩選（騰訊、阿里、7226／7552），由 hk_job.py 抓完數據後呼叫

輸出到 Drive 的 market-data 資料夾：
- 港股B＋ADR訊號_今日.txt：下一個港股交易日的訊號（檔案 ID 固定，每次原地更新）
- 港股B＋ADR訊號_歷史.csv：2020 年起每個港股交易日的訊號（每次從數據重新計算）
  議息和零售銷售日期表從 2026-12 開始，更早的日子「不做原因」不會標這兩項；要看新聞或競價的規則也不會標
  跟《B＋ADR回測報告》的交易日約 99% 相同，差異來自 Yahoo 數據修訂和 ADR 隔夜接近 0 的日子

規則（見《B＋ADR回測報告》）：
- B：前一個美股交易日納指 100 收市漲跌 ≤ -0.26% → 做多，否則做空
- ADR 隔夜：ADR 收市 × 美元兌港元 ÷ 換算股數 ÷ 同一天港股收市 − 1，減去之前 60 天的中位數
  騰訊 TCEHY 1:1、阿里 BABA 1:8；7226／7552 用兩者平均。ADR 跟 B 同向才交易
- 第 3 版（2026-12-10）：只有阿里強訊號（同向且 |ADR 隔夜| ≥ 1%）用真錢；騰訊、7226／7552、阿里弱訊號只記紙上
  （實測牛熊證來回差價約正股 23–28bp，弱訊號和騰訊扣成本後是負數）
- 第 4 版（2026-12-11）：止損 2.5%；14:00–15:55 之間平倉（等收市的話 15:58–15:59）；美股假期翌日不做；
  未收市的美股交易日不用（工作在美股交易時段執行也不會誤用盤中價）
- 不做：聯儲局議息公布日（美國日期＝港股當天）、美國零售銷售公布後第一個港股交易日、
  美股假期翌日（訊號港股前一日已用過）、政治局非經濟會議翌日（要看新聞）、09:20 個股跳空跟恒指相差 ≥ 3%（要看競價）
- 減半：VIX ≥ 30、恒指前一天跌 ≥ 2%、恒指 20 天波動（年化）≥ 30%、人大開幕、政治局經濟會議當日和翌日、中央經濟工作會議期間
"""
import datetime as dt
import os

import numpy as np
import pandas as pd

TODAY_FILE = "港股B＋ADR訊號_今日.txt"
HIST_FILE = "港股B＋ADR訊號_歷史.csv"
# 聯儲局議息公布日（美國日期），聯儲局網站 2026-12-04 的日程；2027 年為暫定，每年核對一次
FOMC_DATES = {"2026-12-09", "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15",
              "2027-10-27", "2027-11-17"}
# 美國零售銷售公布日（美國日期），美國人口普查局 2026-12-04 的日程；2028 年起到 census.gov/retail/release_schedule.html 更新
RETAIL_DATES = {"2026-12-16", "2027-01-15", "2027-02-17", "2027-03-16", "2027-04-16", "2027-05-14", "2027-06-16",
                "2027-07-16", "2027-08-16", "2027-09-16", "2027-10-15", "2027-11-16", "2027-12-15"}
CAL_END = "2027-12-31"
STRONG = 1.0   # 阿里強訊號門檻：|ADR 隔夜（已扣中位數）| ≥ 1%
NAMES = {"ndx": "納斯達克100 (美國日期)", "vix": "VIX 恐慌指數 (美國日期)", "fx": "美元兌港元", "hsi": "恒生指數",
         "tcehy": "騰訊ADR TCEHY (美國日期)", "baba": "阿里ADR BABA (美國日期,1股=8港股)",
         "t": "騰訊 0700", "a": "阿里巴巴 9988"}


def _close(df, name):
    s = df[(df["週期"] == "日線") & (df["標的"] == name)].set_index("時間_香港")["收市"].astype(float)
    return s[~s.index.duplicated(keep="last")].sort_index()


def _next_weekday(d):
    d = d + dt.timedelta(days=1)
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    return d


def build(df, now_hk=None):
    """每個港股交易日一行（跟回測一樣）：用該日之前最後一個美股交易日的數據"""
    c = {k: _close(df, v) for k, v in NAMES.items()}
    if now_hk is not None:
        # 美股收市＝香港時間翌日 04:00（夏令）或 05:00（冬令）；未收市的一日是盤中價，不能用
        for k in ["ndx", "vix", "tcehy", "baba"]:
            c[k] = c[k][[x + pd.Timedelta(hours=29) <= pd.Timestamp(now_hk) for x in c[k].index]]
    nret = c["ndx"].pct_change()
    hsi_r = c["hsi"].pct_change()
    hsi_vol = hsi_r.rolling(20).std() * np.sqrt(247)
    days = list(c["hsi"].index[c["hsi"].index >= "2019-06-01"])
    # 美股已收市、但港股還沒開市 → 加上下一個港股交易日（遇港股假期要順延）
    # 美股假期翌日早上：美股沒有新收市，但港股今天照開 → 也要加上今天（會標「美股假期翌日」不做）
    new_hk_morning = now_hk is not None and now_hk.date() > days[-1].date() and now_hk.hour < 16
    if c["ndx"].index[-1] >= days[-1] or new_hk_morning:
        days.append(pd.Timestamp(_next_weekday(days[-1].date())))
    rows = []
    for i, d in enumerate(days):
        us = nret.index[nret.index < d]
        if not len(us) or i == 0:
            continue
        u, prev = us[-1], days[i - 1]
        r = {"港股日": d.date(), "美股日期": u.date(), "納指%": nret[u] * 100, "VIX": c["vix"].get(u, np.nan),
             "恒指前日%": hsi_r.get(prev, np.nan) * 100, "恒指20天波動%": hsi_vol.get(prev, np.nan) * 100,
             "_last_hk": prev.date()}
        for k, adr, ratio, hk in [("騰訊", "tcehy", 1.0, "t"), ("阿里", "baba", 8.0, "a")]:
            a, h = c[adr], c[hk]
            f = c["fx"][c["fx"].index <= u]
            # ADR 收市對比同一個日曆日的港股收市；那天港股休市就沒有數據
            r[k + "_raw"] = (a[u] * f.iloc[-1] / ratio / h[u] - 1) if (u in a.index and u in h.index and len(f)) else np.nan
        rows.append(r)
    D = pd.DataFrame(rows)
    for k in ["騰訊", "阿里"]:
        D[k + "ADR隔夜%"] = (D[k + "_raw"] - D[k + "_raw"].rolling(60, min_periods=20).median().shift(1)) * 100
    D["7226/7552ADR隔夜%"] = D[["騰訊ADR隔夜%", "阿里ADR隔夜%"]].mean(axis=1, skipna=False)
    D["B方向"] = np.where(D["納指%"] <= -0.26, "做多", "做空")
    for k in ["騰訊", "阿里", "7226/7552"]:
        v = D[k + "ADR隔夜%"]
        same = ((D["B方向"] == "做多") & (v > 0)) | ((D["B方向"] == "做空") & (v <= 0))
        if k == "阿里":
            ok = np.where(v.abs() >= STRONG, "同向・強訊號→交易", "同向・弱訊號→不做（記紙上）")
        else:
            ok = "同向→只記紙上"
        D[k] = np.where(v.isna(), "無資料", np.where(same, ok, "反向→不做"))
    skip, half = [], []
    for _, r in D.iterrows():
        s, h = [], []
        ds = r["港股日"].isoformat()
        if ds in FOMC_DATES:
            s.append("議息公布日")
        if r["_last_hk"] and r["美股日期"] < r["_last_hk"]:
            s.append("美股假期翌日（訊號已用過）")
        d = r["港股日"]
        last = r["_last_hk"].isoformat() if r["_last_hk"] else ""
        if any(last <= x < ds for x in RETAIL_DATES):
            s.append("零售銷售公布後首日")
        if r["VIX"] >= 30:
            h.append("VIX≥30")
        if r["恒指前日%"] <= -2:
            h.append("恒指前日跌≥2%")
        if r["恒指20天波動%"] >= 30:
            h.append("恒指20天波動≥30%")
        if d.month == 3 and (d.day == 5 or (d.weekday() == 0 and d.day in (6, 7))):
            h.append("人大開幕")
        skip.append("、".join(s)); half.append("、".join(h))
    D["不做原因"], D["減半原因"] = skip, half
    D["處理"] = np.where(D["不做原因"] != "", "全部不做", np.where(D["減半原因"] != "", "注碼減半", "正常"))
    cols = ["港股日", "美股日期", "納指%", "B方向", "騰訊ADR隔夜%", "阿里ADR隔夜%", "7226/7552ADR隔夜%",
            "騰訊", "阿里", "7226/7552", "VIX", "恒指前日%", "恒指20天波動%", "處理", "不做原因", "減半原因"]
    return D[cols]


def today_text(D, now_hk):
    r = D.iloc[-1]
    L = [f"港股 B＋ADR 開市前訊號（更新於香港時間 {now_hk:%Y-%m-%d %H:%M}）",
         f"適用港股交易日：{r['港股日']}（如遇港股假期順延）｜用美股 {r['美股日期']} 收市數據", ""]
    if r["港股日"] <= now_hk.date() and now_hk.hour >= 12:
        L += ["⚠ 這是今天（已開市）的訊號，只供記錄；下一個交易日的訊號在香港時間 06:07 後更新（GitHub 有時延遲，請看第一行的更新時間）。", ""]
    if "美股假期翌日" in r["不做原因"]:
        L += [f"⚠ 美股前一晚休市：這個訊號（美股 {r['美股日期']}）港股前一日已經用過，今天全部不做（記紙上）。", ""]
    if (now_hk.date() - r["美股日期"]).days > 4:
        L += ["⚠ 美股數據超過 4 天，可能是長假或數據未更新，不要用。", ""]
    L.append(f"前晚納指 100：{r['納指%']:+.2f}% → B 方向：{r['B方向']}")
    L.append(f"VIX {r['VIX']:.1f}｜恒指前日 {r['恒指前日%']:+.2f}%｜恒指 20 天波動 {r['恒指20天波動%']:.0f}%")
    if r["VIX"] < 15:
        L.append("VIX < 15：B 歷來較弱，可減注")
    L.append(f"處理：{r['處理']}" + (f"（{r['不做原因']}）" if r["不做原因"] else "") +
             (f"（{r['減半原因']}）" if r["減半原因"] else ""))
    L.append("")
    多 = r["B方向"] == "做多"
    for k, prod in [("騰訊", "騰訊 10 倍" + ("牛證" if 多 else "熊證")), ("阿里", "阿里 10 倍" + ("牛證" if 多 else "熊證")),
                    ("7226/7552", "7226（2 倍做多）" if 多 else "7552（2 倍做空）")]:
        v = r[k + "ADR隔夜%"]
        L.append(f"  {k:<9} ADR 隔夜（已扣平常溢價）{'無資料' if pd.isna(v) else f'{v:+.2f}%':>8}｜{r[k]}｜工具：{prod}")
    d = r["港股日"]
    L += ["", "要自己確認："]
    if (d.month in (4, 7) and d.day >= 20) or (d.month == 12 and d.day <= 20):
        L.append("・現在是政治局經濟會議" + ("和中央經濟工作會議" if d.month == 12 else "") + "的月份：開會當日和翌日（工作會議為會議期間）注碼減半")
    L += ["・前一個交易日如有「中共中央政治局召开会议」新聞、而內容不是經濟形勢 → 今天不做",
          "・業績公布當天及翌日不做該股；09:20 競價個股跳空跟恒指跳空相差 ≥ 3% 不做該股",
          "・09:31–09:35 限價盤進場（09:45 前買不到就不做）；止損＝正股反向 2.5%；不設止賺",
          "・14:00–15:55 之間平倉（等收市的話 15:58–15:59）",
          "・只有阿里強訊號用真錢：揀 100 份換 1 股的 10 倍牛熊證，每次總資金 25%；騰訊、7226／7552、弱訊號只記紙上",
          "・詳細規則見《交易規則完整手冊》第 4 版"]
    if d.isoformat() > CAL_END:
        L.append("⚠ 議息和零售銷售日期表只到 2027 年底，請更新 hk_signal.py")
    L += ["", "回測結果不代表未來表現。ADR 篩選只在 2020–2026 年有效，沒有更早的樣本外驗證。"]
    return "\n".join(L)


def run(df, st, tmp):
    now_hk = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(hours=8)
    D = build(df, now_hk)
    txt = today_text(D, now_hk)
    print(txt, flush=True)
    st.put_text(TODAY_FILE, txt)
    H = D[D["港股日"] >= dt.date(2020, 1, 1)].round(3)
    path = os.path.join(tmp, HIST_FILE)
    H.to_csv(path, index=False, encoding="utf-8-sig")
    st.upload(path, HIST_FILE, mimetype="text/csv")
    print(f"已上傳 {HIST_FILE}：{len(H):,} 行", flush=True)
