(function () {
  'use strict';

  var csrfMeta = document.querySelector('meta[name="csrf-token"]');
  var csrfToken = csrfMeta ? csrfMeta.getAttribute('content') : '';
  var progressEl = document.getElementById('htmx-progress');
  var pageLoader = document.getElementById('jm-loader');
  var pendingGlobalProgress = 0;

  function hidePageLoader() {
    if (!pageLoader || pageLoader.classList.contains('is-done')) {
      return;
    }
    pageLoader.classList.add('is-done');
    window.setTimeout(function () {
      if (pageLoader) {
        pageLoader.setAttribute('hidden', '');
      }
    }, 450);
  }

  function triggeringElementHasIndicator(elt) {
    if (!elt) {
      return false;
    }
    if (elt.getAttribute && elt.getAttribute('hx-indicator')) {
      return true;
    }
    return !!elt.closest('[hx-indicator]');
  }

  function showGlobalProgress() {
    if (!progressEl) {
      return;
    }
    progressEl.hidden = false;
    progressEl.setAttribute('aria-hidden', 'false');
    progressEl.classList.add('is-active');
  }

  function hideGlobalProgress() {
    if (!progressEl || pendingGlobalProgress > 0) {
      return;
    }
    progressEl.classList.remove('is-active');
    progressEl.hidden = true;
    progressEl.setAttribute('aria-hidden', 'true');
  }

  function showHtmxToast() {
    var root = document.getElementById('htmx-toast-root');
    if (!root) {
      return;
    }
    root.hidden = false;
    root.innerHTML =
      '<div class="htmx-toast" role="alert">' +
      '<span class="htmx-toast__message">Something went wrong, please try again.</span>' +
      '<button type="button" class="htmx-toast__close btn-ghost" aria-label="Dismiss">&times;</button>' +
      '</div>';
    var closeBtn = root.querySelector('.htmx-toast__close');
    if (closeBtn) {
      closeBtn.addEventListener('click', function () {
        root.hidden = true;
        root.innerHTML = '';
      });
    }
    window.setTimeout(function () {
      if (!root.hidden) {
        root.hidden = true;
        root.innerHTML = '';
      }
    }, 6000);
  }

  document.body.addEventListener('htmx:configRequest', function (event) {
    if (csrfToken) {
      event.detail.headers['X-CSRFToken'] = csrfToken;
    }
  });

  document.body.addEventListener('htmx:beforeRequest', function (event) {
    if (triggeringElementHasIndicator(event.detail.elt)) {
      return;
    }
    pendingGlobalProgress += 1;
    showGlobalProgress();
  });

  document.body.addEventListener('htmx:afterRequest', function (event) {
    if (triggeringElementHasIndicator(event.detail.elt)) {
      return;
    }
    pendingGlobalProgress = Math.max(0, pendingGlobalProgress - 1);
    hideGlobalProgress();
  });

  document.body.addEventListener('htmx:responseError', function (event) {
    console.error('[HTMX] responseError', event.detail);
    showHtmxToast();
  });

  document.body.addEventListener('htmx:sendError', function (event) {
    console.error('[HTMX] sendError', event.detail);
    showHtmxToast();
  });

  window.addEventListener('load', function () {
    window.setTimeout(hidePageLoader, 320);
  });
  // Fallback if load already fired or assets cached
  if (document.readyState === 'complete') {
    window.setTimeout(hidePageLoader, 320);
  } else {
    document.addEventListener('DOMContentLoaded', function () {
      window.setTimeout(function () {
        if (document.readyState === 'complete') {
          hidePageLoader();
        }
      }, 1200);
    });
  }

  function loadCartDrawerIfNeeded() {
    var body = document.getElementById('cart-drawer-body');
    if (!body || body.dataset.drawerHydrated === 'true' || !window.htmx) {
      return;
    }
    var url = body.getAttribute('hx-get');
    if (!url) {
      return;
    }
    htmx.ajax('GET', url, { target: '#cart-drawer-body', swap: 'innerHTML' });
    body.dataset.drawerHydrated = 'true';
  }

  var cartDrawerScroll = 0;
  document.body.addEventListener('htmx:beforeSwap', function (e) {
    var s = e.detail.target && e.detail.target.id === 'cart-drawer-body' && e.detail.target.querySelector('.cart-drawer-scroll');
    if (s) cartDrawerScroll = s.scrollTop;
  });

  var cartOffcanvas = document.getElementById('cartOffcanvas');
  if (cartOffcanvas) {
    cartOffcanvas.addEventListener('shown.bs.offcanvas', function () {
      loadCartDrawerIfNeeded();
    });
  }

  document.body.addEventListener('htmx:afterSwap', function (event) {
    if (event.detail.target && event.detail.target.id === 'cart-drawer-body') {
      event.detail.target.dataset.drawerHydrated = 'true';
      var s = event.detail.target.querySelector('.cart-drawer-scroll');
      if (s) s.scrollTop = cartDrawerScroll;
    }
    if (event.detail.target && event.detail.target.id === 'search-suggestions') {
      initSearchSuggestionsKeyboard();
      updateSearchDropdownState();
    }
  });

  function updateSearchDropdownState() {
    var input = document.getElementById('site-search-input');
    var panel = document.getElementById('search-suggestions-dropdown');
    var results = document.getElementById('search-suggestions');
    if (!input || !panel || !results) {
      return;
    }
    var isOpen = results.innerHTML.trim().length > 0 || panel.querySelector('.htmx-request');
    input.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
  }

  function closeSearchSuggestions() {
    var input = document.getElementById('site-search-input');
    var results = document.getElementById('search-suggestions');
    if (!input || !results) {
      return;
    }
    results.innerHTML = '';
    input.setAttribute('aria-expanded', 'false');
    input.focus();
  }

  function initSearchSuggestionsKeyboard() {
    var input = document.getElementById('site-search-input');
    var results = document.getElementById('search-suggestions');
    if (!input || !results) {
      return;
    }
    var links = results.querySelectorAll('.search-suggestion-link');
    links.forEach(function (link, index) {
      link.setAttribute('data-suggestion-index', String(index));
    });
    if (links.length) {
      input.dataset.activeSuggestion = '0';
      links[0].classList.add('is-active');
    } else {
      delete input.dataset.activeSuggestion;
    }
  }

  function setActiveSearchSuggestion(input, links, index) {
    links.forEach(function (link) { link.classList.remove('is-active'); });
    if (index < 0 || index >= links.length) {
      delete input.dataset.activeSuggestion;
      return;
    }
    input.dataset.activeSuggestion = String(index);
    links[index].classList.add('is-active');
    links[index].scrollIntoView({ block: 'nearest' });
  }

  var searchInput = document.getElementById('site-search-input');
  if (searchInput) {
    searchInput.addEventListener('keydown', function (event) {
      var results = document.getElementById('search-suggestions');
      if (!results) {
        return;
      }
      var links = results.querySelectorAll('.search-suggestion-link');
      var activeIndex = parseInt(searchInput.dataset.activeSuggestion || '-1', 10);

      if (event.key === 'Escape') {
        event.preventDefault();
        closeSearchSuggestions();
        return;
      }

      if (!links.length) {
        return;
      }

      if (event.key === 'ArrowDown') {
        event.preventDefault();
        var next = activeIndex < links.length - 1 ? activeIndex + 1 : 0;
        setActiveSearchSuggestion(searchInput, links, next);
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        var prev = activeIndex > 0 ? activeIndex - 1 : links.length - 1;
        setActiveSearchSuggestion(searchInput, links, prev);
      } else if (event.key === 'Enter' && activeIndex >= 0 && links[activeIndex]) {
        event.preventDefault();
        window.location.href = links[activeIndex].href;
      }
    });

    searchInput.addEventListener('input', function () {
      if (!searchInput.value.trim()) {
        closeSearchSuggestions();
      }
    });

    searchInput.addEventListener('blur', function () {
      window.setTimeout(function () {
        var results = document.getElementById('search-suggestions');
        if (!results || document.activeElement === searchInput) {
          return;
        }
        if (!results.contains(document.activeElement)) {
          results.innerHTML = '';
          searchInput.setAttribute('aria-expanded', 'false');
        }
      }, 150);
    });
  }

  document.body.addEventListener('htmx:beforeRequest', function (event) {
    if (event.detail.elt && event.detail.elt.id === 'site-search-input') {
      var results = document.getElementById('search-suggestions');
      if (results) {
        results.innerHTML = '';
      }
      updateSearchDropdownState();
    }
  });

  document.body.addEventListener('htmx:afterRequest', function (event) {
    if (event.detail.elt && event.detail.elt.id === 'site-search-input') {
      updateSearchDropdownState();
    }
  });

  function updatePlpSidebarScroll() {
    // Disabled to prevent scroll glitching: max-height is handled purely via CSS calc()
    /*
    var sidebar = document.querySelector('.plp-filters-desktop');
    if (!sidebar) return;
    var rect = sidebar.getBoundingClientRect();
    var availableHeight = window.innerHeight - rect.top - 24;
    sidebar.style.maxHeight = Math.max(300, availableHeight) + 'px';
    */
  }

  // window.addEventListener('scroll', updatePlpSidebarScroll, { passive: true });
  // window.addEventListener('resize', updatePlpSidebarScroll, { passive: true });
  // document.addEventListener('DOMContentLoaded', updatePlpSidebarScroll);
  // updatePlpSidebarScroll();

  function reinitPageScripts() {
    // updatePlpSidebarScroll();
    document.querySelectorAll('.thumb-btn').forEach(function (btn) {
      if (btn.dataset.boundThumb) return;
      btn.dataset.boundThumb = '1';
      btn.addEventListener('click', function () {
        var main = document.getElementById('main-pdp-image');
        if (main) main.src = this.getAttribute('data-full');
        document.querySelectorAll('.thumb-btn').forEach(function (b) {
          b.classList.remove('active', 'is-active');
        });
        this.classList.add('active', 'is-active');
      });
    });
  }

  function applyDocumentLocale(detail) {
    if (!detail || !detail.lang) {
      return;
    }
    document.documentElement.lang = detail.lang;
    document.documentElement.dir = detail.dir || 'ltr';
    var rtlHref = document.body.getAttribute('data-rtl-stylesheet');
    var rtlLink = document.getElementById('rtl-stylesheet');
    if (detail.dir === 'rtl') {
      if (!rtlLink && rtlHref) {
        rtlLink = document.createElement('link');
        rtlLink.id = 'rtl-stylesheet';
        rtlLink.rel = 'stylesheet';
        rtlLink.href = rtlHref;
        document.head.appendChild(rtlLink);
      }
    } else if (rtlLink) {
      rtlLink.remove();
    }
  }

  document.body.addEventListener('preferencesUpdated', function (event) {
    applyDocumentLocale(event.detail);
  });

  document.body.addEventListener('htmx:beforeRequest', function (event) {
    if (event.detail.elt && event.detail.elt.classList.contains('preference-switcher')) {
      sessionStorage.setItem('annoorScrollY', String(window.scrollY));
    }
  });

  document.body.addEventListener('htmx:afterSettle', function (event) {
    if (event.detail.target && event.detail.target.id === 'annoor-app-shell') {
      var saved = sessionStorage.getItem('annoorScrollY');
      if (saved !== null) {
        window.scrollTo(0, parseInt(saved, 10));
        sessionStorage.removeItem('annoorScrollY');
      }
      reinitPageScripts();
    }
    if (event.detail.target && event.detail.target.id === 'product-grid') {
      var toolbar = document.querySelector('.an-plp-toolbar') || event.detail.target;
      var headerOffset = 120;
      var elementPosition = toolbar.getBoundingClientRect().top + window.scrollY;
      var offsetPosition = Math.max(0, elementPosition - headerOffset);
      if (window.scrollY > offsetPosition) {
        window.scrollTo({ top: offsetPosition, behavior: 'smooth' });
      }
      reinitPageScripts();
    }
  });

  reinitPageScripts();


  /* Mobile search sheet: the header search bar opens a full-screen search with live suggestions. */
  (function initMobileSearch() {
    var openBtn = document.getElementById('mobile-search-open');
    var overlay = document.getElementById('mobile-search-overlay');
    var input = document.getElementById('mobile-search-input');
    var clearBtn = document.getElementById('mobile-search-clear');
    var results = document.getElementById('mobile-search-results');
    if (!overlay || !openBtn || !input) return;

    function openSearch() {
      overlay.classList.add('is-open');
      overlay.setAttribute('aria-hidden', 'false');
      document.body.classList.add('mobile-search-open');
      openBtn.setAttribute('aria-expanded', 'true');
      window.setTimeout(function () { input.focus({ preventScroll: true }); }, 120);
    }

    function closeSearch() {
      overlay.classList.remove('is-open');
      overlay.setAttribute('aria-hidden', 'true');
      document.body.classList.remove('mobile-search-open');
      openBtn.setAttribute('aria-expanded', 'false');
      input.blur();
    }

    function syncClearButton() {
      if (clearBtn) clearBtn.hidden = !input.value.trim();
    }

    openBtn.addEventListener('click', openSearch);
    overlay.querySelectorAll('[data-search-dismiss]').forEach(function (el) {
      el.addEventListener('click', closeSearch);
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && overlay.classList.contains('is-open')) closeSearch();
    });
    input.addEventListener('input', function () {
      syncClearButton();
      if (!input.value.trim() && results) results.innerHTML = '';
    });
    if (clearBtn) {
      clearBtn.addEventListener('click', function () {
        input.value = '';
        if (results) results.innerHTML = '';
        syncClearButton();
        input.focus({ preventScroll: true });
      });
    }
    document.body.addEventListener('htmx:afterSwap', function (event) {
      if (event.detail.target && event.detail.target.id === 'mobile-search-results') syncClearButton();
    });
  })();

  document.querySelectorAll('.product-rail-scroll, .chip-scroll').forEach(function (rail) {
    var isDown = false;
    var startX;
    var scrollLeft;
    rail.addEventListener('mousedown', function (e) {
      isDown = true;
      startX = e.pageX - rail.offsetLeft;
      scrollLeft = rail.scrollLeft;
      rail.style.cursor = 'grabbing';
    });
    rail.addEventListener('mouseleave', function () { isDown = false; rail.style.cursor = ''; });
    rail.addEventListener('mouseup', function () { isDown = false; rail.style.cursor = ''; });
    rail.addEventListener('mousemove', function (e) {
      if (!isDown) return;
      e.preventDefault();
      var x = e.pageX - rail.offsetLeft;
      rail.scrollLeft = scrollLeft - (x - startX) * 1.5;
    });
  });
})();

/* Wishlist state, add-to-cart sheet, search category */
(function () {
  'use strict';

  function setWishFilled(svg, filled) {
    if (!svg) return;
    svg.setAttribute('fill', filled ? 'currentColor' : 'none');
  }

  function syncWishlistChrome(detail) {
    var added = !!(detail && detail.added);
    var productId = detail && detail.product_id != null ? String(detail.product_id) : '';
    if (!productId) return;

    document.querySelectorAll('.an-card__wish').forEach(function (btn) {
      var form = btn.closest('form');
      var input = form ? form.querySelector('input[name="product_id"]') : null;
      if (!input || String(input.value) !== productId) return;
      btn.classList.toggle('is-active', added);
      btn.setAttribute('aria-pressed', added ? 'true' : 'false');
      setWishFilled(btn.querySelector('svg'), added);
    });

    document.querySelectorAll('[data-jm-wish-btn]').forEach(function (btn) {
      if (String(btn.getAttribute('data-product-id') || '') !== productId) return;
      btn.classList.toggle('is-active', added);
      btn.setAttribute('aria-pressed', added ? 'true' : 'false');
      setWishFilled(btn.querySelector('svg'), added);
    });
  }

  document.addEventListener('click', function (event) {
    var atcBtn = event.target.closest('[data-jm-add-to-cart]');
    if (atcBtn) {
      event.preventDefault();
      event.stopPropagation();
      var card = atcBtn.closest('.an-card');
      if (card) openAddToCartModal(card);
    }
  });

  window.handleAtcQtyChange = function (delta) {
    var qtyInput = document.getElementById('jm-atc-qty');
    if (!qtyInput) return;
    var maxStock = parseInt(qtyInput.getAttribute('data-max-stock'), 10);
    var currQty = parseInt(qtyInput.value, 10) || 1;
    var errorMsg = document.getElementById('jm-atc-stock-error-msg');

    if (delta > 0 && !isNaN(maxStock) && currQty >= maxStock) {
      if (errorMsg) {
        errorMsg.textContent = maxStock <= 0 ? 'Out of stock' : 'Only ' + maxStock + ' items available in stock.';
        errorMsg.classList.remove('d-none');
      }
      return;
    }

    var newQty = currQty + delta;
    if (newQty < 1) newQty = 1;
    qtyInput.value = newQty;

    if (errorMsg) {
      errorMsg.classList.add('d-none');
      errorMsg.textContent = '';
    }
  };

  function updateAtcState(pid, vid, card) {
    if (!pid) return;
    var itemKey = vid ? (pid + '_' + vid) : pid;
    var inCart = false;
    if (window.jmCartItemKeys && window.jmCartItemKeys.size > 0) {
      inCart = window.jmCartItemKeys.has(itemKey);
    } else if (card) {
      inCart = card.dataset.inCart === 'true';
    }
    var isOut = card ? (card.dataset.isOutOfStock === 'true') : false;
    var checkedRadio = document.querySelector('.atc-variant-radio:checked');
    var stockEl = document.getElementById('jm-atc-stock');
    var qtyInput = document.getElementById('jm-atc-qty');
    var errorMsg = document.getElementById('jm-atc-stock-error-msg');
    
    if (checkedRadio && checkedRadio.dataset.stock !== undefined && checkedRadio.dataset.stock !== '') {
      var st = parseInt(checkedRadio.dataset.stock, 10);
      var th = parseInt(checkedRadio.dataset.thresh || '5', 10);
      isOut = st <= 0;
      if (qtyInput) {
        qtyInput.setAttribute('data-max-stock', String(st));
        if (parseInt(qtyInput.value, 10) > st && st > 0) {
          qtyInput.value = String(st);
        }
      }
      if (errorMsg) {
        errorMsg.textContent = '';
        errorMsg.classList.add('d-none');
      }
      if (stockEl) {
        if (isOut) {
          stockEl.textContent = 'Out of Stock';
          stockEl.className = 'an-atc__stock is-out';
        } else if (st <= th) {
          stockEl.textContent = 'Only ' + st + ' left';
          stockEl.className = 'an-atc__stock is-low';
        } else {
          stockEl.innerHTML = 'In Stock';
          stockEl.className = 'an-atc__stock is-in';
        }
      }
    }
    
    var atcCartForm = document.getElementById('jm-atc-cart');
    var atcViewCart = document.getElementById('jm-atc-view-cart');
    var atcAddBtn = document.getElementById('jm-atc-add-btn');
    var qtyGroup = document.getElementById('jm-atc-qty-group');

    if (atcCartForm && atcViewCart) {
      if (inCart) {
        atcCartForm.classList.add('d-none');
        atcViewCart.classList.remove('d-none');
      } else {
        atcCartForm.classList.remove('d-none');
        atcViewCart.classList.add('d-none');
      }
    }
    if (qtyGroup) qtyGroup.classList.toggle('is-disabled', isOut);
    if (atcAddBtn) {
      if (isOut) {
        atcAddBtn.type = 'button';
        atcAddBtn.disabled = true;
        atcAddBtn.classList.add('disabled');
        atcAddBtn.textContent = 'Sold out';
      } else {
        atcAddBtn.type = 'submit';
        atcAddBtn.disabled = false;
        atcAddBtn.classList.remove('disabled');
        atcAddBtn.textContent = 'Add';
      }
    }
    
  }

  function openAddToCartModal(card) {
    var modalEl = document.getElementById('jmAddToCartModal');
    if (!modalEl || !window.bootstrap) return;

    var variantsData = [];
    try {
      if (card.dataset.productVariants) {
        variantsData = JSON.parse(card.dataset.productVariants);
      }
    } catch (e) { }

    if (variantsData.length <= 1) {
      var selectedVid = variantsData.length === 1 ? String(variantsData[0].id) : (card.dataset.variantId || '');
      var form = document.getElementById('jm-atc-cart');
      if (form && window.htmx) {
        var pidInput = document.getElementById('jm-atc-product-id');
        var vidInput = document.getElementById('jm-atc-variant-id');
        var qtyInput = document.getElementById('jm-atc-qty');
        
        if (pidInput) pidInput.value = card.dataset.productId || '';
        if (vidInput) vidInput.value = selectedVid;
        if (qtyInput) qtyInput.value = '1';
        
        htmx.trigger(form, 'submit');
      }
      return;
    }

    var title = document.getElementById('jmAddToCartTitle');
    var pName = document.getElementById('jm-atc-product-name');
    var price = document.getElementById('jm-atc-price');
    var mrp = document.getElementById('jm-atc-mrp');
    var discount = document.getElementById('jm-atc-discount');
    var stock = document.getElementById('jm-atc-stock');
    var selVariantName = document.getElementById('jm-atc-selected-variant-name');
    
    var productId = document.getElementById('jm-atc-product-id');
    var variantId = document.getElementById('jm-atc-variant-id');
    var isOut = card.dataset.isOutOfStock === 'true';

    var qtyInput = document.getElementById('jm-atc-qty');
    var errorMsg = document.getElementById('jm-atc-stock-error-msg');
    
    if (qtyInput) {
      qtyInput.value = '1';
      qtyInput.setAttribute('data-max-stock', card.dataset.stockQuantity || '0');
    }
    if (errorMsg) {
      errorMsg.textContent = '';
      errorMsg.classList.add('d-none');
    }

    if (pName) pName.textContent = card.dataset.productName || '';
    if (price) price.textContent = card.dataset.productPrice || '';
    if (mrp) mrp.classList.add('d-none');
    if (discount) discount.classList.add('d-none');
    if (selVariantName) selVariantName.hidden = true;
    
    if (stock) {
      stock.innerHTML = card.dataset.productStock || '';
      var cardStockEl = card.querySelector('.an-card__stock');
      if (cardStockEl && cardStockEl.classList.contains('is-low')) {
        stock.className = 'an-atc__stock is-low';
      } else if (isOut || (cardStockEl && cardStockEl.classList.contains('is-out'))) {
        stock.className = 'an-atc__stock is-out';
      } else {
        stock.className = 'an-atc__stock is-in';
      }
    }
    if (productId) productId.value = card.dataset.productId || '';

    if (modalEl.dataset.cartItemKeys !== undefined && !window.jmCartItemKeys) {
      window.jmCartItemKeys = new Set(modalEl.dataset.cartItemKeys.split(',').filter(Boolean));
    }
    if (!window.jmCartItemKeys) window.jmCartItemKeys = new Set();

    var variantsWrap = document.getElementById('jm-atc-variants-wrap');
    var variantsGroup = document.getElementById('jm-atc-variants-group');

    var selectedVid = card.dataset.variantId || '';

    if (variantsWrap && variantsGroup) {
      if (!variantsData || !variantsData.length) {
        variantsWrap.classList.add('d-none');
        variantsGroup.innerHTML = '';
        if (title) title.textContent = 'Select quantity';
        if (variantId) variantId.value = selectedVid;
        updateAtcState(productId ? productId.value : '', selectedVid, card);
      } else {
        variantsWrap.classList.remove('d-none');
        variantsGroup.innerHTML = '';
        if (title) title.textContent = 'Select variant';

        if (!selectedVid && variantsData.length > 0) {
          selectedVid = String(variantsData[0].id);
        }

        variantsData.forEach(function (v) {
          var vidStr = String(v.id);
          var isOutVariant = v.stock <= 0;
          var inputId = 'atc_variant_' + vidStr;

          var radio = document.createElement('input');
          radio.type = 'radio';
          radio.className = 'an-atc__radio atc-variant-radio';
          radio.name = 'atc_variant_option';
          radio.id = inputId;
          radio.value = vidStr;
          radio.autocomplete = 'off';
          radio.dataset.price = v.price || '';
          radio.dataset.mrp = v.mrp || '';
          radio.dataset.discount = v.discount || '0';
          radio.dataset.stock = String(v.stock !== undefined ? v.stock : 0);
          radio.dataset.thresh = String(v.thresh !== undefined ? v.thresh : 5);
          if (vidStr === selectedVid) {
            radio.checked = true;
          }

          var label = document.createElement('label');
          label.className = 'an-atc__opt' + (isOutVariant ? ' is-oos' : '');
          label.setAttribute('for', inputId);
          
          var curSymbol = '';
          if (card.dataset.productPrice) {
            var match = card.dataset.productPrice.match(/^[^\d.,]+/);
            if (match) curSymbol = match[0].trim() + ' ';
          }
          var formattedPrice = curSymbol + parseFloat(v.price || 0).toFixed(2).replace(/\.00$/, '');
          var formattedMrp = v.mrp ? (curSymbol + parseFloat(v.mrp).toFixed(2).replace(/\.00$/, '')) : '';

          var optName = document.createElement('strong');
          optName.textContent = v.name;
          var optPrice = document.createElement('span');
          optPrice.className = 'an-atc__opt-price';
          optPrice.textContent = formattedPrice;
          if (formattedMrp) {
            var optMrp = document.createElement('s');
            optMrp.textContent = formattedMrp;
            optPrice.appendChild(optMrp);
          }
          label.appendChild(optName);
          if (parseInt(v.discount) > 0) {
            var optOff = document.createElement('em');
            optOff.textContent = v.discount + '% OFF';
            label.appendChild(optOff);
          }
          label.appendChild(optPrice);
          if (isOutVariant) {
            var optOut = document.createElement('small');
            optOut.textContent = 'Out of stock';
            label.appendChild(optOut);
          }

          radio.addEventListener('change', function () {
            if (variantId) variantId.value = this.value;
            if (selVariantName) {
              selVariantName.hidden = false;
              selVariantName.textContent = 'Quantity: ' + v.name;
            }
            if (price) {
              price.textContent = curSymbol + parseFloat(this.dataset.price).toFixed(2).replace(/\.00$/, '');
            }
            if (mrp && this.dataset.mrp) {
              mrp.textContent = curSymbol + parseFloat(this.dataset.mrp).toFixed(2).replace(/\.00$/, '');
              mrp.classList.remove('d-none');
            } else if (mrp) {
              mrp.classList.add('d-none');
            }
            if (discount && parseInt(this.dataset.discount) > 0) {
              discount.textContent = this.dataset.discount + '% OFF';
              discount.classList.remove('d-none');
            } else if (discount) {
              discount.classList.add('d-none');
            }
            
            variantsGroup.querySelectorAll('label').forEach(l => l.classList.remove('is-selected'));
            label.classList.add('is-selected');
            
            updateAtcState(productId ? productId.value : '', this.value, null);
          });

          variantsGroup.appendChild(radio);
          variantsGroup.appendChild(label);
        });

        var checked = variantsGroup.querySelector('.atc-variant-radio:checked');
        var initVid = checked ? checked.value : selectedVid;
        if (variantId) variantId.value = initVid;
        
        // trigger change event to style the initially checked radio
        if (checked) {
          checked.dispatchEvent(new Event('change'));
        }
      }
    } else {
      if (variantId) variantId.value = selectedVid;
      if (title) title.textContent = 'Select quantity';
      updateAtcState(productId ? productId.value : '', selectedVid, card);
    }

    bootstrap.Modal.getOrCreateInstance(modalEl).show();
  }

  document.addEventListener('DOMContentLoaded', function () {
  });

  document.body.addEventListener('wishlistUpdated', function (event) {
    var detail = event.detail || {};
    syncWishlistChrome(detail);

    if (detail.added === false && window.location.pathname.indexOf('/wishlist') !== -1) {
      var productId = detail.product_id;
      if (productId) {
        document.querySelectorAll('.an-card__wish').forEach(function (btn) {
          var form = btn.closest('form');
          var input = form ? form.querySelector('input[name="product_id"]') : null;
          if (input && String(input.value) === String(productId)) {
            var gridItem = btn.closest('.product-grid-item');
            if (gridItem) {
              gridItem.style.transition = 'opacity 0.3s ease';
              gridItem.style.opacity = '0';
              setTimeout(function () {
                gridItem.remove();
                var gridInner = document.querySelector('.product-grid-inner');
                if (gridInner && gridInner.children.length === 0) {
                  window.location.reload();
                }
              }, 300);
            }
          }
        });
      }
    }
  });

  function isCardFullyInCart(card, defaultInCart) {
    if (!window.jmCartItemKeys || window.jmCartItemKeys.size === 0) return defaultInCart;
    var pid = card.dataset.productId ? String(card.dataset.productId) : '';
    if (!pid) return defaultInCart;

    var variantsData = [];
    try {
      if (card.dataset.productVariants) {
        variantsData = JSON.parse(card.dataset.productVariants);
      }
    } catch (e) {}

    if (variantsData && variantsData.length > 0) {
      for (var i = 0; i < variantsData.length; i++) {
        var v = variantsData[i];
        if (v && v.stock > 0 && !window.jmCartItemKeys.has(pid + '_' + String(v.id))) {
          return false;
        }
      }
      return true;
    }
    return window.jmCartItemKeys.has(pid) ? true : defaultInCart;
  }

  function setProductCardCartState(productId, inCart) {
    document.querySelectorAll('.an-card[data-product-id="' + productId + '"]').forEach(function (card) {
      var fullyInCart = isCardFullyInCart(card, inCart);
      card.dataset.inCart = fullyInCart ? 'true' : 'false';
      var form = card.querySelector('.an-card__cta');
      var viewCartLink = card.querySelector('.jm-dynamic-view-cart');

      if (fullyInCart) {
        if (form && !form.classList.contains('d-none')) {
          var newLink = document.createElement('a');
          var cartUrl = '/cart/';
          var existingLink = document.querySelector('a[href*="/cart/"]');
          if (existingLink) cartUrl = existingLink.getAttribute('href');

          newLink.href = cartUrl;
          newLink.className = 'btn btn-outline-annoor an-card__atc an-card__atc--in-cart mt-auto jm-dynamic-view-cart';
          newLink.innerHTML = '<span>View Cart</span>';

          form.classList.add('d-none');
          if (viewCartLink) viewCartLink.replaceWith(newLink);
          else form.parentNode.insertBefore(newLink, form.nextSibling);
        }
      } else {
        if (viewCartLink) viewCartLink.remove();
        if (form) form.classList.remove('d-none');
      }
    });
  }

  document.body.addEventListener('cartItemAdded', function (event) {
    var pid = (event.detail && event.detail.product_id) ? String(event.detail.product_id) : '';
    var vid = (event.detail && event.detail.variant_id) ? String(event.detail.variant_id) : '';
    if (pid) {
      if (!window.jmCartItemKeys) {
        var modalEl = document.getElementById('jmAddToCartModal');
        if (modalEl && modalEl.dataset.cartItemKeys !== undefined) {
          window.jmCartItemKeys = new Set(modalEl.dataset.cartItemKeys.split(',').filter(Boolean));
        } else {
          window.jmCartItemKeys = new Set();
        }
      }
      window.jmCartItemKeys.add(vid ? (pid + '_' + vid) : pid);
      setProductCardCartState(pid, true);
    }
    lastSync = 0;
    syncCartStatus();
  });

  document.body.addEventListener('cartItemRemoved', function (event) {
    var pid = (event.detail && event.detail.product_id) ? String(event.detail.product_id) : '';
    var vid = (event.detail && event.detail.variant_id) ? String(event.detail.variant_id) : '';
    if (pid) {
      if (window.jmCartItemKeys) {
        window.jmCartItemKeys.delete(vid ? (pid + '_' + vid) : pid);
      }
      setProductCardCartState(pid, false);
    }
    lastSync = 0;
    syncCartStatus();
  });

  var lastSync = 0;
  function syncCartStatus() {
    if (Date.now() - lastSync < 300) return;
    lastSync = Date.now();

    fetch('/cart/status/', { headers: { 'X-Requested-With': 'XMLHttpRequest' }, cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data || !Array.isArray(data.cart_product_ids)) return;
        var cartSet = new Set(data.cart_product_ids.map(String));
        if (Array.isArray(data.cart_item_keys)) {
          window.jmCartItemKeys = new Set(data.cart_item_keys.map(String));
        }
        document.querySelectorAll('.an-card').forEach(function (card) {
          if (card.dataset.productId) setProductCardCartState(String(card.dataset.productId), cartSet.has(String(card.dataset.productId)));
        });

        var badge = document.getElementById('cart-count-badge');
        if (badge && data.cart_count !== undefined) {
          badge.innerHTML = data.cart_count > 0 ? '<span class="badge-count">' + data.cart_count + '</span>' : '';
        }

        var pdpForm = document.getElementById('buy-form');
        if (pdpForm) {
          var pid = (pdpForm.querySelector('input[name="product_id"]') || {}).value;
          var vid = (pdpForm.querySelector('input[name="variant_id"]') || {}).value;
          if (pid) {
            var itemKey = vid ? (pid + '_' + vid) : pid;
            var inPdp = Array.isArray(data.cart_item_keys) ? data.cart_item_keys.indexOf(itemKey) !== -1 : cartSet.has(pid);
            var addGrp = document.getElementById('pdp-add-to-cart-group');
            var viewGrp = document.getElementById('pdp-view-cart-group');
            var stickyAdd = document.getElementById('sticky-buy-form');
            var stickyView = document.getElementById('pdp-sticky-view-cart-btn');
            if (addGrp) addGrp.classList.toggle('d-none', inPdp);
            if (viewGrp) viewGrp.classList.toggle('d-none', !inPdp);
            if (stickyAdd) stickyAdd.classList.toggle('d-none', inPdp);
            if (stickyView) stickyView.classList.toggle('d-none', !inPdp);
          }
        }
      }).catch(function () { });
  }

  window.addEventListener('pageshow', function (e) {
    syncCartStatus();
    var isBackForward = e.persisted ||
      (window.performance && window.performance.getEntriesByType && window.performance.getEntriesByType('navigation').length > 0 && window.performance.getEntriesByType('navigation')[0].type === 'back_forward') ||
      (window.performance && window.performance.navigation && window.performance.navigation.type === 2);
    if (isBackForward) {
      window.location.reload();
    }
  });
  window.addEventListener('focus', syncCartStatus);
  document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'visible') syncCartStatus(); });
})();
