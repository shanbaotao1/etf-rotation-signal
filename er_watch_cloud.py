#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""er_watch_cloud.py —— 「得分 × ER 背离」预警仪表盘（只读观察，不参与选股/仓位）。

每天收盘后（15:10 工作流）运行一次：
  1) 取 8 只主策略标的 + 3 只判市 proxy 的日线（复用 score_curve_cloud 的取数/口径）；
  2) 对「上一记录日 → 最新交易日」逐日补算：判市 / 动态窗口 / 年化 / R² / score / ER；
  3) 追加进 er_watch_history.jsonl（同一天重跑幂等）；
  4) 重画自包含的 er_watch.html（GitHub Pages 直接看）。

ER（Kaufman 效率系数）= |ln(P_T) - ln(P_0)| / Σ|ln(P_i) - ln(P_{i-1})|，窗口与当日的
动态窗一致（23 或 25，对应 24/26 个点）。ER→1 表示走直线，ER→0 表示来回拉锯。
分级：score>=0.70 且 ER<0.45 → 警戒（高分低 ER）；score>=0.70 且 ER>=0.60 → 确认。
"""
import json
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import score_curve_cloud as SC  # noqa: E402

DATA_DIR = os.environ.get('ER_WATCH_DIR') or HERE
HIST_FILE = os.path.join(DATA_DIR, 'er_watch_history.jsonl')
STATE_FILE = os.path.join(DATA_DIR, 'er_watch_state.json')
OUT_HTML = os.path.join(DATA_DIR, 'er_watch.html')

UNIVERSE = ["513100.XSHG", "518880.XSHG", "511260.XSHG", "510500.XSHG",
            "159915.XSHE", "513030.XSHG", "513520.XSHG", "511090.XSHG"]
NAMES = {
    "513100.XSHG": "纳指ETF", "518880.XSHG": "黄金ETF", "511260.XSHG": "十年国债ETF",
    "510500.XSHG": "中证500ETF", "159915.XSHE": "创业板ETF", "513030.XSHG": "德国ETF",
    "513520.XSHG": "日经ETF", "511090.XSHG": "30年国债ETF",
}
SC_HI = 0.70      # 高分线
ER_LO = 0.45      # 低 ER 线（背离）
ER_HI = 0.60      # 高 ER 线（确认）
SC_LO = 0.30      # 下限闸
KEEP_DAYS = 1500  # 历史保留交易日数
SERIES_DAYS = 120 # 仪表盘走势窗口


def er_of(prices):
    """Kaufman 效率系数：净位移 / 总路程（对数价格）。"""
    if len(prices) < 3:
        return None
    ys = [math.log(p) for p in prices]
    path = sum(abs(ys[i] - ys[i - 1]) for i in range(1, len(ys)))
    if path <= 1e-12:
        return 1.0
    return abs(ys[-1] - ys[0]) / path


def tag_of(sc, er):
    if sc is None or er is None:
        return 'na'
    if sc >= SC_HI:
        if er < ER_LO:
            return 'alert'
        if er >= ER_HI:
            return 'confirm'
        return 'watch'
    if sc < SC_LO and er >= ER_HI:
        return 'def'
    return 'mid'


def record_for_day(book, day, st):
    """算某一天的记录并推进窗口状态 st（原地）。"""
    regime = SC.regime_of(book, day)
    pool = SC.BEAR_POOL if regime == 'bear' else SC.MAIN_POOL
    cap = SC.CAP_BEAR if regime == 'bear' else SC.CAP_NORMAL
    m_eff, med = SC.next_window(book, day, pool, st)
    d = {}
    pxd = {}
    for c in UNIVERSE:
        cl = book.before(c, day)
        px = book.at(c, day)
        if px is None or px <= 0 or len(cl) < m_eff + 1:
            d[c] = None
            continue
        ann, r2, sc = SC.calc_score(cl, px, m_eff)
        er = er_of(cl[-m_eff:] + [px])
        if er is None:
            d[c] = None
            continue
        d[c] = [round(float(sc), 4), round(float(ann), 4), round(float(r2), 4), round(float(er), 3)]
        pxd[c] = round(float(px), 3)
    rec = {'date': day, 'regime': regime, 'window': int(m_eff), 'cap': cap, 'd': d, 'px': pxd}
    return rec, med


def load_history():
    out = {}
    if os.path.exists(HIST_FILE):
        with open(HIST_FILE, 'r', encoding='utf-8', errors='replace') as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    r = json.loads(ln)
                except Exception:
                    continue
                if r.get('date'):
                    out[r['date']] = r
    return out


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, 'r', encoding='utf-8', errors='replace') as f:
            st = json.load(f)
        if st and st.get('date'):
            return st
    return None


# ---------------- 横截面统计（事后衡量，仅描述，不是规则）----------------
def _fwd_ret(recs, i, code, k):
    if i + k >= len(recs):
        return None
    p0 = recs[i].get('px', {}).get(code)
    p1 = recs[i + k].get('px', {}).get(code)
    if not p0 or not p1:
        return None
    return p1 / p0 - 1.0


def compute_stats(recs):
    """按当日状态分组，统计各标的未来 5/10/20 日收益（原始价，未扣费）。"""
    groups = {
        'confirm': '高分·确认（score≥0.70 且 ER≥0.60）',
        'watch':   '高分·观察（score≥0.70 且 0.45≤ER<0.60）',
        'alert':   '高分·警戒（score≥0.70 且 ER<0.45）',
        'def':     '低分·高ER（score<0.30 且 ER≥0.60）',
        'mid':     '其余',
        'all':     '全部 ETF-日',
    }
    acc = {k: {'f5': [], 'f10': [], 'f20': [], 'x20': []} for k in groups}
    for i, r in enumerate(recs):
        d = r.get('d') or {}
        # 当日横截面 20 日均值（用于算超额）
        f20s = [_fwd_ret(recs, i, c, 20) for c in UNIVERSE if d.get(c)]
        f20s = [v for v in f20s if v is not None]
        base20 = sum(f20s) / len(f20s) if len(f20s) >= 4 else None
        for c in UNIVERSE:
            m = d.get(c)
            if not m:
                continue
            sc, er = m[0], m[3]
            tg = tag_of(sc, er)
            f5 = _fwd_ret(recs, i, c, 5)
            f10 = _fwd_ret(recs, i, c, 10)
            f20 = _fwd_ret(recs, i, c, 20)
            for key in (tg, 'all'):
                if key not in acc:
                    continue
                if f5 is not None: acc[key]['f5'].append(f5)
                if f10 is not None: acc[key]['f10'].append(f10)
                if f20 is not None:
                    acc[key]['f20'].append(f20)
                    if base20 is not None:
                        acc[key]['x20'].append(f20 - base20)
    out = []
    for k in ('confirm', 'watch', 'alert', 'def', 'mid', 'all'):
        a = acc[k]
        if not a['f20']:
            continue
        def mean(v):
            return round(sum(v) / len(v), 4) if v else None
        out.append({
            'key': k, 'label': groups[k], 'n': len(a['f20']),
            'f5': mean(a['f5']), 'f10': mean(a['f10']), 'f20': mean(a['f20']),
            'x20': mean(a['x20']),
            'w20': round(sum(1 for v in a['f20'] if v > 0) / len(a['f20']), 3),
        })
    return out


def compute_events(recs):
    """最近 20 次「榜首（按 score）处于警戒」的日期与事后收益。"""
    ev = []
    for i, r in enumerate(recs):
        d = r.get('d') or {}
        cand = [(v[0], c) for c, v in d.items() if v]
        if not cand:
            continue
        cand.sort(reverse=True)
        sc, c = cand[0]
        er = d[c][3]
        if tag_of(sc, er) != 'alert':
            continue
        f5 = _fwd_ret(recs, i, c, 5)
        f10 = _fwd_ret(recs, i, c, 10)
        f20 = _fwd_ret(recs, i, c, 20)
        ev.append({'date': r['date'], 'code': c, 'name': NAMES.get(c, c),
                   'sc': sc, 'er': er,
                   'f5': None if f5 is None else round(f5, 4),
                   'f10': None if f10 is None else round(f10, 4),
                   'f20': None if f20 is None else round(f20, 4)})
    return ev[-20:][::-1]


def build_payload(recs, meta):
    last = recs[-1]
    rows = []
    for c in UNIVERSE:
        m = (last.get('d') or {}).get(c)
        if not m:
            continue
        rows.append({'c': c, 'name': NAMES.get(c, c), 'sc': m[0], 'ann': m[1], 'r2': m[2],
                     'er': m[3], 'tag': tag_of(m[0], m[3])})
    rows.sort(key=lambda x: -x['sc'])
    # 走势：最近 SERIES_DAYS 天的榜首
    seg = recs[-SERIES_DAYS:]
    dates, top_sc, top_er, top_name, top_tag = [], [], [], [], []
    for r in seg:
        d = r.get('d') or {}
        cand = [(v[0], c) for c, v in d.items() if v]
        if not cand:
            continue
        cand.sort(reverse=True)
        sc, c = cand[0]
        er = d[c][3]
        dates.append(r['date'])
        top_sc.append(round(sc, 4))
        top_er.append(round(er, 3))
        top_name.append(NAMES.get(c, c))
        top_tag.append(tag_of(sc, er))
    # 散点：最近 250 天所有标的
    scatter = []
    for r in recs[-250:]:
        for c, v in (r.get('d') or {}).items():
            if v:
                scatter.append([v[3], round(v[0], 4), tag_of(v[0], v[3])])
    cur_scatter = [[x['er'], x['sc'], x['tag'], x['name']] for x in rows]
    top = max(rows, key=lambda x: x['sc'])
    alerts = [x for x in rows if x['tag'] == 'alert']
    stats = compute_stats(recs)
    events = compute_events(recs)
    return {
        'meta': meta, 'date': last['date'], 'regime': last['regime'], 'window': last['window'],
        'cap': last['cap'], 'rows': rows, 'top': top, 'n_alert': len(alerts),
        'alert_names': [x['name'] for x in alerts],
        'series': {'dates': dates, 'sc': top_sc, 'er': top_er, 'name': top_name, 'tag': top_tag},
        'scatter': scatter, 'cur': cur_scatter, 'stats': stats, 'events': events,
    }


def render_html(payload):
    js = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    html = HTML_TOP + '<script id="data" type="application/json">' + js + '</script>\n' + HTML_JS
    return html


# ============================ 页面 ============================
HTML_TOP = '''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>得分 × ER 背离预警 · 只读观察</title>
<style>
  :root{
    --bg:#f5f6f8; --card:#ffffff; --ink:#1e293b; --muted:#64748b; --line:#e2e8f0;
    --accent:#2563eb; --amber:#d97706; --amber-soft:#fef3c7; --teal:#0d9488; --teal-soft:#ccfbf1;
    --indigo:#4f46e5; --red:#dc2626; --green:#16a34a;
  }
  *{box-sizing:border-box}
  html{-webkit-text-size-adjust:100%}
  body{margin:0;background:var(--bg);color:var(--ink);
    font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Segoe UI",sans-serif;
    font-size:14px;line-height:1.55}
  .wrap{max-width:1320px;margin:0 auto;padding:20px 18px 40px}
  header{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap;margin-bottom:12px}
  h1{font-size:21px;margin:0 0 5px;font-weight:700;letter-spacing:.2px}
  h1 .badge{font-size:11.5px;font-weight:600;color:#b45309;background:var(--amber-soft);
    border-radius:999px;padding:2px 9px;margin-left:8px;vertical-align:3px}
  .sub{color:var(--muted);font-size:12.5px;margin:0;line-height:1.65}
  .meta{font-size:12px;color:var(--muted);text-align:right;line-height:1.75;white-space:nowrap}
  .meta b{color:#334155;font-weight:600}
  .banner{background:#fff7ed;border:1px solid #fed7aa;color:#9a3412;border-radius:10px;
    padding:9px 14px;font-size:12.5px;margin-bottom:12px;line-height:1.65}
  .banner b{font-weight:700}
  .cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:14px}
  .card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:11px 14px;min-width:0}
  .card .k{font-size:11.5px;color:var(--muted);margin-bottom:3px}
  .card .v{font-size:18px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .card .v small{font-size:12px;font-weight:500;color:var(--muted);margin-left:5px}
  .card .s{font-size:11.5px;color:var(--muted);margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .sec{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:14px}
  .sec h2{font-size:14.5px;margin:0 0 3px;font-weight:700}
  .sec .desc{font-size:12px;color:var(--muted);margin:0 0 10px;line-height:1.65}
  table.tbl{width:100%;border-collapse:collapse;font-size:13px}
  .tbl th{font-size:11.5px;color:var(--muted);font-weight:500;text-align:right;padding:6px 8px;
    border-bottom:1px solid var(--line);white-space:nowrap}
  .tbl th:first-child,.tbl td:first-child{text-align:left}
  .tbl td{padding:7px 8px;border-bottom:1px solid #f1f5f9;text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
  .tbl tr:last-child td{border-bottom:0}
  .tbl tr.row-alert td{background:#fffbeb}
  .tbl .nm{font-weight:600}
  .tbl .nm .code{font-weight:400;color:var(--muted);font-size:11px;margin-left:5px}
  .tbl .num.strong{font-weight:700}
  .up{color:var(--red)} .dn{color:var(--green)}
  .chip{display:inline-block;padding:1px 8px;border-radius:999px;font-size:11.5px;font-weight:600;line-height:1.7}
  .chip.alert{background:var(--amber-soft);color:#b45309}
  .chip.confirm{background:var(--teal-soft);color:#0f766e}
  .chip.watch{background:#e0e7ff;color:#3730a3}
  .chip.def{background:#f1f5f9;color:#475569}
  .chip.mid{background:#f1f5f9;color:#94a3b8}
  .erbar{display:inline-block;width:64px;height:6px;border-radius:3px;background:#eef2f7;
    vertical-align:middle;margin-right:7px;overflow:hidden}
  .erbar i{display:block;height:100%;border-radius:3px}
  .chartbox{position:relative}
  canvas{display:block;width:100%}
  .legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:12px;color:var(--muted);margin:2px 0 8px}
  .legend i{display:inline-block;width:14px;height:3px;border-radius:2px;vertical-align:middle;margin-right:5px}
  .legend .dot{display:inline-block;width:8px;height:8px;border-radius:50%;vertical-align:middle;margin-right:5px}
  .tip{position:absolute;pointer-events:none;display:none;z-index:10;background:rgba(15,23,42,.94);
    color:#f1f5f9;border-radius:8px;padding:8px 10px;font-size:12px;line-height:1.7;
    box-shadow:0 8px 24px rgba(15,23,42,.25);white-space:nowrap}
  .tip b{color:#fde68a;font-weight:600}
  .two{display:grid;grid-template-columns:minmax(0,1fr);gap:14px}
  footer{margin-top:6px;color:var(--muted);font-size:12px;line-height:1.85}
  footer b{color:#334155;font-weight:600}
  footer a{color:var(--accent);text-decoration:none}
  .formula{background:#f8fafc;border:1px dashed var(--line);border-radius:8px;padding:8px 12px;
    font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;color:#334155;margin:6px 0 2px;overflow-x:auto;white-space:nowrap}
  @media (max-width:860px){
    .cards{grid-template-columns:repeat(2,minmax(0,1fr))}
    .meta{text-align:left;white-space:normal}
    .wrap{padding:14px 10px 30px}
    .sec{padding:12px 10px}
    .tbl th,.tbl td{padding:6px 4px;font-size:12px}
    .erbar{display:none}
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>得分 × ER 背离预警<span class="badge">只读观察 · 不参与仓位</span></h1>
      <p class="sub">主策略 8 只 ETF · 26 点加权回归（动态窗 23/25）· ER＝净位移 / 总路程 · 分数高但路径曲折时亮黄灯</p>
    </div>
    <div class="meta" id="meta"></div>
  </header>

  <div class="banner" id="banner"></div>

  <section class="cards" id="cards"></section>

  <div class="sec">
    <h2>今日全景</h2>
    <p class="desc">按当日 score 从高到低。警戒＝score≥0.70 且 ER＜0.45；确认＝score≥0.70 且 ER≥0.60；观察＝中间；防御＝score＜0.30 且 ER≥0.60（走平的债，不是机会）。</p>
    <div style="overflow-x:auto"><table class="tbl" id="rowsTbl"></table></div>
  </div>

  <div class="sec">
    <h2>榜首的得分与 ER（近 120 个交易日）</h2>
    <p class="desc">每天取 score 最高的那只。蓝线＝得分（左轴），橙线＝ER（右轴，0~0.8）；浅黄竖带＝当天处于「高分低 ER」警戒，浅青竖带＝「高分高 ER」确认。</p>
    <div class="legend">
      <span><i style="background:#2563eb"></i>榜首 score</span>
      <span><i style="background:#d97706"></i>榜首 ER</span>
      <span><i style="background:#d97706;width:8px;height:8px;border-radius:2px"></i>警戒日</span>
      <span><i style="background:#0d9488;width:8px;height:8px;border-radius:2px"></i>确认日</span>
    </div>
    <div class="chartbox"><canvas id="cv1"></canvas><div class="tip" id="tip1"></div></div>
  </div>

  <div class="sec">
    <h2>得分 × ER 分布（近 250 个交易日的全部标的-日）</h2>
    <p class="desc">横轴 ER（0~1，1＝走直线），纵轴 score（上限 4.0，更高的极端分压在顶边）。竖线 ER=0.45 / 0.60、横线 score=0.70。大点＝最新交易日。</p>
    <div class="legend">
      <span><i class="dot" style="background:#d97706"></i>高分低 ER（警戒）</span>
      <span><i class="dot" style="background:#0d9488"></i>高分高 ER（确认）</span>
      <span><i class="dot" style="background:#6366f1"></i>高分中 ER（观察）</span>
      <span><i class="dot" style="background:#94a3b8"></i>其余</span>
    </div>
    <div class="chartbox"><canvas id="cv2"></canvas></div>
  </div>

  <div class="sec">
    <h2>历史检验：这几档分数后来都怎样了</h2>
    <p class="desc" id="statsDesc"></p>
    <div style="overflow-x:auto"><table class="tbl" id="statsTbl"></table></div>
  </div>

  <div class="sec">
    <h2>最近 20 次「榜首 高分低 ER」记录</h2>
    <p class="desc">按发生日倒序；后 5/10/20 日为收盘到收盘的原始涨跌（未扣费，仅事后核对）。"—" 表示还没到期。</p>
    <div style="overflow-x:auto"><table class="tbl" id="evTbl"></table></div>
  </div>

  <footer>
    <div class="formula">y_i = ln(P_i), i = 0…25；w_i = linspace(1, 3, 26)，回归用 w_i²（等效 1→9）、R² 分母用未加权均值 mean(y)；score = (exp(b·250) − 1) · R²；ER = |y_末 − y_首| / Σ|y_i − y_{i−1}|</div>
    <div>用途：<b>只用来读分</b>——分数高不等于走势顺，ER 低说明这波涨幅是反复拉锯换来的，容易把「震荡向上」误读成「直线趋势」。它不是卖出信号。</div>
    <div>已测过两个规则化方向（高分低 ER 硬过滤、ER 条件化缓冲带），含抄底 30% 的完整组合上均未通过冻结评估，故此处只展示、不进实盘。历史统计为样本内描述（2020-10 ~ 2026-12），不代表未来。</div>
    <div><a href="./all_scores.html">← 返回三池动量得分曲线</a> · 数据随每日 15:10 收盘任务自动更新（<code>er_watch_cloud.py</code>）</div>
  </footer>
</div>
'''

HTML_JS = '''<script>
(function(){
  'use strict';
  var D = JSON.parse(document.getElementById('data').textContent);
  function $(id){ return document.getElementById(id); }
  var TAG = {alert:'警戒', confirm:'确认', watch:'观察', def:'防御', mid:'—', na:'—'};
  function pct(v,d){ if(v===null||v===undefined||isNaN(v)) return '—'; var s=(v*100).toFixed(d===undefined?1:d); return (v>0?'+':'')+s+'%'; }
  function vcls(v){ return (v===null||v===undefined)?'':(v>0?'up':(v<0?'dn':'')); }
  function erColor(tag){ return tag==='alert'?'#d97706':(tag==='confirm'?'#0d9488':(tag==='watch'?'#6366f1':'#94a3b8')); }

  // ---- 头部 / 卡片 / 横幅 ----
  var M = D.meta;
  $('meta').innerHTML = '数据日期 <b>'+D.date+'</b> · '+(D.regime==='bear'?'熊市 cap'+D.cap:'非熊 cap'+D.cap)+' · 窗口 '+D.window+' 天<br>生成 '+(M.generated||'')+' · 覆盖 '+M.n_days+' 天';

  var top = D.top, tag = top.tag;
  var bannerTxt;
  if (D.n_alert > 0) {
    bannerTxt = '<b>警戒：</b>今日 ' + D.n_alert + ' 只高分标的同时 ER 偏低（' + D.alert_names.join('、')
      + '）。这表示它们的分数是「来回拉锯」堆出来的，别把分数直接当成直线趋势来信任。'
      + ' 这只是提示，不是卖出信号；今日榜首 ' + top.name + '（score ' + top.sc.toFixed(3) + '，ER ' + top.er.toFixed(2) + '）判定为 <b>' + TAG[tag] + '</b>。';
  } else if (D.n_alert === 0 && top.tag === 'confirm') {
    bannerTxt = '<b>今日无背离：</b>榜首 ' + top.name + ' 走势较直（score ' + top.sc.toFixed(3) + '，ER ' + top.er.toFixed(2) + '，判定为确认）；8 只里没有「高分低 ER」的标的。';
  } else {
    bannerTxt = '<b>今日无背离：</b>8 只里没有「score≥0.70 且 ER＜0.45」的标的；榜首 ' + top.name + '（score ' + top.sc.toFixed(3) + '，ER ' + top.er.toFixed(2) + '，判定为' + TAG[tag] + '）。';
  }
  $('banner').innerHTML = bannerTxt;

  var wk = D.stats.filter(function(s){ return s.key==='alert'; })[0] || {n:0,f20:0,x20:0};
  $('cards').innerHTML =
    '<div class="card"><div class="k">最新交易日</div><div class="v">'+D.date+'</div>'
      + '<div class="s">'+(D.regime==='bear'?'熊市':'非熊')+' · 上限 '+D.cap+' · 窗口 '+D.window+' 天</div></div>'
    + '<div class="card"><div class="k">榜首（按得分）</div><div class="v">'+top.name+'<small>'+top.sc.toFixed(3)+'</small></div>'
      + '<div class="s">年化 '+pct(top.ann,0)+' · R² '+top.r2.toFixed(2)+'</div></div>'
    + '<div class="card"><div class="k">榜首 ER · '+TAG[tag]+'</div><div class="v">'+top.er.toFixed(2)+'</div>'
      + '<div class="s">'+(tag==='alert'?'高分低 ER：走势曲折':(tag==='confirm'?'高分高 ER：直线趋势':'中间区'))+'</div></div>'
    + '<div class="card"><div class="k">今日警戒（高分低 ER）</div><div class="v">'+D.n_alert+' 只</div>'
      + '<div class="s">'+(D.n_alert? D.alert_names.join('、') : '无')+'</div></div>';

  // ---- 今日全景 ----
  var rH = '<tr><th>标的</th><th>年化斜率</th><th>R²</th><th>score</th><th>ER</th><th>状态</th></tr>';
  D.rows.forEach(function(r){
    rH += '<tr class="'+(r.tag==='alert'?'row-alert':'')+'">'
      + '<td class="nm">'+r.name+'<span class="code">'+r.c.slice(0,6)+'</span></td>'
      + '<td class="num '+vcls(r.ann)+'">'+pct(r.ann,1)+'</td>'
      + '<td class="num">'+r.r2.toFixed(3)+'</td>'
      + '<td class="num strong">'+r.sc.toFixed(3)+'</td>'
      + '<td class="num"><span class="erbar"><i style="width:'+Math.round(Math.max(0,Math.min(1,r.er))*100)+'%;background:'+erColor(r.tag)+'"></i></span>'+r.er.toFixed(3)+'</td>'
      + '<td><span class="chip '+r.tag+'">'+TAG[r.tag]+'</span></td></tr>';
  });
  $('rowsTbl').innerHTML = rH;

  // ---- 历史检验 ----
  var sH = '<tr><th>分组</th><th>样本数</th><th>后 5 日</th><th>后 10 日</th><th>后 20 日</th><th>20 日超额</th><th>20 日胜率</th></tr>';
  D.stats.forEach(function(s){
    sH += '<tr'+(s.key==='alert'?' class="row-alert"':'')+'><td class="nm">'+s.label+'</td>'
      + '<td class="num">'+s.n+'</td>'
      + '<td class="num '+vcls(s.f5)+'">'+pct(s.f5)+'</td>'
      + '<td class="num '+vcls(s.f10)+'">'+pct(s.f10)+'</td>'
      + '<td class="num '+vcls(s.f20)+'">'+pct(s.f20)+'</td>'
      + '<td class="num '+vcls(s.x20)+'">'+pct(s.x20)+'</td>'
      + '<td class="num">'+Math.round(s.w20*100)+'%</td></tr>';
  });
  $('statsTbl').innerHTML = sH;
  $('statsDesc').innerHTML = '样本区间 '+M.start+' ~ '+M.end+'（'+M.n_days+' 个交易日、'+D.stats.filter(function(s){return s.key==='all';})[0].n+' 个标的-日）。'
    + '读法：同样是高分，ER 低的一档往后 20 日均值 '+pct(wk.f20)+'、比当日横截面均值高 '+pct(wk.x20)+'，弱于 ER 中/高的高分档。'
    + '「超额」＝该标的未来 20 日收益 − 当日 8 只等权均值，剔除大盘方向。';

  // ---- 事件表 ----
  var eH = '<tr><th>日期</th><th>当日榜首</th><th>score</th><th>ER</th><th>后 5 日</th><th>后 10 日</th><th>后 20 日</th></tr>';
  if (!D.events.length) eH += '<tr><td colspan="7" style="text-align:left;color:var(--muted)">暂无记录</td></tr>';
  D.events.forEach(function(e){
    eH += '<tr><td>'+e.date+'</td><td class="nm">'+e.name+'</td><td class="num">'+e.sc.toFixed(3)+'</td><td class="num">'+e.er.toFixed(2)+'</td>'
      + '<td class="num '+vcls(e.f5)+'">'+pct(e.f5)+'</td>'
      + '<td class="num '+vcls(e.f10)+'">'+pct(e.f10)+'</td>'
      + '<td class="num '+vcls(e.f20)+'">'+pct(e.f20)+'</td></tr>';
  });
  $('evTbl').innerHTML = eH;

  // ---- Canvas 工具 ----
  function fit(cv, h){
    var dpr = window.devicePixelRatio || 1;
    var w = cv.parentElement.clientWidth || 720;
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
    cv.style.height = h + 'px';
    var ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return {ctx:ctx, w:w, h:h};
  }
  function nice(v){ return Math.round(v*100)/100; }
  function niceStep(range){
    var steps=[0.05,0.1,0.2,0.25,0.5,1.0,2.0,5.0];
    for (var i=0;i<steps.length;i++){ if (range/steps[i] <= 6) return steps[i]; }
    return 10;
  }

  // ---- 图 1：榜首 score / ER 双轴 ----
  var cv1 = $('cv1'), tip1 = $('tip1'), geo1 = null;
  function drawSeries(){
    var S = D.series, n = S.dates.length;
    if (!n) return;
    var g = fit(cv1, 300), ctx = g.ctx, w = g.w, h = g.h;
    var P = {l:48, r:46, t:14, b:26};
    var iw = w - P.l - P.r, ih = h - P.t - P.b;
    var scMin = Math.min.apply(null, S.sc), scMax = Math.max.apply(null, S.sc);
    scMin = Math.floor(Math.min(0, scMin) * 10) / 10;
    scMax = Math.ceil((scMax + 0.08) * 10) / 10;
    var ERMAX = 0.8;
    function X(i){ return P.l + iw * (n <= 1 ? 0 : i / (n - 1)); }
    function Y1(v){ return P.t + ih * (1 - (v - scMin) / (scMax - scMin)); }
    function Y2(v){ return P.t + ih * (1 - Math.min(v, ERMAX) / ERMAX); }

    // 竖带
    var step = n > 1 ? iw / (n - 1) : iw;
    for (var i = 0; i < n; i++) {
      var tg = S.tag[i];
      if (tg === 'alert') { ctx.fillStyle = 'rgba(217,119,6,0.13)'; ctx.fillRect(X(i) - step/2, P.t, step + 0.5, ih); }
      else if (tg === 'confirm') { ctx.fillStyle = 'rgba(13,148,136,0.10)'; ctx.fillRect(X(i) - step/2, P.t, step + 0.5, ih); }
    }
    // 网格 + 左轴
    ctx.font = '11px -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif';
    ctx.textBaseline = 'middle';
    ctx.lineWidth = 1;
    var st1 = niceStep(scMax - scMin);
    for (var v = Math.ceil(scMin / st1) * st1; v <= scMax + 1e-9; v += st1) {
      var yy = Y1(v);
      ctx.strokeStyle = '#eef2f7';
      ctx.beginPath(); ctx.moveTo(P.l, yy); ctx.lineTo(w - P.r, yy); ctx.stroke();
      ctx.fillStyle = '#94a3b8'; ctx.textAlign = 'right';
      ctx.fillText(v.toFixed(1), P.l - 7, yy);
    }
    // 右轴 ER
    for (var e = 0; e <= 4; e++) {
      var ev = ERMAX * e / 4, ey = Y2(ev);
      ctx.fillStyle = '#b45309'; ctx.textAlign = 'left';
      ctx.fillText(ev.toFixed(1), w - P.r + 7, ey);
    }
    // x 轴标签
    ctx.fillStyle = '#94a3b8'; ctx.textAlign = 'center'; ctx.textBaseline = 'top';
    var labN = Math.min(6, n);
    for (var j = 0; j < labN; j++) {
      var idx = Math.round((n - 1) * j / Math.max(1, labN - 1));
      ctx.fillText(S.dates[idx].slice(5), X(idx), h - P.b + 8);
    }

    // ER 线
    ctx.strokeStyle = '#d97706'; ctx.lineWidth = 1.5; ctx.beginPath();
    for (var a = 0; a < n; a++) { var px = X(a), py = Y2(S.er[a]); if (a === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py); }
    ctx.stroke();
    // score 线
    ctx.strokeStyle = '#2563eb'; ctx.lineWidth = 2; ctx.beginPath();
    for (var b = 0; b < n; b++) { var qx = X(b), qy = Y1(S.sc[b]); if (b === 0) ctx.moveTo(qx, qy); else ctx.lineTo(qx, qy); }
    ctx.stroke();
    // 警戒点
    for (var c = 0; c < n; c++) {
      if (S.tag[c] === 'alert') {
        ctx.fillStyle = '#d97706'; ctx.beginPath(); ctx.arc(X(c), Y1(S.sc[c]), 3, 0, Math.PI * 2); ctx.fill();
      }
    }
    // 当前点
    if (n) {
      ctx.fillStyle = '#2563eb'; ctx.strokeStyle = '#fff'; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(X(n - 1), Y1(S.sc[n - 1]), 4.5, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    }
    geo1 = {P:P, iw:iw, iw2:iw, n:n, w:w, h:h, X:X, Y1:Y1, Y2:Y2};
  }
  cv1.addEventListener('mousemove', function(ev){
    if (!geo1) return;
    var rect = cv1.getBoundingClientRect();
    var mx = ev.clientX - rect.left;
    var n = geo1.n;
    var i = Math.round((mx - geo1.P.l) / geo1.iw * (n - 1));
    if (i < 0 || i >= n) { tip1.style.display = 'none'; return; }
    var S = D.series;
    tip1.innerHTML = '<div><b>' + S.dates[i] + '</b> · 榜首 ' + S.name[i] + '</div>'
      + '<div>score ' + S.sc[i].toFixed(3) + ' · ER ' + S.er[i].toFixed(2) + ' · ' + TAG[S.tag[i]] + '</div>';
    tip1.style.display = 'block';
    var left = geo1.X(i) + 12;
    if (left > geo1.w - 190) left = geo1.X(i) - 200;
    tip1.style.left = Math.max(4, left) + 'px';
    tip1.style.top = '10px';
  });
  cv1.addEventListener('mouseleave', function(){ tip1.style.display = 'none'; });

  // ---- 图 2：score × ER 散点 ----
  function drawScatter(){
    var g = fit(cv2, 330), ctx = g.ctx, w = g.w, h = g.h;
    var P = {l:50, r:18, t:16, b:34};
    var iw = w - P.l - P.r, ih = h - P.t - P.b;
    var pts = D.scatter || [], cur = D.cur || [];
    var ys = pts.map(function(p){ return p[1]; }).concat(cur.map(function(p){ return p[1]; }));
    var ymaxRaw = Math.max.apply(null, ys.concat([1.0]));
    var ymax = Math.min(4.0, Math.max(1.8, ymaxRaw + 0.3));
    var ymin = Math.min.apply(null, ys.concat([0.0]));
    ymax = Math.ceil(ymax * 10) / 10;
    ymin = Math.max(-0.5, Math.floor((ymin - 0.05) * 10) / 10);
    function X(v){ return P.l + iw * Math.max(0, Math.min(1, v)); }
    function Y(v){ return P.t + ih * (1 - (Math.min(v, ymax) - ymin) / (ymax - ymin)); }

    // 网格
    ctx.font = '11px -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif';
    ctx.lineWidth = 1; ctx.textBaseline = 'middle';
    for (var e = 0; e <= 5; e++) {
      var xv = e / 5, xx = X(xv);
      ctx.strokeStyle = '#eef2f7'; ctx.beginPath(); ctx.moveTo(xx, P.t); ctx.lineTo(xx, P.t + ih); ctx.stroke();
      ctx.fillStyle = '#94a3b8'; ctx.textAlign = 'center'; ctx.textBaseline = 'top';
      ctx.fillText(xv.toFixed(1), xx, P.t + ih + 7);
    }
    var st2 = niceStep(ymax - ymin);
    for (var yy = Math.ceil(ymin / st2) * st2; yy <= ymax + 1e-9; yy += st2) {
      var py = Y(yy);
      ctx.strokeStyle = '#eef2f7'; ctx.beginPath(); ctx.moveTo(P.l, py); ctx.lineTo(P.l + iw, py); ctx.stroke();
      ctx.fillStyle = '#94a3b8'; ctx.textAlign = 'right'; ctx.textBaseline = 'middle';
      ctx.fillText(Math.abs(yy) < 1e-9 ? '0' : yy.toFixed(1), P.l - 7, py);
    }
    // 轴标题
    ctx.fillStyle = '#64748b'; ctx.textAlign = 'center'; ctx.textBaseline = 'top';
    ctx.fillText('ER（净位移 / 总路程，1＝走直线）', P.l + iw / 2, h - 15);
    ctx.save(); ctx.translate(13, P.t + ih / 2); ctx.rotate(-Math.PI / 2);
    ctx.textBaseline = 'middle'; ctx.fillText('score', 0, 0); ctx.restore();

    // 阈值线
    function dash(x1, y1, x2, y2, color) {
      ctx.save(); ctx.setLineDash([4, 4]); ctx.strokeStyle = color; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke(); ctx.restore();
    }
    dash(P.l, Y(0.70), P.l + iw, Y(0.70), '#2563eb');
    dash(X(0.45), P.t, X(0.45), P.t + ih, '#d97706');
    dash(X(0.60), P.t, X(0.60), P.t + ih, '#0d9488');
    ctx.fillStyle = '#2563eb'; ctx.textAlign = 'left'; ctx.textBaseline = 'bottom';
    ctx.fillText('score 0.70', P.l + 4, Y(0.70) - 2);
    ctx.fillStyle = '#b45309'; ctx.textBaseline = 'top';
    ctx.fillText('ER 0.45', X(0.45) - 4, P.t + 2);
    ctx.fillStyle = '#0f766e';
    ctx.fillText('ER 0.60', X(0.60) + 3, P.t + 2);

    // 历史点
    var draw = function(list, r, alpha) {
      list.forEach(function(p) {
        var c = p[2] === 'alert' ? '#d97706' : (p[2] === 'confirm' ? '#0d9488' : (p[2] === 'watch' ? '#6366f1' : '#94a3b8'));
        ctx.globalAlpha = alpha;
        ctx.fillStyle = c;
        ctx.beginPath(); ctx.arc(X(p[0]), Y(p[1]), r, 0, Math.PI * 2); ctx.fill();
      });
      ctx.globalAlpha = 1;
    };
    draw(pts.filter(function(p){ return p[2] === 'mid' || p[2] === 'def'; }), 2.4, 0.28);
    draw(pts.filter(function(p){ return p[2] === 'watch'; }), 2.6, 0.38);
    draw(pts.filter(function(p){ return p[2] === 'confirm'; }), 2.8, 0.5);
    draw(pts.filter(function(p){ return p[2] === 'alert'; }), 2.8, 0.5);

    // 当日大点 + 名称
    cur.forEach(function(p) {
      var cx = X(p[0]), cy = Y(p[1]);
      ctx.fillStyle = erColor(p[2]); ctx.strokeStyle = '#ffffff'; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(cx, cy, 5.5, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      if (p[3] === D.top.name || p[2] === 'alert' || p[2] === 'confirm' || p[2] === 'watch') {
        ctx.fillStyle = '#334155'; ctx.font = '11.5px -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif';
        ctx.textAlign = (cx > P.l + iw - 70) ? 'right' : 'left';
        ctx.textBaseline = 'middle';
        ctx.fillText(p[3], cx + (cx > P.l + iw - 70 ? -9 : 9), cy);
      }
    });
  }

  function redraw(){ drawSeries(); drawScatter(); }
  redraw();
  var rt = null;
  window.addEventListener('resize', function(){ clearTimeout(rt); rt = setTimeout(redraw, 120); });
})();
</script>
</body>
</html>
'''


def write_outputs(recs):
    recs = recs[-KEEP_DAYS:]
    with open(HIST_FILE, 'w', encoding='utf-8') as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False, separators=(',', ':')) + '\n')
    meta = {
        'start': recs[0]['date'], 'end': recs[-1]['date'], 'n_days': len(recs),
        'generated': time.strftime('%Y-%m-%d %H:%M'),
    }
    payload = build_payload(recs, meta)
    html = render_html(payload)
    with open(OUT_HTML, 'w', encoding='utf-8') as f:
        f.write(html)
    return meta, len(html)


def main():
    log = SC.log
    log('=' * 66)
    log('er_watch_cloud · %s（北京时间）' % time.strftime('%Y-%m-%d %H:%M:%S'))
    log('=' * 66)
    raw = {}
    for code in SC.ALL_CODES:
        d, src = SC.fetch_code(code)
        raw[code] = (d, src)
        log('  %-12s %3d 根  %s ~ %s  [%s]' % (code, len(d), min(d), max(d), src))
    book = SC.Book(raw)
    D_last = book.cal[-1]

    hist = load_history()
    st = load_state()
    if st is None:
        if hist:
            last = max(hist)
            win = int(hist[last].get('window') or SC.WIN_LONG)
            st = {'date': last, 'win': win, 'hi': 0, 'lo': 2 if win == SC.WIN_LONG else 0}
        else:
            cal = book.cal
            prior = cal[max(0, len(cal) - 61)]
            st = {'date': prior, 'win': SC.WIN_LONG, 'hi': 0, 'lo': 0}
            log('⚠️ 无历史/无状态 → 冷启动（默认窗口 25）')

    cur = {'win': int(st.get('win') or SC.WIN_LONG),
           'hi': int(st.get('hi') or 0), 'lo': int(st.get('lo') or 0)}
    st_date = st['date']
    prev_of_last = None
    if st_date >= D_last:
        if st_date == D_last and isinstance(st.get('prev'), dict):
            p = st['prev']
            cur = {'win': int(p.get('win') or SC.WIN_LONG), 'hi': int(p.get('hi') or 0),
                   'lo': int(p.get('lo') or 0)}
            todo = [D_last]
            prev_of_last = {'date': str(p.get('date') or st_date), 'win': cur['win'],
                            'hi': cur['hi'], 'lo': cur['lo']}
        else:
            todo = []
    else:
        todo = [d for d in book.cal if st_date < d <= D_last]
    prev_day = st_date
    if todo and todo[0] == D_last and prev_of_last:
        prev_day = prev_of_last['date']
    for day in todo:
        before = {'win': cur['win'], 'hi': cur['hi'], 'lo': cur['lo']}
        rec, med = record_for_day(book, day, cur)
        hist[day] = rec
        prev_of_last = {'date': prev_day, 'win': before['win'], 'hi': before['hi'], 'lo': before['lo']}
        prev_day = day
        log('  %s  %-7s 窗口=%d天 (R²中位 %.3f)  榜首 %s' % (
            day, rec['regime'], rec['window'], med,
            max(((v[0], c) for c, v in rec['d'].items() if v), default=(None, '-'))))

    recs = [hist[d] for d in sorted(hist)]
    if not recs:
        log('✗ 无记录可画')
        return 1
    meta, size = write_outputs(recs)
    if todo:
        state_out = {'date': recs[-1]['date'], 'win': cur['win'], 'hi': cur['hi'], 'lo': cur['lo']}
        if prev_of_last:
            state_out['prev'] = prev_of_last
        with open(STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(state_out, f, ensure_ascii=False)
    log('er_watch: %d 天 %s ~ %s → %s (%.0f KB)  新增 %d 天' % (
        meta['n_days'], meta['start'], meta['end'], os.path.basename(OUT_HTML),
        size / 1024.0, len(todo)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
