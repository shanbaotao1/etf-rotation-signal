#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sector_score.py —— 把轮动V1 定稿 29 只池 + 机器人观察（共 30 只）ETF 的每日动量得分画成单文件 HTML。

数据来源：同目录 sector_score_history.jsonl（每行一天，由 sector_score_cloud.py 每交易日
          收盘后补算追加并裁剪）；页面默认画最近 60 个交易日，可切 30 / 120 / 250 日。
输出：同目录 sector_score.html（纯标准库生成，无第三方依赖、无 CDN，离线可开）。

字段（每行）：
  {"date":"2026-12-23","at":"15:25:03","regime":"bear","window":25,"med":0.1323,
   "cap":3,"eligible":["sz159928", ...],"scores":{"sh588120":0.1834, ...}}
  · regime：三宽基（510300/159915/510500）T-1 与 MA60 比较，2 只及以上跌破 → bear；
  · window：全池 25 日 R² 中位数 >0.65 连续 2 日 → 23 日，否则 25 日；
  · scores：年化收益 × R²（权重 linspace(1,3)，回归等效 w²；R² 分母未加权均值），无数据为 null（曲线断开，不伪造 0 分）；
  · eligible：V1 候选资格（0<得分<cap、R²>0、近 3 日无单日跌超 5%）。

用法：
  python3 sector_score.py                 # 读 sector_score_history.jsonl → sector_score.html
  python3 sector_score.py --out x.html    # 指定输出
"""
import argparse
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
HISTORY = os.path.join(HERE, 'sector_score_history.jsonl')
OUT_HTML = os.path.join(HERE, 'sector_score.html')
KEEP_DAYS = 250   # 最多保留/展示最近 250 个交易日（约一年）

# code, 全称, 简称, 颜色（顺序 = 轮动V1 原始 29 只固定池）
CODES = [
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
    # 池外观察（不属轮动V1 定稿 29 只池；只按同一窗口计分展示）
    ('sh562500', '机器人ETF华夏', '机器人', '#0ea5e9'),
]
CODE_SET = set(c[0] for c in CODES)
WATCH_CODES = {'sh562500'}                 # 池外观察标的（不计入 V1 合格统计）


def load_history(path=HISTORY):
    """读 jsonl，按 date 去重（后写覆盖先写），按日期升序。坏行跳过。"""
    by_date = {}
    bad = 0
    if not os.path.exists(path):
        return [], 0
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                r = json.loads(ln)
                d = str(r.get('date') or '')[:10]
                if len(d) != 10 or 'scores' not in r:
                    bad += 1
                    continue
                by_date[d] = r
            except Exception:                                   # noqa: BLE001
                bad += 1
    recs = [by_date[k] for k in sorted(by_date)]
    return recs, bad


def build_payload(recs, meta):
    dates = [r['date'] for r in recs]
    regime = [1 if r.get('regime') == 'bear' else 0 for r in recs]
    window = [int(r.get('window') or 0) for r in recs]
    med = [r.get('med') for r in recs]
    cap = [float(r.get('cap') or 0) for r in recs]
    elig = [sorted(r.get('eligible') or []) for r in recs]
    series = {}
    for code, _name, _short, _color in CODES:
        arr = []
        for r in recs:
            v = (r.get('scores') or {}).get(code)
            arr.append(None if v is None else round(float(v), 4))
        series[code] = arr
    codes = [{'code': c[0], 'name': c[1], 'short': c[2], 'color': c[3],
              'pool': c[0] not in WATCH_CODES} for c in CODES]
    payload = {
        'codes': codes,
        'dates': dates,
        'regime': regime,
        'window': window,
        'med': med,
        'cap': cap,
        'eligible': elig,
        'series': series,
        'meta': meta,
    }
    return payload


HTML_TMPL = r'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>轮动V1 · 30 只 ETF 动量得分曲线（含机器人观察）</title>
<style>
  :root{
    --bg:#f5f6f8; --card:#ffffff; --ink:#1e293b; --muted:#64748b; --line:#e2e8f0;
    --accent:#2563eb; --warn:#d97706; --bear:#ef4444; --up:#dc2626; --dn:#16a34a;
  }
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--ink);
    font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Segoe UI",sans-serif;}
  .wrap{max-width:1400px;margin:0 auto;padding:20px 18px 36px;}
  header{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap;margin-bottom:14px;}
  h1{font-size:21px;margin:0 0 4px;font-weight:700;letter-spacing:.2px;}
  h1 .tag{font-size:12px;font-weight:500;color:var(--accent);background:#e8f0fe;border-radius:999px;
    padding:2px 9px;margin-left:8px;vertical-align:2px;}
  .sub{color:var(--muted);font-size:12.5px;margin:0;line-height:1.6;}
  .sub a{color:var(--accent);text-decoration:none;font-weight:600;}
  .meta{font-size:12px;color:var(--muted);text-align:right;line-height:1.7;}
  .meta a{color:var(--accent);text-decoration:none;font-weight:600;}
  .cards{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:10px;margin-bottom:12px;}
  .card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:11px 13px;min-width:0;}
  .card .k{font-size:11.5px;color:var(--muted);margin-bottom:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
  .card .v{font-size:17px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-variant-numeric:tabular-nums;}
  .card .v small{font-size:11.5px;font-weight:500;color:var(--muted);margin-left:4px;}
  .card .s{font-size:11.5px;color:var(--muted);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
  .card .v.up{color:var(--up)} .card .v.dn{color:var(--dn)} .card .v.warn{color:var(--warn)}
  .panel{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px 12px;margin-bottom:12px;}
  .ptitle{font-size:13px;font-weight:700;color:#334155;margin:0 0 8px;display:flex;flex-wrap:wrap;align-items:baseline;gap:6px 10px;}
  .ptitle .hint{font-size:11.5px;font-weight:400;color:var(--muted);}
  .ptitle .lgd{font-size:11.5px;font-weight:500;color:#475569;display:inline-flex;align-items:center;gap:4px;}
  .ptitle .lgd i{display:inline-block;width:12px;height:3px;border-radius:2px;}
  .toolbar{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;margin-bottom:10px;font-size:12.5px;}
  .seg{display:inline-flex;border:1px solid var(--line);border-radius:8px;overflow:hidden;background:var(--card);}
  .seg button{border:0;background:transparent;padding:5px 11px;font-size:12.5px;cursor:pointer;color:var(--muted);
    border-right:1px solid var(--line);font-family:inherit;}
  .seg button:last-child{border-right:0;}
  .seg button:hover{background:#f1f5f9;}
  .seg button.on{background:var(--accent);color:#fff;font-weight:600;}
  .toolbar label{display:inline-flex;align-items:center;gap:5px;color:#334155;cursor:pointer;user-select:none;}
  .toolbar input{accent-color:var(--accent);}
  .btn{border:1px solid var(--line);background:var(--card);border-radius:8px;padding:5px 11px;font-size:12.5px;
    cursor:pointer;color:#334155;font-family:inherit;}
  .btn:hover{background:#f1f5f9;}
  .spacer{flex:1 1 auto;}
  .legend{display:flex;flex-wrap:wrap;gap:6px 7px;margin-bottom:10px;}
  .lg{display:inline-flex;align-items:center;gap:6px;background:var(--card);border:1px solid var(--line);
    border-radius:999px;padding:4px 10px 4px 8px;font-size:12px;cursor:pointer;user-select:none;transition:opacity .15s;}
  .lg .sw{width:10px;height:10px;border-radius:3px;flex:0 0 auto;}
  .lg .nm{font-weight:600;}
  .lg .lv{font-variant-numeric:tabular-nums;color:#334155;font-size:11.5px;}
  .lg.off{opacity:.34;}
  .lg.off .nm{text-decoration:line-through;}
  .lg.off .lv{color:#94a3b8;}
  .chartbox{position:relative;}
  .chartbox canvas{display:block;width:100%;}
  #cv{height:470px;}
  .tip{position:absolute;pointer-events:none;display:none;z-index:20;background:rgba(15,23,42,.95);
    color:#f1f5f9;border-radius:8px;padding:9px 11px;font-size:12px;line-height:1.65;
    box-shadow:0 8px 24px rgba(15,23,42,.28);max-width:340px;min-width:200px;}
  .tip .hd{font-weight:700;margin-bottom:4px;font-size:12.5px;}
  .tip .hd small{font-weight:400;color:#94a3b8;margin-left:6px;font-size:11px;}
  .tip .row{display:flex;justify-content:space-between;gap:14px;white-space:nowrap;font-size:11.5px;}
  .tip .row .l{display:flex;align-items:center;gap:5px;min-width:0;overflow:hidden;text-overflow:ellipsis;}
  .tip .dot{width:8px;height:8px;border-radius:2px;flex:0 0 auto;}
  .tip .row .v{font-variant-numeric:tabular-nums;font-weight:600;}
  .tip .muted{color:#94a3b8;}
  .tip .ft{margin-top:5px;padding-top:5px;border-top:1px solid rgba(148,163,184,.3);color:#cbd5e1;font-size:11px;}
  .tip .ok{color:#86efac;font-size:10.5px;margin-left:3px;}
  .two{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:12px;}
  .two .panel{margin-bottom:0;min-width:0;}
  .two canvas{display:block;width:100%;height:190px;}
  .heat-wrap{position:relative;overflow-x:auto;}
  .heat-wrap canvas{display:block;}
  .tbl-wrap{overflow-x:auto;}
  table{border-collapse:collapse;width:100%;font-size:12.5px;min-width:760px;}
  th,td{padding:7px 8px;border-bottom:1px solid #eef1f5;text-align:right;white-space:nowrap;}
  th{color:var(--muted);font-weight:600;font-size:11.5px;background:#fafbfc;position:sticky;top:0;}
  th.l,td.l{text-align:left;}
  th.sortable{cursor:pointer;user-select:none;}
  th.sortable:hover{color:var(--accent);}
  th.sortable .ar{font-size:9px;margin-left:2px;color:#cbd5e1;}
  th.sortable.on{color:var(--accent);} th.sortable.on .ar{color:var(--accent);}
  td.num{font-variant-numeric:tabular-nums;}
  td.up{color:var(--up);} td.dn{color:var(--dn);}
  .rk{display:inline-block;width:20px;height:20px;line-height:20px;text-align:center;border-radius:6px;
    background:#f1f5f9;color:#475569;font-size:11px;font-weight:700;margin-right:7px;}
  .rk.r1{background:#fee2e2;color:#b91c1c;} .rk.r2{background:#ffedd5;color:#c2410c;} .rk.r3{background:#fef9c3;color:#a16207;}
  .nm-cell{display:flex;align-items:center;gap:0;}
  .nm-cell .sw{width:9px;height:9px;border-radius:3px;margin-right:6px;flex:0 0 auto;}
  .nm-cell b{font-weight:600;}
  .nm-cell span.cd{color:var(--muted);font-size:11px;margin-left:6px;}
  .badge{display:inline-block;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:600;}
  .badge.ok{background:#dbeafe;color:#1d4ed8;}
  .badge.neg{background:#dcfce7;color:#15803d;}
  .badge.hot{background:#fef3c7;color:#b45309;}
  .badge.na{background:#f1f5f9;color:#64748b;}
  .badge.obs{background:#e0f2fe;color:#0369a1;}
  .spark{display:block;}
  footer{margin-top:2px;color:var(--muted);font-size:12px;line-height:1.85;}
  footer b{color:#334155;font-weight:600;}
  footer .risk{margin-top:6px;color:#b45309;}
  @media (max-width:1150px){
    .cards{grid-template-columns:repeat(3,minmax(0,1fr));}
  }
  @media (max-width:860px){
    .two{grid-template-columns:1fr;}
    .meta{text-align:left;}
    #cv{height:400px;}
  }
  @media (max-width:560px){
    .cards{grid-template-columns:repeat(2,minmax(0,1fr));}
    .wrap{padding:14px 10px 26px;}
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>轮动V1 · 30 只 ETF 动量得分曲线<span class="tag">29 只定稿池 + 机器人观察 · 17 行业 + 跨境 / 宽基 / 债 / 金 / 红利</span></h1>
      <p class="sub" id="subtitle"></p>
    </div>
    <div class="meta" id="meta"></div>
  </header>

  <section class="cards" id="cards"></section>

  <section class="panel">
    <div class="ptitle">每日动量得分
      <span class="hint" id="mainHint">得分 = 加权对数回归年化收益 × R²（窗口 23/25 日）；点击图例可显示/隐藏，默认显示最新得分前 5 名</span>
    </div>
    <div class="toolbar">
      <span class="seg" id="periodBtns">
        <button data-p="30">30日</button>
        <button data-p="60" class="on">60日</button>
        <button data-p="120">120日</button>
        <button data-p="250">全部</button>
      </span>
      <span class="seg" id="scaleBtns">
        <button data-s="log" class="on">对数刻度</button>
        <button data-s="linear">线性刻度</button>
      </span>
      <label><input type="checkbox" id="chkBear" checked> 熊市底色</label>
      <span class="spacer"></span>
      <button class="btn" id="btnTop5">只看前5</button>
      <button class="btn" id="btnAll">全部显示</button>
    </div>
    <div class="legend" id="legend"></div>
    <div class="chartbox" id="mainBox">
      <canvas id="cv"></canvas>
      <div class="tip" id="tip"></div>
    </div>
  </section>

  <div class="two">
    <section class="panel">
      <div class="ptitle">市场温度：榜首得分 / 中位得分（30 只中）
        <span class="lgd"><i style="background:#dc2626"></i>榜首</span>
        <span class="lgd"><i style="background:#2563eb"></i>中位</span>
        <span class="hint" id="tempHint"></span>
      </div>
      <div class="chartbox" id="tempBox">
        <canvas id="cvT"></canvas>
        <div class="tip" id="tipT"></div>
      </div>
    </section>
    <section class="panel">
      <div class="ptitle">趋势广度：正分只数（30 只中）
        <span class="lgd"><i style="background:#dc2626"></i>得分 &gt; 0</span>
        <span class="lgd"><i style="background:#d97706"></i>得分 ≥ 1</span>
        <span class="hint" id="brHint"></span>
      </div>
      <div class="chartbox" id="brBox">
        <canvas id="cvB"></canvas>
        <div class="tip" id="tipB"></div>
      </div>
    </section>
  </div>

  <section class="panel">
    <div class="ptitle">得分排名热力图
      <span class="hint">近 60 个交易日 · 行按最新得分从高到低排序 · 红 = 正分（趋势向上）/ 绿 = 负分（趋势向下），颜色约深分值越高；悬停看具体数值</span>
    </div>
    <div class="heat-wrap" id="heatBox">
      <canvas id="hm"></canvas>
      <div class="tip" id="tipH"></div>
    </div>
  </section>

  <section class="panel">
    <div class="ptitle">最新排名
      <span class="hint">数据日期 <b id="tblDate"></b> · 点击「最新 / 1日前 / 5日前 / 20日前」列头可排序 · V1 标签按轮动V1 候选资格（0&lt;得分&lt;上限、R²&gt;0、近3日无单日跌超5%）</span>
    </div>
    <div class="tbl-wrap"><table id="tbl"></table></div>
  </section>

  <footer id="foot"></footer>
</div>

<script id="data" type="application/json">__DATA__</script>
<script>
(function(){
  'use strict';
  var D = JSON.parse(document.getElementById('data').textContent);
  var N = D.dates.length;
  var CODES = D.codes;
  var CMAP = {};
  CODES.forEach(function(c){ CMAP[c.code] = c; });

  var S = {
    period: 60,
    log: true,
    bear: true,
    sel: {},
    hover: -1,
    sortK: 'latest',
    sortDir: -1,
    heatDays: Math.min(60, N)
  };

  function $(id){ return document.getElementById(id); }
  function fmt(v, d){ if(v==null || !isFinite(v)) return '—'; return (v>0?'':(v<0?'−':'')) + Math.abs(v).toFixed(d==null?2:d); }
  function signed(v, d){ if(v==null || !isFinite(v)) return '—'; return (v>0?'+':(v<0?'−':'')) + Math.abs(v).toFixed(d==null?2:d); }
  function cssColor(v){ return v>0 ? '#dc2626' : (v<0 ? '#16a34a' : '#64748b'); }

  // ---------- 派生数据 ----------
  var latest = N - 1;
  function scoreAt(code, i){ var a = D.series[code]; if(i<0 || i>=N) return null; var v = a[i]; return (v==null || !isFinite(v)) ? null : v; }
  function latestScores(){
    return CODES.map(function(c){ return {code: c.code, v: scoreAt(c.code, latest)}; })
      .sort(function(a,b){
        var av = a.v==null ? -1e9 : a.v, bv = b.v==null ? -1e9 : b.v;
        return bv - av;
      });
  }
  var rankedLatest = latestScores();
  function topCodes(k){
    var out = {};
    rankedLatest.slice(0, k).forEach(function(x){ out[x.code] = true; });
    return out;
  }
  function setSelTop5(){ S.sel = topCodes(5); }
  function setSelAll(){ CODES.forEach(function(c){ S.sel[c.code] = true; }); }
  setSelTop5();

  // 每日统计（榜首 / 中位 / 正分只数 / >=1 只数）
  var STAT = {max:[], med:[], pos:[], ge1:[], cnt:[]};
  for(var di=0; di<N; di++){
    var vals = [];
    for(var ci=0; ci<CODES.length; ci++){
      var v = scoreAt(CODES[ci].code, di);
      if(v != null) vals.push(v);
    }
    vals.sort(function(a,b){ return a-b; });
    var n = vals.length;
    STAT.cnt.push(n);
    STAT.max.push(n ? vals[n-1] : null);
    STAT.med.push(n ? (n%2 ? vals[(n-1)/2] : (vals[n/2-1]+vals[n/2])/2) : null);
    var p=0, g=0;
    for(var k=0;k<n;k++){ if(vals[k]>0) p++; if(vals[k]>=1) g++; }
    STAT.pos.push(p); STAT.ge1.push(g);
  }

  function range(){
    var p = S.period === 250 ? N : S.period;
    var i0 = Math.max(0, N - p);
    return {i0: i0, i1: N - 1};
  }

  // ---------- 画布工具 ----------
  function fit(canvas, cssH){
    var dpr = window.devicePixelRatio || 1;
    var w = canvas.clientWidth || (canvas.parentNode && canvas.parentNode.clientWidth) || 900;
    var h = cssH;
    canvas.style.height = h + 'px';
    canvas.style.width = '100%';
    canvas.width = Math.max(1, Math.round(w * dpr));
    canvas.height = Math.max(1, Math.round(h * dpr));
    var g = canvas.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    return {w: w, h: h, g: g};
  }

  function yT(v){
    if(!S.log) return v;
    var SYMC = 0.3;
    return (v >= 0 ? 1 : -1) * Math.log(1 + Math.abs(v) / SYMC) / Math.LN10;
  }
  var LOG_TICKS = [-0.9,-0.6,-0.3,-0.1,0,0.1,0.3,1,3,5,10,30,100,300];

  function niceLinTicks(min, max, n){
    var span = max - min; if(span <= 0) span = 1;
    var step = Math.pow(10, Math.floor(Math.log(span / n) / Math.LN10));
    var err = span / n / step;
    if(err >= 7.5) step *= 10; else if(err >= 3.5) step *= 5; else if(err >= 1.5) step *= 2;
    var out = []; var s = Math.ceil(min / step) * step;
    for(var v = s; v <= max + step * 1e-6; v += step){
      out.push(+v.toFixed(10));
      if(out.length > 14) break;
    }
    return out;
  }

  function fmtTick(v){
    if(v === 0) return '0';
    if(Math.abs(v) < 1) return String(+v.toFixed(2));
    if(Math.abs(v) >= 10) return String(Math.round(v));
    return String(+v.toFixed(1));
  }

  function drawXCats(g, X, i0, i1, pad, plotH, hours){
    var n = Math.max(1, i1 - i0);
    var step = Math.max(1, Math.ceil(n / 7));
    g.font = '11px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
    g.textAlign = 'center'; g.textBaseline = 'top'; g.fillStyle = '#94a3b8';
    for(var i = i0; i <= i1; i += step){
      var xx = X(i);
      g.strokeStyle = '#f4f6f9'; g.lineWidth = 1;
      g.beginPath(); g.moveTo(xx, pad.t); g.lineTo(xx, pad.t + plotH); g.stroke();
      g.fillText(D.dates[i].slice(5), xx, pad.t + plotH + 7);
    }
  }

  function drawBearShade(g, X, i0, i1, pad, plotH, unitW){
    if(!S.bear) return;
    var s = i0;
    while(s <= i1){
      if(D.regime[s] === 1){
        var e = s; while(e + 1 <= i1 && D.regime[e + 1] === 1) e++;
        var xa = X(s), xb = (e === i1) ? X(e) + unitW : X(e + 1);
        g.fillStyle = 'rgba(239,68,68,0.05)';
        g.fillRect(xa, pad.t, Math.max(1, xb - xa), plotH);
        s = e + 1;
      } else s++;
    }
  }

  function placeTip(tip, box, x, y){
    tip.style.display = 'block';
    var bw = box.clientWidth || 800, tw = tip.offsetWidth || 220, th = tip.offsetHeight || 120;
    var left = x + 16;
    if(left + tw > bw - 6) left = x - tw - 14;
    if(left < 4) left = 4;
    var top = y - th / 2;
    if(top < 4) top = 4;
    if(top + th > box.clientHeight - 4) top = Math.max(4, box.clientHeight - th - 4);
    tip.style.left = left + 'px';
    tip.style.top = top + 'px';
  }

  // ---------- 主图（29 条得分曲线）----------
  var cv = $('cv'), tip = $('tip'), mainBox = $('mainBox');
  var mainGeom = null;

  function drawMain(){
    var r = range(); var i0 = r.i0, i1 = r.i1;
    var F = fit(cv, window.innerWidth <= 860 ? 400 : 470);
    var g = F.g, w = F.w, h = F.h;
    var pad = {l: 56, r: 16, t: 12, b: 26};
    var plotW = w - pad.l - pad.r, plotH = h - pad.t - pad.b;
    var n = Math.max(1, i1 - i0);
    function X(i){ return pad.l + (i - i0) / n * plotW; }

    // 域
    var vals = [];
    for(var ci=0; ci<CODES.length; ci++){
      var code = CODES[ci].code;
      if(!S.sel[code]) continue;
      for(var i=i0; i<=i1; i++){
        var v = scoreAt(code, i);
        if(v != null) vals.push(v);
      }
    }
    var mn = 0, mx = 0;
    for(var q=0; q<vals.length; q++){ if(vals[q] < mn) mn = vals[q]; if(vals[q] > mx) mx = vals[q]; }
    if(!vals.length){ mn = -1; mx = 1; }
    if(mn === 0 && mx === 0) mx = 1;
    var tMin, tMax;
    if(S.log){
      var tmn = yT(mn), tmx = yT(mx);
      var padT = Math.max(0.06, (tmx - tmn) * 0.06);
      tMin = tmn - padT; tMax = tmx + padT;
    } else {
      var span = mx - mn; if(span <= 0) span = 1;
      tMin = mn - span * 0.06; tMax = mx + span * 0.08;
    }
    function Y(v){ var t = yT(v); return pad.t + (1 - (t - tMin) / (tMax - tMin)) * plotH; }
    mainGeom = {i0: i0, i1: i1, pad: pad, plotW: plotW, plotH: plotH, w: w, h: h, n: n, Y: Y};

    g.clearRect(0, 0, w, h);
    g.fillStyle = '#ffffff'; g.fillRect(0, 0, w, h);

    drawBearShade(g, X, i0, i1, pad, plotH, plotW / n);

    // 网格 & Y 刻度
    var ticks = S.log
      ? LOG_TICKS.filter(function(v){ return yT(v) >= tMin && yT(v) <= tMax; })
      : niceLinTicks(mn, mx, 6);
    g.font = '11px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
    g.textBaseline = 'middle'; g.textAlign = 'right';
    for(var ti=0; ti<ticks.length; ti++){
      var tv = ticks[ti], y = Y(tv);
      if(y < pad.t - 1 || y > pad.t + plotH + 1) continue;
      g.strokeStyle = (tv === 0) ? '#cbd5e1' : '#eef1f5';
      g.lineWidth = (tv === 0) ? 1.2 : 1;
      g.beginPath(); g.moveTo(pad.l, y); g.lineTo(pad.l + plotW, y); g.stroke();
      g.fillStyle = (tv === 0) ? '#475569' : '#94a3b8';
      g.fillText(fmtTick(tv), pad.l - 7, y);
    }
    // Y 轴标题
    g.save();
    g.translate(13, pad.t + plotH / 2); g.rotate(-Math.PI / 2);
    g.textAlign = 'center'; g.textBaseline = 'middle';
    g.fillStyle = '#94a3b8'; g.font = '11px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
    g.fillText('动量得分（年化收益 × R²）', 0, 0);
    g.restore();

    drawXCats(g, X, i0, i1, pad, plotH);

    // 曲线
    for(var k=0; k<CODES.length; k++){
      var c = CODES[k]; if(!S.sel[c.code]) continue;
      var arr = D.series[c.code];
      g.strokeStyle = c.color; g.lineWidth = 1.7;
      g.lineJoin = 'round'; g.lineCap = 'round'; g.globalAlpha = 0.92;
      g.beginPath();
      var pen = false;
      for(var ii=i0; ii<=i1; ii++){
        var vv = scoreAt(c.code, ii);
        if(vv == null){ pen = false; continue; }
        var px = X(ii), py = Y(vv);
        if(!pen){ g.moveTo(px, py); pen = true; } else { g.lineTo(px, py); }
      }
      g.stroke(); g.globalAlpha = 1;
    }

    // 悬停十字线 & 点
    if(S.hover >= i0 && S.hover <= i1){
      var hx = X(S.hover);
      g.strokeStyle = '#94a3b8'; g.lineWidth = 1; g.setLineDash([4,3]);
      g.beginPath(); g.moveTo(hx, pad.t); g.lineTo(hx, pad.t + plotH); g.stroke();
      g.setLineDash([]);
      for(var kk=0; kk<CODES.length; kk++){
        var cc = CODES[kk]; if(!S.sel[cc.code]) continue;
        var hv = scoreAt(cc.code, S.hover);
        if(hv == null) continue;
        g.beginPath(); g.arc(hx, Y(hv), 3.4, 0, Math.PI * 2);
        g.fillStyle = cc.color; g.fill();
        g.strokeStyle = '#ffffff'; g.lineWidth = 1.2; g.stroke();
      }
    }
  }

  function showMainTip(idx, ev){
    var html = '<div class="hd">' + D.dates[idx] + '<small>' +
      (D.regime[idx] === 1 ? '熊市' : '非熊市') + ' · 窗口 ' + D.window[idx] + '日 · 上限 ' + D.cap[idx] + '</small></div>';
    var rows = [];
    for(var k=0; k<CODES.length; k++){
      var c = CODES[k]; if(!S.sel[c.code]) continue;
      var v = scoreAt(c.code, idx);
      rows.push({c: c, v: v});
    }
    rows.sort(function(a,b){
      var av = a.v==null ? -1e9 : a.v, bv = b.v==null ? -1e9 : b.v;
      return bv - av;
    });
    var el = {};
    (D.eligible[idx] || []).forEach(function(x){ el[x] = true; });
    var show = rows.slice(0, 12);
    for(var j=0; j<show.length; j++){
      var r = show[j];
      html += '<div class="row"><span class="l"><i class="dot" style="background:' + r.c.color + '"></i>' +
        r.c.short + (el[r.c.code] ? '<span class="ok">合格</span>' : '') + '</span>' +
        '<span class="v" style="color:' + (r.v == null ? '#94a3b8' : (r.v > 0 ? '#fca5a5' : '#86efac')) + '">' +
        (r.v == null ? '—' : fmt(r.v, 3)) + '</span></div>';
    }
    if(rows.length > show.length) html += '<div class="ft">… 其余 ' + (rows.length - show.length) + ' 只未显示</div>';
    else html += '<div class="ft">合格 ' + (D.eligible[idx] || []).length + ' 只 · 中位得分 ' + fmt(STAT.med[idx], 2) + '</div>';
    tip.innerHTML = html;
    var rect = cv.getBoundingClientRect();
    placeTip(tip, mainBox, ev.clientX - rect.left, ev.clientY - rect.top);
  }

  function mainHoverAt(ev){
    if(!mainGeom) return;
    var rect = cv.getBoundingClientRect();
    var x = ev.clientX - rect.left;
    var gm = mainGeom;
    var rel = (x - gm.pad.l) / gm.plotW;
    var idx = Math.round(rel * gm.n) + gm.i0;
    if(idx < gm.i0) idx = gm.i0;
    if(idx > gm.i1) idx = gm.i1;
    if(x < gm.pad.l - 6 || x > gm.pad.l + gm.plotW + 6){ leaveMain(); return; }
    if(idx !== S.hover){ S.hover = idx; drawMain(); }
    showMainTip(idx, ev);
  }
  function leaveMain(){ S.hover = -1; tip.style.display = 'none'; drawMain(); }

  cv.addEventListener('mousemove', mainHoverAt);
  cv.addEventListener('mouseleave', leaveMain);
  cv.addEventListener('touchstart', function(e){ if(e.touches && e.touches[0]) mainHoverAt(e.touches[0]); }, {passive: true});
  cv.addEventListener('touchmove', function(e){ if(e.touches && e.touches[0]){ mainHoverAt(e.touches[0]); e.preventDefault(); } }, {passive: false});
  cv.addEventListener('touchend', function(){ leaveMain(); });

  // ---------- 副图 1：榜首 / 中位得分 ----------
  var cvT = $('cvT'), tipT = $('tipT'), tempBox = $('tempBox');
  var geomT = null;

  function drawTemp(){
    var r = range(); var i0 = r.i0, i1 = r.i1;
    var F = fit(cvT, 190);
    var g = F.g, w = F.w, h = F.h;
    var pad = {l: 40, r: 44, t: 12, b: 24};
    var plotW = w - pad.l - pad.r, plotH = h - pad.t - pad.b;
    var n = Math.max(1, i1 - i0);
    function X(i){ return pad.l + (i - i0) / n * plotW; }
    var mn = 0, mx = 0;
    for(var i=i0; i<=i1; i++){
      if(STAT.max[i] != null){ if(STAT.max[i] < mn) mn = STAT.max[i]; if(STAT.max[i] > mx) mx = STAT.max[i]; }
      if(STAT.med[i] != null){ if(STAT.med[i] < mn) mn = STAT.med[i]; if(STAT.med[i] > mx) mx = STAT.med[i]; }
    }
    if(mx <= 0) mx = 1;
    var span = mx - mn; if(span <= 0) span = 1;
    var yMin = mn - span * 0.08, yMax = mx + span * 0.08;
    function Y(v){ return pad.t + (1 - (v - yMin) / (yMax - yMin)) * plotH; }
    geomT = {i0: i0, i1: i1, pad: pad, plotW: plotW, plotH: plotH, n: n};
    g.clearRect(0, 0, w, h);
    g.fillStyle = '#ffffff'; g.fillRect(0, 0, w, h);
    drawBearShade(g, X, i0, i1, pad, plotH, plotW / n);
    // 网格
    var ticks = niceLinTicks(yMin, yMax, 4);
    g.font = '10.5px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
    g.textAlign = 'right'; g.textBaseline = 'middle';
    for(var ti=0; ti<ticks.length; ti++){
      var tv = ticks[ti], y = Y(tv);
      if(y < pad.t - 1 || y > pad.t + plotH + 1) continue;
      g.strokeStyle = (tv === 0) ? '#cbd5e1' : '#eef1f5'; g.lineWidth = (tv === 0) ? 1.1 : 1;
      g.beginPath(); g.moveTo(pad.l, y); g.lineTo(pad.l + plotW, y); g.stroke();
      g.fillStyle = (tv === 0) ? '#475569' : '#94a3b8';
      g.fillText(fmtTick(tv), pad.l - 5, y);
    }
    // 日期刻度
    g.textAlign = 'center'; g.textBaseline = 'top'; g.fillStyle = '#94a3b8';
    var step = Math.max(1, Math.ceil(n / 5));
    for(var xidx=i0; xidx<=i1; xidx+=step){ g.fillText(D.dates[xidx].slice(5), X(xidx), pad.t + plotH + 6); }
    // 线
    function line(arr, color, lw){
      g.strokeStyle = color; g.lineWidth = lw; g.lineJoin = 'round'; g.lineCap = 'round';
      g.beginPath(); var pen = false;
      for(var i=i0; i<=i1; i++){
        var v = arr[i]; if(v == null || !isFinite(v)){ pen = false; continue; }
        var px = X(i), py = Y(v);
        if(!pen){ g.moveTo(px, py); pen = true; } else g.lineTo(px, py);
      }
      g.stroke();
    }
    line(STAT.max, '#dc2626', 1.6);
    line(STAT.med, '#2563eb', 1.6);
    // 末端数值
    var lastMax = STAT.max[latest], lastMed = STAT.med[latest];
    g.font = '11px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
    g.textAlign = 'left'; g.textBaseline = 'middle';
    g.fillStyle = '#dc2626'; g.fillText(fmt(lastMax, 2), pad.l + plotW + 5, Y(lastMax == null ? 0 : lastMax));
    g.fillStyle = '#2563eb'; g.fillText(fmt(lastMed, 2), pad.l + plotW + 5, Y(lastMed == null ? 0 : lastMed));
    // 悬停
    if(S.hover >= i0 && S.hover <= i1){
      var hx = X(S.hover);
      g.strokeStyle = '#94a3b8'; g.lineWidth = 1; g.setLineDash([4,3]);
      g.beginPath(); g.moveTo(hx, pad.t); g.lineTo(hx, pad.t + plotH); g.stroke(); g.setLineDash([]);
      var mv = STAT.max[S.hover], dv = STAT.med[S.hover];
      if(mv != null){ g.beginPath(); g.arc(hx, Y(mv), 3, 0, Math.PI*2); g.fillStyle='#dc2626'; g.fill(); }
      if(dv != null){ g.beginPath(); g.arc(hx, Y(dv), 3, 0, Math.PI*2); g.fillStyle='#2563eb'; g.fill(); }
    }
  }

  function tempHoverAt(ev){
    if(!geomT) return;
    var rect = cvT.getBoundingClientRect();
    var x = ev.clientX - rect.left, gm = geomT;
    if(x < gm.pad.l - 6 || x > gm.pad.l + gm.plotW + 6){ leaveTemp(); return; }
    var idx = Math.round((x - gm.pad.l) / gm.plotW * gm.n) + gm.i0;
    if(idx < gm.i0) idx = gm.i0; if(idx > gm.i1) idx = gm.i1;
    if(idx !== S.hover){ S.hover = idx; drawMain(); drawTemp(); drawBreadth(); }
    tipT.innerHTML = '<div class="hd">' + D.dates[idx] + '<small>' + (D.regime[idx] === 1 ? '熊市' : '非熊市') + ' · 窗口 ' + D.window[idx] + '日</small></div>' +
      '<div class="row"><span class="l"><i class="dot" style="background:#dc2626"></i>榜首得分</span><span class="v">' + fmt(STAT.max[idx], 3) + '</span></div>' +
      '<div class="row"><span class="l"><i class="dot" style="background:#2563eb"></i>中位得分</span><span class="v">' + fmt(STAT.med[idx], 3) + '</span></div>' +
      '<div class="row"><span class="l">正分只数</span><span class="v">' + STAT.pos[idx] + ' / ' + STAT.cnt[idx] + '</span></div>';
    placeTip(tipT, tempBox, x, ev.clientY - rect.top);
  }
  function leaveTemp(){ tipT.style.display = 'none'; S.hover = -1; drawMain(); drawTemp(); drawBreadth(); }
  cvT.addEventListener('mousemove', tempHoverAt);
  cvT.addEventListener('mouseleave', leaveTemp);

  // ---------- 副图 2：趋势广度 ----------
  var cvB = $('cvB'), tipB = $('tipB'), brBox = $('brBox');
  var geomB = null;

  function drawBreadth(){
    var r = range(); var i0 = r.i0, i1 = r.i1;
    var F = fit(cvB, 190);
    var g = F.g, w = F.w, h = F.h;
    var pad = {l: 34, r: 16, t: 12, b: 24};
    var plotW = w - pad.l - pad.r, plotH = h - pad.t - pad.b;
    var n = Math.max(1, i1 - i0);
    function X(i){ return pad.l + ((i - i0) + 0.5) / n * plotW; }
    var yMax = Math.max(CODES.length, 1);
    function Y(v){ return pad.t + (1 - v / yMax) * plotH; }
    geomB = {i0: i0, i1: i1, pad: pad, plotW: plotW, plotH: plotH, n: n};
    g.clearRect(0, 0, w, h);
    g.fillStyle = '#ffffff'; g.fillRect(0, 0, w, h);
    // 熊市底色
    if(S.bear){
      var s = i0, unitW = plotW / n;
      while(s <= i1){
        if(D.regime[s] === 1){
          var e = s; while(e + 1 <= i1 && D.regime[e + 1] === 1) e++;
          g.fillStyle = 'rgba(239,68,68,0.05)';
          g.fillRect(X(s) - unitW / 2, pad.t, (e - s + 1) * unitW, plotH);
          s = e + 1;
        } else s++;
      }
    }
    // 网格
    g.font = '10.5px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
    g.textAlign = 'right'; g.textBaseline = 'middle';
    var yt = [0, Math.round(yMax / 3), Math.round(yMax * 2 / 3), yMax];
    for(var ti=0; ti<yt.length; ti++){
      var y = Y(yt[ti]);
      g.strokeStyle = yt[ti] === 0 ? '#cbd5e1' : '#eef1f5'; g.lineWidth = 1;
      g.beginPath(); g.moveTo(pad.l, y); g.lineTo(pad.l + plotW, y); g.stroke();
      g.fillStyle = '#94a3b8'; g.fillText(String(yt[ti]), pad.l - 5, y);
    }
    g.textAlign = 'center'; g.textBaseline = 'top';
    var step = Math.max(1, Math.ceil(n / 5));
    for(var xidx=i0; xidx<=i1; xidx+=step){ g.fillText(D.dates[xidx].slice(5), X(xidx), pad.t + plotH + 6); }
    // 面积：正分只数
    g.beginPath();
    g.moveTo(X(i0), Y(0));
    for(var i=i0; i<=i1; i++){ g.lineTo(X(i), Y(STAT.pos[i])); }
    g.lineTo(X(i1), Y(0));
    g.closePath();
    g.fillStyle = 'rgba(220,38,38,0.12)'; g.fill();
    // 线：正分只数
    function line(arr, color, lw){
      g.strokeStyle = color; g.lineWidth = lw; g.lineJoin = 'round'; g.lineCap = 'round';
      g.beginPath();
      for(var i=i0; i<=i1; i++){
        var px = X(i), py = Y(arr[i]);
        if(i === i0) g.moveTo(px, py); else g.lineTo(px, py);
      }
      g.stroke();
    }
    line(STAT.pos, '#dc2626', 1.6);
    line(STAT.ge1, '#d97706', 1.5);
    // 末端数值
    g.font = '11px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
    g.textAlign = 'right'; g.textBaseline = 'middle';
    g.fillStyle = '#dc2626';
    var ly = Y(STAT.pos[latest]) - 9;
    if(ly < 12) ly = Y(STAT.pos[latest]) + 13;
    g.fillText(STAT.pos[latest] + '只', pad.l + plotW - 2, ly);
    // 悬停
    if(S.hover >= i0 && S.hover <= i1){
      var hx = X(S.hover);
      g.strokeStyle = '#94a3b8'; g.lineWidth = 1; g.setLineDash([4,3]);
      g.beginPath(); g.moveTo(hx, pad.t); g.lineTo(hx, pad.t + plotH); g.stroke(); g.setLineDash([]);
      g.beginPath(); g.arc(hx, Y(STAT.pos[S.hover]), 3, 0, Math.PI*2); g.fillStyle='#dc2626'; g.fill();
    }
  }

  function brHoverAt(ev){
    if(!geomB) return;
    var rect = cvB.getBoundingClientRect();
    var x = ev.clientX - rect.left, gm = geomB;
    if(x < gm.pad.l - 6 || x > gm.pad.l + gm.plotW + 6){ leaveBr(); return; }
    var idx = Math.floor((x - gm.pad.l) / gm.plotW * gm.n) + gm.i0;
    if(idx < gm.i0) idx = gm.i0; if(idx > gm.i1) idx = gm.i1;
    if(idx !== S.hover){ S.hover = idx; drawMain(); drawTemp(); drawBreadth(); }
    tipB.innerHTML = '<div class="hd">' + D.dates[idx] + '<small>' + (D.regime[idx] === 1 ? '熊市' : '非熊市') + '</small></div>' +
      '<div class="row"><span class="l"><i class="dot" style="background:#dc2626"></i>得分 &gt; 0</span><span class="v">' + STAT.pos[idx] + ' / ' + STAT.cnt[idx] + ' 只</span></div>' +
      '<div class="row"><span class="l"><i class="dot" style="background:#d97706"></i>得分 ≥ 1</span><span class="v">' + STAT.ge1[idx] + ' 只</span></div>';
    placeTip(tipB, brBox, x, ev.clientY - rect.top);
  }
  function leaveBr(){ tipB.style.display = 'none'; S.hover = -1; drawMain(); drawTemp(); drawBreadth(); }
  cvB.addEventListener('mousemove', brHoverAt);
  cvB.addEventListener('mouseleave', leaveBr);

  // ---------- 热力图 ----------
  var hm = $('hm'), tipH = $('tipH'), heatBox = $('heatBox');
  var heatGeom = null, heatRows = [], heatHover = -1;

  function heatSortRows(){
    heatRows = CODES.slice().sort(function(a, b){
      var av = scoreAt(a.code, latest), bv = scoreAt(b.code, latest);
      av = av == null ? -1e9 : av; bv = bv == null ? -1e9 : bv;
      return bv - av;
    });
  }

  function drawHeat(){
    heatSortRows();
    var dn = S.heatDays;
    var i0 = Math.max(0, N - dn);
    var left = 92, right = 58, top = 24, rowH = 23, bottom = 8;
    var rowsN = heatRows.length;
    var w = heatBox.clientWidth || 1100;
    var minCell = 12;
    var cellW = Math.max(minCell, (w - left - right) / dn);
    var needW = left + right + cellW * dn;
    var canvasW = Math.max(w, needW);
    var cssH = top + rowH * rowsN + bottom;
    var dpr = window.devicePixelRatio || 1;
    hm.style.width = canvasW + 'px';
    hm.width = Math.round(canvasW * dpr);
    hm.height = Math.round(cssH * dpr);
    var g = hm.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    var W = canvasW, H = cssH;
    g.clearRect(0, 0, W, H);
    g.fillStyle = '#ffffff'; g.fillRect(0, 0, W, H);
    heatGeom = {i0: i0, dn: dn, left: left, top: top, rowH: rowH, cellW: cellW, W: W, H: H};

    // 颜色刻度：|v| 的 90 分位（至少 1.0）
    var absv = [];
    for(var r=0; r<rowsN; r++){
      for(var c=0; c<dn; c++){
        var v = scoreAt(heatRows[r].code, i0 + c);
        if(v != null) absv.push(Math.abs(v));
      }
    }
    absv.sort(function(a,b){ return a-b; });
    var scale = absv.length ? absv[Math.floor(absv.length * 0.9)] : 1;
    scale = Math.max(1.0, scale);
    heatGeom.scale = scale;

    // 顶部日期刻度
    g.font = '10.5px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
    g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillStyle = '#94a3b8';
    var step = Math.max(1, Math.ceil(dn / 8));
    for(var c2=dn-1; c2>=0; c2-=step){
      var cx = left + c2 * cellW + cellW / 2;
      g.fillText(D.dates[i0 + c2].slice(5), cx, top / 2);
    }
    // 行
    for(var r2=0; r2<rowsN; r2++){
      var co = heatRows[r2];
      var y = top + r2 * rowH;
      // 左侧名称
      g.textAlign = 'right'; g.textBaseline = 'middle';
      g.font = '11.5px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
      g.fillStyle = '#334155';
      g.fillText(co.short, left - 7, y + rowH / 2);
      // 色块
      for(var c3=0; c3<dn; c3++){
        var sv = scoreAt(co.code, i0 + c3);
        var x = left + c3 * cellW;
        if(sv == null){
          g.fillStyle = '#f1f5f9';
          g.fillRect(x + 0.5, y + 1.5, Math.max(1, cellW - 1.5), rowH - 3);
          continue;
        }
        var a = 0.10 + 0.82 * Math.pow(Math.min(1, Math.abs(sv) / scale), 0.6);
        g.fillStyle = sv >= 0 ? 'rgba(220,38,38,' + a.toFixed(3) + ')' : 'rgba(22,163,74,' + a.toFixed(3) + ')';
        g.fillRect(x + 0.5, y + 1.5, Math.max(1, cellW - 1.5), rowH - 3);
      }
      // 右侧最新值
      var lv = scoreAt(co.code, latest);
      g.textAlign = 'left'; g.font = '11.5px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
      g.fillStyle = lv == null ? '#94a3b8' : cssColor(lv);
      g.fillText(lv == null ? '—' : fmt(lv, 2), left + dn * cellW + 7, y + rowH / 2);
    }
    // 悬停高亮
    if(heatHover && heatHover.r >= 0){
      var hr = heatHover.r, hc = heatHover.c;
      g.strokeStyle = '#0f172a'; g.lineWidth = 1.5;
      g.strokeRect(left + hc * cellW + 0.5, top + hr * rowH + 1.5, Math.max(1, cellW - 1), rowH - 3);
    }
  }

  function heatHoverAt(ev){
    if(!heatGeom) return;
    var rect = hm.getBoundingClientRect();
    var x = ev.clientX - rect.left, y = ev.clientY - rect.top;
    var gm = heatGeom;
    var c = Math.floor((x - gm.left) / gm.cellW);
    var r = Math.floor((y - gm.top) / gm.rowH);
    if(c < 0 || c >= gm.dn || r < 0 || r >= heatRows.length){
      if(heatHover){ heatHover = null; tipH.style.display = 'none'; drawHeat(); }
      return;
    }
    var co = heatRows[r], di = gm.i0 + c, v = scoreAt(co.code, di);
    var el = {};
    (D.eligible[di] || []).forEach(function(k){ el[k] = true; });
    if(!heatHover || heatHover.r !== r || heatHover.c !== c){
      heatHover = {r: r, c: c};
      drawHeat();
    }
    tipH.innerHTML = '<div class="hd">' + D.dates[di] + '<small>' + (D.regime[di] === 1 ? '熊市' : '非熊市') + ' · 窗口 ' + D.window[di] + '日</small></div>' +
      '<div class="row"><span class="l"><i class="dot" style="background:' + co.color + '"></i>' + co.name + '</span>' +
      '<span class="v" style="color:' + (v == null ? '#94a3b8' : (v > 0 ? '#fca5a5' : '#86efac')) + '">' + (v == null ? '—' : fmt(v, 3)) + '</span></div>' +
      '<div class="row"><span class="l muted">V1 候选资格</span><span class="v">' + (co.pool ? (el[co.code] ? '合格' : '未入选') : '池外观察') + '</span></div>';
    placeTip(tipH, heatBox, x, y);
  }
  function leaveHeat(){ heatHover = null; tipH.style.display = 'none'; drawHeat(); }
  hm.addEventListener('mousemove', heatHoverAt);
  hm.addEventListener('mouseleave', leaveHeat);
  hm.addEventListener('touchstart', function(e){ if(e.touches && e.touches[0]) heatHoverAt(e.touches[0]); }, {passive: true});

  // ---------- 卡片 / 图例 / 表格 ----------
  function renderCards(){
    var box = $('cards');
    var rec = {regime: D.regime[latest], window: D.window[latest], med: D.med[latest], cap: D.cap[latest], elig: D.eligible[latest] || []};
    var top = rankedLatest[0] || {code: '', v: null};
    var topName = top.code ? CMAP[top.code].name : '—';
    var topPrev = top.code ? scoreAt(top.code, latest - 1) : null;
    var topDelta = (top.v != null && topPrev != null) ? top.v - topPrev : null;
    var pos = STAT.pos[latest] || 0, cnt = STAT.cnt[latest] || 0;
    var ge1 = STAT.ge1[latest] || 0;
    var isBear = rec.regime === 1;
    var medTxt = rec.med == null ? '' : ('R²中位 ' + Number(rec.med).toFixed(2) + ' · ' + (Number(rec.med) > 0.65 ? '偏短窗' : '长窗 25 日'));
    function card(k, v, s, cls){
      return '<div class="card"><div class="k">' + k + '</div><div class="v ' + (cls || '') + '">' + v + '</div><div class="s">' + (s || '') + '</div></div>';
    }
    var html = '';
    html += card('最新交易日', D.dates[latest], '共 ' + N + ' 个交易日 · 起点 ' + D.meta.start);
    html += card('市场状态 · 三宽基 MA60', isBear ? '熊市' : '非熊市',
      isBear ? '三宽基中 ≥2 只跌破 MA60（T-1）' : '三宽基跌破 MA60 不足 2 只（T-1）', isBear ? 'warn' : 'up');
    html += card('动态窗口', rec.window + '<small>日</small>', medTxt, rec.window === 23 ? 'warn' : '');
    html += card('榜首 · ' + topName, fmt(top.v, 2),
      top.code ? (top.code + ' · 较前日 ' + (topDelta == null ? '—' : signed(topDelta, 2))) : '—',
      top.v == null ? '' : (top.v > 0 ? 'up' : 'dn'));
    html += card('正分广度', pos + ' / ' + cnt + '<small>只</small>', '得分 ≥ 1：' + ge1 + ' 只 · 中位 ' + fmt(STAT.med[latest], 2), pos * 2 >= cnt ? 'up' : 'dn');
    html += card('V1 合格候选', rec.elig.length + '<small>只</small>', '上限 ' + rec.cap + ' · 0<得分<上限且近3日无大跌', rec.elig.length ? 'up' : '');
    box.innerHTML = html;
  }

  function renderLegend(){
    var box = $('legend');
    var html = '';
    rankedLatest.forEach(function(x){
      var c = CMAP[x.code];
      html += '<span class="lg' + (S.sel[c.code] ? '' : ' off') + '" data-code="' + c.code + '" title="' + c.name + '（' + c.code + '）">' +
        '<i class="sw" style="background:' + c.color + '"></i><span class="nm">' + c.short + '</span>' +
        '<span class="lv">' + fmt(x.v, 2) + '</span></span>';
    });
    box.innerHTML = html;
    var chips = box.querySelectorAll('.lg');
    for(var i=0; i<chips.length; i++){
      chips[i].addEventListener('click', function(){
        var code = this.getAttribute('data-code');
        S.sel[code] = !S.sel[code];
        syncLegend();
        drawMain();
      });
    }
  }
  function syncLegend(){
    var chips = document.querySelectorAll('#legend .lg');
    for(var i=0; i<chips.length; i++){
      var code = chips[i].getAttribute('data-code');
      if(S.sel[code]) chips[i].classList.remove('off');
      else chips[i].classList.add('off');
    }
  }

  function sparkSVG(code, color, nDays, w, h){
    // 近 nDays 得分迷你图
    var i0 = Math.max(0, N - nDays);
    var vals = [];
    for(var i=i0; i<N; i++){ var v = scoreAt(code, i); if(v != null) vals.push(v); }
    if(!vals.length) return '<svg class="spark" width="' + w + '" height="' + h + '"></svg>';
    var mn = Math.min.apply(null, vals.concat([0])), mx = Math.max.apply(null, vals.concat([0]));
    var span = mx - mn; if(span <= 0) span = 1;
    function X(i){ return 2 + (i - i0) / Math.max(1, nDays - 1) * (w - 4); }
    function Y(v){ return h - 3 - (v - mn) / span * (h - 6); }
    var out = '<svg class="spark" width="' + w + '" height="' + h + '" viewBox="0 0 ' + w + ' ' + h + '">';
    var y0 = Y(0).toFixed(1);
    out += '<line x1="1" y1="' + y0 + '" x2="' + (w - 1) + '" y2="' + y0 + '" stroke="#cbd5e1" stroke-width="0.8" stroke-dasharray="2,2"/>';
    var segs = [], cur = [];
    for(var i=i0; i<N; i++){
      var v2 = scoreAt(code, i);
      if(v2 == null){ if(cur.length) { segs.push(cur); cur = []; } }
      else cur.push([X(i).toFixed(1), Y(v2).toFixed(1)]);
    }
    if(cur.length) segs.push(cur);
    segs.forEach(function(seg){
      if(seg.length === 1){
        out += '<circle cx="' + seg[0][0] + '" cy="' + seg[0][1] + '" r="1.4" fill="' + color + '"/>';
      } else {
        out += '<polyline fill="none" stroke="' + color + '" stroke-width="1.3" stroke-linejoin="round" stroke-linecap="round" points="' +
          seg.map(function(p){ return p[0] + ',' + p[1]; }).join(' ') + '"/>';
      }
    });
    out += '</svg>';
    return out;
  }

  function renderTable(){
    var el = {};
    (D.eligible[latest] || []).forEach(function(x){ el[x] = true; });
    var cap = D.cap[latest];
    var rows = CODES.map(function(c){
      var v = scoreAt(c.code, latest);
      var d1 = v != null ? scoreAt(c.code, latest - 1) : null;
      var d5 = v != null ? scoreAt(c.code, latest - 5) : null;
      var d20 = v != null ? scoreAt(c.code, latest - 20) : null;
      var tag;
      if(!c.pool) tag = {t: '观察', cls: 'obs'};
      else if(el[c.code]) tag = {t: '合格', cls: 'ok'};
      else if(v == null) tag = {t: '—', cls: 'na'};
      else if(v <= 0) tag = {t: '负分', cls: 'neg'};
      else if(v >= cap) tag = {t: '超上限', cls: 'hot'};
      else tag = {t: '未入选', cls: 'na'};
      return {c: c, v: v, d1: d1, d5: d5, d20: d20, tag: tag};
    });
    function keyVal(r){
      if(S.sortK === 'latest') return r.v == null ? -1e9 : r.v;
      if(S.sortK === 'd1') return r.d1 == null ? -1e9 : r.d1;
      if(S.sortK === 'd5') return r.d5 == null ? -1e9 : r.d5;
      if(S.sortK === 'd20') return r.d20 == null ? -1e9 : r.d20;
      return 0;
    }
    rows.sort(function(a, b){ return (keyVal(a) - keyVal(b)) * S.sortDir; });
    function th(k, label){
      var on = S.sortK === k;
      var ar = on ? (S.sortDir > 0 ? '▲' : '▼') : '⇅';
      return '<th class="sortable' + (on ? ' on' : '') + '" data-k="' + k + '">' + label + '<span class="ar">' + ar + '</span></th>';
    }
    var html = '<thead><tr><th class="l">#</th><th class="l">ETF</th>' +
      th('latest', '最新得分') + th('d1', '1日前') + th('d5', '5日前') + th('d20', '20日前') +
      '<th class="l">近 20 日得分走势</th><th class="l">V1 标签</th></tr></thead><tbody>';
    rows.forEach(function(r, idx){
      function valCell(v){
        if(v == null) return '<td class="num">—</td>';
        return '<td class="num ' + (v > 0 ? 'up' : (v < 0 ? 'dn' : '')) + '">' + fmt(v, 2) + '</td>';
      }
      html += '<tr><td class="l"><span class="rk' + (idx < 3 ? ' r' + (idx + 1) : '') + '">' + (idx + 1) + '</span></td>' +
        '<td class="l"><span class="nm-cell"><i class="sw" style="background:' + r.c.color + '"></i><b>' + r.c.name + '</b><span class="cd">' + r.c.code + '</span></span></td>' +
        valCell(r.v) + valCell(r.d1) + valCell(r.d5) + valCell(r.d20) +
        '<td class="l">' + sparkSVG(r.c.code, r.c.color, 20, 96, 26) + '</td>' +
        '<td class="l"><span class="badge ' + r.tag.cls + '">' + r.tag.t + '</span></td></tr>';
    });
    html += '</tbody>';
    $('tbl').innerHTML = html;
    $('tblDate').textContent = D.dates[latest];
    var ths = document.querySelectorAll('#tbl th.sortable');
    for(var i=0; i<ths.length; i++){
      ths[i].addEventListener('click', function(){
        var k = this.getAttribute('data-k');
        if(S.sortK === k) S.sortDir = -S.sortDir;
        else { S.sortK = k; S.sortDir = -1; }
        renderTable();
      });
    }
  }

  // ---------- 头部 / 底部 ----------
  function renderHeadFoot(){
    var m = D.meta;
    $('subtitle').innerHTML = '共 ' + N + ' 个交易日（' + m.start + ' ~ ' + m.end + '）· 轮动V1 定稿池 29 只 + 1 只池外观察（机器人ETF 562500）· 每交易日收盘后自动补算 · 打分口径同轮动V1';
    $('meta').innerHTML = '生成时间 ' + m.generated + '<br>来源 sector_score_history.jsonl · sector_score_cloud.py<br>' +
      '<a href="./index.html">← 三策略对比</a> · <a href="./score_curve.html">轮动V1 得分曲线 →</a>';
    $('foot').innerHTML =
      '<b>口径说明</b><br>' +
      '· <b>动量得分</b> = 加权对数回归年化收益 × R²：取 T-1 及之前最近 23 或 25 个交易日收盘 + T 日收盘共 24/26 个点；回归权重是 w²（w 从 1 线性递增到 3，平方后等效 1→9，与实盘 np.polyfit(w=…) 同）、R² 分母用未加权均值，斜率年化后乘拟合优度 R²；得分越高趋势越强，负分代表下跌趋势。<br>' +
      '· <b>动态窗口</b>：29 只（当日有数据的）以 25 日口径算 R² 取中位数，> 0.65 连续 2 日 → 切 23 日短窗，否则 25 日；连续 2 日满足才切换（带迟滞）。<br>' +
      '· <b>市场状态</b>：沪深300ETF 510300 / 创业板ETF 159915 / 中证500ETF 510500 三只宽基，用 T-1 收盘与 60 日均线比较，2 只及以上跌破 → 熊市（图上浅红底色）。熊市只作情绪参考，本页始终展示全部 30 只（29 只池内 + 机器人观察）得分，不切池。<br>' +
      '· <b>V1 标签</b>：按轮动V1 候选资格（0 &lt; 得分 &lt; 上限 5/熊市 3、R² &gt; 0、近 3 日无单日跌超 5%）——只用于观察「如果按轮动V1 的闸门，哪些当前合格」，本页不套用熊市避险池限制、不产生买卖信号也不含费用。<b>机器人ETF（562500）为池外观察标的</b>：与池内同一窗口、同一公式算分并画曲线，但不参与动态窗口 R² 中位数与 V1 合格统计，表中标「观察」。<br>' +
      '· <b>数据</b>：腾讯前复权日线为主（与回测矩阵同源），东财 / 新浪 / baostock 兜底；每个交易日 15:10 结算任务后由 GitHub Actions 自动追加，同日重跑幂等、漏跑次日补齐；页面保留最近 250 个交易日，默认画 60 日。<br>' +
      '<div class="risk">⚠️ 本页仅为历史与每日动量统计观察，不构成任何投资建议。行业主题 ETF 波动大、轮动快，得分高低不代表未来收益。</div>';
  }

  // ---------- 交互 ----------
  function bindSeg(id, attr, cb){
    var box = $(id);
    if(!box) return;
    var btns = box.querySelectorAll('button');
    for(var i=0; i<btns.length; i++){
      btns[i].addEventListener('click', function(){
        for(var j=0; j<btns.length; j++) btns[j].classList.remove('on');
        this.classList.add('on');
        cb(this.getAttribute(attr));
      });
    }
  }
  bindSeg('periodBtns', 'data-p', function(v){
    S.period = v === '250' ? 250 : parseInt(v, 10);
    S.hover = -1; $('tip').style.display = 'none'; $('tipT').style.display = 'none'; $('tipB').style.display = 'none';
    drawAll();
  });
  bindSeg('scaleBtns', 'data-s', function(v){
    S.log = (v === 'log');
    drawMain();
  });
  $('chkBear').addEventListener('change', function(){
    S.bear = this.checked;
    drawMain(); drawTemp(); drawBreadth();
  });
  $('btnTop5').addEventListener('click', function(){
    setSelTop5(); syncLegend(); drawMain();
  });
  $('btnAll').addEventListener('click', function(){
    setSelAll(); syncLegend(); drawMain();
  });

  function drawAll(){
    drawMain(); drawTemp(); drawBreadth(); drawHeat();
  }

  var resizeTimer = null;
  window.addEventListener('resize', function(){
    if(resizeTimer) clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function(){ S.hover = -1; drawAll(); }, 120);
  });

  renderHeadFoot();
  renderCards();
  renderLegend();
  renderTable();
  drawAll();
})();
</script>
</body>
</html>
'''


def render_html(recs, meta, out_path=OUT_HTML):
    payload = build_payload(recs, meta)
    data = json.dumps(payload, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    html = HTML_TMPL.replace('__DATA__', data)
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(html)
    return out_path


def main():
    ap = argparse.ArgumentParser(description='国内行业 ETF 动量得分曲线 → sector_score.html')
    ap.add_argument('--history', default=HISTORY)
    ap.add_argument('--out', default=OUT_HTML)
    a = ap.parse_args()
    recs, bad = load_history(a.history)
    if not recs:
        print('sector_score: 没有可用记录（%s）' % a.history)
        return 1
    if len(recs) > KEEP_DAYS:
        recs = recs[-KEEP_DAYS:]
    meta = {
        'start': recs[0]['date'], 'end': recs[-1]['date'], 'days': len(recs),
        'generated': recs[-1].get('at') and (recs[-1]['date'] + ' ' + str(recs[-1]['at'])) or recs[-1]['date'],
    }
    out = render_html(recs, meta, a.out)
    print('sector_score: %d 个交易日 %s ~ %s → %s (%.0f KB)%s'
          % (len(recs), meta['start'], meta['end'], out, os.path.getsize(out) / 1024.0,
             (' 坏行 %d' % bad) if bad else ''))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
