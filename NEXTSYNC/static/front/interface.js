// Shared controls only. Page forms and business actions keep their own handlers.
(function () {
  "use strict";
  var root = document.documentElement;
  var tema = document.getElementById("alternarTema");
  function atualizarTema() {
    if (!tema) return;
    var escuro = root.getAttribute("data-theme") === "dark";
    tema.setAttribute("aria-label", escuro ? "Ativar tema claro" : "Ativar tema escuro");
    tema.setAttribute("title", tema.getAttribute("aria-label"));
    tema.setAttribute("aria-pressed", String(escuro));
  }
  if (tema) {
    tema.addEventListener("click", function () {
      var proximo = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", proximo);
      root.setAttribute("data-bs-theme", proximo);
      try { localStorage.setItem("nextsync-tema", proximo); } catch (_) {}
      atualizarTema();
    });
    atualizarTema();
  }

  var menu = document.querySelector("header.container .menu");
  var grupos = menu ? Array.from(menu.querySelectorAll(".dropdown")) : [];
  function fechar() {
    grupos.forEach(function (grupo) {
      grupo.classList.remove("aberto");
      grupo.querySelector("[data-front-dropdown]").setAttribute("aria-expanded", "false");
    });
  }
  function abrir(grupo) {
    fechar();
    var botao = grupo.querySelector("[data-front-dropdown]");
    var lista = grupo.querySelector(".dropdown-menu");
    grupo.classList.add("aberto");
    botao.setAttribute("aria-expanded", "true");
    var rect = botao.getBoundingClientRect();
    lista.style.left = Math.max(8, Math.min(rect.left, window.innerWidth - lista.offsetWidth - 8)) + "px";
    lista.style.top = (rect.bottom + 6) + "px";
  }
  grupos.forEach(function (grupo) {
    var botao = grupo.querySelector("[data-front-dropdown]");
    botao.addEventListener("click", function () {
      if (grupo.classList.contains("aberto")) fechar();
      else abrir(grupo);
    });
    grupo.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        fechar(); botao.focus(); event.preventDefault();
      } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (!grupo.classList.contains("aberto")) abrir(grupo);
        var links = Array.from(grupo.querySelectorAll(".dropdown-item"));
        var index = links.indexOf(document.activeElement);
        var next = event.key === "ArrowDown" ? (index + 1) % links.length : (index <= 0 ? links.length - 1 : index - 1);
        links[next].focus();
      }
    });
    grupo.addEventListener("focusout", function () {
      setTimeout(function () { if (!grupo.contains(document.activeElement)) fechar(); }, 0);
    });
  });
  document.addEventListener("click", function (event) {
    if (!event.target.closest("header.container .dropdown")) fechar();
  });
  window.addEventListener("resize", fechar);
  if (menu) menu.addEventListener("scroll", fechar);

  var toggle = document.getElementById("btnMenu");
  function syncMenu() {
    if (!toggle) return;
    var aberto = root.classList.contains("navbar-temporaria");
    toggle.setAttribute("aria-expanded", String(aberto));
    toggle.setAttribute("aria-label", aberto ? "Ocultar menu" : "Mostrar menu");
    toggle.setAttribute("title", toggle.getAttribute("aria-label"));
  }
  if (toggle) {
    toggle.addEventListener("click", function () {
      root.classList.toggle("navbar-temporaria"); syncMenu();
    });
    new MutationObserver(syncMenu).observe(root, {attributes: true, attributeFilter: ["class"]});
  }
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      fechar(); root.classList.remove("navbar-temporaria"); syncMenu();
    }
  });
})();
