(() => {
  'use strict';

  const num = new Intl.NumberFormat(undefined, {maximumFractionDigits: 2});
  const usd = new Intl.NumberFormat(undefined, {style: 'currency', currency: 'USD', maximumFractionDigits: 6});
  const date = new Intl.DateTimeFormat(undefined, {dateStyle: 'medium', timeStyle: 'short'});
  const clock = new Intl.DateTimeFormat(undefined, {timeStyle: 'medium'});
  const show = (value, format = num) => Number.isFinite(value) ? format.format(value) : '—';
  const timestamp = (value, format = date) => Number.isFinite(value) ? format.format(value * 1000) : '—';
  const percent = (value) => Number.isFinite(value) ? `${show(value)}%` : '—';
  const bytes = (value) => {
    if (!Number.isFinite(value) || value < 0) return '—';
    const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'];
    let index = 0;
    while (value >= 1024 && index < units.length - 1) { value /= 1024; index++; }
    return `${show(value)} ${units[index]}`;
  };
  const speed = (value) => Number.isFinite(value) ? `${bytes(value)}/s` : '—';
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const button = (label) => Object.assign(el('button', 'button', label), {type: 'button'});
  const note = (text) => el('p', 'mt-note', text);

  function select(label, options, selected, onChange) {
    const wrapper = el('label', 'mt-select');
    wrapper.append(el('span', null, label));
    const control = el('select');
    for (const [value, name] of options) control.append(Object.assign(el('option', null, name), {value}));
    control.value = selected;
    control.addEventListener('change', () => onChange(control.value));
    wrapper.append(control);
    return wrapper;
  }

  function card(label, value, detail, level) {
    const box = el('div', 'mt-card');
    box.append(el('span', 'mt-label', label), el('strong', 'mt-number', value));
    if (Number.isFinite(level)) {
      const meter = el('progress');
      meter.max = 100;
      meter.value = level;
      meter.setAttribute('aria-label', label);
      box.append(meter);
    }
    if (detail) box.append(note(detail));
    return box;
  }

  function table(title, cols, rows, empty = 'Nothing to show.') {
    if (!rows.length) return note(empty);
    const scroll = el('div', 'mt-scroll');
    scroll.tabIndex = 0;
    scroll.setAttribute('role', 'region');
    scroll.setAttribute('aria-label', title);
    const grid = el('table');
    const head = grid.createTHead().insertRow();
    for (const label of cols) {
      const cell = el('th', null, label);
      cell.scope = 'col';
      head.append(cell);
    }
    const body = grid.createTBody();
    for (const row of rows) {
      const tr = body.insertRow();
      for (const [index, value] of row.entries()) {
        if (index === 0) {
          const cell = el('th', null, value);
          cell.scope = 'row';
          tr.append(cell);
        } else tr.insertCell().textContent = value;
      }
    }
    scroll.append(grid);
    return scroll;
  }

  function section(title, content) {
    const node = el('section', 'mt-panel');
    node.append(el('h2', null, title), content);
    return node;
  }

  function systemView(body, value, state) {
    const restore = new Map([...body.querySelectorAll('.mt-scroll')].map((node) => [node.ariaLabel, node]));
    const focus = document.activeElement;
    const {cpu, memory} = value;
    const cards = el('div', 'mt-cards');
    const minutes = Math.floor(value.uptime_seconds / 60);
    const days = Math.floor(minutes / 1440);
    cards.append(
      card('CPU', percent(cpu.percent), `${show(cpu.count)} logical cores`, cpu.percent),
      card('RAM', percent(memory.percent), `${bytes(memory.used)} of ${bytes(memory.total)} used`, memory.percent),
      card('Load average', value.load.map((n) => show(n)).join(' / '), '1, 5 and 15 minutes'),
      card('Uptime', `${days ? `${show(days)}d ` : ''}${Math.floor(minutes % 1440 / 60)}h ${minutes % 60}m`, value.platform),
    );
    const disks = table('Disks by mount', ['Mount', 'Filesystem', 'Used', 'Free', 'Capacity', 'Used %'], value.disks.map(
      ({mount, filesystem, usage}) => [mount, filesystem ?? '—', bytes(usage?.used), bytes(usage?.free), bytes(usage?.total), percent(usage?.percent)],
    ), 'No mounted filesystems reported.');
    const network = table('Network interfaces', ['Interface', 'Download', 'Upload', 'Received total', 'Sent total'], value.network.map(
      (row) => [row.interface, speed(row.receive_bytes_per_second), speed(row.transmit_bytes_per_second), bytes(row.receive_bytes), bytes(row.transmit_bytes)],
    ), 'No network interfaces reported.');
    const sort = state.processes;
    const processBox = el('div', 'mt-stack');
    let processTable;
    const renderProcesses = () => {
      const rows = value.processes[state.processes].map((row) => [row.name || 'Unavailable', show(row.pid), percent(row.cpu_percent), bytes(row.rss_bytes)]);
      const replacement = table('Top processes', ['Executable', 'PID', 'CPU', 'RAM (RSS)'], rows, 'No accessible processes.');
      if (processTable) processTable.replaceWith(replacement);
      else processBox.append(replacement);
      processTable = replacement;
    };
    processBox.append(select('Rank by', [['by_cpu', 'CPU'], ['by_memory', 'Memory']], sort, (mode) => {
      state.processes = mode;
      renderProcesses();
    }));
    renderProcesses();
    const services = el('div', 'mt-stack');
    for (const [scope, label] of [['system', 'System services'], ['user', 'User services']]) {
      const snapshot = value.services[scope];
      const open = body.querySelector(`details[data-service="${scope}"]`)?.open;
      const item = el('details', 'mt-services');
      item.dataset.service = scope;
      item.open = open ?? (scope === 'system');
      const count = snapshot.status !== 'ok' ? 'Unavailable' : snapshot.units.length < snapshot.count ?
        `${show(snapshot.units.length)} of ${show(snapshot.count)}` : show(snapshot.count);
      item.append(el('summary', null, `${label} (${count})`));
      item.append(snapshot.status === 'ok' ? table(label, ['Service', 'Load', 'Active', 'State'], snapshot.units.map(
        (unit) => [unit.name, unit.load, unit.active, unit.sub],
      ), 'No loaded services.') : note('Could not read this service manager.'));
      services.append(item);
    }
    const previousFocus = focus?.closest('[data-service]')?.dataset.service;
    const rankFocused = focus?.localName === 'select' && body.contains(focus);
    body.replaceChildren(cards, section('Disks by mount', disks), section('Network interfaces', network),
      section('Top processes', processBox), section('Services', services));
    if (rankFocused) processBox.querySelector('select').focus({preventScroll: true});
    if (previousFocus && focus.localName === 'summary') services.querySelector(`[data-service="${previousFocus}"] summary`)?.focus({preventScroll: true});
    for (const node of body.querySelectorAll('.mt-scroll')) {
      const previous = restore.get(node.ariaLabel);
      if (!previous) continue;
      node.scrollLeft = previous.scrollLeft;
      node.scrollTop = previous.scrollTop;
      if (focus === previous) node.focus({preventScroll: true});
    }
  }

  function allowanceCards(holder, data) {
    const items = [];
    for (const [key, provider] of [['codex', 'Codex'], ['anthropic', 'Claude']]) {
      const source = data.allowances[key];
      if (source.status === 'unavailable') items.push(card(`${provider} allowance`, 'Unavailable'));
      for (const window of source.windows) {
        const detail = window.stale ? 'Stale snapshot' : window.resets_at ? `Resets ${timestamp(window.resets_at)}` : 'Reset time unavailable';
        const duration = key === 'codex' && window.window_minutes ? ` · ${show(window.window_minutes / 60)}h` : '';
        items.push(card(`${provider} · ${window.name}${duration}`, `${percent(window.used_percent)} used`, detail,
          window.stale ? undefined : window.used_percent));
      }
    }
    const credit = data.credits.openrouter;
    if (credit.status === 'ok') items.push(card('OpenRouter credit', show(credit.remaining_usd, usd), `${show(credit.used_usd, usd)} used`));
    else if (credit.status === 'unavailable') items.push(card('OpenRouter credit', 'Unavailable'));
    holder.replaceChildren(...items);
    holder.hidden = !items.length;
    return items.length;
  }

  function agentsView(body, data, state) {
    const usage = data.usage;
    if (usage.status !== 'ok') {
      body.replaceChildren(section('Hermes usage', note(usage.status === 'not_configured' ?
        'Local usage is off. Set MYPLACE_HERMES_STATE_DB on the server to enable it.' :
        'Could not read Hermes usage. Check the configured SQLite file and permissions.')));
      return;
    }
    const totals = usage.totals;
    const cards = el('div', 'mt-cards');
    cards.append(card('Sessions', show(totals.sessions), `Started in the last ${usage.days} days`),
      card('Input tokens', show(totals.input_tokens), `${show(totals.cache_read_tokens)} cache reads · ${show(totals.cache_write_tokens)} cache writes`),
      card('Output tokens', show(totals.output_tokens), `${show(totals.reasoning_tokens)} reasoning tokens`),
      card('Recorded actual cost', show(totals.actual_cost_usd, usd), 'Missing charges are not counted'),
      card('Stored estimates', show(totals.estimated_cost_usd, usd), 'Do not add to actual cost'));
    const panel = el('div', 'mt-stack');
    if (usage.truncated) panel.append(note('Totals cover the latest 1,000 sessions in this period.'));
    if (usage.project_index === 'unavailable') panel.append(note('Project names could not be read. Project and repo IDs are masked.'));
    const rows = el('div', 'mt-stack');
    const paging = el('div', 'mt-paging');
    const back = button('Previous');
    const next = button('Next');
    const where = note('');
    where.setAttribute('aria-live', 'polite');
    paging.append(back, where, next);
    const pageSize = 25;
    const render = () => {
      const mode = state.group;
      const list = usage[mode];
      const pages = Math.ceil(list.length / pageSize);
      state.page = Math.max(0, Math.min(state.page, pages - 1));
      const from = state.page * pageSize;
      const numeric = ['Input', 'Output', 'Cache read', 'Cache write', 'Reasoning', 'Actual (USD)', 'Estimate (USD)'];
      const columns = mode === 'sessions' ? ['Session', 'Started', 'Project', 'Models'] :
        [mode === 'models' ? 'Model' : 'Project', 'Sessions'];
      const items = list.slice(from, from + pageSize).map((row) => {
        const keys = mode === 'sessions' ? [row.session, timestamp(row.started_at), row.project, row.models.join(', ')] :
          [mode === 'models' ? row.model : row.project, show(row.sessions)];
        return keys.concat([show(row.input_tokens), show(row.output_tokens), show(row.cache_read_tokens),
          show(row.cache_write_tokens), show(row.reasoning_tokens), show(row.actual_cost_usd, usd), show(row.estimated_cost_usd, usd)]);
      });
      rows.replaceChildren(table('Usage breakdown', columns.concat(numeric), items, 'No recorded sessions started in this period.'));
      where.textContent = pages ? `${show(from + 1)}–${show(Math.min(from + pageSize, list.length))} of ${show(list.length)}` : '';
      paging.hidden = pages < 2;
      back.disabled = state.page === 0;
      next.disabled = state.page + 1 >= pages;
    };
    back.addEventListener('click', () => { state.page--; render(); });
    next.addEventListener('click', () => { state.page++; render(); });
    panel.append(select('Group by', [['projects', 'Project'], ['models', 'Model'], ['sessions', 'Session']], state.group,
      (mode) => { state.group = mode; state.page = 0; render(); }), rows, paging);
    render();
    body.replaceChildren(cards, section('Usage breakdown', panel));
  }

  function mount(root, tab, context = {}) {
    const agents = tab.id === 'agents' && tab.kind === 'agents';
    const system = tab.id === 'system' && tab.kind === 'system';
    if ((!agents && !system) || tab.installed === false || tab.enabled === false || context.signal?.aborted) return;
    const controller = new AbortController();
    const view = el('div', 'myplace-telemetry');
    const actions = el('div', 'mt-actions');
    const widgets = el('div', 'mt-widgets');
    const refresh = button('Refresh');
    let days = 30;
    if (agents) actions.append(select('Period', [['7', '7 days'], ['30', '30 days'], ['90', '90 days']], '30', (period) => {
      days = Number(period);
      state.page = 0;
      void update();
    }));
    actions.append(refresh, widgets);
    (context.actions ?? view).append(actions);
    const status = note('Loading…');
    status.setAttribute('role', 'status');
    const fresh = note('');
    const content = el('div', 'mt-stack');
    view.append(status, fresh, content);
    root.replaceChildren(view);
    const state = {group: 'projects', page: 0, processes: 'by_cpu'};
    let timer;
    let request;
    let paused = false;

    function dispose() {
      controller.abort();
      request?.abort();
      clearTimeout(timer);
      actions.remove();
    }
    context.signal?.addEventListener('abort', dispose, {once: true});

    function schedule() {
      clearTimeout(timer);
      if (system && !paused && !controller.signal.aborted && root.isConnected && !document.hidden) timer = setTimeout(update, 5000);
    }

    async function update() {
      if (controller.signal.aborted || !root.isConnected) return;
      clearTimeout(timer);
      request?.abort();
      const pending = new AbortController();
      request = pending;
      refresh.setAttribute('aria-disabled', 'true');
      try {
        const response = await fetch(system ? '/api/system' : `/api/agents?days=${days}`, {
          signal: pending.signal, cache: 'no-store', credentials: 'same-origin',
        });
        if (response.status === 409 || response.status === 404) {
          paused = true;
          throw new Error('disabled');
        }
        if (!response.ok) throw new Error('unavailable');
        const payload = await response.json();
        if (pending.signal.aborted || controller.signal.aborted) return;
        paused = false;
        if (system) systemView(content, payload, state);
        else {
          const count = allowanceCards(widgets, payload);
          agentsView(content, payload, state);
          if (!count) content.prepend(note('No allowance or credit sources configured.'));
        }
        status.textContent = '';
        fresh.textContent = `Updated ${timestamp(payload.sampled_at, clock)}${system ? ' · refreshes every 5 seconds' : ''}`;
      } catch {
        if (pending.signal.aborted || controller.signal.aborted) return;
        if (paused) {
          content.replaceChildren();
          widgets.replaceChildren();
          fresh.textContent = '';
        }
        status.textContent = paused ? 'Install and enable this tab to see telemetry.' : 'Could not refresh telemetry. Try again.';
      } finally {
        if (request === pending && !controller.signal.aborted) {
          refresh.removeAttribute('aria-disabled');
          schedule();
        }
      }
    }
    refresh.addEventListener('click', () => {
      if (refresh.getAttribute('aria-disabled') !== 'true') void update();
    });
    if (system) document.addEventListener('visibilitychange', () => {
      if (!document.hidden && !paused) void update();
      else clearTimeout(timer);
    }, {signal: controller.signal});
    void update();
    return dispose;
  }

  window.MyPlaceTelemetry = {mount};
})();
