/* Product listing page behaviour: sort / layout / chip controls drive the one filter form (HTMX), brand search. */
(function () {
  'use strict';

  var FORM_ID = 'plp-filter-form';

  function getForm() {
    return document.getElementById(FORM_ID);
  }
function updateClearButtons() {
  var form = getForm();
  if (!form) return;

  var hasActiveFilter = Array.prototype.some.call(form.elements, function (el) {
    if (!el.name || el.type === 'hidden' ||
        ['sort', 'view', 'category', 'subcategory'].indexOf(el.name) !== -1) {
      return false;
    }

    if (el.type === 'checkbox') return el.checked;
    if (el.type === 'radio') return el.checked && el.value !== '';

    return el.value.trim() !== '';
  });

  var filterClearBtn = document.querySelector(
    '#plp-filter-form [data-plp-clear]'
  );

  if (filterClearBtn) {
    filterClearBtn.disabled = !hasActiveFilter;
  }
}


  function submitForm() {
    var form = getForm();
    if (!form) return;
    if (window.htmx) {
      window.htmx.trigger(form, 'submit');
    } else {
      form.submit();
    }
  }

  function setField(name, value) {
    var form = getForm();
    var field = form && form.elements[name];
    if (field && field.type === 'hidden') field.value = value;
  }

  function fieldsNamed(form, name) {
    return Array.prototype.filter.call(form.elements, function (el) { return el.name === name; });
  }

  // Clears a field the way the shopper would: untick one option, select "any", or empty a text/number box.
  function clearField(form, name, value) {
    fieldsNamed(form, name).forEach(function (el) {
      if (el.type === 'checkbox') {
        if (!value || el.value === value) el.checked = false;
      } else if (el.type === 'radio') {
        el.checked = el.value === '';
      } else {
        el.value = '';
      }
    });
  }

  document.addEventListener('change', function (event) {
    var target = event.target;
    if (target && target.matches && target.matches('[data-plp-sort]')) {
      setField('sort', target.value);
      submitForm();
    }
  });

  document.addEventListener('click', function (event) {
    var form = getForm();
    if (!form || !event.target.closest) return;

    var viewBtn = event.target.closest('[data-plp-view]');
    if (viewBtn) {
      setField('view', viewBtn.getAttribute('data-plp-view'));
      submitForm();
      return;
    }

    var removeBtn = event.target.closest('[data-plp-remove]');
    if (removeBtn) {
      var value = removeBtn.getAttribute('data-value');
      removeBtn.getAttribute('data-plp-remove').split(' ').forEach(function (name) {
        clearField(form, name, value);
      });
      submitForm();
      return;
    }

    if (event.target.closest('[data-plp-clear]')) {
      Array.prototype.forEach.call(form.elements, function (el) {
        if (!el.name || el.name === 'sort' || el.name === 'view' || el.name === 'category' || el.name === 'subcategory') return;
        clearField(form, el.name, '');
      });
      updateClearButtons();
      submitForm();
    }
  });

  // Client-side "search brands" box: hides non-matching options without a request.
  function filterBrands(input) {
    var query = input.value.trim().toLowerCase();
    var list = document.getElementById('plp-brand-list');
    if (!list) return;
    list.querySelectorAll('[data-plp-brand-name]').forEach(function (label) {
      label.hidden = query !== '' && label.getAttribute('data-plp-brand-name').indexOf(query) === -1;
    });
  }

  document.addEventListener('input', function (event) {
    if (event.target.matches && event.target.matches('[data-plp-brand-search]')) filterBrands(event.target);
  });

  // The brand list is refreshed by HTMX; keep the search box applied to the new options.
  document.body.addEventListener('htmx:afterSwap', function () {
    var input = document.querySelector('[data-plp-brand-search]');
    if (input && input.value) filterBrands(input);
  });

  // Back/forward: htmx restores a DOM snapshot that does not carry ticked boxes, so re-apply the URL.
  document.body.addEventListener('htmx:historyRestore', function () {
    var form = getForm();
    if (!form) return;
    var params = new URLSearchParams(window.location.search);
    Array.prototype.forEach.call(form.elements, function (el) {
      if (!el.name) return;
      var values = params.getAll(el.name);
      if (el.type === 'checkbox' || el.type === 'radio') {
        el.checked = values.indexOf(el.value) !== -1 || (el.type === 'radio' && el.value === '' && values.length === 0);
      } else if (el.name === 'sort' || el.name === 'view') {
        if (values.length) el.value = values[0];
      } else {
        el.value = values.length ? values[0] : '';
      }
    });
  });
  document.addEventListener('input', function (event) {
  if (event.target.closest && event.target.closest('#plp-filter-form')) {
    updateClearButtons();
  }
});

document.addEventListener('change', function (event) {
  if (event.target.closest && event.target.closest('#plp-filter-form')) {
    updateClearButtons();
  }
});
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', updateClearButtons);
} else {
  updateClearButtons();
}
document.body.addEventListener('htmx:load', updateClearButtons);
document.body.addEventListener('htmx:afterSettle', updateClearButtons);
document.body.addEventListener('htmx:historyRestore', updateClearButtons);
window.addEventListener('pageshow', updateClearButtons);

updateClearButtons();
})();
