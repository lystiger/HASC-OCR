// Kế hoạch detail page: search, status filter and paging over the table, the tabs, and the line panel. Everything here is
// an addition: without it the table lists every line and the panel of the line named in the URL shows under the table
// (CSS :target), and its three forms post as they are.
(function () {
  "use strict";

  var root = document.querySelector("[data-plan-detail]");
  if (!root) return;

  var rows = [].slice.call(root.querySelectorAll("tbody tr.plan-line"));
  var panels = [].slice.call(root.querySelectorAll(".line-panel"));
  var range = root.querySelector("[data-range]");
  var empty = root.querySelector("[data-empty]");
  var pager = root.querySelector("[data-pager]");
  var state = { q: "", status: "all", size: 25, page: 1 };
  var open = null;

  function fold(text) {
    return text.normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/đ/g, "d").toLowerCase();
  }
  rows.forEach(function (row) { row.hascText = fold(row.getAttribute("data-search") || ""); });

  function matching() {
    var q = fold(state.q.trim());
    return rows.filter(function (row) {
      return (state.status === "all" || row.getAttribute("data-state") === state.status) && (!q || row.hascText.indexOf(q) !== -1);
    });
  }

  var ICON = {
    left: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg>',
    right: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>'
  };

  function pageButton(label, text, page, extra, tooltip) {
    var b = document.createElement("button");
    b.type = "button";
    b.className = "pager__btn" + (extra ? " " + extra : "");
    if (label) b.setAttribute("aria-label", label);
    if (tooltip) {
      b.setAttribute("data-tooltip", tooltip);
      b.setAttribute("data-tooltip-pos", "top");
    }
    b.innerHTML = text;
    if (page === null) b.disabled = true;
    else b.addEventListener("click", function () { state.page = page; render(); });
    return b;
  }

  function pageNumbers(pages, page) {
    if (pages <= 7) return Array.from({ length: pages }, function (_, i) { return i + 1; });
    var set = [1, pages, page - 1, page, page + 1].filter(function (n) { return n >= 1 && n <= pages; });
    set = set.filter(function (n, i) { return set.indexOf(n) === i; }).sort(function (a, b) { return a - b; });
    var out = [];
    set.forEach(function (n, i) {
      if (i && n - set[i - 1] > 1) out.push(0);
      out.push(n);
    });
    return out;
  }

  function render() {
    var list = matching();
    var pages = Math.max(1, Math.ceil(list.length / state.size));
    state.page = Math.min(state.page, pages);
    var start = (state.page - 1) * state.size;
    var end = Math.min(start + state.size, list.length);
    var shown = list.slice(start, end);
    rows.forEach(function (row) { row.hidden = shown.indexOf(row) === -1; });
    if (range) range.textContent = list.length ? "Hiển thị " + (start + 1) + "–" + end + " của " + list.length + " dòng" : "Hiển thị 0 của 0 dòng";
    if (empty) empty.hidden = list.length > 0;
    if (!pager) return;
    pager.innerHTML = "";
    pager.appendChild(pageButton("Trang trước", ICON.left, state.page > 1 ? state.page - 1 : null, "", "Trang trước"));
    pageNumbers(pages, state.page).forEach(function (n) {
      if (!n) {
        var gap = document.createElement("span");
        gap.className = "pager__gap";
        gap.textContent = "…";
        pager.appendChild(gap);
        return;
      }
      var b = pageButton("Trang " + n, String(n), n, n === state.page ? "is-current" : "");
      if (n === state.page) b.setAttribute("aria-current", "page");
      pager.appendChild(b);
    });
    pager.appendChild(pageButton("Trang sau", ICON.right, state.page < pages ? state.page + 1 : null, "", "Trang sau"));
  }

  function rowOf(id) { return root.querySelector('tr.plan-line[data-line="' + id + '"]'); }

  // Make sure a line is on the page being shown: drop a filter that hides it, then turn to its page.
  function reveal(id) {
    var row = rowOf(id);
    if (!row) return;
    if (matching().indexOf(row) === -1) {
      state.q = ""; state.status = "all";
      var box = root.querySelector("[data-search]");
      if (box) box.value = "";
      setChoice("status", "all");
    }
    state.page = Math.floor(matching().indexOf(row) / state.size) + 1;
    render();
  }

  // --- the two drop-downs (status filter, rows per page)
  function setChoice(name, value) {
    var dd = root.querySelector('[data-dd="' + name + '"]');
    if (!dd) return;
    [].forEach.call(dd.querySelectorAll(".dd__option"), function (option) {
      var on = option.getAttribute("data-value") === value;
      option.classList.toggle("is-selected", on);
      option.setAttribute("aria-selected", on ? "true" : "false");
      if (on) dd.querySelector("[data-dd-label]").textContent = (name === "status" ? "Trạng thái: " : "") + option.textContent.trim();
    });
  }

  [].forEach.call(root.querySelectorAll("[data-dd]"), function (dd) {
    dd.addEventListener("click", function (event) {
      var option = event.target.closest(".dd__option");
      if (!option) return;
      var name = dd.getAttribute("data-dd"), value = option.getAttribute("data-value");
      if (name === "status") state.status = value; else state.size = parseInt(value, 10);
      state.page = 1;
      setChoice(name, value);
      dd.open = false;
      render();
    });
  });

  var search = root.querySelector("[data-search]");
  if (search) search.addEventListener("input", function () { state.q = search.value; state.page = 1; render(); });

  // --- tabs of the page
  var tabs = [].slice.call(document.querySelectorAll(".plan-tabs [data-tab]"));
  function showTab(name) {
    tabs.forEach(function (tab) {
      var on = tab.getAttribute("data-tab") === name;
      tab.classList.toggle("is-active", on);
      tab.setAttribute("aria-selected", on ? "true" : "false");
    });
    [].forEach.call(root.querySelectorAll("[data-tab-body]"), function (body) {
      body.classList.toggle("is-active", body.getAttribute("data-tab-body") === name);
    });
    if (name !== "verify") close();
  }
  tabs.forEach(function (tab) { tab.addEventListener("click", function () { showTab(tab.getAttribute("data-tab")); }); });

  // --- the line panel
  function syncSave(panel) {
    var save = panel.querySelector("[data-save]");
    if (!save) return;
    var chosen = panel.querySelector(".choice__radio:checked");
    if (!chosen) { save.disabled = true; return; }
    if (chosen.value === "custom") {
      var typed = panel.querySelector('[data-choice="custom"] input[type="text"]');
      var raw = typed ? typed.value.trim() : "";
      save.disabled = !/^\d+([.,]\d+)?$/.test(raw);
      return;
    }
    save.disabled = false;
  }

  function showPane(panel, name) {
    [].forEach.call(panel.querySelectorAll(".line-panel__tabs [data-pane]"), function (tab) {
      var on = tab.getAttribute("data-pane") === name;
      tab.classList.toggle("is-active", on);
      tab.setAttribute("aria-selected", on ? "true" : "false");
    });
    [].forEach.call(panel.querySelectorAll("[data-pane-body]"), function (pane) {
      pane.classList.toggle("is-active", pane.getAttribute("data-pane-body") === name);
    });
  }

  // The panel column sticks under the top bar. Give it exactly the height from where it starts to the window's foot, so
  // its Hủy / Lưu xác nhận buttons are always on screen (CSS alone cannot know how tall the title above it is).
  var wide = window.matchMedia("(min-width: 1200px)");
  function fit() {
    if (!open) return;
    if (!wide.matches) { open.style.height = ""; return; }
    var bar = document.querySelector(".app-topbar");
    var floor = bar ? bar.getBoundingClientRect().height : 0;
    open.style.height = (window.innerHeight - Math.max(root.getBoundingClientRect().top, floor)) + "px";
  }
  window.addEventListener("scroll", fit, { passive: true });
  window.addEventListener("resize", fit);

  function setHash(hash) {
    try { history.replaceState(null, "", location.pathname + location.search + hash); } catch (e) {}
  }

  function openLine(id, focus) {
    var panel = document.getElementById("line-" + id);
    if (!panel || panel.className.indexOf("line-panel") === -1) return;
    if (open && open !== panel) open.classList.remove("is-open");
    [].forEach.call(root.querySelectorAll("tr.is-selected"), function (row) { row.classList.remove("is-selected"); });
    showTab("verify");
    reveal(id);
    var row = rowOf(id);
    if (row) {
      row.classList.add("is-selected");
      if (row.scrollIntoView) row.scrollIntoView({ block: "nearest" });
    }
    showPane(panel, "info");
    syncSave(panel);
    panel.classList.add("is-open");
    root.classList.add("has-panel");
    document.documentElement.classList.add("panel-open");
    open = panel;
    fit();
    setHash("#line-" + id);
    if (focus) panel.focus({ preventScroll: true });
    var body = panel.querySelector(".line-panel__body");
    if (body) body.scrollTop = 0;
  }

  function close() {
    if (!open) return;
    var id = open.getAttribute("data-line"), row = rowOf(id);
    open.classList.remove("is-open");
    open.style.height = "";
    open = null;
    root.classList.remove("has-panel");
    document.documentElement.classList.remove("panel-open");
    [].forEach.call(root.querySelectorAll("tr.is-selected"), function (r) { r.classList.remove("is-selected"); });
    setHash("");
    var link = row && row.querySelector(".row-link");
    if (link) link.focus({ preventScroll: true });
  }

  rows.forEach(function (row) {
    row.addEventListener("click", function (event) {
      if (event.target.closest("a, button, summary") && !event.target.closest(".row-link")) return;
      event.preventDefault();
      openLine(row.getAttribute("data-line"), true);
    });
  });

  panels.forEach(function (panel) {
    var id = panel.getAttribute("data-line");
    panel.addEventListener("click", function (event) {
      if (event.target.closest("[data-close]")) { event.preventDefault(); close(); return; }
      var tab = event.target.closest(".line-panel__tabs [data-pane]");
      if (tab) { showPane(panel, tab.getAttribute("data-pane")); return; }
      if (event.target.closest("[data-save]")) {
        var chosen = panel.querySelector(".choice__radio:checked");
        var form = chosen && chosen.closest("form");
        if (form) form.requestSubmit();
      }
    });
    // The choices live in three forms, so the browser does not group the radios: do it here.
    panel.addEventListener("change", function (event) {
      var radio = event.target;
      if (!radio.classList || !radio.classList.contains("choice__radio")) return;
      [].forEach.call(panel.querySelectorAll(".choice__radio"), function (other) { other.checked = other === radio; });
      syncSave(panel);
    });
    var typed = panel.querySelector('[data-choice="custom"] input[type="text"]');
    if (typed) {
      var selectCustom = function () {
        var radio = panel.querySelector('[data-choice="custom"] .choice__radio');
        if (radio && !radio.checked) { radio.checked = true; radio.dispatchEvent(new Event("change", { bubbles: true })); }
        else { syncSave(panel); }
      };
      typed.addEventListener("focus", selectCustom);
      typed.addEventListener("input", selectCustom);
    }
    syncSave(panel);
  });

  // Capture phase: ui.js closes an open menu on the same key afterwards, and Escape then belongs to the menu, not the panel.
  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape" || !open) return;
    if (document.querySelector("details.dd[open], details.row-menu[open], details.user-menu[open]")) return;
    close();
  }, true);

  function fromHash() {
    var match = /^#line-(\d+)$/.exec(location.hash);
    if (match) openLine(match[1], false); else if (open) close();
  }
  window.addEventListener("hashchange", fromHash);

  // Reveal what needs the script, then apply the first page of rows.
  [].forEach.call(document.querySelectorAll("[data-js-only], .plan-tabs, .line-panel__tabs, .line-panel__foot"), function (el) { el.hidden = false; });
  root.classList.add("is-ready");
  panels.forEach(function (panel) { panel.classList.add("has-tabs"); showPane(panel, "info"); });
  showTab("verify");
  render();
  fromHash();
  // The browser scrolls to a #line-ID target once the page has loaded. The panel is a sticky column, so that would
  // carry the page down past the title; keep the page where it was.
  if (open) {
    var top = window.pageYOffset;
    window.addEventListener("load", function () { requestAnimationFrame(function () { window.scrollTo(0, top); }); });
  }
})();
