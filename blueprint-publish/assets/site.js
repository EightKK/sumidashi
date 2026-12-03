/* blueprint site behaviour. The pages are complete without this file; it adds
   search, hover cards, filters, sorting, diagram zoom/pan/fullscreen/save, highlighting,
   theme switching and the table-of-contents highlight. Works from file:// without network. */
(function () {
  "use strict";
  var DATA = window.BLUEPRINT || { docs: [], dgcss: "" };
  var DOCS = {};
  DATA.docs.forEach(function (d) { DOCS[d.id] = d; });
  window.addEventListener("error", function () { document.documentElement.setAttribute("data-error", "1"); });

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }
  function el(tag, attrs, text) {
    var e = document.createElement(tag);
    for (var k in attrs || {}) e.setAttribute(k, attrs[k]);
    if (text != null) e.textContent = text;
    return e;
  }
  function store(k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; } }

  // ---------- normalisation for Japanese search ----------
  function norm(s) {
    s = String(s || "").normalize("NFKC").toLowerCase();
    return s.replace(/[ァ-ヶ]/g, function (c) { return String.fromCharCode(c.charCodeAt(0) - 0x60); });
  }
  function bigrams(s) { var o = {}; for (var i = 0; i < s.length - 1; i++) o[s.substr(i, 2)] = 1; return o; }
  var INDEX = DATA.docs.map(function (d) {
    return { d: d, title: norm(d.t), text: norm(d.id + " " + d.t + " " + (d.x || "")).replace(/\s+/g, ""), bg: null };
  });
  function search(q) {
    var nq = norm(q).replace(/\s+/g, "");
    if (!nq) return [];
    var hits;
    if (nq.length === 1) hits = INDEX.filter(function (e) { return e.text.indexOf(nq) >= 0; });
    else {
      var qb = Object.keys(bigrams(nq));
      hits = INDEX.filter(function (e) {
        if (!e.bg) e.bg = bigrams(e.text);
        for (var i = 0; i < qb.length; i++) if (!e.bg[qb[i]]) return false;
        return true;
      });
    }
    hits.forEach(function (e) {
      e.score = (norm(e.d.id) === nq ? 1000 : 0) + (e.title === nq ? 200 : 0) + (e.title.indexOf(nq) === 0 ? 80 : 0)
        + (e.title.indexOf(nq) >= 0 ? 40 : 0) + (e.text.indexOf(nq) >= 0 ? 10 : 0);
    });
    hits.sort(function (a, b) { return b.score - a.score || a.d.id.localeCompare(b.d.id); });
    return hits;
  }

  // ---------- search palette ----------
  function setupPalette() {
    var pal = $("#palette"), input = $("#q"), box = $("#results"), sel = 0;
    if (!pal) return;
    function open() { pal.hidden = false; input.value = ""; render(); setTimeout(function () { input.focus(); }, 0); }
    function close() { pal.hidden = true; }
    function render() {
      box.innerHTML = "";
      var res = search(input.value).slice(0, 80);
      if (!input.value.trim()) { box.appendChild(el("p", { "class": "noresult" }, "用語、ID、説明の一部を入力する。ひらがなでも探せる。")); return; }
      if (!res.length) { box.appendChild(el("p", { "class": "noresult" }, "該当なし")); return; }
      var groups = {}, order = [];
      res.forEach(function (e) { if (!groups[e.d.g]) { groups[e.d.g] = []; order.push(e.d.g); } if (groups[e.d.g].length < 8) groups[e.d.g].push(e.d); });
      order.forEach(function (g) {
        box.appendChild(el("p", { "class": "rg" }, g));
        groups[g].forEach(function (d) {
          var a = el("a", { href: d.u || "#", role: "option" });
          a.appendChild(el("span", { "class": "r-id" }, d.id));
          a.appendChild(el("span", { "class": "r-t" }, d.t));
          if (d.s) a.appendChild(el("span", { "class": "r-s" }, d.s));
          a.addEventListener("click", close);
          box.appendChild(a);
        });
      });
      sel = 0; mark();
    }
    function mark() { $$("a", box).forEach(function (a, i) { a.classList.toggle("sel", i === sel); if (i === sel) a.scrollIntoView({ block: "nearest" }); }); }
    input.addEventListener("input", render);
    input.addEventListener("keydown", function (ev) {
      var items = $$("a", box);
      if (ev.key === "ArrowDown") { sel = Math.min(sel + 1, items.length - 1); mark(); ev.preventDefault(); }
      else if (ev.key === "ArrowUp") { sel = Math.max(sel - 1, 0); mark(); ev.preventDefault(); }
      else if (ev.key === "Enter" && items[sel]) { location.href = items[sel].getAttribute("href"); close(); }
      else if (ev.key === "Escape") close();
    });
    pal.addEventListener("click", function (ev) { if (ev.target === pal) close(); });
    var btn = $("#open-search");
    if (btn) btn.addEventListener("click", open);
    document.addEventListener("keydown", function (ev) {
      var typing = /INPUT|TEXTAREA|SELECT/.test((ev.target || {}).tagName || "");
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") { ev.preventDefault(); open(); }
      else if (ev.key === "/" && !typing) { ev.preventDefault(); open(); }
      else if (ev.key === "Escape" && !pal.hidden) close();
    });
  }

  // ---------- hover cards ----------
  function setupHovercards() {
    var hc = $("#hovercard"), timer = null, current = null;
    if (!hc) return;
    var basis = { grounded: "根拠あり", inferred: "推定", proposed: "提案" };
    function show(target) {
      var id = target.getAttribute("data-id"), d = DOCS[id];
      if (!d) return;
      hc.innerHTML = "";
      var k = el("div", { "class": "hc-k" });
      k.appendChild(el("span", { "class": "cid" }, d.id));
      k.appendChild(el("span", {}, d.g));
      if (d.b) k.appendChild(el("span", { "class": "badge b-" + d.b }, basis[d.b] || d.b));
      hc.appendChild(k);
      hc.appendChild(el("p", { "class": "hc-t" }, d.t));
      if (d.s) hc.appendChild(el("p", { "class": "hc-s" }, d.s));
      hc.hidden = false;
      var r = target.getBoundingClientRect(), w = hc.offsetWidth, h = hc.offsetHeight;
      var x = Math.min(Math.max(8, r.left), window.innerWidth - w - 8);
      var y = r.bottom + 8;
      if (y + h > window.innerHeight - 8) y = r.top - h - 8;
      hc.style.left = x + "px"; hc.style.top = Math.max(8, y) + "px";
    }
    document.addEventListener("mouseover", function (ev) {
      var t = ev.target.closest ? ev.target.closest("[data-id]") : null;
      if (t === current) return;
      current = t;
      clearTimeout(timer);
      hc.hidden = true;
      if (t && DOCS[t.getAttribute("data-id")]) timer = setTimeout(function () { show(t); }, 260);
    });
    document.addEventListener("scroll", function () { hc.hidden = true; }, true);
  }

  // ---------- basis filter ----------
  function setupBasisFilter() {
    var saved = {};
    try { saved = JSON.parse(store("bp-basis") || "{}"); } catch (e) { saved = {}; }
    $$("[data-basis-toggle]").forEach(function (b) {
      var k = b.getAttribute("data-basis-toggle");
      function apply(on) {
        b.setAttribute("aria-pressed", on ? "true" : "false");
        document.body.classList.toggle("hide-" + k, !on);
        saved[k] = on; store("bp-basis", JSON.stringify(saved));
      }
      apply(saved[k] !== false);
      b.addEventListener("click", function () { apply(b.getAttribute("aria-pressed") !== "true"); });
    });
  }

  // ---------- theme ----------
  function setupTheme() {
    var b = $(".theme-btn");
    if (!b) return;
    var order = ["", "light", "dark"], label = { "": "自動", light: "ライト", dark: "ダーク" };
    function cur() { return document.documentElement.getAttribute("data-theme") || ""; }
    b.title = "表示テーマ：" + label[cur()];
    b.addEventListener("click", function () {
      var next = order[(order.indexOf(cur()) + 1) % order.length];
      if (next) document.documentElement.setAttribute("data-theme", next); else document.documentElement.removeAttribute("data-theme");
      store("bp-theme", next);
      b.title = "表示テーマ：" + label[next];
    });
  }

  // ---------- side navigation on small screens ----------
  function setupMenu() {
    var b = $(".menu-btn");
    if (!b) return;
    b.addEventListener("click", function () { document.body.classList.toggle("nav-open"); });
    document.addEventListener("click", function (ev) {
      if (document.body.classList.contains("nav-open") && !ev.target.closest(".side") && !ev.target.closest(".menu-btn")) document.body.classList.remove("nav-open");
    });
  }

  // ---------- sortable tables, filters ----------
  function setupSort() {
    $$("table[data-sortable] thead th").forEach(function (th) {
      th.tabIndex = 0; th.title = "クリックで並べ替え";
      function sort() {
        var table = th.closest("table"), tbody = table.tBodies[0];
        var col = Array.prototype.indexOf.call(th.parentNode.children, th);
        var asc = th.getAttribute("aria-sort") !== "ascending";
        $$("th", th.parentNode).forEach(function (x) { x.removeAttribute("aria-sort"); });
        th.setAttribute("aria-sort", asc ? "ascending" : "descending");
        var rows = Array.prototype.slice.call(tbody.rows);
        rows.sort(function (a, b) {
          var x = (a.cells[col] || {}).textContent || "", y = (b.cells[col] || {}).textContent || "";
          var r = x.localeCompare(y, "ja", { numeric: true });
          return asc ? r : -r;
        });
        rows.forEach(function (r) { tbody.appendChild(r); });
      }
      th.addEventListener("click", sort);
      th.addEventListener("keydown", function (ev) { if (ev.key === "Enter") sort(); });
    });
  }
  function setupFilters() {
    $$("input[data-filter-target]").forEach(function (input) {
      var target = $(input.getAttribute("data-filter-target"));
      if (!target) return;
      input.addEventListener("input", function () {
        var q = norm(input.value).replace(/\s+/g, "");
        $$("tbody tr, article.card", target).forEach(function (u) {
          u.classList.toggle("filtered-out", !!q && norm(u.textContent).replace(/\s+/g, "").indexOf(q) < 0);
        });
        $$(".kana-sec", target).forEach(function (s) {
          s.classList.toggle("filtered-out", !$$("article.card:not(.filtered-out)", s).length);
        });
      });
    });
    $$(".ctxfilter").forEach(function (group) {
      var target = $(group.getAttribute("data-filter-target"));
      $$(".chipbtn", group).forEach(function (b) {
        b.addEventListener("click", function () {
          var on = b.getAttribute("aria-pressed") !== "true";
          $$(".chipbtn", group).forEach(function (x) { x.setAttribute("aria-pressed", "false"); });
          b.setAttribute("aria-pressed", on ? "true" : "false");
          var ctx = on ? b.getAttribute("data-ctx") : null;
          $$("article.card", target).forEach(function (c) {
            c.classList.toggle("ctx-out", !!ctx && (" " + (c.getAttribute("data-ctx") || "") + " ").indexOf(" " + ctx + " ") < 0);
            c.style.display = c.classList.contains("ctx-out") ? "none" : "";
          });
        });
      });
    });
  }

  // ---------- diagrams: zoom, pan, fullscreen, save, highlight ----------
  function setupDiagrams() {
    $$(".dg-frame").forEach(function (fr) {
      var view = $(".dg-view", fr), svg = $("svg.dg", view);
      if (!svg) return;
      var vb = svg.viewBox.baseVal, W = vb.width, H = vb.height, scale = 1;
      var zoomLbl = el("span", { "class": "dg-zoom" });
      var tools = $(".dg-tools", fr);
      if (tools) tools.insertBefore(zoomLbl, tools.firstChild);
      function apply() {
        svg.setAttribute("width", Math.round(W * scale));
        svg.setAttribute("height", Math.round(H * scale));
        zoomLbl.textContent = Math.round(scale * 100) + "%";
      }
      function fit(allowUp) {
        var avail = view.clientWidth - 30;
        var s = avail / W;
        if (fr.classList.contains("full")) s = Math.min(s, (view.clientHeight - 30) / H);
        scale = Math.max(0.25, allowUp ? Math.min(s, 2) : Math.min(1, s < 0.62 ? 0.62 : s));
        apply();
      }
      function zoomBy(f, cx, cy) {
        var old = scale;
        scale = Math.min(4, Math.max(0.2, scale * f));
        var r = view.getBoundingClientRect();
        cx = cx == null ? r.width / 2 : cx; cy = cy == null ? r.height / 2 : cy;
        var px = (view.scrollLeft + cx) / old, py = (view.scrollTop + cy) / old;
        apply();
        view.scrollLeft = px * scale - cx; view.scrollTop = py * scale - cy;
      }
      fit(false);
      fr.addEventListener("click", function (ev) {
        var b = ev.target.closest("button[data-dg]");
        if (!b) return;
        var a = b.getAttribute("data-dg");
        if (a === "in") zoomBy(1.25);
        else if (a === "out") zoomBy(0.8);
        else if (a === "fit") fit(true);
        else if (a === "full") {
          fr.classList.toggle("full");
          document.body.classList.toggle("dg-open", fr.classList.contains("full"));
          b.textContent = fr.classList.contains("full") ? "閉じる" : "全画面";
          fit(true);
        } else if (a === "save") save(svg);
      });
      document.addEventListener("keydown", function (ev) {
        if (ev.key === "Escape" && fr.classList.contains("full")) { var b = $('button[data-dg="full"]', fr); if (b) b.click(); }
      });
      // Wheel zoom. Full screen: the wheel always zooms. On the page: the wheel zooms once the diagram has been
      // clicked, while the pointer stays on it, so that scrolling down a page with many diagrams never gets stuck.
      // Ctrl/Cmd + wheel and trackpad pinch (which arrives as ctrl + wheel) zoom at any time.
      var hint = el("div", { "class": "dg-hint", "aria-hidden": "true" });
      hint.textContent = "クリックすると、ホイールで拡大縮小できる";
      fr.appendChild(hint);
      var hintTimer = null;
      function showHint() {
        hint.style.top = (view.offsetTop + Math.min(view.clientHeight, window.innerHeight) / 2) + "px";
        hint.classList.add("show");
        clearTimeout(hintTimer);
        hintTimer = setTimeout(function () { hint.classList.remove("show"); }, 1400);
      }
      function activate(on) {
        fr.classList.toggle("active", on);
        if (on) hint.classList.remove("show");
      }
      view.addEventListener("wheel", function (ev) {
        var zoomNow = ev.ctrlKey || ev.metaKey || fr.classList.contains("full") || fr.classList.contains("active");
        if (!zoomNow) {
          if (Math.abs(ev.deltaY) > Math.abs(ev.deltaX)) showHint();
          return;
        }
        ev.preventDefault();
        var dy = ev.deltaY * (ev.deltaMode === 1 ? 16 : ev.deltaMode === 2 ? 400 : 1);
        var f = Math.exp(-Math.max(-300, Math.min(300, dy)) * 0.0016);
        var r = view.getBoundingClientRect();
        zoomBy(f, ev.clientX - r.left, ev.clientY - r.top);
      }, { passive: false });
      view.addEventListener("mouseleave", function () { if (!drag) activate(false); });
      document.addEventListener("mousedown", function (ev) { if (!view.contains(ev.target)) activate(false); });
      var drag = null;
      view.addEventListener("mousedown", function (ev) {
        if (ev.button !== 0) return;
        activate(true);
        if (ev.target.closest("a")) return;
        drag = { x: ev.clientX, y: ev.clientY, l: view.scrollLeft, t: view.scrollTop };
        view.classList.add("grabbing");
      });
      window.addEventListener("mousemove", function (ev) {
        if (!drag) return;
        view.scrollLeft = drag.l - (ev.clientX - drag.x); view.scrollTop = drag.t - (ev.clientY - drag.y);
      });
      window.addEventListener("mouseup", function () { drag = null; view.classList.remove("grabbing"); });
      highlight(svg);
    });
  }
  function save(svg) {
    var clone = svg.cloneNode(true);
    clone.setAttribute("width", svg.viewBox.baseVal.width);
    clone.setAttribute("height", svg.viewBox.baseVal.height);
    var defs = document.querySelector("svg.dg-defs defs");
    if (defs) clone.insertBefore(defs.cloneNode(true), clone.firstChild);
    var style = document.createElementNS("http://www.w3.org/2000/svg", "style");
    style.textContent = DATA.dgcss + "\n.dg{background:#fff}";
    clone.insertBefore(style, clone.firstChild);
    var blob = new Blob(['<?xml version="1.0" encoding="UTF-8"?>\n' + new XMLSerializer().serializeToString(clone)], { type: "image/svg+xml" });
    var a = el("a", { href: URL.createObjectURL(blob), download: (svg.getAttribute("aria-label") || "diagram") + ".svg" });
    document.body.appendChild(a); a.click(); a.remove();
  }
  function highlight(svg) {
    var edges = $$(".dg-edge[data-from]", svg);
    if (!edges.length) return;
    var trace = svg.classList.contains("dg-trace");
    function related(id) {
      var nodes = {}, es = [];
      nodes[id] = 1;
      if (trace) {
        // follow the chain to the left and to the right, never back
        ["from", "to"].forEach(function (dir) {
          var frontier = [id], seen = {}; seen[id] = 1;
          while (frontier.length) {
            var n = frontier.pop();
            edges.forEach(function (e) {
              var a = e.getAttribute("data-from"), b = e.getAttribute("data-to");
              var src = dir === "to" ? a : b, dst = dir === "to" ? b : a;
              if (src === n) { es.push(e); nodes[dst] = 1; if (!seen[dst]) { seen[dst] = 1; frontier.push(dst); } }
            });
          }
        });
      } else {
        edges.forEach(function (e) {
          var a = e.getAttribute("data-from"), b = e.getAttribute("data-to");
          if (a === id || b === id) { es.push(e); nodes[a] = 1; nodes[b] = 1; }
        });
      }
      return { nodes: nodes, edges: es };
    }
    $$(".dg-node[data-node]", svg).forEach(function (n) {
      n.addEventListener("mouseenter", function () {
        var r = related(n.getAttribute("data-node"));
        svg.classList.add("dimmed");
        r.edges.forEach(function (e) { e.classList.add("hl"); });
        $$(".dg-node[data-node]", svg).forEach(function (m) { if (r.nodes[m.getAttribute("data-node")]) m.classList.add("hl"); });
      });
      n.addEventListener("mouseleave", function () {
        svg.classList.remove("dimmed");
        $$(".hl", svg).forEach(function (x) { x.classList.remove("hl"); });
      });
    });
  }

  // ---------- table of contents highlight ----------
  function setupToc() {
    var links = $$(".toc a");
    if (!links.length || !window.IntersectionObserver) return;
    var map = {};
    links.forEach(function (a) { map[a.getAttribute("href").slice(1)] = a; });
    var obs = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting && map[en.target.id]) {
          links.forEach(function (a) { a.classList.remove("active"); });
          map[en.target.id].classList.add("active");
        }
      });
    }, { rootMargin: "-80px 0px -70% 0px" });
    Object.keys(map).forEach(function (id) { var t = document.getElementById(id); if (t) obs.observe(t); });
  }

  // ---------- print: open collapsed sections ----------
  window.addEventListener("beforeprint", function () {
    $$("details").forEach(function (d) { if (!d.open) { d.setAttribute("data-was-closed", "1"); d.open = true; } });
  });
  window.addEventListener("afterprint", function () {
    $$("details[data-was-closed]").forEach(function (d) { d.open = false; d.removeAttribute("data-was-closed"); });
  });

  function init() {
    setupPalette(); setupHovercards(); setupBasisFilter(); setupTheme(); setupMenu();
    setupSort(); setupFilters(); setupDiagrams(); setupToc();
    document.documentElement.setAttribute("data-ready", "1");
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
