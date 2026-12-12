(() => {
  'use strict';

  const base = '/api/listings';
  const date = new Intl.DateTimeFormat(undefined, {dateStyle: 'medium', timeStyle: 'short'});
  const stamp = (value) => date.format(value * 1000);
  const money = (value, currency) => new Intl.NumberFormat(undefined, {
    style: 'currency', currency, maximumFractionDigits: 3,
  }).format(value);
  const labels = {manual: 'Saved only', feed: 'Local feed', ebay: 'eBay Browse API'};
  const condition = {used: 'Used', new: 'New', any: 'Any condition', unknown: 'Condition unknown'};
  const statuses = {
    manual: 'Saved only', paused: 'Paused', not_configured: 'Source not configured', waiting: 'Waiting for first check',
    ok: 'Up to date', unavailable: 'Source unavailable',
  };
  const deal = {within_budget: 'Within budget', below_median: 'Below the peer median'};
  const defaults = {
    name: '', query: '', location: '', country: 'DE', currency: 'EUR', condition: 'used', source: 'manual',
    budget: null, enabled: false, pickup_only: false, alerts_enabled: true, notes: '', exclude: '',
  };

  function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  const note = (text) => el('p', text, 'muted');
  function button(label, fn, className = '') {
    const node = el('button', label, `button ${className}`);
    node.type = 'button';
    node.addEventListener('click', fn);
    return node;
  }

  function offerLink(item) {
    const plain = () => el('strong', item.title);
    if (!item.url) return plain();
    try {
      const url = new URL(item.url);
      if (url.protocol !== 'https:' || url.username || url.password) return plain();
      return Object.assign(el('a', item.title), {href: url.href, target: '_blank', rel: 'noopener noreferrer'});
    } catch { return plain(); }
  }

  function cost(item) {
    const price = money(item.price, item.currency);
    if (item.total === null) return `${price} · shipping unknown`;
    if (item.pickup) return `${price} · pickup`;
    return `${money(item.total, item.currency)} · ${price} + ${money(item.shipping, item.currency)} shipping`;
  }

  function marketOffers(watch, selected) {
    const list = el('ul', undefined, 'mw-list');
    for (const offer of selected) {
      const row = el('li', undefined, 'mw-row');
      row.append(offerLink(offer), el('p', cost(offer), 'mw-price'));
      const meta = [condition[offer.condition], offer.location, deal[offer.deal]].filter(Boolean);
      if (offer.peer_median !== null) {
        meta.push(`Peer median ${money(offer.peer_median, watch.currency)} (${offer.peer_count} other asks)`);
      }
      row.append(note(meta.join(' · ')));
      if (offer.history.length > 1) {
        const history = el('details');
        const points = el('ul');
        history.append(el('summary', 'Price history'), points);
        for (const point of [...offer.history].reverse()) {
          points.append(el('li', `${stamp(point.at)} · ${cost({...point, currency: watch.currency, pickup: offer.pickup})}`));
        }
        row.append(history);
      }
      list.append(row);
    }
    return list;
  }

  function mount(root, tab, context = {}) {
    const controller = new AbortController();
    const view = el('div', undefined, 'mw-view');
    const toolbar = el('div', undefined, 'mw-actions');
    const editor = el('div');
    const cards = el('div', undefined, 'mw-stack');
    const status = note('Loading watches…');
    status.setAttribute('role', 'status');
    const add = button('Add watch', () => showEditor(defaults), 'primary');
    const reload = button('Reload view', () => run(() => load()));
    add.disabled = true;
    toolbar.append(add, reload);
    view.append(toolbar, status, editor, cards);
    root.replaceChildren(view);
    let data;
    let busy = false;

    function close() {
      controller.abort();
      context.signal?.removeEventListener('abort', close);
    }
    if (context.signal?.aborted) close();
    else context.signal?.addEventListener('abort', close, {once: true});

    async function request(path = '', method = 'GET', body) {
      const headers = {Accept: 'application/json'};
      if (body !== undefined) headers['Content-Type'] = 'application/json';
      const response = await fetch(base + path, {method, headers, body: JSON.stringify(body),
        signal: controller.signal, mode: 'same-origin', cache: 'no-store'});
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        const detail = payload.detail;
        let error = 'Could not load or save watches. Try again.';
        if (response.status < 500 && typeof detail === 'string') error = detail;
        if (response.status === 422) error = 'Check the search, location, budget and country/currency settings.';
        throw new Error(error);
      }
      return response.status === 204 ? null : response.json();
    }

    async function run(action) {
      if (busy || controller.signal.aborted) return;
      busy = true;
      reload.disabled = true;
      view.setAttribute('aria-busy', 'true');
      status.textContent = '';
      try { await action(); }
      catch (error) {
        if (!controller.signal.aborted) status.textContent = error.message || 'Could not load or save watches.';
      } finally {
        view.removeAttribute('aria-busy');
        reload.disabled = false;
        busy = false;
      }
    }

    async function load(message = '') {
      data = await request();
      if (controller.signal.aborted) return;
      add.disabled = false;
      status.textContent = message;
      render();
    }

    const watchPath = (watch) => '/watches/' + encodeURIComponent(watch.id);

    function showEditor(watch, returnFocus = add) {
      if (busy || !data) return;
      const form = el('form', undefined, 'panel mw-card');
      const heading = el('h2', watch.id ? 'Edit watch' : 'Add watch');
      const fields = el('fieldset');
      const controls = {};
      const help = note('Your saved city, budget and notes are not sent to eBay.');
      function field(key, label, options = {}) {
        const wrapper = el('label', undefined, options.wide ? 'mw-wide' : '');
        wrapper.append(el('span', label));
        const input = el(options.items ? 'select' : options.area ? 'textarea' : 'input');
        input.name = key;
        if (options.items) {
          for (const [value, text] of options.items) input.append(Object.assign(el('option', text), {value}));
        } else if (!options.area) input.type = options.type || 'text';
        if (input.type === 'checkbox') {
          input.checked = watch[key];
          wrapper.className = 'mw-check';
          wrapper.prepend(input);
        } else {
          input.value = watch[key] ?? '';
          wrapper.append(input);
        }
        if (options.max) input.maxLength = options.max;
        if (options.required) input.required = true;
        fields.append(wrapper);
        controls[key] = input;
        return input;
      }
      field('name', 'What are you looking for?', {max: 120, required: true});
      field('query', 'Search words', {max: 120, required: true});
      field('location', 'City or pickup area', {max: 100});
      field('exclude', 'Exclude words or phrases (comma-separated)', {max: 240});
      field('country', 'Country code', {max: 2, required: true}).pattern = '[A-Za-z]{2}';
      field('currency', 'Currency code', {max: 3, required: true}).pattern = '[A-Za-z]{3}';
      Object.assign(field('budget', 'Max price including shipping (optional)', {type: 'number'}), {
        min: '0.01', max: '10000000', step: '0.01',
      });
      field('condition', 'Condition', {items: ['used', 'new', 'any'].map((key) => [key, condition[key]])});
      const source = field('source', 'Source', {items: Object.entries(labels).map(([key, text]) =>
        [key, key === 'manual' || data.sources[key] ? text : `${text} (not configured)`])});
      field('notes', 'Notes', {area: true, max: 1000, wide: true});
      field('enabled', 'Check automatically', {type: 'checkbox'});
      field('pickup_only', 'Pickup only', {type: 'checkbox'});
      field('alerts_enabled', 'Show deal alerts here', {type: 'checkbox'});
      const updateOptions = () => {
        controls.enabled.disabled = source.value === 'manual';
        controls.alerts_enabled.disabled = source.value === 'manual';
        controls.pickup_only.disabled = source.value === 'ebay';
        controls.location.required = !controls.pickup_only.disabled && controls.pickup_only.checked;
        help.hidden = source.value !== 'ebay';
      };
      source.addEventListener('change', updateOptions);
      controls.pickup_only.addEventListener('change', updateOptions);
      updateOptions();
      const actions = el('div', undefined, 'mw-actions');
      const save = Object.assign(el('button', 'Save watch', 'button primary'), {type: 'submit'});
      actions.append(save, button('Cancel', () => {
        if (!busy) { editor.replaceChildren(); (returnFocus.isConnected ? returnFocus : add).focus(); }
      }));
      form.append(heading, fields, help, actions);
      form.addEventListener('submit', (event) => {
        event.preventDefault();
        if (busy) return;
        const body = Object.fromEntries(Object.entries(controls).map(([key, node]) =>
          [key, node.type === 'checkbox' ? node.checked : node.value.trim()]));
        body.country = body.country.toUpperCase();
        body.currency = body.currency.toUpperCase();
        body.enabled = !controls.enabled.disabled && body.enabled;
        body.pickup_only = !controls.pickup_only.disabled && body.pickup_only;
        body.alerts = body.alerts_enabled;
        delete body.alerts_enabled;
        body.budget = body.budget === '' ? null : Number(body.budget);
        fields.disabled = save.disabled = true;
        void run(async () => {
          try {
            await request(watch.id ? watchPath(watch) : '/watches', watch.id ? 'PUT' : 'POST', body);
            editor.replaceChildren();
            add.focus();
            await load('Watch saved.');
          } finally { fields.disabled = save.disabled = false; }
        });
      });
      editor.replaceChildren(form);
      controls.name.focus();
    }

    function card(watch, open) {
      const article = el('article', undefined, 'panel mw-card');
      const head = el('div', undefined, 'mw-head');
      const text = el('div');
      text.append(el('h2', watch.name), note([watch.location, watch.country, condition[watch.condition],
        labels[watch.source]].filter(Boolean).join(' · ')));
      head.append(text, el('span', statuses[watch.status], 'mw-tag'));
      article.append(head);
      if (watch.notes) article.append(el('p', watch.notes, 'mw-notes'));
      article.append(note(`Search: ${watch.query}${watch.pickup_only ? ' · Pickup only' : ''}${watch.budget === null ? '' :
        ` · Budget ${money(watch.budget, watch.currency)}`}`));
      if (watch.last_checked !== null) article.append(note(`Last successful check: ${stamp(watch.last_checked)}`));
      if (watch.status === 'unavailable') article.append(note('Could not check the source. Previous results are shown below.'));
      if (watch.status === 'not_configured') article.append(note('Configure this source on the MyPlace server to start checking.'));
      const actions = el('div', undefined, 'mw-actions');
      const edit = button('Edit watch', () => showEditor(watch, edit));
      actions.append(edit);
      if (['waiting', 'ok', 'unavailable'].includes(watch.status)) {
        actions.append(button('Check now', () => run(async () => {
          const result = await request(watchPath(watch) + '/refresh', 'POST');
          const message = {ok: 'Check complete.', paused: 'Watch is paused.', unavailable: 'Source unavailable.',
            not_configured: 'Configure this source before checking.', not_due: 'Checked recently. Try again later.'};
          await load(message[result.status]);
        })));
      }
      actions.append(button('Remove watch', () => {
        if (!busy && window.confirm(`Remove “${watch.name}” and its price history?`)) void run(async () => {
          await request(watchPath(watch), 'DELETE');
          editor.replaceChildren();
          add.focus();
          await load('Watch removed.');
        });
      }, 'quiet'));
      article.append(actions);
      if (watch.alerts.length) {
        const section = el('details', undefined, 'mw-results');
        section.dataset.section = `${watch.id}-alerts`;
        const unread = watch.alerts.filter((entry) => !entry.read).length;
        section.open = open.get(section.dataset.section) ?? unread > 0;
        section.append(el('summary', unread ? `Deal alerts (${unread} unread)` : 'Deal alerts'));
        const list = el('ul', undefined, 'mw-list');
        for (const alert of watch.alerts) {
          const row = el('li', undefined, 'mw-row');
          row.append(offerLink(alert), note(`${cost(alert)} · ${deal[alert.deal]} · ${stamp(alert.at)}`));
          if (!alert.read) row.append(button('Mark as read', () => run(async () => {
            await request(`${watchPath(watch)}/alerts/${encodeURIComponent(alert.id)}/read`, 'POST');
            await load('Alert marked as read.');
          }), 'quiet'));
          list.append(row);
        }
        section.append(list);
        article.append(section);
      }
      if (watch.last_checked !== null) {
        const section = el('details', undefined, 'mw-results');
        section.dataset.section = `${watch.id}-offers`;
        section.open = open.get(section.dataset.section) ?? true;
        section.append(el('summary', `Asking prices (${watch.offers.length})`));
        for (const [key, peer] of Object.entries(watch.comparisons)) {
          section.append(note(peer.median === null ? `${condition[key]}: not enough comparable prices` :
            `${condition[key]} median: ${money(peer.median, watch.currency)} (${peer.count} comparable asks)`));
        }
        section.append(watch.offers.length ? marketOffers(watch, watch.offers) : note('No matching offers in the last check.'));
        article.append(section);
      }
      return article;
    }

    function render() {
      const open = new Map([...cards.querySelectorAll('details[data-section]')].map((node) => [node.dataset.section, node.open]));
      cards.replaceChildren(...(data.watches.length ? data.watches.map((watch) => card(watch, open)) : [
        el('div', 'No watches yet. Save something you want to buy, then choose a source if you want automatic checks.', 'empty-state'),
      ]));
    }

    void run(() => load());
    status.textContent = 'Loading watches…';
    return close;
  }

  window.MyPlaceWatches = {mount};
})();
