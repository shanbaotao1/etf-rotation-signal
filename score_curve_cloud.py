#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""score_curve_cloud.py —— GitHub Actions 版「每日 ETF 动量得分」补算器。

每个交易日收盘后（北京 15:25 的 workflow）运行一次：
  1) 用腾讯前复权日线（东财 / 新浪兜底）取 9 只标的的日收盘；
  2) 按极空间主脚本 online_etf_rotation.py / _score_curve_seed.py 同一套口径，
     对「上一交易日之后 → 最新交易日」逐日补算：判市 / 动态窗口 / 各只得分 / eligible；
  3) 追加进 score_history.jsonl（只留最近 30 个交易日，同一天重跑替换当日记录）；
  4) 调 score_curve.py 生成自包含的 score_curve.html（GitHub Pages 直接可看）。

口径（与定版完全一致，纯标准库实现，无第三方依赖）：
  · 判市：510300 / 159915 / 510500 用 T-1 及之前 60 日均线；below*2 > n_ok → 熊；无有效样本→熊
  · 池：非熊 = 主池 5 只；熊市 = 避险篮 6 只；分数上限 cap：非熊 5 / 熊 3
  · 动态窗口：当前池 R²（25 日口径）中位数 > 0.65 → 23 日；否则 25 日；连续 2 日才切（迟滞）
  · 每只分 = 年化收益 × R²：closes(T-1 及之前) 取末 m_eff 根 + T 日价做 26 点加权回归，
    权重 linspace(1, 3)，分值 round 到 4 位；算不出 → null（曲线断档，不伪造 0）
  · eligible：sc!=0 且 r2>0 且 近3日任一日不跌超5% 且 0<sc<cap

与极空间 14:50 版唯一差别：这里用当日收盘价（极空间用 14:50 实时价，实测差 ≤0.001 级）。
输出文件（均在本脚本同目录）：score_history.jsonl / score_window_state.json / score_curve.html

环境变量：
  SCORE_CURVE_DIR    数据目录（默认脚本所在目录）
  SCORE_CURVE_LIMIT  每只标的取多少根日线（默认 420）
"""
import bisect
import datetime as _dt
import json
import math
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

DATA_DIR = os.environ.get('SCORE_CURVE_DIR') or HERE
HIST_FILE = os.path.join(DATA_DIR, 'score_history.jsonl')
STATE_FILE = os.path.join(DATA_DIR, 'score_window_state.json')
OUT_HTML = os.path.join(DATA_DIR, 'score_curve.html')
KLINE_LIMIT = int(os.environ.get('SCORE_CURVE_LIMIT') or 420)

# ---- 定版参数（与 online_etf_rotation.py 逐项一致，勿改）----
MAIN_POOL = ["513100.XSHG", "518880.XSHG", "511260.XSHG", "510500.XSHG", "159915.XSHE"]
BEAR_POOL = ["513100.XSHG", "518880.XSHG", "513030.XSHG", "511260.XSHG", "513520.XSHG",
             "511090.XSHG"]
PROXIES = ["510300.XSHG", "159915.XSHE", "510500.XSHG"]
ALL_CODES = ["513100.XSHG", "518880.XSHG", "511260.XSHG", "510500.XSHG", "159915.XSHE",
             "513030.XSHG", "513520.XSHG", "511090.XSHG", "510300.XSHG"]
MOMENTUM_DAYS = 25
WIN_SHORT = 23
WIN_LONG = 25
R2_QUALITY = 0.65
HYST = 2
CAP_NORMAL = 5
CAP_BEAR = 3
LIN_MAX = 3.0
MA_MIN_BARS = 61
MIN_SCORE = 0.0
KEEP_DAYS = 30

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36')


def log(msg):
    sys.stdout.write('%s\n' % msg)
    sys.stdout.flush()


def bj_now():
    return _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=8)


# ============================ 行情抓取 ============================
def http_get(url, timeout=20, tries=3, headers=None):
    h = {'User-Agent': UA, 'Accept': '*/*'}
    if headers:
        h.update(headers)
    last = None
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
            return raw.decode('utf-8', 'ignore')
        except Exception as e:                                  # noqa: BLE001
            last = e
            if k + 1 < tries:
                time.sleep(1.2 * (k + 1))
    raise RuntimeError('%s（%s）' % (url.split('?')[0], last))


def _tx_symbol(code):
    return ('sh' if code.endswith('XSHG') else 'sz') + code.split('.')[0]


def _em_secid(code):
    return ('1.' if code.endswith('XSHG') else '0.') + code.split('.')[0]


def fetch_tx(code, limit=KLINE_LIMIT):
    """腾讯前复权日线（与回测矩阵 _mx_qfq 同源，逐位一致）。返回 {date: close}。"""
    sym = _tx_symbol(code)
    out = {}
    end = ''
    for _ in range(3):
        u = ('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,%s,%d,qfq'
             % (sym, end, 640))
        raw = http_get(u, headers={'Referer': 'https://gu.qq.com/'})
        d = json.loads(raw)['data'][sym]
        arr = d.get('qfqday') or d.get('day') or []
        if not arr:
            break
        for x in arr:
            try:
                out[str(x[0])[:10]] = float(x[2])
            except Exception:                                   # noqa: BLE001
                continue
        if len(arr) < 640 or len(out) >= limit:
            break
        end = str(arr[0][0])[:10]
        time.sleep(0.2)
    dates = sorted(out)[-limit:]
    return {d: out[d] for d in dates}


def fetch_em(code, limit=KLINE_LIMIT):
    """东方财富前复权日线（fqt=1）。返回 {date: close}。"""
    u = ('https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=%s'
         '&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56'
         '&klt=101&fqt=1&beg=0&end=20500101&lmt=%d&_=%d'
         % (_em_secid(code), limit, int(time.time() * 1000)))
    raw = http_get(u, headers={'Referer': 'http://quote.eastmoney.com/'})
    d = json.loads(raw)
    kl = (d.get('data') or {}).get('klines') or []
    out = {}
    for row in kl:
        p = row.split(',')
        try:
            out[str(p[0])[:10]] = float(p[2])
        except Exception:                                       # noqa: BLE001
            continue
    return out


def fetch_sina(code, limit=KLINE_LIMIT):
    """新浪日线（不复权，最后兜底）。返回 {date: close}。"""
    sym = _tx_symbol(code)
    u = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
         'CN_MarketData.getKLineData?symbol=%s&scale=240&datalen=%d&ma=no' % (sym, limit))
    raw = http_get(u, headers={'Referer': 'https://finance.sina.com.cn'})
    arr = json.loads(raw)
    out = {}
    for item in arr or []:
        try:
            out[str(item['day'])[:10]] = float(item['close'])
        except Exception:                                       # noqa: BLE001
            continue
    return out


def fetch_code(code):
    """按 腾讯 → 东财 → 新浪 依次尝试，返回 (series_dict, source_tag)。"""
    for tag, fn in (('tx', fetch_tx), ('em', fetch_em), ('sina', fetch_sina)):
        try:
            d = fn(code)
            if len(d) >= 70:
                return d, tag
            log('  ⚠️ %s %s 只返回 %d 根 → 换下一个源' % (code, tag, len(d)))
        except Exception as e:                                  # noqa: BLE001
            log('  ⚠️ %s %s 失败: %s' % (code, tag, e))
    raise SystemExit('✗ %s 三个行情源都取不到足够K线（需≥70根）' % code)


# ============================ 打分 / 口径 ============================
def calc_score(closes, current_price, m_days):
    """年化收益 × R²；与实盘/回测 online_etf_rotation.calculate_score_exponential 逐位同式。

    ★ 2026-12-30 口径校正（此前网页版与实盘不一致；对比回测见 _evolution/reports/T20261230_webf.md）：
      ① 回归权重是 w²：实盘 np.polyfit(x, y, 1, w=linspace(1, LIN_MAX)) 的 w 乘在
         「未平方残差」上 → 等效平方权重（1→9），不是 1→3；
      ② R² 的 ss_tot 用「未加权均值」mean(y)，不是加权均值；分子/分母都仍用线性权重 w（1→3）。
    返回 (ann, r2, score)；数据不足返回 (0, 0, 0)。"""
    if len(closes) < m_days:
        return 0.0, 0.0, 0.0
    prices = list(closes[-m_days:]) + [current_price]
    ys = [math.log(p) for p in prices]
    n = len(ys)
    xs = list(range(n))
    ws = [1.0 + (LIN_MAX - 1.0) * i / (n - 1) for i in range(n)]   # R² 权重（线性 1→3）
    wf = [w * w for w in ws]                                       # 回归权重（w²，等价 np.polyfit(w=…)）
    sw = sum(wf)
    xm = sum(w * x for w, x in zip(wf, xs)) / sw
    ym = sum(w * y for w, y in zip(wf, ys)) / sw
    sxx = sum(w * (x - xm) ** 2 for w, x in zip(wf, xs))
    sxy = sum(w * (x - xm) * (y - ym) for w, x, y in zip(wf, xs, ys))
    if sxx <= 0:
        return 0.0, 0.0, 0.0
    slope = sxy / sxx
    intercept = ym - slope * xm
    ann = math.exp(slope * 250.0) - 1.0
    ybar = sum(ys) / n
    ssr = 0.0
    for w, x, y in zip(ws, xs, ys):
        yp = slope * x + intercept
        ssr += w * (y - yp) ** 2
    sst = sum(w * (y - ybar) ** 2 for w, y in zip(ws, ys))
    r2 = (1.0 - ssr / sst) if sst > 0 else 0.0
    return ann, r2, ann * r2


def recent_drop(closes, days=3, thr=0.95):
    """近 N 日任一日跌幅超 1-thr（只看 T-1 及之前收盘）。"""
    if len(closes) < days + 1:
        return False
    for i in range(1, days + 1):
        prev = closes[-i - 1]
        if prev > 0 and closes[-i] / prev < thr:
            return True
    return False


class Book(object):
    """9 只标的的日期对齐收盘序列。"""

    def __init__(self, raw):
        self.dates = {}
        self.closes = {}
        cal = {}
        for code, (dmap, _src) in raw.items():
            ds = sorted(dmap)
            self.dates[code] = ds
            self.closes[code] = [dmap[d] for d in ds]
            for d in ds:
                cal[d] = cal.get(d, 0) + 1
        # 交易日历：至少 6 只标的有价的日子（正常交易日 9 只齐全）
        self.cal = sorted(d for d, n in cal.items() if n >= 6)

    def before(self, code, day):
        """day 之前（不含 day）的收盘序列。"""
        i = bisect.bisect_left(self.dates[code], day)
        return self.closes[code][:i]

    def at(self, code, day):
        i = bisect.bisect_left(self.dates[code], day)
        ds = self.dates[code]
        if i < len(ds) and ds[i] == day:
            return self.closes[code][i]
        return None


def regime_of(book, day):
    below = 0
    n_ok = 0
    for c in PROXIES:
        cl = book.before(c, day)
        if len(cl) >= MA_MIN_BARS:
            n_ok += 1
            ma60 = sum(cl[-60:]) / 60.0
            if not (cl[-1] > ma60):
                below += 1
    if n_ok == 0:
        return 'bear'
    return 'bear' if below * 2 > n_ok else 'nonbear'


def next_window(book, day, pool, st):
    """按引擎同口径推进一天动态窗口状态（st 为 {win,hi,lo}，原地修改）。"""
    r2s = []
    for c in pool:
        cl = book.before(c, day)
        if len(cl) < MOMENTUM_DAYS + 1:
            continue
        _a, r2, _s = calc_score(cl, cl[-1], MOMENTUM_DAYS)
        if r2 > 0:
            r2s.append(r2)
    r2s.sort()
    med = r2s[len(r2s) // 2] if r2s else 0.0
    win, hi, lo = st['win'], st['hi'], st['lo']
    if med > R2_QUALITY:
        hi += 1
        lo = 0
        if hi >= HYST:
            win = WIN_SHORT
    else:
        lo += 1
        hi = 0
        if lo >= HYST:
            win = WIN_LONG
    st.update(win=win, hi=hi, lo=lo)
    return win, med


def score_day(book, day, st):
    """算某一天的记录；返回 (record, 窗口中位数说明)。st 会被推进。"""
    regime = regime_of(book, day)
    cap = CAP_BEAR if regime == 'bear' else CAP_NORMAL
    pool = BEAR_POOL if regime == 'bear' else MAIN_POOL
    m_eff, med = next_window(book, day, pool, st)
    scores = {}
    elig = []
    for c in pool:
        cl = book.before(c, day)
        px = book.at(c, day)
        if px is None or px <= 0 or len(cl) < m_eff:
            scores[c] = None
            continue
        _ann, r2, sc = calc_score(cl, px, m_eff)
        if sc == 0 and r2 == 0:
            scores[c] = None
            continue
        scores[c] = round(float(sc), 4)
        if (sc != 0 and r2 > 0 and not recent_drop(cl, 3, 0.95)
                and MIN_SCORE < sc < cap):
            elig.append((float(sc), c))
    elig.sort(reverse=True)
    rec = {
        'date': day,
        'at': bj_now().strftime('%H:%M:%S'),
        'regime': regime,
        'window': int(m_eff),
        'cap': cap,
        'eligible': [c for _, c in elig],
        'scores': scores,
    }
    return rec, med


# ============================ 主流程 ============================
def load_history():
    by_date = {}
    if os.path.exists(HIST_FILE):
        with open(HIST_FILE, 'r', encoding='utf-8', errors='replace') as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    r = json.loads(ln)
                    d = str(r.get('date') or '')[:10]
                    if len(d) == 10 and 'scores' in r:
                        by_date[d] = r
                except Exception:                               # noqa: BLE001
                    continue
    return by_date


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:                                       # noqa: BLE001
            pass
    return None


def main():
    log('=' * 66)
    log('score_curve_cloud · %s（北京时间）' % bj_now().strftime('%Y-%m-%d %H:%M:%S'))
    log('=' * 66)

    # 1) 行情
    raw = {}
    for code in ALL_CODES:
        d, src = fetch_code(code)
        raw[code] = (d, src)
        log('  %-12s %3d 根  %s ~ %s  [%s]' % (code, len(d), min(d), max(d), src))
    book = Book(raw)
    D_last = book.cal[-1]
    log('日历 %d 个交易日，最新交易日 %s' % (len(book.cal), D_last))

    # 2) 历史与窗口状态
    hist = load_history()
    st = load_state()
    if not hist and st is None:
        # 无历史：只补最近 30 个交易日（不需要先验窗口状态时从默认 25 起算，仅作冷启动）
        prior = book.cal[-KEEP_DAYS - 5:book.cal.index(D_last)][:-1]
        st = {'date': prior[0] if prior else D_last, 'win': WIN_LONG, 'hi': 0, 'lo': 0}
        log('⚠️ 无历史/无状态 → 冷启动（默认窗口 25）')
    if st is None:
        # 有历史但缺状态：按最近一条历史记录回推（窗口=该日 window，hi/lo 取保守值）
        last = max(hist)
        st = {'date': last, 'win': int(hist[last].get('window') or WIN_LONG),
              'hi': 0, 'lo': 2 if int(hist[last].get('window') or WIN_LONG) == WIN_LONG else 0}
        log('⚠️ 缺 score_window_state.json → 按历史末日推断状态: %s' % st)

    st_date = str(st.get('date') or '')
    cur = {'win': int(st.get('win') or WIN_LONG),
           'hi': int(st.get('hi') or 0),
           'lo': int(st.get('lo') or 0)}

    # 3) 待补算的日期
    if st_date >= D_last:
        # 同一天重跑：从 prev 状态重算当日（幂等）
        if st_date == D_last and isinstance(st.get('prev'), dict):
            p = st['prev']
            cur = {'win': int(p.get('win') or WIN_LONG), 'hi': int(p.get('hi') or 0),
                   'lo': int(p.get('lo') or 0)}
            todo = [D_last]
        else:
            todo = []
        prev_of_last = st.get('prev')
    else:
        todo = [d for d in book.cal if d > st_date and d <= D_last]
        prev_of_last = None
    if not todo:
        log('无新交易日（状态已到 %s）→ 仅重画页面' % D_last)
    prev_day = st_date
    if st_date == D_last and isinstance(st.get('prev'), dict) and len(todo) == 1 and todo[0] == D_last:
        prev_day = str(st['prev'].get('date') or st_date)
    for day in todo:
        before = {'win': cur['win'], 'hi': cur['hi'], 'lo': cur['lo']}
        rec, med = score_day(book, day, cur)
        old = hist.get(day)
        if old and all(old.get(k) == rec.get(k) for k in
                       ('regime', 'window', 'cap', 'eligible', 'scores')):
            rec = old          # 同日重跑结果一致 → 保留原记录（含 at），避免无意义提交
        log('  %s  %-7s cap=%d 窗口=%d天 (R²中位 %.3f)  合格 %d 只  %s'
            % (day, rec['regime'], rec['cap'], rec['window'], med,
               len(rec['eligible']),
               '  '.join('%s %.4f' % (k, v) if v is not None else '%s null' % k
                         for k, v in rec['scores'].items())))
        hist[day] = rec
        prev_of_last = {'date': prev_day, 'win': before['win'],
                        'hi': before['hi'], 'lo': before['lo']}
        prev_day = day

    # 4) 落盘：只留最近 KEEP_DAYS 个交易日
    recs = [hist[d] for d in sorted(hist)][-KEEP_DAYS:]
    with open(HIST_FILE, 'w', encoding='utf-8') as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    if todo:
        state_out = {'date': D_last, 'win': cur['win'], 'hi': cur['hi'], 'lo': cur['lo']}
        if prev_of_last:
            state_out['prev'] = prev_of_last
        with open(STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(state_out, f, ensure_ascii=False)
    else:
        state_out = '未改动（无新交易日 / 数据源滞后）'
    log('写入 %s（%d 个交易日 %s ~ %s）；状态 %s'
        % (os.path.basename(HIST_FILE), len(recs), recs[0]['date'], recs[-1]['date'], state_out))

    # 5) 重画 HTML
    import score_curve as SC
    recs2, bad = SC.load_history(HIST_FILE)
    if len(recs2) > SC.KEEP_DAYS:
        recs2 = recs2[-SC.KEEP_DAYS:]
    meta = {
        'start': recs2[0]['date'], 'end': recs2[-1]['date'], 'days': len(recs2),
        'generated': bj_now().strftime('%Y-%m-%d %H:%M'),
    }
    SC.render_html(recs2, meta, OUT_HTML)
    log('score_curve: %d 个交易日 %s ~ %s → %s (%.0f KB)%s'
        % (len(recs2), meta['start'], meta['end'], os.path.basename(OUT_HTML),
           os.path.getsize(OUT_HTML) / 1024.0, (' 坏行 %d' % bad) if bad else ''))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
