// Apply the ZIP's saved theme before rendering, including Bootstrap components.
(function () {
  "use strict";
  var tema;
  try { tema = localStorage.getItem("nextsync-tema"); } catch (_) {}
  if (tema !== "light" && tema !== "dark") {
    tema = window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
  }
  document.documentElement.setAttribute("data-theme", tema);
  document.documentElement.setAttribute("data-bs-theme", tema);
})();
