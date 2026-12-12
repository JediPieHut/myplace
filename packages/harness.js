// An in-memory test stand-in. No real fetch is ever forwarded.
(() => {
  'use strict';
  const {tab, fixture} = window.MyPlacePreview;
  const controller = new AbortController();
  window.addEventListener('pagehide', () => controller.abort(), {once: true});
  let saved = structuredClone(fixture.storage ?? {});
  let revision = 0;
  const currentTag = () => `"preview-${revision}"`;
  const snapshot = () => Response.json(saved, {headers: {ETag: currentTag()}});
  const offline = () => Response.json({detail: 'This action is unavailable in the offline preview.'}, {status: 409});

  window.fetch = async (input, options = {}) => {
    const method = (options.method ?? 'GET').toUpperCase();
    const signal = options.signal ?? controller.signal;
    signal.throwIfAborted();
    if (typeof input !== 'string' || !input.startsWith('/api/')) return offline();
    const {pathname, searchParams} = new URL(input, 'https://preview.invalid');
    if (tab.kind === 'tracker' && pathname === `/api/data/${encodeURIComponent(tab.id)}`) {
      if (method === 'GET') return snapshot();
      if (method === 'PUT') {
        if (new Headers(options.headers).get('If-Match') !== currentTag()) return new Response(null, {status: 412});
        saved = JSON.parse(options.body);
        revision++;
        return snapshot();
      }
    }
    if (method === 'GET' && Object.hasOwn(fixture.responses ?? {}, pathname)) {
      const data = structuredClone(fixture.responses[pathname]);
      if (pathname === '/api/agents' && data.usage) {
        const days = Number(searchParams.get('days'));
        if ([7, 30, 90].includes(days)) data.usage.days = days;
      }
      return Response.json(data, {headers: {ETag: currentTag()}});
    }
    return offline();
  };

  // Do not navigate to external links from shipped renderers in the example.
  const stopNavigation = event => {
    const href = event.target.closest?.('a[href]')?.getAttribute('href');
    if (href && !href.startsWith('#')) event.preventDefault();
  };
  document.addEventListener('click', stopNavigation);
  document.addEventListener('auxclick', stopNavigation);
  if (tab.kind === 'ideas' || tab.kind === 'research') {
    // The library reader still opens entries, but the sandbox URL cannot be used for deep links.
    history.replaceState = () => {};
  }

  window.MyPlacePreview.context = {
    signal: controller.signal,
    actions: document.querySelector('#plugin-actions'),
    watchDirty() {},
    storage: {
      load: async () => ({data: structuredClone(saved), etag: currentTag()}),
      save: async (value, etag) => {
        if (etag !== currentTag()) throw Object.assign(new Error('Preview changed'), {status: 412});
        saved = structuredClone(value);
        revision++;
        return currentTag();
      },
      conflict(status) { status.textContent = 'The preview changed. Reload the frame.'; },
    },
  };
})();
