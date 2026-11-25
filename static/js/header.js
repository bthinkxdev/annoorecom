/* Mobile app-bar behaviour: hide on scroll down, show on scroll up (see the .an-header rules in annoor.css). */
(function () {
  'use strict';
  var header = document.querySelector('.an-header');
  if (!header) return;

  var phone = window.matchMedia('(max-width: 991.98px)');
  var DELTA = 8;                      // ignore jitter smaller than this many px
  var lastY = window.pageYOffset;
  var ticking = false;

  function overlayOpen() {
    return !!document.querySelector('.offcanvas.show, .modal.show, .mobile-search.is-open');
  }

  function show() { header.classList.remove('is-hidden'); }

  function update() {
    ticking = false;
    var y = window.pageYOffset;
    var h = header.offsetHeight;
    header.classList.toggle('is-stuck', y > 2);

    if (!phone.matches || overlayOpen() || header.contains(document.activeElement)) {
      show();
      lastY = y;
      return;
    }
    // Rubber-band overscroll (iOS) at either end reports fake direction changes: leave the bar as it is.
    var max = document.documentElement.scrollHeight - window.innerHeight;
    if (y < 0 || y > max) return;

    var delta = y - lastY;
    if (y <= h) {                      // near the top the bar is always shown
      show();
    } else if (Math.abs(delta) >= DELTA) {
      if (delta > 0) header.classList.add('is-hidden'); else show();
    } else {
      return;
    }
    lastY = y;
  }

  window.addEventListener('scroll', function () {
    if (!ticking) { ticking = true; window.requestAnimationFrame(update); }
  }, { passive: true });
  window.addEventListener('resize', update);
  header.addEventListener('focusin', show);
  document.addEventListener('shown.bs.offcanvas', show);
  document.addEventListener('shown.bs.modal', show);
  update();
})();
