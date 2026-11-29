#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""政策新聞：列表頁解析（相對網址、日期）、JSON 解析、相關度、重複網址不重複存、來源各自獨立、證監會回補可以續傳"""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import policy_news as pn  # noqa: E402

# 1 相關度
assert pn.relevance("证监会发布《上市公司董事会秘书监管规则》")[0] == 2
assert pn.relevance("央行宣布下调存款准备金率0.5个百分点")[0] == 1
assert pn.relevance("财政部党组理论学习中心组开展集体学习研讨")[0] == 0
assert "减持" in pn.relevance("证监会就减持新规答记者问")[1]
# 政府網站常見的「基金」「互聯互通」不是股市：不能算高相關
assert pn.relevance("蓝佛安会见国际农业发展基金总裁拉里奥")[0] == 0
assert pn.relevance("国家自然科学基金条例")[0] == 0 and pn.relevance("基金会管理条例")[0] == 0
assert pn.relevance("亚太经合组织互联互通蓝图")[0] == 0
assert pn.relevance("国务院办公厅关于促进政府投资基金高质量发展的指导意见")[0] == 1
assert pn.relevance("私募投资基金监督管理条例")[0] == 2 and pn.relevance("沪深港通扩容")[0] == 2

# 1b 證監會要聞：「證監會」「證券」不算（每則都有），改看具體的詞；其他來源照舊
R = lambda t, src="证监会要闻": pn.relevance(t, "", src)[0]  # noqa: E731
assert R("中国证监会有关部门负责人就近期稳市场稳预期相关工作答记者问") == 2 and R("中国证监会同意瓦楞原纸期货和期权注册") == 2
assert R("吴清主席会见印度驻华大使魏嘉盟") == 1 and R("中国证监会在沪召开国际顾问委员会第23次会议") == 1
assert R("国务院办公厅转发中国证监会等部门的通知", "国务院最新政策") == 2          # 其他來源：「證監會」仍算
# 重新評分：舊資料跟著新關鍵字更新
con0 = sqlite3.connect(":memory:"); pn.ensure(con0)
con0.execute('insert into policy_news values(?,?,?,?,?,?,?,?)', ("2026-11-27", "证监会要闻", "中国证监会有关部门负责人答记者问", 1, "", "https://x/1", "", "2026-11-28"))
assert pn.rescore(con0) == 1 and con0.execute('select 相关度 from policy_news').fetchone()[0] == 2 and pn.rescore(con0) == 0

# 2 列表頁：相對網址補成完整、日期在附近、太短的標題與導覽連結不收
page = '''<ul><li><a href="./202611/t20261127_4005566.htm" title="财政部：进一步支持资本市场稳定运行">财政部：进一步支持…</a><span>2026-11-27</span></li>
<li><a href="/safe/2026/1127/28178.html">国家外汇管理局公布2026年10月我国国际收支数据</a> <em>2026.11.27</em></li>
<li><a href="/rmyh/index.html">新闻</a> 2026-11-27</li><li><a href="javascript:void(0)">这是一个脚本连结的标题很长</a>2026-11-27</li>
<li><a href="./a.htm">没有日期的这一则新闻标题也很长</a></li></ul>'''
it = pn.parse_list_html(page, "https://www.mof.gov.cn/zhengwuxinxi/caizhengxinwen/")
assert [x["日期"] for x in it] == ["2026-11-27", "2026-11-27"], it
assert it[0]["网址"] == "https://www.mof.gov.cn/zhengwuxinxi/caizhengxinwen/202611/t20261127_4005566.htm" and "资本市场" in it[0]["标题"]
assert it[1]["网址"] == "https://www.mof.gov.cn/safe/2026/1127/28178.html"

# 3 JSON
g = pn.parse_gov_json(json.dumps([{"TITLE": "基金会管理条例", "URL": "https://www.gov.cn/a.htm", "DOCRELPUBTIME": "2026-11-10", "SUB_TITLE": ""},
                                  {"TITLE": "", "URL": "https://x", "DOCRELPUBTIME": "2026-11-10"}]))
assert len(g) == 1 and g[0]["日期"] == "2026-11-10"
c = pn.parse_csrc_json(json.dumps({"data": {"results": [{"title": "证监会要闻一则", "url": "//www.csrc.gov.cn/c1.shtml",
                                                          "publishedTimeStr": "2026-11-27 18:53:52", "memo": "摘要 内容"}]}}))
assert c[0]["网址"] == "https://www.csrc.gov.cn/c1.shtml" and c[0]["日期"] == "2026-11-27"

# 4 存檔：同網址不重複；來源各自獨立
con = sqlite3.connect(":memory:")
pn.ensure(con)
assert pn.save(con, "A", g, "2026-11-28") == 1 and pn.save(con, "A", g, "2026-11-29") == 0
assert con.execute('select "首次抓到日" from policy_news').fetchone()[0] == "2026-11-28"

# 5 update：一個來源失敗不影響其他；證監會回補可續傳
def csrc_page(p, total=130, per=20):
    lo, hi = (p - 1) * per, min(p * per, total)
    rows = [{"title": f"证监会新闻第{i}则关于上市公司", "url": f"//www.csrc.gov.cn/c{i}.shtml", "publishedTimeStr": f"2026-01-{1 + i % 28:02d} 10:00:00", "memo": ""}
            for i in range(lo, hi)]
    return json.dumps({"data": {"results": rows}})


calls = []


def fake_fetch(url, **kw):
    calls.append(url)
    if "pbc.gov.cn" in url:
        raise RuntimeError("連不上")
    if "searchList" in url:
        return csrc_page(int(url.rsplit("page=", 1)[1]))
    if url.endswith(".json"):
        return json.dumps([{"TITLE": "国务院印发资本市场相关通知", "URL": "https://www.gov.cn/" + url[-12:], "DOCRELPUBTIME": "2026-11-20"}])
    return '<a href="/x/1.html" title="发改委发布稳增长政策新闻">t</a> 2026-11-26'


con2 = sqlite3.connect(":memory:")
logs = []
r = pn.update(con2, log=logs.append, fetch=fake_fetch, max_csrc_pages=5, today="2026-11-29")
assert r["人民银行新闻"][2] and r["财政部财政新闻"][2] is None and r["国务院最新政策"][1] == 1, r
n1 = con2.execute('select count(*) from policy_news where "来源"=?', ("证监会要闻",)).fetchone()[0]
assert n1 == 120, n1                                    # 第 1 頁＋第 2～6 頁（共 6 頁 × 20）
r2 = pn.update(con2, log=lambda *_: None, fetch=fake_fetch, max_csrc_pages=5, today="2026-11-30")
n2 = con2.execute('select count(*) from policy_news where "来源"=?', ("证监会要闻",)).fetchone()[0]
assert n2 == 130, n2                                    # 接著往更舊的頁面補完（共 130 則，第 8 頁是空頁）
r3 = pn.update(con2, log=lambda *_: None, fetch=fake_fetch, max_csrc_pages=5, today="2026-12-01")
assert r3["证监会要闻"][1] == 0                          # 全部補完後只剩看第 1 頁，沒有新增
print("政策新聞測試通過")
