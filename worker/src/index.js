// Visitor counter API for www.jasonltr.com.
//
// Runs on the route www.jasonltr.com/api/*, so the page calls it on its own
// origin: no CORS headers needed. Everything else on the site is still served
// by GitHub Pages through Cloudflare.
//
//   GET  /api/count  -> {"count": N}            read only
//   POST /api/count  -> {"count": N}            add one, then read
//
// "Once per visitor per day" is decided by the browser (localStorage, see
// docs/counter.js): it POSTs on its first visit of the day and GETs after that.
// No IP addresses or other visitor data are stored.

const SITE_ORIGINS = ['https://www.jasonltr.com', 'https://jasonltr.com'];
const COUNTER_ID = 'visitors';

const json = (body, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
  });

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname !== '/api/count') return json({ error: 'not found' }, 404);

    if (request.method === 'GET') {
      const row = await env.DB.prepare('SELECT count FROM counter WHERE id = ?')
        .bind(COUNTER_ID).first();
      return json({ count: row ? row.count : 0 });
    }

    if (request.method === 'POST') {
      // Browsers send Origin on POST; only count calls made from the site itself.
      const origin = request.headers.get('origin');
      if (!SITE_ORIGINS.includes(origin)) return json({ error: 'forbidden' }, 403);
      const row = await env.DB.prepare(
        `INSERT INTO counter (id, count) VALUES (?, 1)
         ON CONFLICT (id) DO UPDATE SET count = count + 1
         RETURNING count`
      ).bind(COUNTER_ID).first();
      return json({ count: row.count });
    }

    return new Response(null, { status: 405, headers: { allow: 'GET, POST' } });
  },
};
