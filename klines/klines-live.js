/* 实时 K 线列：打开页面时从 Binance 公网接口拉 BTCUSDT 各周期 K 线，Canvas 现画 + EMA20。
   无构建、无 bot、无静态快照。拉取失败时回退 localStorage 缓存，再不行就显示提示。 */
(function () {
  "use strict";

  var BASE = "https://data-api.binance.vision";
  var SYMBOL = "BTCUSDT";
  var EMA_PERIOD = 20;
  var CACHE_KEY = "btc_klines_live_v1";
  // (周期, 标签, 画出来的根数)
  var SPECS = [
    { interval: "1h", label: "1H", bars: 24 },
    { interval: "4h", label: "4H", bars: 24 },
    { interval: "1d", label: "日线", bars: 12 },
    { interval: "1w", label: "周线", bars: 6 }
  ];

  var box = document.getElementById("klines");
  if (!box) return;

  function money(v) {
    return Number(v).toLocaleString("en-US", { maximumFractionDigits: 0 });
  }
  function dev(close, ema) {
    var d = (close - ema) / ema * 100;
    return (d >= 0 ? "+" : "") + d.toFixed(1) + "%";
  }

  function ema(values, period) {
    if (values.length < period) return values.map(function () { return null; });
    var k = 2 / (period + 1);
    var out = [];
    var prev = values.slice(0, period).reduce(function (a, b) { return a + b; }, 0) / period;
    for (var i = 0; i < period - 1; i++) out.push(null);
    out.push(prev);
    for (var j = period; j < values.length; j++) {
      prev = values[j] * k + prev * (1 - k);
      out.push(prev);
    }
    return out;
  }

  function fetchKlines(interval, limit) {
    var url = BASE + "/api/v3/klines?symbol=" + SYMBOL + "&interval=" + interval + "&limit=" + limit;
    return fetch(url).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    }).then(function (rows) {
      return rows.map(function (r) {
        return { t: r[0], o: +r[1], h: +r[2], l: +r[3], c: +r[4] };
      });
    });
  }

  function drawChart(canvas, bars, emas) {
    var dpr = window.devicePixelRatio || 1;
    var W = 340, H = 150;
    canvas.width = W * dpr;
    canvas.height = H * dpr;
    canvas.style.width = W + "px";
    canvas.style.height = H + "px";
    var ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, W, H);

    var highs = bars.map(function (b) { return b.h; });
    var lows = bars.map(function (b) { return b.l; });
    var emaVals = emas.filter(function (v) { return v !== null; });
    var max = Math.max.apply(null, highs.concat(emaVals));
    var min = Math.min.apply(null, lows.concat(emaVals));
    var pad = (max - min) * 0.08 || 1;
    max += pad; min -= pad;

    var n = bars.length;
    var slot = W / n;
    var bw = Math.max(1.5, slot * 0.6);
    function y(v) { return H - (v - min) / (max - min) * H; }

    // 网格
    ctx.strokeStyle = "rgba(128,128,128,.15)";
    ctx.lineWidth = 1;
    for (var gy = 1; gy <= 3; gy++) {
      var yy = (H / 4) * gy;
      ctx.beginPath(); ctx.moveTo(0, yy); ctx.lineTo(W, yy); ctx.stroke();
    }

    // K 线
    bars.forEach(function (b, i) {
      var x = i * slot + slot / 2;
      var up = b.c >= b.o;
      ctx.strokeStyle = up ? "#e05260" : "#2eb872";
      ctx.fillStyle = ctx.strokeStyle;
      ctx.beginPath();
      ctx.moveTo(x, y(b.h)); ctx.lineTo(x, y(b.l));
      ctx.stroke();
      var top = y(Math.max(b.o, b.c));
      var hgt = Math.max(1, Math.abs(y(b.o) - y(b.c)));
      ctx.fillRect(x - bw / 2, top, bw, hgt);
    });

    // EMA20
    ctx.strokeStyle = "rgba(90,140,255,.9)";
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    var started = false;
    bars.forEach(function (b, i) {
      var e = emas[i];
      if (e === null) return;
      var x = i * slot + slot / 2;
      if (!started) { ctx.moveTo(x, y(e)); started = true; }
      else ctx.lineTo(x, y(e));
    });
    ctx.stroke();
  }

  function render(payload) {
    var stamp = payload.stamp || "";
    var h = '<div class="kl-head"><span>K 线 · EMA' + EMA_PERIOD + ' · 实时</span><span>' + stamp + '</span></div>';
    payload.charts.forEach(function (c) {
      h += '<figure class="kl">'
        + '<figcaption class="kl-h"><span><b>' + c.label + '</b> × ' + c.bars + '</span>'
        + '<span class="v">' + money(c.close) + '</span></figcaption>'
        + '<canvas class="kl-canvas" data-key="' + c.interval + '"></canvas>'
        + '<div class="kl-s"><span>EMA' + EMA_PERIOD + ' <i>' + money(c.ema20) + '</i></span>'
        + '<span>偏离 ' + dev(c.close, c.ema20) + '</span></div>'
        + '</figure>';
    });
    box.innerHTML = h;

    payload.charts.forEach(function (c) {
      var canvas = box.querySelector('canvas[data-key="' + c.interval + '"]');
      if (canvas) drawChart(canvas, c.bars, c.emas);
    });
  }

  function renderError(msg) {
    box.innerHTML = '<div class="kl-head"><span>K 线 · 实时</span><span>拉取失败</span></div>'
      + '<p style="padding:14px;color:#888;font-size:12px;line-height:1.7">' + msg + '</p>';
  }

  function loadCache() {
    try {
      var raw = localStorage.getItem(CACHE_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch (e) { return null; }
  }
  function saveCache(payload) {
    try { localStorage.setItem(CACHE_KEY, JSON.stringify(payload)); } catch (e) {}
  }

  function nowStamp() {
    var d = new Date(Date.now() + 8 * 3600 * 1000); // UTC+8
    function p(x) { return (x < 10 ? "0" : "") + x; }
    return d.getUTCFullYear() + "-" + p(d.getUTCMonth() + 1) + "-" + p(d.getUTCDate())
      + " " + p(d.getUTCHours()) + ":" + p(d.getUTCMinutes());
  }

  box.innerHTML = '<div class="kl-head"><span>K 线 · EMA' + EMA_PERIOD + '</span><span>拉取中…</span></div>';

  Promise.all(SPECS.map(function (s) {
    var warmup = Math.min(1000, s.bars + EMA_PERIOD);
    return fetchKlines(s.interval, warmup).then(function (rows) {
      var closes = rows.map(function (r) { return r.c; });
      var emasAll = ema(closes, EMA_PERIOD);
      var bars = rows.slice(-s.bars);
      var emas = emasAll.slice(-s.bars);
      var lastEma = null;
      for (var i = emasAll.length - 1; i >= 0; i--) {
        if (emasAll[i] !== null) { lastEma = emasAll[i]; break; }
      }
      return {
        interval: s.interval, label: s.label, bars: s.bars,
        close: bars[bars.length - 1].c, ema20: lastEma,
        barsData: bars, emas: emas
      };
    });
  })).then(function (charts) {
    var payload = { stamp: nowStamp(), charts: charts };
    saveCache(payload);
    render(payload);
  }).catch(function (err) {
    console.warn("实时 K 线拉取失败，回退缓存：", err);
    var cached = loadCache();
    if (cached && cached.charts && cached.charts.length) {
      cached.stamp = (cached.stamp || "") + "（缓存）";
      render(cached);
    } else {
      renderError("无法从 Binance 拉取行情（" + (err && err.message || err) + "），且本机无缓存。检查网络后刷新重试。");
    }
  });
})();
