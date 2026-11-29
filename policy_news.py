# -*- coding: utf-8 -*-
"""
政府網站的股市政策新聞：國務院（最新政策、要聞）、證監會要聞、人民銀行新聞、財政部、發改委、外匯局
  存進 macro.db 的 policy_news 表，一則一列，網址是唯一鍵（重複抓到不會重複存）：
    期間（發布日期）、來源、標題、相關度（2＝直接談資本市場／證券／上市公司，1＝貨幣、財政、稅、房地產、外匯等會影響股市，0＝其他）、
    命中的關鍵字、網址、摘要、首次抓到日
  每個來源各自獨立：某個網站這次連不上，只影響那一個，其他照存；紀錄裡會印每個來源抓到幾則、新增幾則。
  證監會要聞有 3,000 多則歷史：每次最多往回補 MAX_CSRC_PAGES 頁，補不完下次接著補；已經存過的頁面會停止。
"""
import html
import json
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

import requests

TZ = timezone(timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
TABLE = "policy_news"
MAX_CSRC_PAGES = 90
CSRC_JSON = ("https://www.csrc.gov.cn/searchList/a1a078ee0bc54721ab6b148884c784a8?_isAgg=true&_isJson=true"
             "&_pageSize=20&_template=index&_rangeTimeSort=true&_channelName=&page={p}")

# ---- 相關度關鍵字
HIGH = ("资本市场", "证券", "股票", "股市", "上市公司", "证监会", "退市", "减持", "增持", "回购", "IPO", "注册制", "北交所", "科创板",
        "创业板", "证券交易所", "期货", "衍生品", "融资融券", "印花税", "中央汇金", "汇金", "平准", "新国九条", "国九条", "并购重组",
        "中小投资者", "投资者保护", "投资者教育", "沪深港通", "港股通", "债券通", "互换通", "ETF", "做空", "量化交易", "量化投资", "分红",
        "市值管理", "社保基金", "险资", "保险资金", "养老金",
        # 「基金」太容易指別的（农业发展基金、科学基金、医疗保障基金…），只收明確是證券市場的說法
        "公募基金", "私募基金", "私募投资基金", "证券投资基金", "基金公司", "基金管理人", "基金销售", "基金托管")
MID = ("货币政策", "降准", "降息", "利率", "LPR", "存款准备金", "再贷款", "流动性", "公开市场", "财政政策", "专项债", "国债", "特别国债",
       "减税", "税收", "税", "房地产", "楼市", "汇率", "外汇", "人民币", "金融", "银行", "保险", "债券", "稳增长", "扩大内需", "消费",
       "投资", "产业政策", "新质生产力", "科技创新", "化债", "地方债", "关税", "贸易", "外资", "对外开放", "国有企业", "国企改革")


# 證監會要聞幾乎每則標題都有「證監會」「證券」，拿它們當關鍵字沒有鑑別力：這個來源不算這兩個詞，改用比較具體的詞；
# 沒命中任何詞的（會見外賓、黨建活動）算 1（至少是證券監管機構的新聞）
GENERIC_BY_SOURCE = {"证监会要闻": ("证监会", "证券")}
EXTRA_BY_SOURCE = {"证监会要闻": ("答记者问", "新闻发言人", "查处", "处罚", "违法", "信息披露", "常务会议", "稳市场", "稳预期", "投资者", "上市")}


def relevance(title, summary="", source=""):
    """(相關度 0／1／2, 命中的關鍵字)"""
    text = f"{title} {summary}"
    skip = GENERIC_BY_SOURCE.get(source, ())
    hi = [k for k in HIGH + EXTRA_BY_SOURCE.get(source, ()) if k in text and k not in skip]
    if hi:
        return 2, "、".join(hi[:6])
    mid = [k for k in MID if k in text]
    if mid:
        return 1, "、".join(mid[:6])
    return (1, "") if source in GENERIC_BY_SOURCE else (0, "")


def rescore(con):
    """用目前的關鍵字重新評分所有已存的列（調整關鍵字後舊資料也跟著更新）；回傳有變動的則數"""
    n = 0
    for rid, src, t, sm, rel, kw in con.execute(f'select rowid, "来源", "标题", "摘要", "相关度", "关键词" from {TABLE}').fetchall():
        r, k = relevance(t, sm or "", src)
        if (r, k) != (rel, kw):
            con.execute(f'update {TABLE} set "相关度"=?, "关键词"=? where rowid=?', (r, k, rid))
            n += 1
    con.commit()
    return n


# ---- 抓取小工具
def get(url, timeout=25, tries=3):
    err = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=UA, timeout=timeout)
            r.raise_for_status()
            return r.content.decode("utf-8", errors="replace")
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(2 * (i + 1))
    raise err


DATE_RE = re.compile(r"(20\d\d)[-./年](\d{1,2})[-./月](\d{1,2})")


def parse_list_html(text, base):
    """列表頁 → [{日期, 標題, 網址}]。
    日期只在「這個連結和相鄰連結之間」找，不會偷鄰居的日期；整頁統一一個方向（日期在標題後面，或在標題前面），
    看哪個方向找得到日期的連結比較多。"""
    anchors = list(re.finditer(r'<a\b[^>]*?href="([^"#][^"]*)"[^>]*>(.*?)</a>', text, re.S | re.I))
    cand = []
    for i, m in enumerate(anchors):
        href, inner = m.group(1), m.group(2)
        label = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", inner))).strip()
        t = re.search(r'title="([^"]+)"', m.group(0))
        title = (html.unescape(t.group(1)).strip() if t and len(t.group(1)) >= len(label) else label).replace("\u200b", "")
        if len(title) < 6 or not re.search(r"[\u4e00-\u9fff]", title) or href.lower().startswith(("javascript", "mailto")):
            continue
        nxt = anchors[i + 1].start() if i + 1 < len(anchors) else len(text)
        prv = anchors[i - 1].end() if i > 0 else 0
        after = DATE_RE.search(text[m.end():min(nxt, m.end() + 400)])
        before = DATE_RE.search(text[max(prv, m.start() - 400):m.start()])
        cand.append((href, title, after, before))
    use_after = sum(1 for c in cand if c[2]) >= sum(1 for c in cand if c[3])
    out, seen = [], set()
    for href, title, after, before in cand:
        d = after if use_after else before
        if not d:
            continue
        url = urljoin(base, href)
        if url in seen:
            continue
        seen.add(url)
        out.append({"日期": f"{d.group(1)}-{int(d.group(2)):02d}-{int(d.group(3)):02d}", "标题": title[:200], "网址": url, "摘要": ""})
    return out


def parse_gov_json(text):
    """國務院 JSON：[{TITLE, URL, DOCRELPUBTIME, SUB_TITLE}]"""
    out = []
    for x in json.loads(text):
        t, u, d = (x.get("TITLE") or "").strip(), x.get("URL") or "", (x.get("DOCRELPUBTIME") or "")[:10]
        if t and u and DATE_RE.match(d):
            out.append({"日期": d, "标题": t[:200], "网址": u, "摘要": (x.get("SUB_TITLE") or "")[:300]})
    return out


def parse_csrc_json(text):
    out = []
    for x in json.loads(text)["data"]["results"]:
        t, u, d = (x.get("title") or "").strip(), x.get("url") or "", (x.get("publishedTimeStr") or "")[:10]
        if u.startswith("//"):
            u = "https:" + u
        if t and u and DATE_RE.match(d):
            out.append({"日期": d, "标题": t[:200], "网址": u, "摘要": re.sub(r"\s+", " ", x.get("memo") or "")[:300]})
    return out


HTML_SOURCES = (
    ("人民银行新闻", "https://www.pbc.gov.cn/goutongjiaoliu/113456/113469/index.html"),
    ("财政部财政新闻", "https://www.mof.gov.cn/zhengwuxinxi/caizhengxinwen/"),
    ("发改委新闻发布", "https://www.ndrc.gov.cn/xwdt/xwfb/"),
    ("外管局外汇新闻", "https://www.safe.gov.cn/safe/whxw/index.html"),
)
GOV_JSON = (
    ("国务院最新政策", "https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json"),
    ("国务院要闻", "https://www.gov.cn/yaowen/liebiao/YAOWENLIEBIAO.json"),
)


# ---- 資料庫
def ensure(con):
    con.execute(f"""create table if not exists {TABLE}(
        "期間" text, "来源" text, "标题" text, "相关度" integer, "关键词" text, "网址" text primary key, "摘要" text, "首次抓到日" text)""")


def save(con, source, items, today):
    """新的網址才存（首次抓到日＝今天）；回傳新增幾則"""
    new = 0
    for it in items:
        rel, kw = relevance(it["标题"], it.get("摘要", ""), source)
        cur = con.execute(f'insert or ignore into {TABLE} values(?,?,?,?,?,?,?,?)',
                          (it["日期"], source, it["标题"], rel, kw, it["网址"], it.get("摘要", ""), today))
        new += cur.rowcount
    con.commit()
    return new


def update(con, log=print, fetch=get, max_csrc_pages=MAX_CSRC_PAGES, today=None):
    """抓全部來源。回傳 {來源: (抓到幾則, 新增幾則, 錯誤或 None)}"""
    ensure(con)
    today = today or datetime.now(TZ).date().isoformat()
    res = {}

    def run(name, fn):
        try:
            items = fn()
            new = save(con, name, items, today)
            res[name] = (len(items), new, None)
            log(f"  政策新聞 {name}：抓到 {len(items)} 則，新增 {new} 則")
        except Exception as e:  # noqa: BLE001
            res[name] = (0, 0, f"{type(e).__name__}: {str(e)[:120]}")
            log(f"  政策新聞 {name}：失敗 {type(e).__name__} {str(e)[:100]}")

    for name, url in GOV_JSON:
        run(name, lambda url=url: parse_gov_json(fetch(url)))
    for name, url in HTML_SOURCES:
        run(name, lambda url=url: parse_list_html(fetch(url), url))

    def csrc():
        """第 1 頁每次都看（抓新的）；更舊的頁面從「已存筆數」推算的位置接著補，每次最多 max_csrc_pages 頁；遇到空頁就結束"""
        stored = con.execute(f'select count(*) from {TABLE} where "来源"=?', ("证监会要闻",)).fetchone()[0]
        start = max(2, stored // 20 - 2)             # 往前多退 2 頁：新聞上面一直加新的，舊的會往下掉
        got = new = 0
        for p in [1] + list(range(start, start + max_csrc_pages)):
            items = parse_csrc_json(fetch(CSRC_JSON.format(p=p)))
            if not items:
                break
            got, new = got + len(items), new + save(con, "证监会要闻", items, today)
            time.sleep(0.3)
        return got, new

    try:
        got, new = csrc()
        res["证监会要闻"] = (got, new, None)
        log(f"  政策新聞 证监会要闻：抓到 {got} 則，新增 {new} 則")
    except Exception as e:  # noqa: BLE001
        res["证监会要闻"] = (0, 0, f"{type(e).__name__}: {str(e)[:120]}")
        log(f"  政策新聞 证监会要闻：失敗 {type(e).__name__} {str(e)[:100]}")
    changed = rescore(con)
    if changed:
        log(f"  政策新聞：依目前關鍵字重新評分，{changed} 則相關度有變")
    return res
