(function () {
  // Copy-to-clipboard for any button with data-copy-target
  document.addEventListener("click", function (ev) {
    const btn = ev.target.closest("[data-copy-target]");
    if (!btn) return;
    const id = btn.getAttribute("data-copy-target");
    const el = document.getElementById(id);
    if (!el) return;
    const text = el.innerText || el.textContent || "";
    if (!navigator.clipboard) return;
    navigator.clipboard.writeText(text.trim()).then(function () {
      const prev = btn.textContent;
      btn.textContent = "Copied!";
      setTimeout(function () {
        btn.textContent = prev;
      }, 1500);
    });
  });

  // Interactive walkthrough tabs
  document.querySelectorAll("[data-tab-group]").forEach(function (group) {
    const buttons = group.querySelectorAll("[data-tab]");
    const panels = group.querySelectorAll("[data-panel]");
    buttons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        const key = btn.getAttribute("data-tab");
        buttons.forEach(function (b) {
          b.classList.toggle("active", b === btn);
          b.setAttribute("aria-selected", b === btn ? "true" : "false");
        });
        panels.forEach(function (p) {
          p.classList.toggle("active", p.getAttribute("data-panel") === key);
        });
      });
    });
  });

  // Gallery category filter pills
  document.querySelectorAll("[data-filter]").forEach(function (pill) {
    pill.addEventListener("click", function () {
      const cat = pill.getAttribute("data-filter");
      document.querySelectorAll("[data-filter]").forEach(function (p) {
        p.classList.toggle("active", p === pill);
      });
      document.querySelectorAll(".demo-card").forEach(function (card) {
        const cats = (card.getAttribute("data-categories") || "").split(/\s+/);
        const show = cat === "all" || cats.includes(cat);
        card.classList.toggle("hidden", !show);
      });
    });
  });
})();
