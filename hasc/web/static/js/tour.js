/* Basic tour for office accounts. The steps and their words come from the server (#tour-config, hasc/web/tour.py).
   A grey scrim covers the page with the step's target cut out and ringed; a card beside it holds the words and the
   buttons Bỏ qua, Quay lại and Tiếp (Xong on the last step). Steps whose target is missing or hidden are skipped.
   The position lives in sessionStorage, so the tour can cross pages, and is tied to this login (data-login, a hash of
   the session the server rendered): the next login never resumes it, and the logout page clears it. Finishing,
   skipping and Esc all tell the server (POST seen-url) that this account has seen it. */
(function () {
  "use strict";

  var config = document.getElementById("tour-config");
  if (!config) return;

  var STEPS = JSON.parse(config.getAttribute("data-steps"));
  var SEEN_URL = config.getAttribute("data-seen-url");
  var USER = config.getAttribute("data-user");
  var LOGIN = USER + ":" + config.getAttribute("data-login");
  var STATE_KEY = "hasc.tour";
  var DONE_KEY = "hasc.tour.done";
  var GAP = 12;

  var root = null;
  var spot = null;
  var card = null;
  var parts = {};
  var current = -1;
  var inerted = [];
  var returnFocus = null;

  function readState() {
    try {
      var state = JSON.parse(sessionStorage.getItem(STATE_KEY));
      return state && state.login === LOGIN ? state : null;
    } catch (e) { return null; }
  }

  function writeState(index, dir) {
    try { sessionStorage.setItem(STATE_KEY, JSON.stringify({ login: LOGIN, i: index, dir: dir })); } catch (e) {}
  }

  function clearState() {
    try { sessionStorage.removeItem(STATE_KEY); } catch (e) {}
  }

  function onThisPage(step) {
    return step.page === "*" || step.page === location.pathname;
  }

  // The step's target, or null when it is missing, hidden, empty or off screen (a folded sidebar sits left of the window).
  function target(step) {
    if (!onThisPage(step)) return null;
    var el = document.querySelector(step.target);
    if (!el) return null;
    for (var node = el; node; node = node.parentElement) if (node.hidden) return null;
    var style = getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") return null;
    var rect = el.getBoundingClientRect();
    if (rect.width < 1 || rect.height < 1) return null;
    if (rect.right <= 0 || rect.left >= window.innerWidth) return null;
    return el;
  }

  function hasEarlierStep(index) {
    for (var k = index - 1; k >= 0; k--) {
      if (!onThisPage(STEPS[k]) || target(STEPS[k])) return true;
    }
    return false;
  }

  function build() {
    root = document.createElement("div");
    root.className = "tour";
    spot = document.createElement("div");
    spot.className = "tour__spot";
    card = document.createElement("div");
    card.className = "tour__card";
    card.setAttribute("role", "dialog");
    card.setAttribute("aria-modal", "true");
    card.setAttribute("aria-labelledby", "tour-title");
    card.setAttribute("aria-describedby", "tour-line");
    card.innerHTML =
      '<h2 class="tour__title" id="tour-title"></h2>' +
      '<p class="tour__line" id="tour-line"></p>' +
      '<p class="tour__count" id="tour-count"></p>' +
      '<div class="tour__buttons">' +
      '<button type="button" class="btn btn--ghost btn--md tour__skip">Bỏ qua</button>' +
      '<button type="button" class="btn btn--secondary btn--md tour__back">Quay lại</button>' +
      '<button type="button" class="btn btn--primary btn--md tour__next">Tiếp</button>' +
      "</div>";
    parts = {
      title: card.querySelector(".tour__title"),
      line: card.querySelector(".tour__line"),
      count: card.querySelector(".tour__count"),
      skip: card.querySelector(".tour__skip"),
      back: card.querySelector(".tour__back"),
      next: card.querySelector(".tour__next")
    };
    parts.skip.addEventListener("click", function () { end(); });
    parts.back.addEventListener("click", function () { go(current - 1, -1); });
    parts.next.addEventListener("click", function () {
      if (current >= STEPS.length - 1) end(); else go(current + 1, 1);
    });
    // A click on the scrim must not move focus out of the card: the button that had it keeps it.
    root.addEventListener("mousedown", function (event) {
      if (!card.contains(event.target)) event.preventDefault();
    });
    root.appendChild(spot);
    root.appendChild(card);
    document.body.appendChild(root);
    // Nothing under the scrim can be clicked, tabbed to or read while the card is open.
    Array.prototype.forEach.call(document.body.children, function (child) {
      if (child !== root && !child.inert) { child.inert = true; inerted.push(child); }
    });
    returnFocus = document.activeElement;
    document.addEventListener("keydown", onKey, true);
    document.addEventListener("focusin", onFocusIn, true);
    window.addEventListener("resize", refresh);
    window.addEventListener("scroll", place, true);
    document.addEventListener("htmx:afterSettle", refresh);
    // The folding sidebar slides out when the window narrows: look again once it has settled.
    document.addEventListener("transitionend", refresh, true);
  }

  function teardown() {
    document.removeEventListener("keydown", onKey, true);
    document.removeEventListener("focusin", onFocusIn, true);
    window.removeEventListener("resize", refresh);
    window.removeEventListener("scroll", place, true);
    document.removeEventListener("htmx:afterSettle", refresh);
    document.removeEventListener("transitionend", refresh, true);
    inerted.forEach(function (el) { el.inert = false; });
    inerted = [];
    if (root) root.remove();
    root = spot = card = null;
    current = -1;
  }

  // Show the first usable step from `index` going in `dir`; a step on another page moves the tour there.
  function go(index, dir) {
    for (var j = index; j >= 0 && j < STEPS.length; j += dir) {
      var step = STEPS[j];
      if (!onThisPage(step)) {
        writeState(j, dir);
        location.assign(step.page);
        return;
      }
      var el = target(step);
      if (el) { render(j, el); return; }
    }
    if (dir < 0) go(0, 1); else end();
  }

  function render(index, el) {
    var step = STEPS[index];
    if (!root) build();
    current = index;
    writeState(index, 1);
    parts.title.textContent = step.title;
    parts.line.textContent = step.line;
    parts.count.textContent = (index + 1) + "/" + STEPS.length;
    parts.next.textContent = index >= STEPS.length - 1 ? "Xong" : "Tiếp";
    updateBack();
    el.scrollIntoView({ block: "center", inline: "nearest" });
    place();
    parts.next.focus();
  }

  function updateBack() {
    parts.back.hidden = !hasEarlierStep(current);
  }

  // The window changed size or the page changed under the tour: a step whose target is gone moves on, as on load; a
  // target the new layout pushed out of the window is scrolled back to the middle, as on a step change, before the
  // card is placed beside it.
  function refresh(event) {
    if (!root || current < 0) return;
    if (event && event.type === "transitionend" && card.contains(event.target)) return;
    var el = target(STEPS[current]);
    if (!el) { go(current + 1, 1); return; }
    var rect = el.getBoundingClientRect();
    if (rect.top < 0 || rect.bottom > window.innerHeight) el.scrollIntoView({ block: "center", inline: "nearest" });
    updateBack();
    place();
    if (!card.contains(document.activeElement)) parts.next.focus();
  }

  // Scroll the page so the card fits beside a target too tall for either side as it stands: the target moves down
  // under a card at the top, or up above a card at the bottom, whichever the page can scroll to. False when neither.
  function makeRoom(rect, h, pad, vh) {
    var maxScroll = document.documentElement.scrollHeight - vh;
    var downBy = rect.top - (h + 2 * GAP + pad + 1);
    var upBy = rect.bottom - (vh - h - 2 * GAP - pad - 1);
    var by = window.scrollY + downBy >= 0 && window.scrollY + downBy <= maxScroll ? downBy
      : window.scrollY + upBy >= 0 && window.scrollY + upBy <= maxScroll ? upBy : null;
    if (by === null) return false;
    card.dataset.scrolled = "1";
    window.scrollBy(0, by);
    place();
    return true;
  }

  function place() {
    if (!root || current < 0) return;
    var el = target(STEPS[current]);
    if (!el) return;
    var rect = el.getBoundingClientRect();
    var pad = 4;
    spot.style.left = (rect.left - pad) + "px";
    spot.style.top = (rect.top - pad) + "px";
    spot.style.width = (rect.width + 2 * pad) + "px";
    spot.style.height = (rect.height + 2 * pad) + "px";

    var vw = window.innerWidth;
    var vh = window.innerHeight;
    card.style.left = card.style.top = card.style.right = card.style.bottom = "";
    var w = card.offsetWidth;
    var h = card.offsetHeight;
    var x, y;
    if (vw < 640) {
      // A phone: the card sits full width above or below the target, on the side with room, and never over it. When
      // neither side has room but target and card fit together, the page scrolls to make room (see makeRoom).
      x = GAP;
      var roomBelow = vh - (rect.bottom + pad) - 2 * GAP;
      var roomAbove = rect.top - pad - 2 * GAP;
      if (h <= roomBelow && roomBelow >= roomAbove) y = rect.bottom + pad + GAP;
      else if (h <= roomAbove) y = rect.top - pad - GAP - h;
      else if (rect.height + 2 * pad + h + 3 * GAP <= vh && !card.dataset.scrolled && makeRoom(rect, h, pad, vh)) return;
      else y = rect.top + rect.height / 2 < vh / 2 ? vh - h - GAP : GAP;
    } else {
      var clampX = function (v) { return Math.max(GAP, Math.min(v, vw - w - GAP)); };
      var clampY = function (v) { return Math.max(GAP, Math.min(v, vh - h - GAP)); };
      var below = rect.bottom + pad + GAP;
      var above = rect.top - pad - GAP - h;
      if (below + h + GAP <= vh) { x = clampX(rect.left); y = below; }
      else if (above >= GAP) { x = clampX(rect.left); y = above; }
      else if (rect.right + pad + GAP + w + GAP <= vw) { x = rect.right + pad + GAP; y = clampY(rect.top); }
      else if (rect.left - pad - GAP - w >= GAP) { x = rect.left - pad - GAP - w; y = clampY(rect.top); }
      else { x = clampX(rect.left); y = clampY(below); }
    }
    card.style.left = x + "px";
    card.style.top = y + "px";
    delete card.dataset.scrolled;
  }

  function onKey(event) {
    if (!card) return;
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      end();
    } else if (event.key === "Tab") {
      var buttons = Array.prototype.filter.call(card.querySelectorAll("button"), function (b) { return !b.hidden; });
      var first = buttons[0];
      var last = buttons[buttons.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      else if (!card.contains(document.activeElement)) { event.preventDefault(); first.focus(); }
    }
  }

  function onFocusIn(event) {
    if (card && !card.contains(event.target)) parts.next.focus();
  }

  // The walk is over (Xong, Bỏ qua or Esc): remember it here and tell the server.
  function end() {
    var back = returnFocus && document.contains(returnFocus) ? returnFocus : document.getElementById("tour-help");
    teardown();
    clearState();
    try { sessionStorage.setItem(DONE_KEY, LOGIN); } catch (e) {}
    try {
      fetch(SEEN_URL, { method: "POST", credentials: "same-origin", keepalive: true }).catch(function () {});
    } catch (e) {}
    if (back && back.focus) back.focus();
  }

  function start() {
    try { sessionStorage.removeItem(DONE_KEY); } catch (e) {}
    go(0, 1);
  }

  function wasDone() {
    try { return sessionStorage.getItem(DONE_KEY) === LOGIN; } catch (e) { return false; }
  }

  document.addEventListener("click", function (event) {
    var starter = event.target.closest("[data-tour-start]");
    if (!starter) return;
    var menu = starter.closest("details");
    if (menu) menu.open = false;
    start();
  });

  function boot() {
    var saved = readState();
    if (saved) go(saved.i, saved.dir || 1);
    else if (config.hasAttribute("data-tour-auto") && !wasDone()) start();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
