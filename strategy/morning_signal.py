"""每日開市前訊號：策略 B ＋ ADR 隔夜篩選（騰訊、阿里、7226／7552）。

用法（香港時間 05:00 美股收市後至 09:15 之間執行）：
    python morning_signal.py                      # 印出今天的訊號
    python morning_signal.py --history 400        # 另外輸出過去 400 天的訊號到 adr_daily.csv（給回測用）

需要：Python 3、pandas。資料來源：Yahoo Finance 的公開日線（^NDX、TCEHY、BABA、HKD=X、0700.HK、9988.HK）。
Yahoo 偶爾會改格式或擋請求；如果出錯，可以手動計算（見報告第 9 節）。

規則：
    B 方向：前一個美股交易日納指 100 收市漲跌 ≤ -0.26% → 做多，否則做空。
    ADR 隔夜：ADR 收市價 × 美元兑港元 ÷ 每股 ADR 換算 ÷ 港股前收 − 1，
              再減去過去 60 天這個數字的中位數（扣掉長期溢價和匯率區間的偏差）。
              騰訊 TCEHY：1 ADR = 1 股；阿里 BABA：1 ADR = 8 股。7226／7552 用兩者平均。
    同向：B 做多且 ADR 隔夜 > 0，或 B 做空且 ADR 隔夜 ≤ 0 → 交易；否則不交易（只記錄）。
注意：這個 ADR 篩選是在 2020–2026 年的資料上看出來的，沒有樣本外驗證（騰訊 2010–2019 年無效）。
執行（2026-12-08 起，第 2 版）：停損 2.5%、每次投入總資金 25%、暫停規則，見《交易規則完整手冊》。
第 3 版（2026-12-10）：
    只用真錢做阿里的強訊號：同向，而且 |阿里 ADR 隔夜（已扣平常溢價）| ≥ 1.0%（STRONG）。
    弱訊號（同向但不到 1.0%）、騰訊、7226／7552：只記紙上結果。
    原因：實測牛熊證來回差價約正股 23–28bp（舊假設 6–11bp），見《實際交易成本與淨回報報告》。
    阿里小時線 2023-12 至 2026-12、止損 2.5%、未扣成本：強訊號每筆 +53bp（t 3.3）、弱訊號 +16bp；
    日線 2019–2026：強 +56bp、弱 +29bp。扣實測成本（每注約 HK$7,000）後強約 +24bp、弱約 -13bp。
    騰訊扣成本及開市第一分鐘差距（約 14bp）後平均每筆是負數；強訊號毛回報略高，但扣成本後仍約打和或略負。
    限制：近一年半強弱的分別變細；強訊號的牛證後段只約 +4bp，熊證兩段都好。
第 4 版（2026-12-11）：
    出場放寬為 14:00–15:55 任何時間（等收市的話 15:58–15:59）；11:00 前賣出明顯較差。
    美股假期翌日（訊號港股已用過）不做；晚上執行會略過未收市的美股。
    逐年樣本外：牛熊證每筆淨回報約 +15bp（事後回測 +24bp）；見《全面復盤與策略優化報告》。

事件規則（主報告第 7 節；全部 180 項因素的檢查見《全面因素檢查報告》）：
    聯儲局議息公布日（美國日期）當天的港股交易日不做：港股收市後美國才公布，2020–2026 年 49 次 B 平均每筆 -49bp。
    09:20 競價時，個股開市跳空跟恒指跳空相差 3% 以上（多數是公司消息）→ 當天不做該股。
    減注：VIX ≥ 30、恒指前一天跌 ≥ 2%、或恒指 20 天波動 ≥ 30% → 注碼減半（逆向大波動的日子較多）。
    VIX < 15 時 B 歷來較弱，可減注。
    政治局月度例會（內容不是分析經濟形勢）的翌日不做（2020–2026 年 7 年中 6 年較差，逐年樣本外檢驗每年都選中；2020 年以前沒有此現象）。
    美國零售銷售公布後第一個港股交易日不做（試行；2020–2026 年同向日比其他日子差 87bp，7 年都較差；2020 年以前沒有此現象）。
    中國經濟會議注碼減半：政治局經濟會議（4 月底、7 月底、12 月初）當日和翌日、中央經濟工作會議期間、人大開幕當日。
    政治局和中央經濟工作會議不會預先公布日期，程式只能提醒；要自己看新聞（新華網／人民網「中共中央政治局召开会议」）。
    美國 CPI、非農、PPI、GDP、PCE，中國經濟數據，利率、美元、商品，星期幾、月份、假期，前日走勢和成交量：測試過，不需要特別處理。
"""
import sys, json, time, argparse, urllib.request, datetime as dt
import pandas as pd, numpy as np

UA = {'User-Agent': 'Mozilla/5.0'}
STRONG = 0.01   # 第 3 版：阿里 ADR 隔夜（已扣平常溢價）絕對值門檻；約等於 2019 年以來同向日的中位數
# 聯儲局議息公布日（美國日期），取自聯儲局網站 2026-12-04 的日程；2027 年為暫定，請每年核對一次。
FOMC_DATES = {'2026-12-09', '2027-01-27', '2027-03-17', '2027-04-28', '2027-06-09', '2027-07-28', '2027-09-15', '2027-10-27', '2027-11-17'}
# 美國零售銷售（Advance Monthly Retail Trade）公布日（美國日期，08:30 紐約時間），取自美國人口普查局 2026-12-04 的日程。
# 公布時港股已收市，受影響的是公布後第一個港股交易日。2027-12 之後的日期請到 census.gov/retail/release_schedule.html 更新。
RETAIL_DATES = {'2026-12-16', '2027-01-15', '2027-02-17', '2027-03-16', '2027-04-16', '2027-05-14', '2027-06-16',
                '2027-07-16', '2027-08-16', '2027-09-16', '2027-10-15', '2027-11-16', '2027-12-15'}
def yahoo(sym, days=200):
    now = int(time.time()); p1 = now - days * 86400 * 2
    url = f'https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&period1={p1}&period2={now}'
    for k in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
                j = json.load(r)
            res = j['chart']['result'][0]; tz = res['meta'].get('exchangeTimezoneName', 'UTC')
            ts = pd.to_datetime(res['timestamp'], unit='s', utc=True).tz_convert(tz).tz_localize(None).normalize()
            s = pd.Series(res['indicators']['quote'][0]['close'], index=ts, dtype=float).dropna()
            return s[~s.index.duplicated(keep='last')]
        except Exception as e:
            err = e; time.sleep(2)
    raise SystemExit(f'下載 {sym} 失敗：{err}')

def build(days, hk_now=None):
    ndx = yahoo('%5ENDX', days); fx = yahoo('HKD%3DX', days)
    adr = {'騰訊': (yahoo('TCEHY', days), 1.0, yahoo('0700.HK', days)), '阿里': (yahoo('BABA', days), 8.0, yahoo('9988.HK', days))}
    nret = ndx.pct_change()
    # one row per US session u: signal for the next HK trading day
    rows = []
    for u in nret.index[1:]:
        r = dict(美股日期=u.date(), 納指=nret[u])
        for k, (a, ratio, hk) in adr.items():
            if u not in a.index: r[k + '_raw'] = np.nan; continue
            h = hk[hk.index <= u]
            if not len(h) or h.index[-1] != u: r[k + '_raw'] = np.nan; continue   # HK closed that day -> skip
            f = fx[fx.index <= u].iloc[-1]
            r[k + '_raw'] = a[u] * f / ratio / h.iloc[-1] - 1
        rows.append(r)
    D = pd.DataFrame(rows).set_index('美股日期')
    if hk_now is not None:   # 美股收市＝香港時間翌日 04:00（夏令）或 05:00（冬令）；未收市的一日是盤中價，不能用
        done = [dt.datetime.combine(x, dt.time()) + dt.timedelta(hours=29) <= hk_now for x in D.index]
        D = D[done]
    for k in adr:
        base = D[k + '_raw'].rolling(60, min_periods=20).median().shift(1)
        D[k] = D[k + '_raw'] - base
    D['7226/7552'] = D[['騰訊', '阿里']].mean(axis=1, skipna=False)
    D['B'] = np.where(D['納指'] <= -0.0026, '多', '空')
    for k in ['騰訊', '阿里', '7226/7552']:
        agree = ((D.B == '多') & (D[k] > 0)) | ((D.B == '空') & (D[k] <= 0))
        if k == '阿里':
            ok = np.where(D[k].abs() >= STRONG, '同向・強訊號→交易', '同向・弱訊號→不交易（記紙上）')
        else:
            ok = '同向→只記紙上（扣實測成本後不划算）'
        D[k + '_同向'] = np.where(D[k].isna(), '無資料', np.where(agree, ok, '反向→不交易'))
    return D

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--history', type=int, default=0); a = ap.parse_args()
    hk_now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(hours=8)
    D = build(max(a.history, 120) + 90, hk_now)
    last = D.iloc[-1]; u = D.index[-1]
    if hk_now.hour >= 17:
        print('⚠ 現在是香港晚上：今晚美股未收市，以下用的是上一個已收市的美股交易日，只供參考。明天的訊號請在香港時間 05:00 後再執行。')
    print(f'香港時間 {hk_now:%Y-%m-%d %H:%M}｜用美股 {u} 收市的資料')
    if hk_now.hour < 6:
        print('⚠ 美股收市不久，Yahoo 的收市價可能未最終確定；建議 08:00 後再執行一次。')
    if (hk_now.date() - u).days > 4: print('⚠ 美股資料超過 4 天，可能是長假或資料未更新，今天不要用。')
    stale = False
    try:
        h9 = yahoo('9988.HK', 10); h9 = h9[h9.index.date < hk_now.date()]
        if len(h9) and h9.index[-1].date() > u:
            stale = True
            print(f'⚠ 美股前一晚休市：上面的訊號（美股 {u}）港股在 {h9.index[-1]:%m-%d} 已經用過，是舊訊號。今天全部不做（記紙上）。')
    except SystemExit:
        print('⚠ 無法下載阿里港股日線，請自己確認前一晚美股有沒有開市；美股假期翌日不做。')
    print(f'前晚納指 100：{last["納指"] * 100:+.2f}%  → B 方向：做{last.B}')
    today = hk_now.date().isoformat()
    if today in FOMC_DATES:
        print('⚠ 今天是聯儲局議息公布日（港股收市後才公布）：2020–2026 年這些日子 B 平均每筆 -49bp。今天全部不做。')
    half = []; last_hk = None
    try:
        vix = yahoo('%5EVIX', 30).iloc[-1]
        msg = '平靜：B 歷來較弱，同向日每筆約 +7bp，接近成本，可減注' if vix < 15 else ('恐慌' if vix >= 30 else '正常')
        if vix >= 30: half.append('VIX ≥ 30')
        print(f'VIX：{vix:.1f}（{msg}）')
    except SystemExit:
        print('VIX：下載失敗，略過')
    try:
        hsi = yahoo('%5EHSI', 60)
        hsi = hsi[hsi.index.date < hk_now.date()]            # 只用今天以前的收市價
        last_hk = hsi.index[-1].date()
        r = hsi.pct_change()
        prev, rv = r.iloc[-1], r.tail(20).std() * np.sqrt(247)
        if prev <= -0.02: half.append('恒指前一天跌 ≥ 2%')
        if rv >= 0.30: half.append('恒指 20 天波動 ≥ 30%')
        print(f'恒指 {hsi.index[-1]:%m-%d}：{prev * 100:+.2f}%｜20 天波動（年化）{rv * 100:.0f}%')
        try:
            t7 = yahoo('0700.HK', 10); t7 = t7[t7.index.date < hk_now.date()]
            if len(t7) and hsi.index[-1] < t7.index[-1]:
                print(f'⚠ Yahoo 的恒指日線缺少 {t7.index[-1]:%m-%d}：上面的恒指升跌和波動是舊數據，請自行確認前一天恒指有沒有跌 2% 以上。')
        except SystemExit:
            pass
    except SystemExit:
        print('恒指：下載失敗，略過（請自行檢查前一天是否跌 2% 以上）')
    d = hk_now.date()
    # 零售銷售：公布日（美國）在上一個港股交易日當天或之後、今天之前 → 今天是公布後第一個港股交易日
    rs = [r for r in RETAIL_DATES if (last_hk.isoformat() if last_hk else str(u)) <= r < today]
    if rs:
        print(f'⚠ 美國零售銷售已於 {rs[0]}（美國時間）公布：今天是公布後第一個港股交易日。2020–2026 年這些日子 B 同向日比其他日子差 87bp。今天三隻都不做（試行，照樣記錄紙上結果）。')
    if d.month == 3 and (d.day == 5 or (d.weekday() == 0 and d.day in (6, 7))):
        half.append('人大開幕（政府工作報告）')
    if (d.month in (4, 7) and d.day >= 20) or (d.month == 12 and d.day <= 20):
        print('提醒：現在是' + ('政治局經濟會議和中央經濟工作會議' if d.month == 12 else '政治局經濟會議') +
              '的月份。開會當日和翌日（中央經濟工作會議為會議期間）注碼減半；日期不會預先公布，請看新聞。')
    print('提醒：如果昨天（或上周五）新華社有「中共中央政治局召开会议」的新聞、而內容不是分析經濟形勢，今天不做。')
    if half:
        print('⚠ 減注：' + '、'.join(half) + ' → 今天注碼減半（逆向大波動的日子較多），停損一定要預先設好。')
    if stale:
        print('  （以下是舊訊號，只供參考）')
    for k, prod in [('騰訊', '騰訊 10 倍' + ('牛證' if last.B == '多' else '熊證')), ('阿里', '阿里 10 倍' + ('牛證' if last.B == '多' else '熊證')),
                    ('7226/7552', '7226（2 倍做多）' if last.B == '多' else '7552（-2 倍反向）')]:
        v = last[k]; txt = '無資料' if pd.isna(v) else f'{v * 100:+.2f}%'
        print(f'  {k:<9} ADR 隔夜（已扣平常溢價）{txt:>8}｜{last[k + "_同向"]}｜工具：{prod}')
    if last['阿里_同向'].startswith('同向・強') and last.B == '多':
        print('  注意：強訊號的牛證（做多）近一年半不穩定（後段每筆只約 +4bp）；可以照做，但要特別留意紙上和實際結果。')
    print('提醒：業績公布當天及翌日不做該股；09:20 競價時個股跳空跟恒指跳空相差 3% 以上也不做該股；')
    print('      09:30–09:35 進場，越早越好（過了 09:45 當天不做）；停損＝正股（或恒科）反向 2.5%（10 倍證約為證價 -25%，7226／7552 約為 -5%）；14:00–15:55 之間平倉（等收市的話 15:58–15:59），不設止賺。')
    print('      第 3 版：只有阿里強訊號（|ADR 隔夜| ≥ 1.0%）用真錢；騰訊、7226／7552、阿里弱訊號只記紙上。')
    print('      選證：阿里揀 100 份換 1 股的牛熊證（一格約正股 12bp），買賣價差 1 格；用限價盤，記下買入時的買賣價。')
    print('      注碼：每次用總資金 25%，向下取整手；資金 ≥ HK$5 萬且最近 100 筆平均 ≥ +20bp 才可改 30%。')
    print('      停損線：資金跌到最高點的 60% 就停止真錢交易，改紙上；紙上最近 100 筆平均 ≥ +30bp 才恢復（見《交易規則完整手冊》）。')
    if a.history:
        out = D.tail(a.history).copy()
        out.to_csv('adr_daily.csv', encoding='utf-8-sig'); print('已輸出 adr_daily.csv（每列＝一個美股交易日，對應下一個港股交易日的訊號）')

if __name__ == '__main__':
    main()
