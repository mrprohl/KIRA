// Tooltip for the charts: every day has an invisible column with data-tip (mouse, touch and keyboard focus).
(function () {
  var tip = document.getElementById('tip');
  if (!tip) { return; }
  function show(el, x, y) {
    tip.textContent = el.getAttribute('data-tip');
    tip.hidden = false;
    var w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = Math.max(6, Math.min(window.innerWidth - w - 6, x - w / 2)) + 'px';
    tip.style.top = Math.max(6, y - h - 12) + 'px';
  }
  function hide() { tip.hidden = true; }
  document.addEventListener('pointermove', function (ev) {
    var el = ev.target.closest ? ev.target.closest('[data-tip]') : null;
    if (el) { show(el, ev.clientX, ev.clientY); } else { hide(); }
  });
  document.addEventListener('focusin', function (ev) {
    if (ev.target.hasAttribute && ev.target.hasAttribute('data-tip')) {
      var r = ev.target.getBoundingClientRect();
      show(ev.target, r.left + r.width / 2, r.top + 20);
    }
  });
  document.addEventListener('focusout', hide);
})();

// Settings and installation: a field whose switch is off is hidden (data-when / data-unless on the field). Follow the
// form while it is filled in – conditions on values that are not in this form keep the state the server rendered.
(function () {
  var fields = document.querySelectorAll('.field[data-when], .field[data-unless]');
  if (!fields.length) { return; }
  function holds(cond, form) {
    var key = cond.replace(/[!=].*$/, ''), el = form.elements[key];
    if (!el) { return null; }
    if (cond.slice(-1) === '!') { return el.value.trim() !== ''; }
    if (cond.indexOf('=') > 0) { return el.value === cond.slice(cond.indexOf('=') + 1); }
    return el.type === 'checkbox' ? el.checked : el.value === 'true';
  }
  function update() {
    fields.forEach(function (field) {
      var form = field.closest('form');
      if (!form) { return; }
      var when = field.getAttribute('data-when'), unless = field.getAttribute('data-unless');
      var a = when ? holds(when, form) : true, b = unless ? holds(unless, form) : false;
      if (a === null || b === null) { return; }
      field.classList.toggle('field-off', !(a && !b));
    });
  }
  document.addEventListener('input', update);
  document.addEventListener('change', update);
})();

// Strictness slider: the text below says what the chosen level means.
(function () {
  document.addEventListener('input', function (ev) {
    var el = ev.target;
    if (!el.getAttribute || !el.getAttribute('data-levels')) { return; }
    var out = el.closest('.field').querySelector('.level-text'), texts = JSON.parse(el.getAttribute('data-levels'));
    if (out) { out.textContent = el.getAttribute('data-word') + ' ' + el.value + ': ' + (texts[el.value - 1] || ''); }
  });
})();
