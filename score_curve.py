#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""score_curve.py —— 把每日「参与打分的 ETF 动量得分」画成曲线（单文件 HTML）。

数据来源：同目录 score_history.jsonl（每行一天，由 score_curve_cloud.py 每交易日
          收盘后补算追加并裁剪）。只画**最近 30 个交易日**。
输出：同目录 score_curve.html（纯标准库生成，无第三方依赖、无 CDN，离线可开）。

字段（每行）：
  {"date":"2026-12-17","at":"15:25:03","regime":"bear","window":25,"cap":3,
   "eligible":["511090.XSHG"],"scores":{"513100.XSHG":-0.0717, ...}}
  · scores 只含当日实际参与打分的那一池：非熊=主池5只，熊市=避险篮6只；
    某只未参与打分/无数据 → 不出现或 null（曲线断开，不伪造 0 分）。
  · 同一 date 多行只取最后一行（同一天重跑不会重复）。

用法：
  python3 score_curve.py                 # 读 score_history.jsonl → score_curve.html
  python3 score_curve.py --out x.html    # 指定输出
"""
import argparse
import datetime as _dt
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
HISTORY = os.path.join(HERE, 'score_history.jsonl')
OUT_HTML = os.path.join(HERE, 'score_curve.html')
KEEP_DAYS = 30   # 只画最近 30 个交易日（滚动窗口）

# code, 名称, 颜色（浅色底，8 色可区分）
CODES = [
    ('513100.XSHG', '纳指ETF国泰', '#2563eb', '两池'),
    ('518880.XSHG', '黄金ETF华安', '#d97706', '两池'),
    ('511260.XSHG', '十年国债ETF国泰', '#0d9488', '两池'),
    ('510500.XSHG', '中证500ETF南方', '#7c3aed', '主池'),
    ('159915.XSHE', '创业板ETF易方达', '#db2777', '主池'),
    ('513030.XSHG', '德国ETF华安', '#64748b', '熊篮'),
    ('513520.XSHG', '日经ETF华夏', '#dc2626', '熊篮'),
    ('511090.XSHG', '30年国债ETF鹏扬', '#65a30d', '熊篮'),
]
CODE_SET = set(c[0] for c in CODES)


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
            except Exception:
                bad += 1
    recs = [by_date[k] for k in sorted(by_date)]
    return recs, bad


def build_payload(recs):
    dates = [r['date'] for r in recs]
    regime = [1 if r.get('regime') == 'bear' else 0 for r in recs]
    window = [int(r.get('window') or 0) for r in recs]
    cap = [float(r.get('cap') or 0) for r in recs]
    elig = []
    series = {c[0]: [] for c in CODES}
    for r in recs:
        sc = r.get('scores') or {}
        _el = []
        for c in CODES:
            code = c[0]
            v = sc.get(code)
            if isinstance(v, (int, float)):
                if v != v:  # NaN
                    v = None
                else:
                    v = round(float(v), 4)
            else:
                v = None
            series[code].append(v)
        for x in (r.get('eligible') or []):
            if x in CODE_SET and x not in _el:
                _el.append(x)
        elig.append(_el)
    return {
        'dates': dates, 'regime': regime, 'window': window, 'cap': cap,
        'elig': elig, 'series': series,
        'codes': [{'code': c[0], 'name': c[1], 'color': c[2], 'pool': c[3]} for c in CODES],
    }


HTML_TMPL = r'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ETF 动量得分曲线 · 轮动V1</title>
<style>
  :root{
    --bg:#f5f6f8; --card:#ffffff; --ink:#1e293b; --muted:#64748b; --line:#e2e8f0;
    --accent:#2563eb; --warn:#d97706; --bear:#ef4444;
  }
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--ink);
    font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Segoe UI",sans-serif;}
  .wrap{max-width:1360px;margin:0 auto;padding:20px 18px 36px;}
  header{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap;margin-bottom:14px;}
  h1{font-size:21px;margin:0 0 4px;font-weight:700;letter-spacing:.2px;}
  h1 .tag{font-size:12px;font-weight:500;color:var(--accent);background:#e8f0fe;border-radius:999px;
    padding:2px 9px;margin-left:8px;vertical-align:2px;}
  .sub{color:var(--muted);font-size:12.5px;margin:0;line-height:1.6;}
  .meta{font-size:12px;color:var(--muted);text-align:right;line-height:1.7;white-space:nowrap;}
  .cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:12px;}
  .card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:11px 14px;min-width:0;}
  .card .k{font-size:11.5px;color:var(--muted);margin-bottom:3px;}
  .card .v{font-size:17px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
  .card .v small{font-size:12px;font-weight:500;color:var(--muted);margin-left:4px;}
  .card .v .up{color:#dc2626}.card .v .dn{color:#16a34a}
  .card .s{font-size:11.5px;color:var(--muted);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
  .toolbar{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;margin-bottom:10px;font-size:12.5px;}
  .seg{display:inline-flex;border:1px solid var(--line);border-radius:8px;overflow:hidden;background:var(--card);}
  .seg button{border:0;background:transparent;padding:5px 11px;font-size:12.5px;cursor:pointer;color:var(--muted);
    border-right:1px solid var(--line);font-family:inherit;}
  .seg button:last-child{border-right:0;}
  .seg button:hover{background:#f1f5f9;}
  .seg button.on{background:var(--accent);color:#fff;font-weight:600;}
  .toolbar label{display:inline-flex;align-items:center;gap:5px;color:#334155;cursor:pointer;user-select:none;}
  .toolbar input{accent-color:var(--accent);}
  .legend{display:flex;flex-wrap:wrap;gap:6px 8px;margin-bottom:10px;}
  .lg{display:inline-flex;align-items:center;gap:6px;background:var(--card);border:1px solid var(--line);
    border-radius:999px;padding:4px 11px 4px 8px;font-size:12.5px;cursor:pointer;user-select:none;
    transition:opacity .15s;}
  .lg .sw{width:12px;height:12px;border-radius:3px;flex:0 0 auto;}
  .lg .nm{font-weight:600;}
  .lg .cd{color:var(--muted);font-size:11px;}
  .lg .lv{font-variant-numeric:tabular-nums;color:#334155;margin-left:2px;font-size:12px;}
  .lg .pl{font-size:10.5px;color:var(--muted);border:1px solid var(--line);border-radius:4px;padding:0 4px;}
  .lg.off{opacity:.38;}
  .lg.off .nm{text-decoration:line-through;}
  .chartbox{position:relative;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:8px 6px 4px;}
  canvas{display:block;width:100%;}
  #cv{height:470px;}
  #cv2{height:170px;}
  .p2{margin-top:12px;}
  .p2title{font-size:12.5px;color:#334155;font-weight:600;margin:0 4px 6px;}
  .p2title span{font-weight:400;color:var(--muted);margin-left:6px;}
  .tip{position:absolute;pointer-events:none;display:none;z-index:10;background:rgba(15,23,42,.94);
    color:#f1f5f9;border-radius:8px;padding:9px 11px;font-size:12px;line-height:1.65;
    box-shadow:0 8px 24px rgba(15,23,42,.28);max-width:330px;min-width:210px;}
  .tip .hd{font-weight:700;margin-bottom:4px;font-size:12.5px;}
  .tip .hd small{font-weight:400;color:#94a3b8;margin-left:6px;}
  .tip .row{display:flex;justify-content:space-between;gap:14px;white-space:nowrap;}
  .tip .row .l{display:flex;align-items:center;gap:5px;}
  .tip .dot{width:8px;height:8px;border-radius:2px;flex:0 0 auto;}
  .tip .row .v{font-variant-numeric:tabular-nums;font-weight:600;}
  .tip .ok{color:#86efac;font-size:11px;font-weight:400;}
  .tip .top{color:#fde68a;font-size:10.5px;margin-left:3px;}
  .tip .ft{margin-top:5px;padding-top:5px;border-top:1px solid rgba(148,163,184,.3);color:#94a3b8;font-size:11px;}
  footer{margin-top:14px;color:var(--muted);font-size:12px;line-height:1.8;}
  footer b{color:#334155;font-weight:600;}
  @media (max-width:860px){
    .cards{grid-template-columns:repeat(2,minmax(0,1fr));}
    .meta{text-align:left;}
    #cv{height:400px;}
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>ETF 动量得分曲线<span class="tag">轮动V1 · 每日收盘打分</span></h1>
      <p class="sub" id="subtitle"></p>
    </div>
    <div class="meta" id="meta"></div>
  </header>

  <section class="cards" id="cards"></section>

  <section class="toolbar">
    <span class="seg" id="yscaleBtns">
      <button data-s="symlog" class="on">对数刻度</button>
      <button data-s="linear">线性刻度</button>
    </span>
    <label><input type="checkbox" id="chkBear" checked> 熊市底色</label>
    <label><input type="checkbox" id="chkThr" checked> 0 / 0.30 / 上限线</label>
  </section>

  <section class="legend" id="legend"></section>

  <section class="chartbox">
    <canvas id="cv"></canvas>
    <div class="tip" id="tip"></div>
  </section>

  <section class="p2">
    <div class="p2title">每日榜首得分（当日合格候选中的最高分）<span>低于 0.30 下限闸 → 兜底十年国债 511260；无合格候选 → 无信号切防御</span></div>
    <div class="chartbox"><canvas id="cv2"></canvas></div>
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
  var COLORS = {}; CODES.forEach(function(c){ COLORS[c.code] = c.color; });
  var MIN_TOP = 0.30;
  var S = { i0:0, i1:Math.max(0,N-1), log:true, hidden:{}, bear:true, thr:true };
  var tip = document.getElementById('tip');

  function pad2(n){ return n<10 ? '0'+n : ''+n; }
  function fmtPct(v, digits){ var s = v.toFixed(digits==null?4:digits); return s; }
  function signed(v){ return (v>0?'+':(v<0?'−':'')) + Math.abs(v).toFixed(4); }
  function css(e){ return getComputedStyle(e); }

  // ---------- 时间范围：固定最近 30 个交易日 ----------
  function setRange(){
    S.i0 = 0;
    S.i1 = Math.max(0, N-1);
  }

  // ---------- 纵轴（对称对数：sign(v)*log10(1+|v|/0.3)） ----------
  var SYMC = 0.3;
  function yT(v){
    if(!S.log) return v;
    return (v>=0?1:-1) * Math.log(1 + Math.abs(v)/SYMC) / Math.LN10;
  }
  var LOG_TICKS = [-0.9,-0.6,-0.3,-0.1,0,0.1,0.3,1,3,5,10,30,100];

  function niceLinTicks(min, max, n){
    var span = max-min; if(span<=0) span = 1;
    var step = Math.pow(10, Math.floor(Math.log(span/n)/Math.LN10));
    var err = span/n/step;
    if(err>=7.5) step*=10; else if(err>=3.5) step*=5; else if(err>=1.5) step*=2;
    var out=[]; var s = Math.ceil(min/step)*step;
    for(var v=s; v<=max+step*1e-6; v+=step){ out.push(+v.toFixed(10)); if(out.length>14) break; }
    return out;
  }

  // ---------- 主图 ----------
  var cv = document.getElementById('cv'), ctx = cv.getContext('2d');
  var baseCanvas = document.createElement('canvas');
  var PAD = {l:58, r:18, t:14, b:26};
  var geom = null;   // {W,H,plotW,plotH,yMin,yMax,ticks}
  var lastMouse = null;

  function setupCanvas(c, cssH){
    var dpr = window.devicePixelRatio || 1;
    var w = c.clientWidth || c.parentNode.clientWidth || 900;
    var h = cssH || c.clientHeight || 400;
    c.width = Math.round(w*dpr); c.height = Math.round(h*dpr);
    var g = c.getContext('2d');
    g.setTransform(dpr,0,0,dpr,0,0);
    return {w:w, h:h, g:g};
  }

  function visibleValues(){
    var out=[];
    for(var k=0;k<CODES.length;k++){
      var code = CODES[k].code; if(S.hidden[code]) continue;
      var arr = D.series[code];
      for(var i=S.i0;i<=S.i1;i++){ var v=arr[i]; if(v!=null && isFinite(v)) out.push(v); }
    }
    return out;
  }

  function computeDomain(){
    var vals = visibleValues();
    var mn = 0, mx = 0;
    for(var i=0;i<vals.length;i++){ if(vals[i]<mn) mn=vals[i]; if(vals[i]>mx) mx=vals[i]; }
    if(!vals.length){ mn=-1; mx=1; }
    if(mn===0 && mx===0){ mx=1; }
    if(S.log){
      var tmn = yT(mn), tmx = yT(mx);
      var padT = Math.max(0.06, (tmx-tmn)*0.06);
      return {yMin: mn, yMax: mx, tMin: tmn-padT, tMax: tmx+padT};
    } else {
      var span = mx-mn; if(span<=0) span = 1;
      return {yMin: mn, yMax: mx, tMin: mn-span*0.06, tMax: mx+span*0.08};
    }
  }

  function drawChart(c, g, w, h, opt){
    opt = opt || {};
    var i0=S.i0, i1=S.i1, n = i1-i0;
    if(n < 1) n = 1;
    var pad = opt.pad || PAD;
    var plotW = w - pad.l - pad.r, plotH = h - pad.t - pad.b;
    var dom = opt.dom;
    function X(i){ return pad.l + (i-i0)/n*plotW; }
    function Y(v){ var t = yT(v); return pad.t + (1 - (t - dom.tMin)/(dom.tMax - dom.tMin))*plotH; }

    g.clearRect(0,0,w,h);
    // 背景
    g.fillStyle = '#ffffff'; g.fillRect(0,0,w,h);

    // 熊市底色
    if(S.bear && !opt.noBear){
      var s = i0;
      while(s <= i1){
        if(D.regime[s]===1){
          var e = s; while(e+1 <= i1 && D.regime[e+1]===1) e++;
          var xa = X(s), xb = X(e+1 <= i1 ? e+1 : e) ;
          if(e===s) xb = xa + plotW/n;
          if(e===i1) xb = X(i1) + plotW/n;
          g.fillStyle = 'rgba(239,68,68,0.055)';
          g.fillRect(xa, pad.t, Math.max(1, xb-xa), plotH);
          s = e+1;
        } else s++;
      }
    }

    // 横向网格 + Y 轴刻度
    var ticks;
    if(S.log){
      ticks = LOG_TICKS.filter(function(v){ return yT(v) >= dom.tMin && yT(v) <= dom.tMax; });
    } else {
      ticks = niceLinTicks(dom.yMin, dom.yMax, 6);
    }
    g.font = '11px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
    g.textBaseline = 'middle'; g.textAlign = 'right';
    for(var ti=0; ti<ticks.length; ti++){
      var tv = ticks[ti], y = Y(tv);
      if(y < pad.t-1 || y > pad.t+plotH+1) continue;
      g.strokeStyle = (tv===0) ? '#cbd5e1' : '#eef1f5';
      g.lineWidth = (tv===0) ? 1.2 : 1;
      g.beginPath(); g.moveTo(pad.l, y); g.lineTo(pad.l+plotW, y); g.stroke();
      g.fillStyle = (tv===0) ? '#475569' : '#94a3b8';
      g.fillText(tv===0 ? '0' : String(tv), pad.l-7, y);
    }
    // Y 轴标题
    g.save();
    g.translate(13, pad.t + plotH/2); g.rotate(-Math.PI/2);
    g.textAlign = 'center'; g.textBaseline = 'middle';
    g.fillStyle = '#94a3b8'; g.font = '11px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
    g.fillText('动量得分（年化收益 × R²）', 0, 0);
    g.restore();

    // X 轴刻度
    g.textAlign = 'center'; g.textBaseline = 'top'; g.fillStyle = '#94a3b8';
    g.font = '11px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
    if(n <= 300){
      // 短区间：等距约 6~8 个日期刻度
      var step = Math.max(1, Math.ceil(n/7));
      for(var i=i0; i<=i1; i+=step){
        var xx = X(i);
        g.strokeStyle = '#f4f6f9'; g.lineWidth = 1;
        g.beginPath(); g.moveTo(xx, pad.t); g.lineTo(xx, pad.t+plotH); g.stroke();
        g.fillText(D.dates[i].slice(2), xx, pad.t+plotH+7);
      }
    } else {
      for(var yy=2019; yy<=2027; yy++){
        var pref = yy + '-01-01';
        var idx = -1;
        for(var i=i0; i<=i1; i++){ if(D.dates[i] >= pref){ idx = i; break; } }
        if(idx < 0) continue;
        if(D.dates[i0] > pref && idx===i0) { /* still show */ }
        var xx2 = X(idx);
        if(xx2 < pad.l+8) continue;
        g.strokeStyle = '#eef1f5'; g.lineWidth = 1;
        g.beginPath(); g.moveTo(xx2, pad.t); g.lineTo(xx2, pad.t+plotH); g.stroke();
        g.fillText(String(yy), xx2, pad.t+plotH+7);
      }
    }

    // 阈值线
    if(S.thr && !opt.noThr){
      // 0 线
      var y0 = Y(0);
      g.strokeStyle = '#94a3b8'; g.lineWidth = 1; g.setLineDash([]);
      g.beginPath(); g.moveTo(pad.l, y0); g.lineTo(pad.l+plotW, y0); g.stroke();
      // 0.30 下限闸
      var y03 = Y(MIN_TOP);
      if(y03 > pad.t-1 && y03 < pad.t+plotH+1){
        g.strokeStyle = '#f59e0b'; g.lineWidth = 1.1; g.setLineDash([5,4]);
        g.beginPath(); g.moveTo(pad.l, y03); g.lineTo(pad.l+plotW, y03); g.stroke();
        g.setLineDash([]);
      }
      // 当日上限 step 线（非熊5 / 熊3）
      g.strokeStyle = '#cbd5e1'; g.lineWidth = 1.1; g.setLineDash([2,3]);
      g.beginPath();
      var started = false;
      for(var i=i0; i<=i1; i++){
        var cy = Y(D.cap[i]);
        if(!started){ g.moveTo(X(i), cy); started = true; }
        if(i>i0 && D.cap[i] !== D.cap[i-1]){ g.lineTo(X(i), Y(D.cap[i-1])); g.lineTo(X(i), cy); }
        else if(i>i0){ g.lineTo(X(i), cy); }
      }
      g.stroke(); g.setLineDash([]);
    }

    // 曲线
    for(var k=0; k<CODES.length; k++){
      var code = CODES[k].code;
      if(S.hidden[code]) continue;
      var arr = D.series[code];
      g.strokeStyle = COLORS[code];
      g.lineWidth = 1.35;
      g.lineJoin = 'round'; g.lineCap = 'round';
      g.globalAlpha = 0.92;
      var pen = false, runStart = -1;
      g.beginPath();
      for(var i=i0; i<=i1; i++){
        var v = arr[i];
        if(v!=null && isFinite(v)){
          var px = X(i), py = Y(v);
          if(!pen){ g.moveTo(px, py); pen = true; runStart = i; }
          else g.lineTo(px, py);
        } else {
          if(pen){
            g.stroke(); g.beginPath(); pen = false;
            // 单点/双点段：画小圆点，避免看不到
            if(i - runStart >= 1 && i - runStart <= 2){
              for(var j=runStart;j<i;j++){
                var vv = arr[j]; if(vv==null) continue;
                g.beginPath(); g.arc(X(j), Y(vv), 1.7, 0, Math.PI*2);
                g.fillStyle = COLORS[code]; g.fill();
              }
            }
            g.beginPath();
          }
        }
      }
      if(pen){
        g.stroke();
        if((i1 - runStart) <= 1){
          for(var j2=runStart;j2<=i1;j2++){
            var vv2 = arr[j2]; if(vv2==null) continue;
            g.beginPath(); g.arc(X(j2), Y(vv2), 2.0, 0, Math.PI*2);
            g.fillStyle = COLORS[code]; g.fill();
          }
        }
      }
      // 30 天短窗口：每个交易日画一个实心点，单点/缺档也看得见
      if(n <= 45){
        g.globalAlpha = 1;
        for(var i9=i0;i9<=i1;i9++){
          var v9 = arr[i9];
          if(v9==null || !isFinite(v9)) continue;
          g.beginPath(); g.arc(X(i9), Y(v9), 2.2, 0, Math.PI*2);
          g.fillStyle = COLORS[code]; g.fill();
        }
        g.globalAlpha = 0.92;
      }
      g.globalAlpha = 1;
    }

    // 色块标记当前悬停日
    if(opt.hoverIdx != null && opt.hoverIdx >= i0 && opt.hoverIdx <= i1){
      var hx = X(opt.hoverIdx);
      g.strokeStyle = 'rgba(15,23,42,.45)'; g.lineWidth = 1; g.setLineDash([3,3]);
      g.beginPath(); g.moveTo(hx, pad.t); g.lineTo(hx, pad.t+plotH); g.stroke();
      g.setLineDash([]);
      // 当日有点的曲线画实心点
      for(var k2=0;k2<CODES.length;k2++){
        var code2 = CODES[k2].code; if(S.hidden[code2]) continue;
        var v3 = D.series[code2][opt.hoverIdx];
        if(v3!=null && isFinite(v3)){
          g.beginPath(); g.arc(X(opt.hoverIdx), Y(v3), 3.1, 0, Math.PI*2);
          g.fillStyle = COLORS[code2]; g.fill();
          g.strokeStyle = '#fff'; g.lineWidth = 1.2; g.stroke();
        }
      }
    }
    return {X:X, Y:Y, pad:pad, plotW:plotW, plotH:plotH, dom:dom};
  }

  // ---------- 箭头/底部面板：每日榜首得分 ----------
  function topEligible(i){
    var el = D.elig[i] || [], best = null;
    for(var k=0;k<el.length;k++){
      var v = D.series[el[k]] ? D.series[el[k]][i] : null;
      if(v!=null && isFinite(v) && (best==null || v>best)) best = v;
    }
    return best;
  }

  var cv2 = document.getElementById('cv2'), ctx2 = cv2.getContext('2d');

  function drawSecond(geom2, w, h){
    var g = ctx2, i0=S.i0, i1=S.i1, n = Math.max(1, i1-i0);
    var pad = {l:PAD.l, r:PAD.r, t:12, b:22};
    var plotW = w - pad.l - pad.r, plotH = h - pad.t - pad.b;
    function X(i){ return pad.l + (i-i0)/n*plotW; }
    var vals = [];
    for(var i=i0;i<=i1;i++){ var t = topEligible(i); if(t!=null) vals.push(t); }
    var mx = 0; for(var j=0;j<vals.length;j++) if(vals[j]>mx) mx = vals[j];
    if(mx<=0) mx = 1;
    // 用同款对称对数
    function T(v){ return (v>=0?1:-1)*Math.log(1+Math.abs(v)/SYMC)/Math.LN10; }
    var tMax = T(mx) * 1.12, tMin = 0;
    function Y(v){ return pad.t + (1 - (T(v)-tMin)/(tMax-tMin))*plotH; }

    g.clearRect(0,0,w,h);
    g.fillStyle = '#ffffff'; g.fillRect(0,0,w,h);

    // 熊市底色
    if(S.bear){
      var s = i0;
      while(s<=i1){
        if(D.regime[s]===1){ var e=s; while(e+1<=i1 && D.regime[e+1]===1) e++;
          var xa=X(s), xb=(e===i1)?X(i1)+plotW/n:X(e+1);
          g.fillStyle='rgba(239,68,68,0.045)'; g.fillRect(xa,pad.t,Math.max(1,xb-xa),plotH); s=e+1;
        } else s++;
      }
    }
    // Y 刻度
    var tks = [0,0.3,1,3,10,30,100].filter(function(v){ return T(v) <= tMax; });
    g.font='11px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
    g.textAlign='right'; g.textBaseline='middle';
    for(var k=0;k<tks.length;k++){
      var y = Y(tks[k]);
      g.strokeStyle = (tks[k]===0)?'#cbd5e1':'#eef1f5'; g.lineWidth=1;
      g.beginPath(); g.moveTo(pad.l,y); g.lineTo(pad.l+plotW,y); g.stroke();
      g.fillStyle = (tks[k]===0.3)?'#d97706':'#94a3b8';
      g.fillText(String(tks[k]), pad.l-7, y);
    }
    // 0.30 线
    var y03 = Y(0.30);
    g.strokeStyle='#f59e0b'; g.lineWidth=1.1; g.setLineDash([5,4]);
    g.beginPath(); g.moveTo(pad.l,y03); g.lineTo(pad.l+plotW,y03); g.stroke(); g.setLineDash([]);

    // 面积 + 折线
    var pts = [];
    for(var i=i0;i<=i1;i++){ var v=topEligible(i); pts.push(v); }
    var grad = g.createLinearGradient(0,pad.t,0,pad.t+plotH);
    grad.addColorStop(0,'rgba(37,99,235,0.22)'); grad.addColorStop(1,'rgba(37,99,235,0.01)');
    g.beginPath();
    var started=false, segStart=null;
    for(var i2=i0;i2<=i1;i2++){
      var v2 = pts[i2-i0];
      if(v2!=null && isFinite(v2)){
        if(!started){ g.moveTo(X(i2), Y(v2)); started=true; segStart=i2; }
        else g.lineTo(X(i2), Y(v2));
      } else if(started){
        // close segment to baseline for fill later: we'll fill separately simpler: build polygons
        started=false;
      }
    }
    g.strokeStyle='#2563eb'; g.lineWidth=1.35; g.lineJoin='round'; g.stroke();

    // 简单面积：按段填充
    g.fillStyle = grad;
    for(var i3=i0;i3<=i1;){
      if(pts[i3-i0]==null){ i3++; continue; }
      var st=i3; var lastV=null;
      while(i3<=i1 && pts[i3-i0]!=null){ lastV=pts[i3-i0]; i3++; }
      var en=i3-1;
      g.beginPath();
      g.moveTo(X(st), Y(0));
      for(var i4=st;i4<=en;i4++) g.lineTo(X(i4), Y(pts[i4-i0]));
      g.lineTo(X(en), Y(0));
      g.closePath(); g.fill();
    }

    // X 轴年份
    g.textAlign='center'; g.textBaseline='top'; g.fillStyle='#94a3b8';
    g.font='11px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
    if(n<=300){
      var step=Math.max(1,Math.ceil(n/7));
      for(var i5=i0;i5<=i1;i5+=step){ g.fillText(D.dates[i5].slice(2), X(i5), pad.t+plotH+6); }
    } else {
      for(var yy=2019; yy<=2027; yy++){
        var pref=yy+'-01-01'; var idx=-1;
        for(var i6=i0;i6<=i1;i6++){ if(D.dates[i6]>=pref){ idx=i6; break; } }
        if(idx<0 || idx===i0) continue;
        g.fillText(String(yy), X(idx), pad.t+plotH+6);
      }
    }
  }

  // ---------- 渲染 ----------
  function render(){
    var info = setupCanvas(cv, cv.clientHeight || 470);
    var dom = computeDomain();
    var g2 = drawChart(cv, info.g, info.w, info.h, {dom:dom, hoverIdx:(lastMouse!=null?hoverIndexFromMouse(lastMouse):null)});
    geom = g2;
    baseCanvas.width = cv.width; baseCanvas.height = cv.height;
    var bg = baseCanvas.getContext('2d');
    bg.setTransform(1,0,0,1,0,0);
    bg.drawImage(cv, 0, 0);

    var info2 = setupCanvas(cv2, cv2.clientHeight || 170);
    drawSecond(null, info2.w, info2.h);
  }

  function hoverIndexFromMouse(mx){
    if(!geom) return null;
    var i0=S.i0, i1=S.i1, n=Math.max(1,i1-i0);
    var frac = (mx - geom.pad.l)/geom.plotW;
    if(frac < -0.02 || frac > 1.02) return null;
    var idx = Math.round(i0 + Math.max(0, Math.min(1, frac))*n);
    return Math.max(i0, Math.min(i1, idx));
  }

  function showHover(mx, my){
    if(!geom) return;
    var idx = hoverIndexFromMouse(mx);
    if(idx==null){ hideHover(); return; }
    // 重绘（带悬停高亮）
    drawChart(cv, ctx, cv.clientWidth, cv.clientHeight, {dom:geom.dom, hoverIdx:idx});

    // tooltip
    var el = (D.elig[idx] || []);
    var rows = [];
    for(var k=0;k<CODES.length;k++){
      var c = CODES[k]; var v = D.series[c.code][idx];
      if(v==null || !isFinite(v)) continue;
      rows.push({code:c.code, name:c.name, color:c.color, v:v, ok: el.indexOf(c.code) >= 0});
    }
    rows.sort(function(a,b){ return b.v - a.v; });
    var bestElig = null;
    for(var i=0;i<rows.length;i++){ if(rows[i].ok){ bestElig = rows[i]; break; } }
    var html = '<div class="hd">' + D.dates[idx] +
      '<small>' + (D.regime[idx]==='1' || D.regime[idx]===1 ? '熊市 · 避险篮' : '非熊 · 主池') +
      ' · 窗口' + D.window[idx] + '天 · 上限' + D.cap[idx] + '</small></div>';
    for(var i=0;i<rows.length;i++){
      var r = rows[i];
      html += '<div class="row"><span class="l"><span class="dot" style="background:'+r.color+'"></span>' +
        r.code.slice(0,6) + ' ' + r.name +
        (r.ok ? '<span class="ok">合格</span>' : '') +
        (bestElig && r.code===bestElig.code ? '<span class="top">榜首</span>' : '') +
        '</span><span class="v">' + signed(r.v) + '</span></div>';
    }
    if(!rows.length) html += '<div class="row">当日无得分记录</div>';
    if(bestElig==null && rows.length){
      html += '<div class="ft">无合格候选（分≤0 / R²≤0 / 超上限 / 近3日跌5%）→ 切防御</div>';
    } else if(bestElig && bestElig.v < MIN_TOP){
      html += '<div class="ft">榜首 ' + signed(bestElig.v) + ' &lt; 0.30 下限闸 → 兜底十年国债 511260</div>';
    } else if(bestElig){
      html += '<div class="ft">榜首合格 → 目标 ' + bestElig.code.slice(0,6) + ' ' + bestElig.name + '</div>';
    }
    tip.innerHTML = html;
    tip.style.display = 'block';
    var box = cv.getBoundingClientRect();
    var tw = tip.offsetWidth, th = tip.offsetHeight;
    var left = mx + 16; if(left + tw > box.width - 4) left = mx - tw - 16;
    if(left < 4) left = 4;
    var top = Math.min(Math.max(6, my - th/2), Math.max(6, box.height - th - 6));
    tip.style.left = left + 'px'; tip.style.top = top + 'px';
  }
  function hideHover(){
    tip.style.display = 'none';
    if(!geom) return;
    var dpr = window.devicePixelRatio || 1;
    ctx.setTransform(dpr,0,0,dpr,0,0);
    ctx.clearRect(0,0,cv.clientWidth,cv.clientHeight);
    ctx.drawImage(baseCanvas, 0, 0, cv.clientWidth, cv.clientHeight);
  }

  // ---------- 头部卡片 / 图例 / 文案 ----------
  function buildCards(){
    var li = N-1;
    var rec = {date: D.dates[li], regime: D.regime[li], window: D.window[li], cap: D.cap[li], elig: D.elig[li] || []};
    var el = rec.elig, best = null;
    for(var k=0;k<el.length;k++){
      var v = D.series[el[k]] ? D.series[el[k]][li] : null;
      if(v!=null && (best==null || v>best.v)) best = {code: el[k], v: v};
    }
    var nm = '';
    if(best){ for(var i=0;i<CODES.length;i++) if(CODES[i].code===best.code) nm = CODES[i].name; }
    var regTxt = rec.regime===1 ? '熊市 · 用避险篮(6只)' : '非熊 · 用主池(5只)';
    var gateTxt, gateSub;
    if(best==null){ gateTxt = '无合格候选'; gateSub = '全池得分 ≤0 / R²≤0 / 超上限 → 切防御'; }
    else if(best.v < MIN_TOP){ gateTxt = '低于 0.30 下限闸'; gateSub = '榜首 ' + best.v.toFixed(4) + ' → 兜底十年国债 511260'; }
    else { gateTxt = '≥ 0.30 下限闸'; gateSub = '按榜首合格标的选股'; }

    document.getElementById('cards').innerHTML =
      '<div class="card"><div class="k">最新交易日</div><div class="v">' + rec.date + '</div>' +
        '<div class="s">滚动最近 ' + N + ' 个交易日（' + D.dates[0].slice(5) + '–' + D.dates[N-1].slice(5) + '）</div></div>' +
      '<div class="card"><div class="k">判市 · 动态窗口</div><div class="v">' + regTxt + '<small>窗口 ' + rec.window + ' 天 / 上限 ' + rec.cap + '</small></div>' +
        '<div class="s">窗口 23/25（池 R²中位数&gt;0.65 连2日→23）</div></div>' +
      '<div class="card"><div class="k">当日最高合格得分</div><div class="v">' +
        (best ? ('<span class="' + (best.v>=0?'up':'dn') + '">' + signed(best.v) + '</span><small>' + best.code.slice(0,6) + ' ' + nm + '</small>') : '—') +
        '</div><div class="s">' + (el.length ? ('合格 ' + el.length + ' 只') : '无合格候选') + ' · 当时参与打分 ' + Object.keys(D.series).filter(function(c){return D.series[c][li]!=null;}).length + ' 只</div></div>' +
      '<div class="card"><div class="k">下限闸（0.30）</div><div class="v">' + gateTxt + '</div><div class="s">' + gateSub + '</div></div>';
  }

  function buildLegend(){
    var li = N-1;
    var wrap = document.getElementById('legend');
    wrap.innerHTML = '';
    CODES.forEach(function(c){
      var d = document.createElement('span');
      d.className = 'lg' + (S.hidden[c.code] ? ' off' : '');
      d.title = '点击显示/隐藏';
      var v = D.series[c.code][li];
      d.innerHTML = '<span class="sw" style="background:' + c.color + '"></span>' +
        '<span class="nm">' + c.name + '</span>' +
        '<span class="cd">' + c.code.slice(0,6) + '</span>' +
        '<span class="pl">' + c.pool + '</span>' +
        '<span class="lv">' + (v!=null ? signed(v) : '—') + '</span>';
      d.addEventListener('click', function(){
        S.hidden[c.code] = !S.hidden[c.code];
        d.classList.toggle('off', !!S.hidden[c.code]);
        render();
        hideHover();
      });
      wrap.appendChild(d);
    });
  }

  function buildTexts(meta){
    document.getElementById('subtitle').innerHTML =
      '最近 30 个交易日滚动窗口（每交易日收盘后追加新点、自动替换最旧点）。' +
      '横轴 时间 · 纵轴 动量得分 = 年化收益 × R²（25 根 T-1 收盘 + T 日价；权重 linspace(1,3) 的平方入回归即等效 1→9、R² 分母用未加权均值，与实盘/回测同一函数）。' +
      '只画当日实际参与打分的池：<b>非熊 = 主池 5 只</b>，<b>熊市 = 避险篮 6 只</b>；曲线空档 = 该标的当日未参与打分。';
    document.getElementById('meta').innerHTML =
      '数据区间 ' + meta.start + ' ~ ' + meta.end + '（' + meta.days + ' 个交易日）<br>' +
      '生成时间 ' + meta.generated + '<br>来源 score_history.jsonl · score_curve_cloud.py' +
      '<br><a href="./index.html" style="color:#2563eb;text-decoration:none;font-weight:600">← 三策略对比</a> · <a href="./sector_score.html" style="color:#2563eb;text-decoration:none;font-weight:600">定稿池 29 只 + 机器人得分 →</a>';
    document.getElementById('foot').innerHTML =
      '<b>怎么读：</b>得分 &gt; 0 才可能入选；当日得分 ≥ 上限（非熊 5 / 熊 3）视为过热被剔；' +
      '榜首得分 &lt; 0.30 触发下限闸 → 兜底十年国债 511260；无任何合格候选 → 无信号切防御 ETF。' +
      '换仓缓冲带另要求新榜首领先现持 ≥ 0.01 分才换仓。<br>' +
      '<b>刻度：</b>默认对称对数刻度（±0.3 以内近似线性，之上按 log₁₀ 压缩，用于同时看清 0.1 级与 100 级极端值）；可切线性刻度。<br>' +
      '<b>数据更新：</b>GitHub Actions 每个交易日 15:25（北京时间）用<b>当日收盘价</b>按定版口径补算当日得分（与极空间 14:50 同式，差异 ≤0.001 级），追加进 score_history.jsonl；' +
      '滚动裁剪：<b>只保留最近 30 个交易日</b>（新点进、最旧点出）；同一天重跑只替换当日记录；随后自动重画本页并提交。<br>' +
      '⚠️ 仅为策略观测，不构成投资建议。';
  }

  // ---------- 交互 ----------
  document.getElementById('yscaleBtns').addEventListener('click', function(e){
    var b = e.target.closest('button'); if(!b) return;
    [].forEach.call(this.querySelectorAll('button'), function(x){ x.classList.remove('on'); });
    b.classList.add('on');
    S.log = (b.getAttribute('data-s') === 'symlog');
    hideHover(); render();
  });
  document.getElementById('chkBear').addEventListener('change', function(){ S.bear = this.checked; render(); hideHover(); });
  document.getElementById('chkThr').addEventListener('change', function(){ S.thr = this.checked; render(); hideHover(); });

  cv.addEventListener('mousemove', function(e){
    var r = cv.getBoundingClientRect();
    var mx = e.clientX - r.left, my = e.clientY - r.top;
    lastMouse = {x:mx, y:my};
    showHover(mx, my);
  });
  cv.addEventListener('mouseleave', function(){ lastMouse = null; hideHover(); });

  var rz = null;
  window.addEventListener('resize', function(){
    if(rz) clearTimeout(rz);
    rz = setTimeout(function(){ render(); }, 160);
  });

  // ---------- 启动 ----------
  if(!N){
    document.getElementById('cards').innerHTML = '<div class="card" style="grid-column:1/-1">暂无数据：还没有 score_history.jsonl 记录。</div>';
    return;
  }
  var m = window.__META__ || {};
  buildTexts(m);
  buildCards();
  buildLegend();
  render();
})();
</script>
</body>
</html>
'''


def render_html(recs, meta, out_path=OUT_HTML):
    payload = build_payload(recs)
    data_json = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    data_json = data_json.replace('</', '<\\/')
    meta_json = json.dumps(meta, ensure_ascii=False, separators=(',', ':'))
    html = HTML_TMPL.replace('__DATA__', data_json)
    html = html.replace('window.__META__', meta_json)
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(html)
    return out_path


def main():
    ap = argparse.ArgumentParser(description='每日 ETF 动量得分曲线 → score_curve.html')
    ap.add_argument('--history', default=HISTORY)
    ap.add_argument('--out', default=OUT_HTML)
    a = ap.parse_args()

    recs, bad = load_history(a.history)
    if not recs:
        print('score_curve: 没有可用记录（%s）' % a.history)
        return 0
    if len(recs) > KEEP_DAYS:
        recs = recs[-KEEP_DAYS:]
    meta = {
        'start': recs[0]['date'], 'end': recs[-1]['date'], 'days': len(recs),
        'generated': _dt.datetime.now().strftime('%Y-%m-%d %H:%M'),
    }
    out = render_html(recs, meta, a.out)
    print('score_curve: %d 个交易日 %s ~ %s → %s (%.0f KB)%s'
          % (len(recs), meta['start'], meta['end'], os.path.basename(out),
             os.path.getsize(out) / 1024.0, ('，跳过坏行 %d' % bad) if bad else ''))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
