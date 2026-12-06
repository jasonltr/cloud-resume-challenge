// Visitor counter: counts each browser once per day.
// The API is a Cloudflare Worker on this same domain (see worker/ in the repo).
// The first visit of the day POSTs (adds one); later visits that day only GET.
// If the API is unreachable, the counter simply stays hidden.
(function () {
  var KEY = 'counted-on';
  var d = new Date();
  var today = d.getFullYear() + '-' + (d.getMonth() + 1) + '-' + d.getDate(); // visitor's local date

  var counted = false;
  try { counted = localStorage.getItem(KEY) === today; } catch (e) {}

  fetch('/api/count', { method: counted ? 'GET' : 'POST' })
    .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
    .then(function (data) {
      if (typeof data.count !== 'number') return;
      if (!counted) { try { localStorage.setItem(KEY, today); } catch (e) {} }
      document.getElementById('counter').textContent = data.count.toLocaleString();
      document.getElementById('visit-count').hidden = false;
    })
    .catch(function () { /* leave the counter hidden */ });
})();
