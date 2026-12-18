/* BrickDust release: midnight between 24 and 25 December 2026, UK time (UTC+0 in December).
   Before it: [data-before] shown, [data-after] hidden, [data-countdown] counts down.
   After it: the other way round. Test the "after" state with ?release=now */
(function () {
  var R = Date.UTC(2026, 11, 25, 0, 0, 0);
  if (location.search.indexOf('release=now') >= 0) R = 0;
  function pad(n) { return n < 10 ? '0' + n : '' + n; }
  function fmt(ms) {
    var s = Math.floor(ms / 1000), d = Math.floor(s / 86400); s %= 86400;
    var h = Math.floor(s / 3600); s %= 3600; var m = Math.floor(s / 60); s %= 60;
    return (d > 0 ? d + 'd ' : '') + pad(h) + ':' + pad(m) + ':' + pad(s);
  }
  function each(sel, fn) { var l = document.querySelectorAll(sel); for (var i = 0; i < l.length; i++) fn(l[i]); }
  function tick() {
    var left = R - Date.now(), out = left <= 0;
    each('[data-before]', function (e) { e.hidden = out; });
    each('[data-after]', function (e) { e.hidden = !out; });
    if (!out) {
      each('[data-countdown]', function (e) { e.textContent = e.getAttribute('data-countdown') + fmt(left); });
      setTimeout(tick, 1000 - (Date.now() % 1000) + 10);
    }
  }
  tick();
})();
