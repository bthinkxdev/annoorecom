/* Registers the service worker and offers "Add to Home Screen" (banner + the homepage app promo button). */
(function () {
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () {});
    });
  }

  var TEXT = {
    en: { msg: "Install AnNoor on your device for one-tap shopping.", yes: "Install", no: "Not now" },
    ar: { msg: "ثبّت تطبيق النور على جهازك لتسوّق أسرع.", yes: "تثبيت", no: "ليس الآن" },
  };
  var T = TEXT[(document.documentElement.lang || "en").slice(0, 2)] || TEXT.en;
  var deferredPrompt = null;
  var DISMISS_KEY = "an-install-dismissed";

  function install() {
    if (!deferredPrompt) return;
    deferredPrompt.prompt();
    deferredPrompt.userChoice.finally(function () {
      deferredPrompt = null;
      removeBanner();
      setPromoButtons(false);
    });
  }

  function setPromoButtons(visible) {
    document.querySelectorAll("[data-pwa-install]").forEach(function (btn) {
      btn.hidden = !visible;
      if (visible && !btn.dataset.bound) {
        btn.dataset.bound = "1";
        btn.addEventListener("click", install);
      }
    });
    document.querySelectorAll("[data-pwa-fallback]").forEach(function (el) { el.hidden = visible; });
  }

  function removeBanner() {
    var b = document.getElementById("an-install-banner");
    if (b) b.remove();
  }

  window.addEventListener("beforeinstallprompt", function (e) {
    e.preventDefault();
    deferredPrompt = e;
    setPromoButtons(true);
    try { if (localStorage.getItem(DISMISS_KEY)) return; } catch (err) {}
    showBanner();
  });

  window.addEventListener("appinstalled", function () {
    removeBanner();
    deferredPrompt = null;
    setPromoButtons(false);
  });

  function showBanner() {
    if (document.getElementById("an-install-banner")) return;
    var b = document.createElement("div");
    b.id = "an-install-banner";
    b.className = "an-install-banner";
    b.setAttribute("role", "dialog");
    b.innerHTML = '<span>' + T.msg + '</span>' +
      '<span class="an-install-banner__actions">' +
      '<button type="button" id="an-install-yes" class="btn btn-sm btn-light">' + T.yes + '</button>' +
      '<button type="button" id="an-install-no" class="btn btn-sm btn-outline-light">' + T.no + '</button></span>';
    document.body.appendChild(b);
    document.getElementById("an-install-yes").onclick = install;
    document.getElementById("an-install-no").onclick = function () {
      try { localStorage.setItem(DISMISS_KEY, "1"); } catch (err) {}
      removeBanner();
    };
  }
})();
