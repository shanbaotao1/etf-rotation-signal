#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sector_score_cloud.py —— 轮动V1 定稿 29 只 ETF「每日动量得分」补算器。

每个交易日收盘后（GitHub Actions daily_signal.yml 的 15:10 结算步骤）运行：
  1) 取轮动V1 定稿 29 只池 + 1 只观察标的（562500 机器人ETF）+ 3 只判市宽基（510300 / 159915 / 510500）日收盘
     （29 只含 17 行业主题 + 4 跨境 + 3 宽基 + 2 国债 + 1 黄金 + 2 红利低波）：
     腾讯前复权（主源，与回测矩阵同源）→ 东财前复权 → baostock 前复权兜底
     （新浪为不复权数据，仅保留手工 SECTOR_SOURCE=sina 调试，不进入自动兜底链）；
  2) 按轮动V1 定稿口径逐日补算：
       · 得分 = 加权对数回归年化收益 × R²（权重 linspace(1,3)，回归等效 w² 1→9、R² 分母未加权均值；窗口动态 23/25 日）
       · 动态窗口：29 只池当日之前 25 日 R² 中位数 > 0.65 连续 2 日 → 23 日，否则 25 日
       · 市场状态：510300 / 159915 / 510500 用 T-1 收盘与 60 日均线比较，2 只及以上跌破 → 熊
       · V1 候选资格：0 < 得分 < 上限（非熊 5 / 熊 3），R² > 0，近 3 日无单日跌超 5%
         （仅 29 只定稿池参与；页面 29 只全部展示，不执行熊市切避险池；机器人 ETF 为池外观察标的，
          只按同一窗口计分展示，不进 R² 中位数、不计入 V1 合格）
  3) 追加进 sector_score_history.jsonl（滚动保留最近 250 个交易日；同日重跑幂等）；
  4) 调 sector_score.py 重画 sector_score.html。

与 score_curve_cloud.py 同一套公式与状态机，仅标的池不同（29 只定稿池 + 机器人观察，不按熊市切池）。

环境变量：
  SECTOR_DATA_DIR      数据目录（默认脚本所在目录）
  SECTOR_KLINE_LIMIT   每只取多少根日线（默认 420）
  SECTOR_SOURCE        只走指定源：tx / em / sina / bs（本地调试用，默认依次尝试）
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

DATA_DIR = os.environ.get('SECTOR_DATA_DIR') or HERE
HIST_FILE = os.path.join(DATA_DIR, 'sector_score_history.jsonl')
STATE_FILE = os.path.join(DATA_DIR, 'sector_score_state.json')
OUT_HTML = os.path.join(DATA_DIR, 'sector_score.html')
KLINE_LIMIT = int(os.environ.get('SECTOR_KLINE_LIMIT') or 420)
SOURCE_PREF = (os.environ.get('SECTOR_SOURCE') or '').strip().lower()

# ---- 轮动V1 定稿 29 只池（顺序 = 原始固定池；17 行业主题 + 4 跨境 + 3 宽基 + 2 国债 + 1 黄金 + 2 红利）----
V1_POOL_CODES = [
    ('sh513100', '纳指ETF国泰', '纳指', '#1d4ed8'),
    ('sh513520', '日经ETF华夏', '日经', '#e11d48'),
    ('sh513030', '德国ETF华安', '德国', '#64748b'),
    ('sh513130', '恒生科技ETF华泰柏瑞', '恒生科技', '#c026d3'),
    ('sh510180', '上证180ETF华安', '上证180', '#0f766e'),
    ('sz159915', '创业板ETF易方达', '创业板', '#f43f5e'),
    ('sh510500', '中证500ETF南方', '中证500', '#6366f1'),
    ('sh588120', '科创100ETF国泰', '科创100', '#2563eb'),
    ('sh515070', '人工智能ETF华夏', '人工智能', '#dc2626'),
    ('sh512480', '半导体ETF国联安', '半导体', '#d97706'),
    ('sh516510', '云计算ETF易方达', '云计算', '#059669'),
    ('sz159667', '工业母机ETF国泰', '工业母机', '#7c3aed'),
    ('sz159755', '电池ETF广发', '电池', '#db2777'),
    ('sh516160', '新能源ETF南方', '新能源', '#0891b2'),
    ('sh512710', '军工龙头ETF富国', '军工', '#65a30d'),
    ('sz159227', '航空航天ETF华夏', '航空航天', '#ea580c'),
    ('sh510410', '资源ETF博时', '资源', '#4f46e5'),
    ('sz159980', '有色ETF大成', '有色', '#be123c'),
    ('sz159985', '豆粕ETF华夏', '豆粕', '#0d9488'),
    ('sh512290', '生物医药ETF国泰', '生物医药', '#a16207'),
    ('sz159992', '创新药ETF银华', '创新药', '#9333ea'),
    ('sz159928', '消费ETF汇添富', '消费', '#0284c7'),
    ('sz159865', '养殖ETF国泰', '养殖', '#475569'),
    ('sh512000', '券商ETF华宝', '券商', '#b45309'),
    ('sh511090', '30年国债ETF鹏扬', '30年国债', '#84cc16'),
    ('sh511260', '十年国债ETF国泰', '10年国债', '#14b8a6'),
    ('sh518880', '黄金ETF华安', '黄金', '#f59e0b'),
    ('sh563020', '红利低波ETF易方达', '红利低波', '#8b5cf6'),
    ('sh520810', '港股通红利ETF', '港股红利', '#ec4899'),
]
# ---- 池外观察标的：只按当日同一窗口计分并展示，不参与动态窗口 R² 中位数 / V1 合格统计 ----
WATCH_CODES = [
    ('sh562500', '机器人ETF华夏', '机器人', '#0ea5e9'),
]
SECTOR_CODES = V1_POOL_CODES + WATCH_CODES    # 页面展示 30 只
POOL = [c[0] for c in V1_POOL_CODES]          # V1 定稿 29 只（窗口中位 / 合格统计只用它）
POOL_SET = set(POOL)
WATCH = [c[0] for c in WATCH_CODES]
ALL_SCORED = [c[0] for c in SECTOR_CODES]     # 逐日打分的 30 只（29 池 + 1 观察）
PROXIES = ['sh510300', 'sz159915', 'sh510500']
ALL_CODES = list(dict.fromkeys(ALL_SCORED + PROXIES))   # 159915 / 510500 同时在池与判市中，去重

# ---- 定版口径常量（与 online_etf_rotation.py / score_curve_cloud.py 一致，勿改）----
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
KEEP_DAYS = 250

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
                time.sleep(1.0 * (k + 1))
    raise RuntimeError('%s（%s）' % (url.split('?')[0], last))


def _tx_symbol(code):
    return code


def _em_secid(code):
    return ('1.' if code.startswith('sh') else '0.') + code[2:]


def fetch_tx(code, limit=KLINE_LIMIT):
    """腾讯前复权日线（与回测矩阵 _mx_qfq 同源）。返回 {date: close}。"""
    out = {}
    end = ''
    for _ in range(3):
        u = ('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,%s,%d,qfq'
             % (code, end, 640))
        raw = http_get(u, headers={'Referer': 'https://gu.qq.com/'})
        d = json.loads(raw)['data'][code]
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
    """新浪日线（不复权，兜底）。返回 {date: close}。"""
    u = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
         'CN_MarketData.getKLineData?symbol=%s&scale=240&datalen=%d&ma=no' % (code, limit))
    raw = http_get(u, headers={'Referer': 'https://finance.sina.com.cn'})
    arr = json.loads(raw)
    out = {}
    for item in arr or []:
        try:
            out[str(item['day'])[:10]] = float(item['close'])
        except Exception:                                       # noqa: BLE001
            continue
    return out


def fetch_bs(code, limit=KLINE_LIMIT):
    """baostock 前复权日线（adjustflag=2，本地/兜底用；Actions 里需 pip install baostock）。"""
    import baostock as bs
    sym = ('sh.' if code.startswith('sh') else 'sz.') + code[2:]
    start = (bj_now() - _dt.timedelta(days=int(limit * 1.8))).strftime('%Y-%m-%d')
    lg = bs.login()
    try:
        if str(getattr(lg, 'error_code', '0')) != '0':
            return {}
        rs = bs.query_history_k_data_plus(sym, 'date,close', start_date=start,
                                          end_date=bj_now().strftime('%Y-%m-%d'),
                                          frequency='d', adjustflag='2')
        out = {}
        while rs.error_code == '0' and rs.next():
            r = rs.get_row_data()
            try:
                d = str(r[0])[:10]
                c = float(r[1])
                if len(d) == 10 and c > 0:
                    out[d] = c
            except Exception:                                   # noqa: BLE001
                continue
        dates = sorted(out)[-limit:]
        return {d: out[d] for d in dates}
    finally:
        try:
            bs.logout()
        except Exception:                                       # noqa: BLE001
            pass


def fetch_code(code):
    """按 腾讯 → 东财 → 新浪 → baostock 依次尝试，返回 (series_dict, source_tag)。"""
    # 自动兜底只走复权源：腾讯/东财失败时用 baostock 前复权，避免新浪不复权在分红日造成假跳空
    chain = (('tx', fetch_tx), ('em', fetch_em), ('bs', fetch_bs))
    if SOURCE_PREF:
        chain = tuple(x for x in (('tx', fetch_tx), ('em', fetch_em),
                                  ('sina', fetch_sina), ('bs', fetch_bs)) if x[0] == SOURCE_PREF)
        if not chain:
            raise SystemExit('未知 SECTOR_SOURCE=%s（可选 tx/em/sina/bs）' % SOURCE_PREF)
    for tag, fn in chain:
        try:
            d = fn(code)
            if len(d) >= 70:
                return d, tag
            log('  ⚠️ %s %s 只返回 %d 根 → 换下一个源' % (code, tag, len(d)))
        except Exception as e:                                  # noqa: BLE001
            log('  ⚠️ %s %s 失败: %s' % (code, tag, e))
    raise SystemExit('✗ %s 所有行情源都取不到足够K线（需≥70根）' % code)


# ============================ 打分 / 口径 ============================
def calc_score(closes, current_price, m_days):
    """年化收益 × R²；与实盘/回测 online_etf_rotation.calculate_score_exponential 逐位同式。

    ★ 2026-12-30 口径校正（原网页版按 1→3 线性权重回归 + 加权均值 R²，与实盘不一致；
      对比回测见 _evolution/reports/T20261230_webf.md）：
      ① 回归权重是 w²（实盘 np.polyfit(w=…) 的 w 乘在未平方残差上，等效 1→9）；
      ② R² 的 ss_tot 用未加权均值 mean(y)；分子/分母的权重仍用线性 w（1→3）。
    返回 (ann, r2, score)。"""
    if len(closes) < m_days:
        return 0.0, 0.0, 0.0
    prices = list(closes[-m_days:]) + [current_price]
    n = len(prices)
    ys = [math.log(p) if p > 0 else 0.0 for p in prices]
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
    """31 只标的（29 只定稿池 + 1 只观察 + 判市 510300）的日期对齐收盘序列。"""

    def __init__(self, raw, min_codes=6):
        self.dates = {}
        self.closes = {}
        cal = {}
        for code, item in raw.items():
            dmap = item[0] if isinstance(item, tuple) else item
            ds = sorted(dmap)
            self.dates[code] = ds
            self.closes[code] = [dmap[d] for d in ds]
            for d in ds:
                cal[d] = cal.get(d, 0) + 1
        # 交易日历：至少 min_codes 只标的有价的日子
        self.cal = sorted(d for d, n in cal.items() if n >= min_codes)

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
    """三宽基 T-1 与 60 日均线比较：2 只及以上跌破 → bear。"""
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


def next_window(book, day, st):
    """按引擎同口径推进一天动态窗口状态（st={win,hi,lo} 原地修改）；返回 (win, med)。"""
    r2s = []
    for c in POOL:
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
    """算某一天的记录；st 会被推进。返回 (record, R²中位数)。"""
    regime = regime_of(book, day)
    cap = CAP_BEAR if regime == 'bear' else CAP_NORMAL
    m_eff, med = next_window(book, day, st)
    scores = {}
    elig = []
    for c in ALL_SCORED:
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
        if (c in POOL_SET and sc != 0 and r2 > 0 and not recent_drop(cl, 3, 0.95)
                and MIN_SCORE < sc < cap):
            elig.append((float(sc), c))
    elig.sort(reverse=True)
    rec = {
        'date': day,
        'at': bj_now().strftime('%H:%M:%S'),
        'regime': regime,
        'window': int(m_eff),
        'med': round(float(med), 4),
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
    log('sector_score_cloud · %s（北京时间）' % bj_now().strftime('%Y-%m-%d %H:%M:%S'))
    log('=' * 66)

    # 1) 行情
    raw = {}
    for code in ALL_CODES:
        d, src = fetch_code(code)
        raw[code] = (d, src)
        log('  %-9s %3d 根  %s ~ %s  [%s]' % (code, len(d), min(d), max(d), src))
    book = Book(raw)
    D_last = book.cal[-1]
    log('日历 %d 个交易日，最新交易日 %s' % (len(book.cal), D_last))

    # 2) 历史与窗口状态
    hist = load_history()
    st = load_state()
    if not hist and st is None:
        prior = book.cal[-KEEP_DAYS - 5:book.cal.index(D_last)][:-1]
        st = {'date': prior[0] if prior else D_last, 'win': WIN_LONG, 'hi': 0, 'lo': 0}
        log('⚠️ 无历史/无状态 → 冷启动（默认窗口 25）')
    if st is None:
        last = max(hist)
        st = {'date': last, 'win': int(hist[last].get('window') or WIN_LONG),
              'hi': 0, 'lo': 2 if int(hist[last].get('window') or WIN_LONG) == WIN_LONG else 0}
        log('⚠️ 缺 sector_score_state.json → 按历史末日推断状态: %s' % st)

    st_date = str(st.get('date') or '')
    cur = {'win': int(st.get('win') or WIN_LONG),
           'hi': int(st.get('hi') or 0),
           'lo': int(st.get('lo') or 0)}

    # 3) 待补算的日期
    if st_date >= D_last:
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
        log('  %s  %-7s 窗口=%d日 (R²中位 %.3f) 合格 %d 只  %s'
            % (day, rec['regime'], rec['window'], med, len(rec['eligible']),
               '  '.join('%s %.3f' % (k[2:], v) if v is not None else '%s null' % k[2:]
                         for k, v in rec['scores'].items())))
        hist[day] = rec
        prev_of_last = {'date': prev_day, 'win': before['win'],
                        'hi': before['hi'], 'lo': before['lo']}
        prev_day = day

    # 4) 落盘：滚动最近 KEEP_DAYS 个交易日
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
    import sector_score as SS
    recs2, bad = SS.load_history(HIST_FILE)
    if len(recs2) > SS.KEEP_DAYS:
        recs2 = recs2[-SS.KEEP_DAYS:]
    meta = {
        'start': recs2[0]['date'], 'end': recs2[-1]['date'], 'days': len(recs2),
        'generated': bj_now().strftime('%Y-%m-%d %H:%M'),
    }
    SS.render_html(recs2, meta, OUT_HTML)
    log('sector_score: %d 个交易日 %s ~ %s → %s (%.0f KB)%s'
        % (len(recs2), meta['start'], meta['end'], os.path.basename(OUT_HTML),
           os.path.getsize(OUT_HTML) / 1024.0, (' 坏行 %d' % bad) if bad else ''))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
