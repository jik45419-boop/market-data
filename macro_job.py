# -*- coding: utf-8 -*-
"""GitHub Actions 用：從 Drive 下載 macro.db.gz → 更新 → 上傳 macro.db.gz 和 Excel（股市相关数据_历年.xlsx）"""
import os
import sqlite3
import sys
from pathlib import Path

import breadth
import news_sentiment
import policy_news
import macro
from common import gunzip_file, gzip_file, notice
from store import get_store

DATA = macro.DATA
DB = macro.DB
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


SMALL_TABLES = ("daily_panel", "daily_panel_cols", "fred", "_datasets")
SMALL_LIMIT = 9 * 1024 * 1024      # Drive 連接工具一次最多下載 10MB，留一點餘量


def export_small(store):
    """另存一份小檔 macro_small.db.gz（只有合併寬表、欄位說明、FRED 和數據清單），讓 Claude 能從 Drive 直接下載。
    出錯只記警告，不影響主流程。超過 9MB 時先拿掉 FRED，還是太大就不上傳。"""
    small = DATA / "macro_small.db"
    gz = DATA / "macro_small.db.gz"
    try:
        for drop in ((), ("fred",)):
            small.unlink(missing_ok=True)
            con = sqlite3.connect(str(small))
            con.execute("attach database ? as src", (str(DB),))
            have = {r[0] for r in con.execute("select name from src.sqlite_master where type='table'")}
            for t in SMALL_TABLES:
                if t in have and t not in drop:
                    con.execute(f'create table "{t}" as select * from src."{t}"')
            con.commit()
            con.execute("detach database src")
            con.execute("vacuum")
            con.close()
            gzip_file(small, gz)
            size = gz.stat().st_size
            if size <= SMALL_LIMIT:
                store.upload(gz, gz.name)
                print(f"已上傳 {gz.name}（{size / 1e6:.1f} MB；{'不含 ' + '、'.join(drop) if drop else '含全部小表'}）", flush=True)
                return
        print(f"::warning title=小檔太大::{gz.name} 有 {size / 1e6:.1f} MB，超過 9MB，這次沒上傳", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"::warning title=小檔匯出失敗::{type(e).__name__}: {str(e)[:300]}", flush=True)


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    store = get_store()
    gz = DATA / "macro.db.gz"
    if "macro.db.gz" in store.files:
        store.download("macro.db.gz", gz)
        gunzip_file(gz, DB)
        print("已下載上次的 macro.db", flush=True)
    else:
        print("Drive 上還沒有 macro.db，從頭抓", flush=True)

    only = {x for x in os.environ.get("ONLY", "").split(",") if x.strip()} or None

    # 政府網站的政策新聞：先抓，這樣後面合併寬表當天就有最新的每日則數。每個來源各自獨立，失敗只記在 _datasets.last_error
    if not only or "policy_news" in only:
        con = macro.open_db(DB)
        name = "政府网站股市政策新闻（国务院、证监会、人民银行、财政部、发改委、外管局）"
        try:
            res = policy_news.update(con, log=macro.log)
            failed = {k: v[2] for k, v in res.items() if v[2]}
            macro.mark(con, "policy_news", name, "政策事件", "各政府网站", "逐则累积",
                       "相关度 2＝直接谈资本市场、证券、上市公司，1＝货币财政税房地产外汇等，0＝其他；证监会要闻有 3 千多则历史，分批补",
                       not failed, "；".join(f"{k}：{e}" for k, e in failed.items()) or None)
        except Exception as e:  # noqa: BLE001
            macro.mark(con, "policy_news", name, "政策事件", "各政府网站", "逐则累积", "", False, f"{type(e).__name__}: {str(e)[:200]}")
            macro.log(f"政策新聞失敗：{type(e).__name__} {e}")
        con.close()

    ok, bad = macro.run(only, budget_min=float(os.environ.get("BUDGET_MIN", "300")))

    # 市場寬度：用同一個 Drive 資料夾裡的 A 股日線數據包計算（第一次要下載全部數據包，之後只讀最近 15 個月）
    if not only or "market_breadth" in only:
        con = macro.open_db(DB)
        try:
            n = breadth.update(store, con, DATA / "packs", log=macro.log,
                               max_minutes=float(os.environ.get("BREADTH_MIN", "120")))
            macro.mark(con, "market_breadth", "市场宽度（涨跌停家数、站上均线比例、新高新低、腾落线）", "估值情绪",
                       "用 A 股日线数据包自行计算", "自算", "沪深主板＋创业板；漲跌停按主板 10%、ST 5%、创业板 2020-08-24 起 20%", True)
            last, cnt = con.execute('select max("期間"), count(*) from market_breadth').fetchone()
            macro.log(f"市場寬度：新增 {n} 天；資料庫最新日期 {last}，共 {cnt} 天")
        except Exception as e:  # noqa: BLE001
            macro.mark(con, "market_breadth", "市场宽度（涨跌停家数、站上均线比例、新高新低、腾落线）", "估值情绪",
                       "用 A 股日线数据包自行计算", "自算", "", False, f"{type(e).__name__}: {str(e)[:200]}")
            macro.log(f"市場寬度失敗：{type(e).__name__} {e}")
        con.close()

    # 新聞情緒：用 news 資料夾裡 news_live.py 存的每日新聞計算
    if not only or "news_sentiment" in only:
        con = macro.open_db(DB)
        name = "新闻情绪（利多／利空则数、情绪指数、增持减持回购公告数）"
        try:
            news_sentiment.update(store, con, DATA / "news", log=macro.log)
            macro.mark(con, "news_sentiment", name, "估值情绪", "用 news_live 存的每日新闻自行计算", "自算",
                       "关键字判断，只是粗略的情绪温度计；2026-11 开始有新闻存档", True)
        except Exception as e:  # noqa: BLE001
            macro.mark(con, "news_sentiment", name, "估值情绪", "用 news_live 存的每日新闻自行计算", "自算", "", False,
                       f"{type(e).__name__}: {str(e)[:200]}")
            macro.log(f"新聞情緒失敗：{type(e).__name__} {e}")
        con.close()

    con = macro.open_db(DB)
    for t, issue, n in macro.quality_report(con):
        macro.log(f"品質檢查：{t} {issue} {n} 筆")
    print("::group::資料摘要（每張表一行）", flush=True)
    for ln in macro.data_summary(con):
        print(ln, flush=True)
    print("::endgroup::", flush=True)
    con.close()

    gzip_file(DB, gz)
    store.upload(gz, "macro.db.gz")
    export_small(store)        # 給 Claude 讀的小檔（Drive 連接工具只能下載 10MB 以內）
    out = DATA / "export"
    try:        # Excel 匯出若出錯，資料庫已經上傳了，不要讓整個流程失敗；但要在紀錄裡看得到
        path, skipped = macro.export(DB, out)
        store.upload(path, path.name, mimetype=XLSX_MIME)
        for sid, _ in skipped:            # 太大放不進 Excel 的表，另存 CSV
            f = out / f"{sid}.csv.gz"
            store.upload(f, f.name)
    except Exception as e:  # noqa: BLE001
        path = Path("（Excel 匯出失敗）")
        print(f"::warning title=Excel 匯出失敗::{type(e).__name__}: {str(e)[:300]}", flush=True)

    con = sqlite3.connect(str(DB))
    errs = con.execute("select id, name, last_error from _datasets where last_error is not null").fetchall()
    con.close()
    msg = f"成功 {ok} 種、失敗 {bad} 種；已上傳 macro.db.gz 與 {path.name}"
    if errs:
        msg += "。這次有錯誤：" + "、".join(f"{n}" for _, n, _ in errs[:15])
    notice("股市相關數據", msg)
    sys.exit(0)        # 個別來源失敗不讓流程變紅燈（錯誤記在 _datasets.last_error）


if __name__ == "__main__":
    main()
