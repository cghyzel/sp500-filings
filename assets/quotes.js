// Stock quote widgets from TradingView, loaded only when a widget scrolls into view.
// Markup: <div class="tv-quote tradingview-widget-container" data-symbol="NASDAQ:NVDA" data-range="12M"></div>
(function () {
  var SRC = "https://s3.tradingview.com/external-embedding/embed-widget-mini-symbol-overview.js";

  function load(el) {
    var symbol = el.getAttribute("data-symbol");
    var dark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    el.setAttribute("data-loaded", "");
    el.textContent = "";
    var widget = document.createElement("div");
    widget.className = "tradingview-widget-container__widget";
    el.appendChild(widget);
    var credit = document.createElement("div");
    credit.className = "tradingview-widget-copyright";
    var link = document.createElement("a");
    link.href = "https://www.tradingview.com/symbols/" + symbol.replace(":", "-") + "/";
    link.rel = "noopener nofollow";
    link.target = "_blank";
    link.textContent = symbol.split(":")[1] + " quote by TradingView";
    credit.appendChild(link);
    el.appendChild(credit);
    var script = document.createElement("script");
    script.type = "text/javascript";
    script.src = SRC;
    script.async = true;
    script.textContent = JSON.stringify({
      symbol: symbol, width: "100%", height: parseInt(el.getAttribute("data-height") || "220", 10),
      locale: "en", dateRange: el.getAttribute("data-range") || "12M",
      colorTheme: dark ? "dark" : "light", isTransparent: true, autosize: false, largeChartUrl: ""
    });
    el.appendChild(script);
  }

  var els = document.querySelectorAll(".tv-quote[data-symbol]");
  if (!els.length) return;

  // The widget's colors are fixed when it loads, so reload loaded widgets when light/dark mode changes.
  if (window.matchMedia) {
    var mq = window.matchMedia("(prefers-color-scheme: dark)");
    var reload = function () {
      document.querySelectorAll(".tv-quote[data-loaded]").forEach(load);
    };
    if (mq.addEventListener) mq.addEventListener("change", reload); else if (mq.addListener) mq.addListener(reload);
  }
  if (!("IntersectionObserver" in window)) { els.forEach(load); return; }
  var io = new IntersectionObserver(function (entries) {
    entries.forEach(function (e) {
      if (e.isIntersecting) { io.unobserve(e.target); load(e.target); }
    });
  }, { rootMargin: "200px" });
  els.forEach(function (el) { io.observe(el); });
})();
