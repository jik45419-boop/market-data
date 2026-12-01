# -*- coding: utf-8 -*-
"""
日資料合併寬表 daily_panel：一天一列、約 100 個指標一欄，日期是 A 股交易日。

每個值的定義：「這一天晚上（A 股收盤後）已經能知道的最新數字」，所以回測可以直接用，不會偷看未來。
  mode "cn"    ：中國、港股（北京時間收盤前後公布）→ 當天就能知道
  mode "us"    ：歐美收盤在北京時間隔天凌晨 → 往後挪一天（週五的美股收盤，要到下週一才能用）；lag 再往後加幾天
  mode "avail" ：月、季資料 → 用表裡的「可用日」（公布日），公布後一直沿用到下一期
日資料超過 MAX_AGE 天沒更新就留空（來源停更時不要一直沿用舊值）。

欄位清單與來源見 SPECS；每次執行會寫一張說明表 daily_panel_cols。
某個來源這次抓失敗時，保留上次已經算好的那一欄。
"""
import sqlite3

import pandas as pd

START = "2005-01-04"
MAX_AGE = 10               # 日資料：最新一筆距今超過幾天就留空
STALE_DAYS = 4             # 「落後欄位數」：日資料最新一筆距今超過幾天算落後


def S(name, table, val, mode="cn", lag=0, where=None, scale=1.0, maxage=MAX_AGE, date="期間", note="",
      fn=None, cols=None, codes=None, agg=None):
    return dict(name=name, table=table, val=val, mode=mode, lag=lag, where=where or {}, scale=scale, maxage=maxage,
                date=date, note=note, fn=fn, cols=cols, codes=codes, agg=agg)


def _idx(n):
    return S(n, "cn_index_daily", "close", where={"品種": n}, note="收盤")


CN_FUT = (("沪铜", "铜 CU"), ("螺纹钢", "螺纹钢 RB"), ("铁矿石", "铁矿石 I"), ("焦煤", "焦煤 JM"), ("原油SC", "原油 SC"),
          ("豆粕", "豆粕 M"), ("生猪", "生猪 LH"))
OVERSEAS_FUT = (("COMEX黄金", "COMEX 黄金"), ("COMEX白银", "COMEX 白银"), ("COMEX铜", "COMEX 铜"),
                ("WTI原油", "NYMEX WTI 原油"), ("布伦特原油", "布伦特原油"), ("美国天然气", "NYMEX 天然气"))
MONTHLY = (
    ("CPI同比%", "cn_cpi", "全国-同比增长"), ("PPI同比%", "cn_ppi", "当月同比增长"),
    ("官方制造业PMI", "cn_pmi", "制造业-指数"), ("官方非制造业PMI", "cn_pmi", "非制造业-指数"),
    ("财新制造业PMI", "cn_pmi_cx_mfg", "制造业PMI"),
    ("M1同比%", "cn_money_supply", "货币(M1)-同比增长"), ("M2同比%", "cn_money_supply", "货币和准货币(M2)-同比增长"),
    ("社融增量(亿元)", "cn_social_financing", "社会融资规模增量"), ("出口同比%", "cn_trade", "当月出口额-同比增长"),
    ("社会消费品零售同比%", "cn_retail", "同比增长"), ("工业增加值同比%", "cn_ip", "同比增长"),
    ("GDP同比%", "cn_gdp", "国内生产总值-同比增长"),
)
US_MONTHLY = (
    ("美国CPI同比%", "美国:CPI:非季调:当月同比"), ("美国核心CPI同比%", "美国:核心CPI:季调:当月同比"),
    ("美国失业率%", "美国:失业率:季调"), ("美国新增非农(千人)", "美国:新增非农就业人数:当月值:季调"),
    ("美国ISM制造业PMI", "美国:供应管理协会(ISM):PMI:季调"), ("美国ISM服务业PMI", "美国:供应管理协会(ISM):服务业PMI:季调"),
)
FLOW_ALL = None
FLOW_HS300 = ("510300", "510310", "510330", "159919")

SPECS = (
    # ---- A 股指数
    [_idx(n) for n in ("上证指数", "深证成指", "沪深300", "上证50", "中证500", "中证1000", "创业板指", "科创50", "中证全指", "中证红利")]
    # ---- 市场寬度（自己用全市場日線算的）
    + [S("沪深主板创业板成交额(亿元)", "market_breadth", "成交额(亿元)", note="不含科创板、北交所"), S("上涨家数", "market_breadth", "上涨家数", note="沪深主板＋创业板，不含科创板、北交所"),
       S("下跌家数", "market_breadth", "下跌家数", note="沪深主板＋创业板，不含科创板、北交所"), S("涨停家数", "market_breadth", "涨停家数", note="沪深主板＋创业板，不含科创板、北交所"),
       S("跌停家数", "market_breadth", "跌停家数", note="沪深主板＋创业板，不含科创板、北交所"), S("站上20日线%", "market_breadth", "站上20日线%"),
       S("站上60日线%", "market_breadth", "站上60日线%"), S("站上250日线%", "market_breadth", "站上250日线%"),
       S("60日新高家数", "market_breadth", "60日新高家数"), S("60日新低家数", "market_breadth", "60日新低家数"),
       S("250日新高家数", "market_breadth", "250日新高家数"), S("250日新低家数", "market_breadth", "250日新低家数"),
       S("腾落线ADL", "market_breadth", "腾落线ADL")]
    # ---- 估值與情緒
    + [S("股息率%", "dividend_yield", "股息率"), S("股债利差", "equity_bond_spread", "股债利差", note="小数（0.05＝5%）"),
       S("巴菲特指标%", "buffett_index", None, cols=["总市值", "GDP"], fn=lambda d: d["总市值"] / d["GDP"] * 100, note="总市值÷GDP"),
       S("破净股占比", "below_net_asset", "below_net_asset_ratio"), S("大盘拥挤度", "congestion", "congestion"),
       S("全A本益比中位数", "a_pe", "middlePETTM", maxage=45, note="来源每月一笔")]
    + [S(f"波指_{n}", "qvix", "close", where={"品種": n}, note="期权隐含波动率；新指数上市前为空")
       for n in ("50ETF", "300ETF", "500ETF", "创业板ETF", "科创50ETF")]
    # ---- 資金面
    + [S("融资余额(亿元)", "margin_account", "融资余额"), S("融券余额(亿元)", "margin_account", "融券余额"),
       S("平均维持担保比例%", "margin_account", "平均维持担保比例"),
       S("北向净买入", "hsgt_north", "当日成交净买额", note="2024-08 起交易所不再公布"),
       S("南向净买入", "hsgt_south", "当日成交净买额")]
    + [S("沪深300ETF溢价率%", "etf_premium", "溢价率%", where={"基金代码": "510300"}),
       S("创业板ETF溢价率%", "etf_premium", "溢价率%", where={"基金代码": "159915"}),
       S("宽基ETF净申购合计(亿元)", "etf_flows", "估算净申购(亿元)", codes=FLOW_ALL, note="14 档宽基 ETF；份额折算日不计"),
       S("沪深300ETF净申购(亿元)", "etf_flows", "估算净申购(亿元)", codes=FLOW_HS300, note="510300／510310／510330／159919"),
       S("SPDR黄金ETF持仓(吨)", "gold_etf_spdr", "总库存", mode="us", lag=1)]
    # ---- 利率
    + [S("LPR1年%", "cn_lpr", "1年期LPR", maxage=None), S("LPR5年以上%", "cn_lpr", "5年期以上LPR", maxage=None),
       S("中国2年国债%", "cn_us_bond_yield", "中国国债收益率2年"), S("中国10年国债%", "cn_us_bond_yield", "中国国债收益率10年"),
       S("美国2年国债%", "cn_us_bond_yield", "美国国债收益率2年", mode="us"),
       S("美国10年国债%", "cn_us_bond_yield", "美国国债收益率10年", mode="us"),
       S("SHIBOR隔夜%", "cn_shibor", "O/N-定价"), S("FR007%", "cn_repo_fr", "FR007", date="date"),
       S("联邦基金有效利率%", "us_policy_rates_daily", "数值%", mode="us", where={"利率": "EFFR"}),
       S("SOFR%", "us_policy_rates_daily", "数值%", mode="us", where={"利率": "SOFR"})]
    # ---- 商品
    + [S("上海金(元/克)", "gold_sge_au9999", "close"), S("上海银(元/千克)", "silver_sge_ag9999", "close")]
    + [S(n, "cn_futures_main", "收盘价", where={"品種": k}, note="主力连续，换月会有跳空") for n, k in CN_FUT]
    + [S(n, "foreign_futures", "close", mode="us", where={"品種": k}) for n, k in OVERSEAS_FUT]
    + [S("BDI", "bdi", "最新值"), S("中国大宗商品价格指数", "cn_commodity_index", "最新值")]
    # ---- 匯率與美元
    + [S("美元兑人民币中间价", "cn_fx_central_parity", "美元", scale=0.01, note="元／美元"),
       S("美元指数", "dxy", "close", mode="us")]
    # ---- 海外市場與流動性
    + [S(n, "global_index", "close", mode="us", where={"品種": n}) for n in ("标普500", "纳斯达克", "道琼斯", "纳斯达克中国金龙")]
    + [S(n, "global_index", "close", where={"品種": n}, note="北京時間 16:00 收盤，當晚可用") for n in ("恒生指数", "恒生国企", "恒生科技")]
    + [S("VIX", "vix", "CLOSE", mode="us"), S("逆回购余额(亿美元)", "us_rrp", "接受金额(亿美元)", mode="us"),
       S("TGA余额(亿美元)", "us_tga", "TGA余额(百万美元)", mode="us", lag=1, scale=0.01, note="隔天傍晚才公布"),
       S("联准会持有证券(亿美元)", "us_fed_soma", "合计(亿美元)", mode="us", lag=1, note="每週三的数字，週四公布")]
    # ---- 期貨會員多空持倉（前 20 名會員；交易所收盤後公布，當天可用）
    + [S(f"股指期货_{v}{m}", "cffex_summary", f"股指期货_{v}{m}", maxage=10, note="前 20 名会员合计" if m != "多空比" else "多单合计÷空单合计")
       for v in ("IF", "IH", "IC", "IM") for m in ("多单合计", "空单合计", "净多单", "多空比")]
    + [S(f"股指期货_{p}净多单", "cffex_summary", f"股指期货_{p}净多单", note="四个品种合计；只算进入前 20 名的部分")
       for p in ("中信期货", "国泰君安", "海通期货", "华泰期货", "银河期货")]
    + [S(f"上期所_{v}{m}", "commodity_rank_shfe", m, date="_期", where={"品種": v}, note="前 20 名会员合计")
       for v in ("AU", "AG", "CU", "AL", "RB") for m in ("净多单", "多空比")]
    # 國債期貨會員持倉（中金所，前 20 名）
    + [S(f"国债期货_{v}{m}", "cffex_bond_rank", m, date="_期", where={"品種": v}, note="前 20 名会员合计")
       for v in ("TS", "TF", "T", "TL") for m in ("净多单", "多空比")]
    # CFTC 官方：每週二的持倉，週五公布（北京時間週六凌晨）→ 往後加 4 天；超過 21 天沒更新就留空
    + [S(n, "cftc_official", c, date="日期", lag=4, maxage=21, where={"品種": k}, note="每周；投机＝非商业，商业＝套保")
       for n, k, c in (("CFTC黄金投机净多", "黄金", "投机净多"), ("CFTC原油投机净多", "WTI原油", "投机净多"), ("CFTC白银投机净多", "白银", "投机净多"),
                       ("CFTC铜投机净多", "铜", "投机净多"), ("CFTC黄金商业净多", "黄金", "商业净多"), ("CFTC原油商业净多", "WTI原油", "商业净多"),
                       ("CFTC标普500投机净多", "标普500E-mini", "投机净多"), ("CFTC纳斯达克投机净多", "纳斯达克E-mini", "投机净多"),
                       ("CFTC_VIX投机净多", "VIX", "投机净多"), ("CFTC美元指数投机净多", "美元指数", "投机净多"),
                       ("CFTC美债10年投机净多", "美债10年", "投机净多"))]
    + [S("比特币(美元)", "btc_daily", "close", date="日期", mode="us"),
       S("成交额前5%占比%", "market_breadth", "成交额前5%占比%", note="大盘拥挤度的自算版：成交额最大的前 5% 个股占全市场成交额的比例")]
    # ---- 政府網站的政策新聞數（週末、休市日的新聞算進下一個交易日；沒有新聞的日子是 0，不是沿用前一天）
    + [S("政策新闻数", "policy_news", None, cols=["相关度"], fn=lambda d: pd.Series(1.0, index=d.index), agg="count",
         maxage=None, note="国务院、证监会、人行、财政部、发改委、外管局当天发布的新闻则数"),
       S("高相关政策新闻数", "policy_news", None, cols=["相关度"], fn=lambda d: (d["相关度"] == 2).astype(float), agg="count",
         maxage=None, note="标题或摘要直接谈资本市场、证券、上市公司等")]
    # ---- 月、季資料（依「可用日」沿用到下一期）
    + [S(n, t, v, mode="avail", date="可用日", maxage=None, note="月／季资料，公布日起沿用") for n, t, v in MONTHLY]
    + [S(n, "us_macro", "数值", mode="avail", date="可用日", maxage=None, where={"指标": k}, note="月资料，公布日起沿用")
       for n, k in US_MONTHLY]
)

MERGED_DROP = (
    "cn_index_daily", "global_index", "cn_futures_main", "foreign_futures", "gold_sge_au9999", "silver_sge_ag9999",
    "qvix", "vix", "dxy", "cn_us_bond_yield", "cn_shibor", "hsgt_north", "hsgt_south", "margin_sse", "margin_szse",
    "margin_account", "dividend_yield", "equity_bond_spread", "buffett_index", "below_net_asset", "congestion", "bdi",
    "cn_commodity_index", "us_rrp", "us_fed_soma", "us_tga", "us_policy_rates_daily", "etf_premium", "etf_flows",
    "cn_fx_central_parity", "gold_etf_spdr", "cn_lpr",
)


def _has(con, t):
    return con.execute("select 1 from sqlite_master where type='table' and name=?", (t,)).fetchone() is not None


def _series(con, sp):
    """一個指標 → (availability 日期, 數值) 的 DataFrame；來源表不存在或沒資料回傳 None"""
    t = sp["table"]
    if not _has(con, t):
        return None
    have = [r[1] for r in con.execute(f'pragma table_info("{t}")')]
    need = [sp["date"]] + list(sp["where"]) + (sp["cols"] or [sp["val"]])
    if sp["codes"] is not None or sp["table"] == "etf_flows":
        need.append("基金代码")
    need = list(dict.fromkeys(need))
    if any(c not in have for c in need):
        return None
    q = f'select {",".join(chr(34) + c + chr(34) for c in need)} from "{t}"'
    params = []
    if sp["where"]:
        q += " where " + " and ".join(f'"{k}"=?' for k in sp["where"])
        params = list(sp["where"].values())
    df = pd.read_sql(q, con, params=params)
    if df.empty:
        return None
    if t == "etf_flows":
        df["基金代码"] = df["基金代码"].astype(str).str.strip()
        if sp["codes"] is not None:
            df = df[df["基金代码"].isin(sp["codes"])]
    d = pd.to_datetime(df[sp["date"]].astype(str).str[:10], errors="coerce")
    v = sp["fn"](df) if sp["fn"] else df[sp["val"]]
    v = pd.to_numeric(v, errors="coerce") * sp["scale"]
    out = pd.DataFrame({"d": d, "v": v}).dropna()
    if sp["agg"] == "count":             # 計數欄：同一天加總，之後在 build_panel 排進交易日
        return out.groupby("d", as_index=False)["v"].sum().rename(columns={"d": "a"})[["a", "v"]]
    if t == "etf_flows":                 # 多檔基金：同一天加總
        out = out.groupby("d", as_index=False)["v"].sum(min_count=1).dropna()
    if out.empty:
        return None
    shift = (1 + sp["lag"]) if sp["mode"] == "us" else sp["lag"]
    out["a"] = out["d"] + pd.Timedelta(days=shift) if shift else out["d"]
    return out.sort_values("a").drop_duplicates("a", keep="last")[["a", "v"]]


def calendar(con, old=None):
    """A 股交易日：用上證指數日線的日期；表不在（這次抓失敗）就沿用上次面板的日期"""
    if _has(con, "cn_index_daily"):
        d = pd.read_sql('select "期間" from cn_index_daily where "品種"=? and "期間">=?', con, params=("上证指数", START))
        if len(d):
            return sorted(set(d["期間"].astype(str).str[:10]))
    if old is not None and len(old):
        return sorted(old["期間"].astype(str))
    return None


def build_panel(con, specs=SPECS, old=None):
    cal = calendar(con, old)
    if cal is None:
        raise RuntimeError("沒有上證指數日線，也沒有上次的面板，無法建立日期")
    left = pd.DataFrame({"d": pd.to_datetime(cal)})
    oldx = old.set_index("期間") if old is not None and len(old) else None
    cols, behind = {}, pd.Series(0, index=range(len(cal)))
    for sp in specs:
        s = _series(con, sp)
        if s is not None and sp["agg"] == "count":
            # 新聞日期落在週末、休市日的，算進下一個交易日；第一則新聞之前是「沒資料」（空），之後沒有新聞的日子是 0
            pos = left["d"].searchsorted(s["a"], side="left")
            v = pd.Series(0.0, index=range(len(cal)))
            v[left["d"] < s["a"].min()] = float("nan")
            for p_, x in zip(pos, s["v"]):
                if p_ < len(cal):
                    v.iloc[p_] += x
            cols[sp["name"]] = v.values
            continue
        if s is not None:
            m = pd.merge_asof(left, s.assign(a2=s["a"]), left_on="d", right_on="a", direction="backward")
            age = (m["d"] - m["a2"]).dt.days
            v = m["v"]
            if sp["maxage"] is not None:
                v = v.where(age <= sp["maxage"])
                behind = behind + ((age > STALE_DAYS) & v.notna()).astype(int)
            v = pd.Series(v.values, index=cal)
            if oldx is not None and sp["name"] in oldx.columns and v.notna().any():
                # 來源只提供最近約十年（例如新浪期貨），視窗每天往前滑；原表已刪、面板是唯一的歷史，
                # 所以「來源已經不涵蓋的更早日期」保留上次面板的值，不要跟著丟掉
                first = v.first_valid_index()
                early = [d for d in cal if d < first]
                if early:
                    v.loc[early] = oldx[sp["name"]].reindex(early).values
            cols[sp["name"]] = v.values
        elif oldx is not None and sp["name"] in oldx.columns:
            cols[sp["name"]] = oldx[sp["name"]].reindex(cal).values       # 這次來源抓失敗：保留上次那一欄
    df = pd.DataFrame(cols)
    df.insert(0, "期間", cal)
    df["落后栏位数"] = behind.values
    return df


def columns_doc(specs=SPECS):
    mode = {"cn": "当天可用", "us": "往后挪 1 天（欧美收盘在北京时间隔天凌晨）", "avail": "依可用日（公布日）"}
    return pd.DataFrame([{"列名": s["name"], "来源表": s["table"], "来源栏": s["val"] or "（计算）",
                          "对齐": mode[s["mode"]] + (f"，再晚 {s['lag']} 天" if s["lag"] else ""),
                          "过旧留空(天)": s["maxage"] if s["maxage"] is not None else "不限",
                          "说明": s["note"]} for s in specs])


def drop_merged(con, tables=MERGED_DROP):
    """面板建好後，刪掉已經併進去的日資料表（下次執行會重新抓；進度要靠舊資料的表不在這個清單）"""
    n = 0
    for t in tables:
        if _has(con, t):
            con.execute(f'drop table "{t}"')
            con.execute("delete from _datasets where id=?", (t,))
            n += 1
    con.commit()
    return n
