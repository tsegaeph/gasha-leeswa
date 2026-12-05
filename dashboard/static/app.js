// Gasha caseworker dashboard: no framework, no external scripts.
(function () {
  "use strict";

  // Auto-logout in the browser after 30 minutes without a user action
  // (the server enforces it too; the 10 s refresh does not count).
  if (document.body.dataset.idleLogout) {
    var IDLE_MS = 30 * 60 * 1000, last = Date.now();
    ["click", "keydown", "touchstart"].forEach(function (ev) {
      document.addEventListener(ev, function () { last = Date.now(); }, { passive: true });
    });
    setInterval(function () {
      if (Date.now() - last >= IDLE_MS) { window.location.href = "/login?expired=1"; }
    }, 15000);
  }

  // Message templates fill the text box.
  document.querySelectorAll("button.tpl").forEach(function (b) {
    b.addEventListener("click", function () {
      var box = document.getElementById("msg-text");
      if (box) { box.value = b.dataset.text; box.focus(); }
    });
  });

  // Forms with data-confirm ask first (e.g. Delete evidence).
  document.querySelectorAll("form[data-confirm]").forEach(function (f) {
    f.addEventListener("submit", function (e) {
      if (!window.confirm(f.dataset.confirm)) { e.preventDefault(); }
    });
  });

  // Case queue: refresh every 10 s, highlight new cases.
  var table = document.getElementById("queue");
  if (!table) { return; }
  var seen = {};
  document.querySelectorAll("#queue-rows tr[data-ref]").forEach(function (tr) { seen[tr.dataset.ref] = true; });
  function refresh() {
    fetch("/queue/rows?" + table.dataset.query, { credentials: "same-origin", cache: "no-store" })
      .then(function (r) {
        if (r.status === 401) { window.location.href = "/login?expired=1"; return null; }
        return r.ok ? r.json() : null;
      })
      .then(function (data) {
        if (!data) { return; }
        document.getElementById("queue-rows").innerHTML = data.rows;
        Object.keys(data.counts).forEach(function (k) {
          var el = document.querySelector('[data-count="' + k + '"]');
          if (el) { el.textContent = data.counts[k]; }
        });
        data.refs.forEach(function (ref) {
          if (!seen[ref]) {
            var tr = document.querySelector('#queue-rows tr[data-ref="' + ref + '"]');
            if (tr) { tr.classList.add("is-new"); }
            seen[ref] = true;
          }
        });
      })
      .catch(function () { /* offline for a moment: try again next time */ });
  }
  setInterval(refresh, 10000);
})();
