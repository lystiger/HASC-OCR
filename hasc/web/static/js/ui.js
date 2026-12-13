// The site's own messages, field checks and loading screen, in Vietnamese, in place of the
// browser's alert(), English validation bubbles and silent waits. Without JavaScript every form
// still works and the browser's own checks apply (ADR 7); this script only adds `novalidate`.
(function () {
  "use strict";

  var region = null;

  function toastRegion() {
    if (!region) {
      region = document.createElement("div");
      region.className = "toast-region";
      region.setAttribute("aria-live", "polite");
      document.body.appendChild(region);
    }
    return region;
  }

  // kind: "info", "success", "warning" or "error".
  function toast(text, kind) {
    var item = document.createElement("div");
    item.className = "toast toast--" + (kind || "info");
    item.setAttribute("role", kind === "error" || kind === "warning" ? "alert" : "status");
    var message = document.createElement("span");
    message.textContent = text;
    var close = document.createElement("button");
    close.type = "button";
    close.className = "icon-btn icon-btn--sm icon-btn--light toast__close";
    close.setAttribute("aria-label", "Đóng");
    close.setAttribute("data-tooltip", "Đóng");
    close.setAttribute("data-tooltip-pos", "bottom");
    close.setAttribute("data-tooltip-align", "end");
    close.innerHTML = CLOSE_ICON;
    close.addEventListener("click", function () { item.remove(); });
    item.appendChild(message);
    item.appendChild(close);
    toastRegion().appendChild(item);
    setTimeout(function () { item.remove(); }, kind === "error" ? 8000 : 5000);
  }

  var loadingTimer = null;

  function showLoading(text) {
    var overlay = document.querySelector(".loading-overlay");
    if (!overlay) {
      overlay = document.createElement("div");
      overlay.className = "loading-overlay";
      overlay.setAttribute("role", "status");
      overlay.innerHTML = '<div class="loading-box"><span class="spinner" aria-hidden="true"></span><span class="loading-text"></span></div>';
      document.body.appendChild(overlay);
    }
    overlay.querySelector(".loading-text").textContent = text || "Đang xử lý...";
    overlay.hidden = false;
    // A hung network must not lock the page for good.
    clearTimeout(loadingTimer);
    loadingTimer = setTimeout(function () {
      hideLoading();
      toast("Mạng chậm hoặc mất kết nối. Xem danh sách đã gửi trước khi gửi lại.", "warning");
    }, 90000);
  }

  function hideLoading() {
    clearTimeout(loadingTimer);
    var overlay = document.querySelector(".loading-overlay");
    if (overlay) overlay.hidden = true;
  }

  function fieldName(field) {
    var label = field.id && document.querySelector('label[for="' + field.id + '"], label[for="' + field.id + '-text"]');
    return label ? label.textContent.trim() : (field.getAttribute("aria-label") || "Trường này");
  }

  function problem(field) {
    var v = field.validity;
    if (field.hascDateText && field.hascDateText.value && !field.value) return fieldName(field) + " phải có dạng dd/mm/yyyy";
    if (v.valueMissing) return field.type === "file" ? "Chưa chọn tệp" : "Chưa nhập " + fieldName(field).toLowerCase();
    if (v.tooShort) return fieldName(field) + " phải có ít nhất " + field.minLength + " ký tự";
    if (v.rangeUnderflow) return fieldName(field) + " phải từ " + field.min + " trở lên";
    if (v.rangeOverflow) return fieldName(field) + " tối đa là " + field.max;
    if (v.badInput || v.typeMismatch || v.stepMismatch) return fieldName(field) + " không hợp lệ";
    return "";
  }

  // The element that carries the red border and the note: a file group or a date box wraps its inputs.
  function holder(field) {
    return field.closest(".file-pick, .date-field") || field;
  }

  function clearError(field) {
    field.classList.remove("is-invalid");
    field.removeAttribute("aria-invalid");
    field.removeAttribute("aria-describedby");
    var note = (field.closest(".password-field") || field).parentElement.querySelector(".field-error");
    if (note) note.remove();
  }

  function markError(target, text) {
    target.classList.add("is-invalid");
    target.setAttribute("aria-invalid", "true");
    var box = target.closest(".password-field") || target;  // the note goes below the eye button too
    var note = box.parentElement.querySelector(".field-error");
    if (!note) {
      note = document.createElement("div");
      note.className = "field-error";
      note.id = "field-error-" + Math.random().toString(36).slice(2, 8);
      box.insertAdjacentElement("afterend", note);
    }
    note.textContent = text;
    target.setAttribute("aria-describedby", note.id);
  }

  // A form may add its own check: form.hascCheck = function () { return [element, message] or null }.
  function check(form) {
    var first = null;
    form.querySelectorAll("input, select, textarea").forEach(function (field) {
      // The photo buttons are checked by their page (hascCheck); a required file field is checked here.
      if (!field.willValidate || (field.type === "file" && !field.required)) return;
      // A file field inside a .file-pick is invisible: its group carries the red border and the note.
      var target = holder(field);
      clearError(target);
      var text = problem(field);
      if (text) {
        markError(target, text);
        first = first || [target, text];
      }
    });
    if (typeof form.hascCheck === "function") {
      var extra = form.hascCheck();
      if (extra) {
        markError(extra[0], extra[1]);
        first = first || extra;
      }
    }
    return first;
  }

  // Says why the form cannot be sent yet, in a note at its first wrong field (no pop-up as well: one message); false when it can be sent.
  function refuse(form) {
    var bad = check(form);
    if (!bad) return false;
    // A group (the photo buttons) cannot take focus itself: focus its first control.
    var focusable = bad[0].matches("input, select, textarea, button") ? bad[0] : bad[0].querySelector("input, select, textarea, button");
    if (focusable) focusable.focus();
    return true;
  }

  var EYE = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>';
  var EYE_OFF = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17.94 17.94A10.1 10.1 0 0 1 12 19c-6.5 0-10-7-10-7a18.4 18.4 0 0 1 5.06-5.94"/><path d="M9.9 4.24A9.1 9.1 0 0 1 12 4c6.5 0 10 7 10 7a18.5 18.5 0 0 1-2.16 3.19"/><path d="M14.12 14.12a3 3 0 1 1-4.24-4.24"/><path d="M1 1l22 22"/></svg>';
  var CLOSE_ICON = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';
  var ERROR_ICON = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9.5" fill="currentColor" stroke="none"/><path d="M8.5 8.5l7 7M15.5 8.5l-7 7" stroke="#FFFFFF" stroke-width="2"/></svg>';

  // An eye button on each password field shows what was typed; pressed again, it hides it.
  function addEye(input) {
    var box = document.createElement("span");
    box.className = "password-field";
    input.parentNode.insertBefore(box, input);
    box.appendChild(input);
    var button = document.createElement("button");
    button.type = "button";
    button.className = "icon-btn icon-btn--sm icon-btn--light password-toggle";
    button.setAttribute("data-tooltip-pos", "top");
    button.setAttribute("data-tooltip-align", "end");
    function show(on) {
      input.type = on ? "text" : "password";
      button.innerHTML = on ? EYE_OFF : EYE;
      var label = on ? "Ẩn mật khẩu" : "Hiện mật khẩu";
      button.setAttribute("aria-label", label);
      button.setAttribute("data-tooltip", label);
      button.setAttribute("aria-pressed", on ? "true" : "false");
    }
    button.addEventListener("click", function () { show(input.type === "password"); input.focus(); });
    // Hidden again on sending, so a password manager sees a password field and nothing stays shown.
    if (input.form) input.form.addEventListener("submit", function () { show(false); });
    show(false);
    box.appendChild(button);
  }

  var CALENDAR = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>';

  function pad(n) { return (n < 10 ? "0" : "") + n; }

  // "2026-12-05" -> "05/12/2026"; anything else -> "".
  function isoToDisplay(iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
    return m ? m[3] + "/" + m[2] + "/" + m[1] : "";
  }

  // "05/12/2026" (also 5/12/2026, 05-12-2026, 05.12.2026) -> "2026-12-05"; "" for a day that does not exist.
  function displayToIso(text) {
    var m = /^\s*(\d{1,2})[\/.\-](\d{1,2})[\/.\-](\d{4})\s*$/.exec(text || "");
    if (!m) return "";
    var d = +m[1], mo = +m[2], y = +m[3];
    var date = new Date(Date.UTC(y, mo - 1, d));
    if (y < 1900 || y > 2100 || date.getUTCMonth() !== mo - 1 || date.getUTCDate() !== d) return "";
    return y + "-" + pad(mo) + "-" + pad(d);
  }

  // Typing 05122026 shows 05/12/2026; only while typing at the end, so a fix in the middle is left alone.
  function maskDate(input, event) {
    if (input.selectionStart !== input.value.length) return;
    var digits = input.value.replace(/\D/g, "").slice(0, 8);
    var out = digits.slice(0, 2);
    if (digits.length > 2) out += "/" + digits.slice(2, 4);
    if (digits.length > 4) out += "/" + digits.slice(4);
    var deleting = event && /^delete/.test(event.inputType || "");
    if (deleting && /\/$/.test(input.value)) out = input.value.replace(/\/$/, "");
    input.value = out;
  }

  // Browsers show a date field in the language of the machine (mm/dd/yyyy on an English one). Here every date
  // reads and types as dd/mm/yyyy, with the browser's own calendar (a wheel on a phone) behind a button. The
  // native date input stays in the form, hidden, so the server still gets yyyy-mm-dd.
  function setUpDate(iso) {
    if (iso.hascDateText) return;
    var coarse = window.matchMedia && window.matchMedia("(pointer: coarse)").matches;
    var box = document.createElement("span");
    box.className = "date-field";
    var text = document.createElement("input");
    text.type = "text";
    text.className = "date-field__text";
    if (iso.id) text.id = iso.id + "-text";
    text.placeholder = "dd/mm/yyyy";
    text.maxLength = 10;
    text.autocomplete = "off";
    text.inputMode = coarse ? "none" : "numeric";
    text.readOnly = coarse;  // a phone opens its date wheel on tap; no keyboard in the way
    if (iso.required) text.setAttribute("aria-required", "true");
    var button = document.createElement("button");
    button.type = "button";
    button.className = "icon-btn icon-btn--sm icon-btn--light date-field__btn";
    button.setAttribute("aria-label", "Mở lịch chọn ngày");
    button.setAttribute("data-tooltip", "Mở lịch chọn ngày");
    button.setAttribute("data-tooltip-pos", "top");
    button.setAttribute("data-tooltip-align", "end");
    button.innerHTML = CALENDAR;
    iso.parentNode.insertBefore(box, iso);
    box.appendChild(text);
    box.appendChild(button);
    box.appendChild(iso);
    iso.classList.add("date-field__native");
    iso.tabIndex = -1;
    iso.setAttribute("aria-hidden", "true");
    iso.hascDateText = text;
    if (iso.id) {
      document.querySelectorAll('label[for="' + iso.id + '"]').forEach(function (label) { label.htmlFor = text.id; });
    }

    var syncing = false;
    function fromIso() { text.value = isoToDisplay(iso.value); }
    function fromText() {
      var value = displayToIso(text.value);
      if (value === iso.value) return;
      iso.value = value;
      syncing = true;  // the form hears the change (the operator's send button shows the date), the box keeps what was typed
      iso.dispatchEvent(new Event("input", { bubbles: true }));
      iso.dispatchEvent(new Event("change", { bubbles: true }));
      syncing = false;
    }
    function openCalendar() {
      try { iso.showPicker(); } catch (e) { iso.focus(); }
    }
    text.addEventListener("input", function (event) { maskDate(text, event); fromText(); });
    text.addEventListener("blur", function () { if (iso.value) fromIso(); });
    iso.addEventListener("change", function () { if (!syncing) fromIso(); });
    button.addEventListener("click", openCalendar);
    if (coarse) text.addEventListener("click", openCalendar);
    fromIso();
  }

  // Carbon file uploader & photo picker (.file-pick).
  // Renders the chosen file as a Carbon file item (truncated name + tooltip, × remove button, inline error when
  // extension or size is invalid), enables/disables [data-uploader-submit], and supports drag-and-drop.
  function validateFile(file, uploader) {
    if (!file || !uploader) return "";
    var extAttr = (uploader.getAttribute("data-extensions") || "").trim();
    if (extAttr) {
      var exts = extAttr.split(",").map(function (e) { return e.trim().toLowerCase(); }).filter(Boolean);
      var lower = (file.name || "").toLowerCase();
      var okExt = exts.some(function (ext) { return lower.endsWith(ext); });
      if (!okExt) return "Chỉ nhận tệp " + exts.join(", ") + ".";
    }
    var maxMb = parseFloat(uploader.getAttribute("data-max-mb") || "");
    if (maxMb > 0 && file.size > maxMb * 1024 * 1024) {
      return "Tệp vượt quá giới hạn " + maxMb + " MB.";
    }
    if (file.size === 0) {
      return "Tệp rỗng, vui lòng chọn tệp khác.";
    }
    return "";
  }

  function renderFileItem(list, file, errorText, onRemove) {
    list.innerHTML = "";
    if (!file) return;
    var item = document.createElement("div");
    item.className = "cds-file-item" + (errorText ? " cds-file-item--error" : "");
    var row = document.createElement("div");
    row.className = "cds-file-item__row";
    var title = document.createElement("span");
    title.className = "cds-file-item__name";
    title.textContent = file.name;
    title.title = file.name;
    row.appendChild(title);
    if (errorText) {
      var statusIcon = document.createElement("span");
      statusIcon.className = "cds-file-item__status";
      statusIcon.setAttribute("aria-hidden", "true");
      statusIcon.innerHTML = ERROR_ICON;
      row.appendChild(statusIcon);
    }
    var remove = document.createElement("button");
    remove.type = "button";
    remove.className = "icon-btn icon-btn--sm icon-btn--light cds-file-item__remove";
    remove.setAttribute("aria-label", "Bỏ tệp " + file.name);
    remove.setAttribute("data-tooltip", "Bỏ tệp");
    remove.setAttribute("data-tooltip-pos", "top");
    remove.setAttribute("data-tooltip-align", "end");
    remove.innerHTML = CLOSE_ICON;
    remove.addEventListener("click", onRemove);
    row.appendChild(remove);
    item.appendChild(row);
    if (errorText) {
      var err = document.createElement("div");
      err.className = "cds-file-item__error";
      err.setAttribute("role", "alert");
      err.textContent = errorText;
      item.appendChild(err);
    }
    list.appendChild(item);
  }

  function setUpFilePick(group) {
    if (group.hascPick) return;
    group.hascPick = true;
    var uploader = group.closest("[data-uploader]");
    var form = group.closest("form");
    var inputs = group.querySelectorAll("input[type=file]");
    var name = group.querySelector(".file-pick__name");
    var list = group.querySelector("[data-uploader-list]");
    var submitBtn = uploader ? uploader.querySelector("[data-uploader-submit]") : null;
    var trigger = group.querySelector("[data-uploader-trigger]");

    function activeFile() {
      var found = [].find.call(inputs, function (inp) { return inp.files && inp.files.length; });
      return found ? { input: found, file: found.files[0] } : null;
    }

    function sync() {
      var picked = activeFile();
      var err = picked ? validateFile(picked.file, uploader) : "";
      if (name) {
        name.textContent = picked ? "Đã chọn: " + picked.file.name : (name.dataset.empty || "Chưa chọn tệp");
      }
      if (list) {
        renderFileItem(list, picked ? picked.file : null, err, function () {
          inputs.forEach(function (inp) { inp.value = ""; });
          sync();
          if (inputs[0]) inputs[0].focus();
        });
      }
      if (submitBtn) {
        var submitting = form && form.dataset.submitting === "1";
        submitBtn.disabled = submitting || !picked || !!err;
      }
      group.hascFileError = err;
      // Auto uploader (Carbon default): a valid pick is sent at once, once; the item shows it is sending.
      if (picked && !err && form && uploader && uploader.hasAttribute("data-auto-submit") && form.dataset.submitting !== "1") {
        var item = list && list.querySelector(".cds-file-item");
        if (item) {
          item.classList.add("cds-file-item--loading");
          var sending = document.createElement("div");
          sending.className = "cds-file-item__note";
          sending.textContent = "Đang tải lên...";
          item.appendChild(sending);
          var x = item.querySelector(".cds-file-item__remove");
          if (x) x.disabled = true;
        }
        if (typeof form.requestSubmit === "function") form.requestSubmit(); else form.submit();
      }
    }

    inputs.forEach(function (input) {
      input.addEventListener("change", function () {
        if (input.files && input.files.length) {
          inputs.forEach(function (other) { if (other !== input) other.value = ""; });
        }
        sync();
      });
    });

    if (trigger && inputs.length === 1) {
      trigger.addEventListener("click", function () { inputs[0].click(); });
    }

    if (form && uploader && !form.hascUploaderCheck) {
      var prevCheck = form.hascCheck;
      form.hascUploaderCheck = true;
      form.hascCheck = function () {
        var picked = activeFile();
        if (picked && group.hascFileError) return [group, group.hascFileError];
        return typeof prevCheck === "function" ? prevCheck() : null;
      };
    }

    group.hascSyncUploader = sync;
    sync();

    if (!group.classList.contains("file-pick--drop") || inputs.length !== 1) return;
    var input = inputs[0];
    ["dragenter", "dragover"].forEach(function (type) {
      group.addEventListener(type, function (event) {
        event.preventDefault();
        group.classList.add("is-dragover");
      });
    });
    group.addEventListener("dragleave", function (event) {
      if (!event.relatedTarget || !group.contains(event.relatedTarget)) group.classList.remove("is-dragover");
    });
    group.addEventListener("drop", function (event) {
      event.preventDefault();
      group.classList.remove("is-dragover");
      if (!event.dataTransfer.files.length) return;
      var one = new DataTransfer();  // the field takes one file
      one.items.add(event.dataTransfer.files[0]);
      input.files = one.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    });
  }

  function lockSubmit(form, submitter) {
    if (form.hasAttribute("data-no-loading")) return;
    form.dataset.submitting = "1";
    var btn = (submitter && submitter.matches("button, input[type=submit]")) ? submitter
      : form.querySelector("[data-uploader-submit], button[type=submit], button:not([type])");
    if (btn) {
      btn.classList.add("is-loading");
      btn.setAttribute("aria-busy", "true");
      // Defer disabling to next microtask only for named submit buttons (e.g. name="action" value="save")
      // so the browser still includes the submitter's name/value in POST form data while blocking any second click.
      if (btn.name) {
        setTimeout(function () { btn.disabled = true; }, 0);
      } else {
        btn.disabled = true;
      }
    }
  }

  function unlockSubmits() {
    document.querySelectorAll("form[data-submitting]").forEach(function (form) {
      delete form.dataset.submitting;
      form.querySelectorAll(".is-loading").forEach(function (btn) {
        btn.classList.remove("is-loading");
        btn.removeAttribute("aria-busy");
        if (!btn.hasAttribute("data-uploader-submit")) btn.disabled = false;
      });
      form.querySelectorAll(".file-pick").forEach(function (group) {
        if (typeof group.hascSyncUploader === "function") group.hascSyncUploader();
      });
    });
  }

  // Runs on the page and again on every part htmx swaps in (the accounts screen after an add), which
  // would otherwise lose the Vietnamese checks and messages. Each box and form is set up once.
  function setUp(root) {
    // A message the server put on the page also pops up; the page copy stays for reading later.
    root.querySelectorAll("[data-toast]").forEach(function (box) {
      if (box.hascShown) return;
      box.hascShown = true;
      toast(box.textContent.replace(/\s+/g, " ").trim(), box.getAttribute("data-toast"));
      if (box.hasAttribute("data-toast-only")) box.hidden = true;  // the pop-up is enough where space is short
    });
    root.querySelectorAll('input[type="password"]').forEach(function (input) {
      if (input.hascEye) return;
      input.hascEye = true;
      addEye(input);
    });
    root.querySelectorAll(".file-pick").forEach(setUpFilePick);
    root.querySelectorAll('input[type="date"]').forEach(setUpDate);
    root.querySelectorAll("form").forEach(function (form) {
      if (form.hascReady) return;
      form.hascReady = true;
      form.setAttribute("novalidate", "");
      function clearFor(event) { clearError(holder(event.target)); }
      form.addEventListener("input", clearFor);
      form.addEventListener("change", clearFor);
      form.addEventListener("submit", function (event) {
        // Prevent duplicate submissions while a previous submit is still in flight.
        if (form.dataset.submitting === "1") {
          event.preventDefault();
          return;
        }
        // htmx has already sent (or, at htmx:confirm below, refused) its own forms by now.
        if (form.hasAttribute("hx-post")) {
          if (!check(form) && !form.hasAttribute("data-no-loading")) {
            lockSubmit(form, event.submitter);
            showLoading(form.getAttribute("data-loading"));
          }
          return;
        }
        // Cancel in an onsubmit confirm() stops the submit: no loading screen.
        if (event.defaultPrevented) return;
        if (refuse(form)) {
          event.preventDefault();
          return;
        }
        lockSubmit(form, event.submitter);
        // A form that navigates gets the loading screen; a download (data-no-loading) does not.
        if (!form.hasAttribute("data-no-loading")) showLoading(form.getAttribute("data-loading"));
      });
    });
  }

  document.addEventListener("DOMContentLoaded", function () { setUp(document); });
  document.addEventListener("htmx:load", function (event) { setUp(event.detail.elt); });
  // htmx sends its forms from a submit listener that runs before the one above, so an empty field
  // would reach the server: check here, where htmx still lets the request be cancelled.
  document.addEventListener("htmx:confirm", function (event) {
    var form = event.detail.elt;
    if (form.tagName === "FORM" && form.hascReady && refuse(form)) event.preventDefault();
  });

  // Coming back with the browser's Back button must not leave the loading screen or disabled submit lock up.
  window.addEventListener("pageshow", function () { hideLoading(); unlockSubmits(); });
  // An htmx form (adding an account) swaps the page in place instead of navigating: hide it when that
  // post ends. Only a post: the pages' polling (GET) must not close the screen of a running upload.
  // (detail.elt is not reliably the form: htmx may name the swap target instead, so use requestConfig.)
  function htmxPost(event, path) {
    var config = event.detail.requestConfig;
    return !!config && config.verb === "post" && (!path || config.path === path);
  }
  document.addEventListener("htmx:afterRequest", function (event) {
    if (htmxPost(event)) hideLoading();
    if (htmxPost(event)) unlockSubmits();
  });
  // On the accounts screen a 400 is the page with the reason (a username already taken): show it.
  // htmx skips 4xx by default, which left the last temporary password on screen as if the new account
  // had been made. Elsewhere a 400 is JSON, which must not be swapped into the page.
  document.addEventListener("htmx:beforeSwap", function (event) {
    if (event.detail.xhr.status === 400 && htmxPost(event, "/admin/accounts")) {
      event.detail.shouldSwap = true;
      event.detail.isError = false;
    }
  });

  // After an htmx post the page is replaced where it stands; on a phone the add form is far down, so
  // the result (the one-time password, or the error) would sit off-screen above. Bring it into view.
  document.addEventListener("htmx:afterSettle", function (event) {
    if (!htmxPost(event)) return;
    var box = event.detail.target.querySelector(".temp-password-box, .alert");
    if (box) box.scrollIntoView({ block: "start" });
  });

  // A menu (row menu, filter, account menu) closes on a click outside it and on Escape, so only one is open at a time.
  var MENUS = "details.row-menu[open], details.dd[open], details.user-menu[open]";
  document.addEventListener("click", function (event) {
    document.querySelectorAll(MENUS).forEach(function (menu) { if (!menu.contains(event.target)) menu.open = false; });
  });
  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") return;
    document.querySelectorAll(MENUS).forEach(function (menu) {
      menu.open = false;
      var summary = menu.querySelector("summary");
      if (summary) summary.focus();
    });
  });

  // Desktop sidebar: collapse and expand, remembered across pages (the head of base.html applies it early).
  var sidebarToggles = document.querySelectorAll("[data-sidebar-toggle]");
  function syncSidebarToggle(btn, collapsed) {
    var label = collapsed ? "Mở rộng thanh bên" : "Thu gọn thanh bên";
    btn.setAttribute("aria-label", label);
    btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
    btn.setAttribute("data-tooltip", label);
  }
  for (var i = 0; i < sidebarToggles.length; i++) {
    sidebarToggles[i].hidden = false;
    syncSidebarToggle(sidebarToggles[i], document.documentElement.classList.contains("sidebar-collapsed"));
    sidebarToggles[i].addEventListener("click", function () {
      var collapsed = document.documentElement.classList.toggle("sidebar-collapsed");
      for (var j = 0; j < sidebarToggles.length; j++) syncSidebarToggle(sidebarToggles[j], collapsed);
      try { localStorage.setItem("hasc.sidebar", collapsed ? "collapsed" : "open"); } catch (e) {}
    });
  }

  // Hồ sơ table rows: clicking anywhere on a row follows its "Xem" link (while keeping the real link intact).
  document.addEventListener("click", function (event) {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (event.target.closest("a, button, input, select, textarea, summary, details")) return;
    var row = event.target.closest(".sheet-table tbody tr");
    if (!row) return;
    var link = row.querySelector(".c-action a[href]");
    if (link) window.location.href = link.getAttribute("href");
  });

  window.hascUI = { toast: toast, showLoading: showLoading, hideLoading: hideLoading, isoToDisplay: isoToDisplay, displayToIso: displayToIso };
})();
