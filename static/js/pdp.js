/* Product detail page: variant pricing/stock, quantity stepper, gallery video, reviews link, share, rails. */
(function () {
  'use strict';

  var ADD_BUTTON_SELECTOR = '#buy-form button, #sticky-buy-form button';

  function formatMoney(symbol, value) {
    return symbol + ' ' + parseFloat(value).toFixed(2).replace(/\.00$/, '');
  }

  // Enable/disable one add-to-cart button without touching its icon: only the .btn-text label changes.
  function setButtonState(btn, enabled) {
    if (!btn) return;
    btn.type = enabled ? 'submit' : 'button';
    btn.classList.toggle('disabled', !enabled);
    btn.onclick = enabled ? null : function (e) { e.preventDefault(); return false; };
    var label = btn.querySelector('.btn-text');
    var text = btn.getAttribute(enabled ? 'data-label-in' : 'data-label-out');
    if (label && text) label.textContent = text;
  }

  function setStockText(inStock, quantity, threshold) {
    var el = document.getElementById('pdp-stock-text');
    if (!el) return;
    var low = inStock && quantity !== undefined && threshold !== undefined && quantity <= threshold;
    el.classList.toggle('is-out', !inStock);
    el.classList.toggle('is-low', low);
    el.classList.toggle('is-in', inStock && !low);
    if (!inStock) el.textContent = el.getAttribute('data-label-out');
    else if (low) el.textContent = (el.getAttribute('data-label-low') || '').replace('__n__', quantity);
    else el.textContent = el.getAttribute('data-label-in');
  }

  function setCartGroups(inCart) {
    var map = { 'pdp-add-to-cart-group': !inCart, 'pdp-view-cart-group': inCart, 'sticky-buy-form': !inCart, 'pdp-sticky-view-cart-btn': inCart };
    Object.keys(map).forEach(function (id) {
      var el = document.getElementById(id);
      if (el) el.classList.toggle('d-none', !map[id]);
    });
  }

  var variantGroup = document.getElementById('variant-select-group');
  var variantRadios = document.querySelectorAll('.variant-radio');
  if (variantGroup && variantRadios.length > 0) {
    variantRadios.forEach(function (radio) {
      radio.addEventListener('change', function () {
        var url = variantGroup.getAttribute('data-price-url');
        var vid = this.value;

        document.querySelectorAll('.pdp-variant-id-input').forEach(function (input) { input.value = vid; });
        document.querySelectorAll('.pdp-qty-input').forEach(function (input) { input.value = '1'; });

        fetch(url + '?quantity=1' + (vid ? '&variant_id=' + vid : ''))
          .then(function (r) { return r.json(); })
          .then(function (data) {
            var symbol = variantGroup.getAttribute('data-currency-symbol') || '';
            var price = formatMoney(symbol, data.price);

            var elPriceValue = document.getElementById('pdp-price-value');
            if (elPriceValue) elPriceValue.textContent = price;
            var elSticky = document.getElementById('pdp-sticky-price');
            if (elSticky) elSticky.textContent = price;

            var elMrp = document.getElementById('pdp-price-mrp');
            if (elMrp) {
              var hasMrp = data.has_mrp_discount === 'true' && data.mrp;
              elMrp.hidden = !hasMrp;
              if (hasMrp) elMrp.textContent = formatMoney(symbol, data.mrp);
            }

            document.querySelectorAll('[data-pdp-discount]').forEach(function (el) {
              var show = data.discount_percent > 0;
              el.hidden = !show;
              if (show) el.textContent = '-' + data.discount_percent + '%';
            });

            var stickyVariantName = document.getElementById('pdp-sticky-variant-name');
            var checkedLabel = document.querySelector('label[for="variant_' + vid + '"]');
            if (stickyVariantName && checkedLabel) stickyVariantName.textContent = checkedLabel.textContent.trim();

            if (data.is_in_cart !== undefined) setCartGroups(!!data.is_in_cart);

            if (data.is_in_stock !== undefined) {
              document.querySelectorAll(ADD_BUTTON_SELECTOR).forEach(function (btn) { setButtonState(btn, !!data.is_in_stock); });
              ['buy-now-form', 'sticky-buy-now-form'].forEach(function (id) {
                var form = document.getElementById(id);
                if (form) form.classList.toggle('d-none', !data.is_in_stock);
              });
              var stepper = document.querySelector('.an-pqty');
              if (stepper) stepper.classList.toggle('is-disabled', !data.is_in_stock);
              setStockText(!!data.is_in_stock, data.stock_quantity, data.low_stock_threshold);
            }
            if (data.stock_quantity !== undefined) {
              var qtyInput = document.getElementById('pdp-qty');
              if (qtyInput) qtyInput.setAttribute('data-max-stock', data.stock_quantity);
            }
            if (window.validatePdpStock) window.validatePdpStock();
          });
      });
    });

    var checkedRadio = document.querySelector('.variant-radio:checked');
    if (checkedRadio) checkedRadio.dispatchEvent(new Event('change'));
  }

  window.handlePdpQtyChange = function (delta) {
    var qtyInput = document.getElementById('pdp-qty');
    if (!qtyInput) return;
    var maxStock = parseInt(qtyInput.getAttribute('data-max-stock'), 10);
    var currQty = parseInt(qtyInput.value, 10) || 1;
    var errorMsg = document.getElementById('pdp-stock-error-msg');

    if (delta > 0 && !isNaN(maxStock) && currQty >= maxStock) {
      if (errorMsg) {
        errorMsg.textContent = maxStock <= 0 ? 'Out of stock' : 'Only ' + maxStock + ' items available in stock.';
        errorMsg.classList.remove('d-none');
      }
      return;
    }

    var newQty = Math.max(1, currQty + delta);
    qtyInput.value = newQty;
    document.querySelectorAll('.pdp-qty-input').forEach(function (i) { i.value = newQty; });

    if (errorMsg) {
      errorMsg.classList.add('d-none');
      errorMsg.textContent = '';
    }
    if (window.validatePdpStock) window.validatePdpStock();
  };

  window.validatePdpStock = function () {
    var qtyInput = document.getElementById('pdp-qty');
    if (!qtyInput) return;
    var maxStock = parseInt(qtyInput.getAttribute('data-max-stock'), 10);
    if (isNaN(maxStock)) return;
    var errorMsg = document.getElementById('pdp-stock-error-msg');

    if ((parseInt(qtyInput.value, 10) || 1) > maxStock && maxStock > 0) {
      qtyInput.value = maxStock;
      document.querySelectorAll('.pdp-qty-input').forEach(function (i) { i.value = maxStock; });
    }
    if (errorMsg) {
      errorMsg.textContent = '';
      errorMsg.classList.add('d-none');
    }
    var inStock = maxStock > 0;
    document.querySelectorAll('#buy-form button, #sticky-buy-form button, #buy-now-form button, #sticky-buy-now-form button').forEach(function (btn) {
      if (btn.hasAttribute('data-label-in')) {
        setButtonState(btn, inStock);
      } else {
        btn.type = inStock ? 'submit' : 'button';
        btn.classList.toggle('disabled', !inStock);
        btn.onclick = inStock ? null : function (e) { e.preventDefault(); return false; };
      }
    });
  };

  if (window.validatePdpStock) window.validatePdpStock();

  // Gallery video: a video thumbnail swaps the image stage for a player; any image thumbnail swaps it back.
  var videoBox = document.getElementById('pdp-video-box');
  var galleryStage = document.querySelector('.an-gal__stage');

  function stopVideo() {
    if (!videoBox) return;
    while (videoBox.firstChild) videoBox.removeChild(videoBox.firstChild);
    videoBox.hidden = true;
    if (galleryStage) galleryStage.hidden = false;
    document.querySelectorAll('.an-gal__thumb--video.is-playing').forEach(function (b) { b.classList.remove('is-playing'); });
  }

  function playVideo(thumb) {
    var kind = thumb.getAttribute('data-video-kind');
    var src = thumb.getAttribute('data-video-src');
    if (!videoBox || !src) return;
    var player;
    if (kind === 'embed') {
      player = document.createElement('iframe');
      player.src = src + (src.indexOf('?') === -1 ? '?' : '&') + 'autoplay=1';
      player.title = thumb.getAttribute('aria-label') || '';
      player.allow = 'autoplay; fullscreen; picture-in-picture';
      player.allowFullscreen = true;
      player.referrerPolicy = 'strict-origin-when-cross-origin';
    } else {
      player = document.createElement('video');
      player.src = src;
      player.controls = true;
      player.autoplay = true;
      player.playsInline = true;
      var poster = thumb.getAttribute('data-video-poster');
      if (poster) player.poster = poster;
    }
    stopVideo();
    videoBox.appendChild(player);
    videoBox.hidden = false;
    if (galleryStage) galleryStage.hidden = true;
    document.querySelectorAll('.an-gal__thumb').forEach(function (b) { b.classList.remove('active', 'is-active'); });
    thumb.classList.add('is-playing');
  }

  document.querySelectorAll('[data-pdp-video]').forEach(function (thumb) {
    thumb.addEventListener('click', function () { playVideo(thumb); });
  });
  document.querySelectorAll('.an-gal__thumb.thumb-btn').forEach(function (thumb) {
    thumb.addEventListener('click', stopVideo);
  });

  // "N reviews" link under the title opens the Reviews tab, then scrolls to it.
  document.querySelectorAll('[data-pdp-open-tab]').forEach(function (link) {
    link.addEventListener('click', function (event) {
      var paneId = link.getAttribute('data-pdp-open-tab');
      var trigger = document.getElementById(paneId + '-btn');
      var pane = document.getElementById(paneId);
      if (!trigger || !pane || !window.bootstrap) return;
      event.preventDefault();
      var scrollToPane = function () { pane.scrollIntoView({ behavior: 'smooth', block: 'start' }); };
      if (trigger.classList.contains('active')) {
        scrollToPane();
      } else {
        trigger.addEventListener('shown.bs.tab', scrollToPane, { once: true });
        window.bootstrap.Tab.getOrCreateInstance(trigger).show();
      }
    });
  });
  if (window.location.hash === '#reviews') {
    var reviewsTab = document.getElementById('pdp-tab-reviews-btn');
    if (reviewsTab && window.bootstrap) window.bootstrap.Tab.getOrCreateInstance(reviewsTab).show();
  }

  // Zoom viewer opens on the image that is currently selected.
  var galleryModal = document.getElementById('pdpGalleryModal');
  if (galleryModal) {
    galleryModal.addEventListener('show.bs.modal', function () {
      var carouselEl = document.getElementById('pdpGalleryCarousel');
      if (!carouselEl || !window.bootstrap) return;
      var carousel = window.bootstrap.Carousel.getOrCreateInstance(carouselEl);
      var thumbs = Array.prototype.slice.call(document.querySelectorAll('.an-gal__thumb.thumb-btn'));
      var index = thumbs.findIndex(function (t) { return t.classList.contains('is-active'); });
      if (index > -1) carousel.to(index);
    });
  }

  // Share: the native share sheet when the browser has one, otherwise copy the link.
  document.addEventListener('click', function (event) {
    var btn = event.target.closest && event.target.closest('[data-pdp-share]');
    if (!btn) return;
    var data = { title: btn.getAttribute('data-title') || document.title, url: window.location.href.split('#')[0] };
    if (navigator.share) {
      navigator.share(data).catch(function () {});
    } else if (navigator.clipboard) {
      navigator.clipboard.writeText(data.url).then(function () {
        var label = btn.querySelector('span');
        if (!label) return;
        var original = label.textContent;
        label.textContent = btn.getAttribute('data-copied') || original;
        window.setTimeout(function () { label.textContent = original; }, 2000);
      });
    }
  });

  // Product rails (related / recently viewed): arrow buttons scroll the track by roughly two cards.
  document.querySelectorAll('.an-railsec').forEach(function (section) {
    var track = section.querySelector('[data-rail-track]');
    var prev = section.querySelector('[data-rail-scroll="prev"]');
    var next = section.querySelector('[data-rail-scroll="next"]');
    if (!track || !prev || !next) return;

    function update() {
      var max = track.scrollWidth - track.clientWidth - 1;
      prev.disabled = Math.abs(track.scrollLeft) <= 0;
      next.disabled = Math.abs(track.scrollLeft) >= max || max <= 0;
    }
    function scrollByDir(dir) {
      var item = track.querySelector('.an-rail__item');
      var step = (item ? item.getBoundingClientRect().width + 14 : 220) * 2;
      var rtl = document.documentElement.dir === 'rtl' ? -1 : 1;
      track.scrollBy({ left: dir * rtl * step, behavior: 'smooth' });
    }
    prev.addEventListener('click', function () { scrollByDir(-1); });
    next.addEventListener('click', function () { scrollByDir(1); });
    track.addEventListener('scroll', update, { passive: true });
    window.addEventListener('resize', update);
    update();
  });
})();
