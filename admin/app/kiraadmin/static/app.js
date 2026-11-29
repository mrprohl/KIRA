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
