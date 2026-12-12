(() => {
  'use strict';
  const base = '/api/hermes-tools';
  const packageLimit = 64 * 1024;
  const levels = {info: 'Info', warning: 'Warning', error: 'Error'};

  function el(tag, text, cls) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }

  function button(label, run, cls = 'button') {
    const node = el('button', label, cls);
    node.type = 'button';
    node.addEventListener('click', run);
    return node;
  }

  async function request(path = '', init) {
    const response = await fetch(`${base}${path}`, {cache: 'no-store', mode: 'same-origin', redirect: 'error', ...init});
    const result = await response.json().catch(() => null);
    if (!response.ok || result === null) {
      throw new Error(typeof result?.detail === 'string' ? result.detail : 'Could not load MyPlace tools.');
    }
    return result;
  }

  const packageRequest = (path, body) => request(path, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body,
  });
  const list = async () => (await request()).tools;
  const itemPath = key => `/${encodeURIComponent(key)}`;
  const value = (obj, key) => (Object.hasOwn(obj, key) && obj[key] !== null) ? String(obj[key]) : '—';

  function downloadLink(key, label = 'Download package') {
    const node = el('a', label, 'button quiet');
    node.href = `${base}${itemPath(key)}/export`;
    node.download = `${key}.tool.json`;
    return node;
  }

  function liveStatus() {
    const node = el('p', null, 'muted');
    node.setAttribute('role', 'status');
    return node;
  }

  function setupNotes(steps) {
    const section = el('section', null, 'ht-setup');
    section.append(el('h3', 'Setup for your Hermes'),
      el('p', 'These notes come from the package author. MyPlace never sends them to Hermes or runs them. Read them before asking your own agent to follow any step.', 'muted'));
    if (steps.length) {
      const notes = el('ol');
      notes.append(...steps.map(step => el('li', step)));
      section.append(notes);
    } else {
      section.append(el('p', 'This package has no setup notes.'));
    }
    return section;
  }

  function resultMetrics(fields, metrics) {
    const grid = el('dl', null, 'ht-metrics');
    for (const field of fields) {
      const tile = el('div', null, 'panel ht-metric');
      tile.append(el('dt', field.label), el('dd', value(metrics, field.key)));
      grid.append(tile);
    }
    return grid;
  }

  function resultRows(columns, rows) {
    const section = el('section', null, 'panel ht-section');
    section.append(el('h2', 'Rows'));
    if (!rows.length) {
      section.append(el('p', 'No rows in the latest results.', 'muted'));
      return section;
    }
    const scroll = el('div', null, 'ht-table-scroll');
    scroll.tabIndex = 0;
    scroll.setAttribute('role', 'region');
    scroll.setAttribute('aria-label', 'Result rows');
    const table = el('table');
    const head = table.createTHead().insertRow();
    for (const column of columns) {
      const th = el('th', column.label);
      th.scope = 'col';
      head.append(th);
    }
    const body = table.createTBody();
    for (const row of rows) {
      const tr = body.insertRow();
      for (const column of columns) tr.append(el('td', value(row, column.key)));
    }
    scroll.append(table);
    section.append(scroll);
    return section;
  }

  function resultAlerts(alerts) {
    const section = el('section', null, 'panel ht-section');
    section.append(el('h2', 'Alerts'));
    if (!alerts.length) {
      section.append(el('p', 'No alerts in the latest results.', 'muted'));
    } else {
      const items = el('ul', null, 'ht-alerts');
      for (const alert of alerts) {
        const item = el('li', null, 'ht-alert');
        item.dataset.level = alert.level;
        item.append(el('strong', levels[alert.level]), el('span', alert.message));
        items.append(item);
      }
      section.append(items);
    }
    return section;
  }

  async function render(container, id) {
    const root = el('div', null, 'ht-view');
    root.append(el('p', 'Loading tool…', 'muted'));
    container.replaceChildren(root);
    try {
      const {definition, snapshot, published_at: publishedAt, setup} = await request(itemPath(id));
      const hero = el('section', null, 'panel ht-section');
      const time = publishedAt ? el('time', new Date(publishedAt).toLocaleString()) : null;
      if (time) time.dateTime = publishedAt;
      const meta = el('p', time ? 'Last published: ' : 'No results published yet.', 'muted');
      if (time) meta.append(time);
      const actions = el('div', null, 'actions');
      actions.append(button('Refresh results', () => render(container, id), 'button quiet'), downloadLink(id));
      hero.append(el('h2', 'Published results'), meta, actions);
      const notes = el('details');
      notes.append(el('summary', 'Set up publishing'), setupNotes(setup));
      hero.append(notes);
      root.replaceChildren(hero);
      if (!snapshot) {
        const empty = el('section', null, 'panel ht-section');
        empty.append(el('h2', 'Waiting for the first publish'),
          el('p', 'Ask your Hermes to publish a snapshot using the MyPlace tools skill, then refresh this tab.', 'muted'));
        root.append(empty);
        return;
      }
      if (definition.metrics.length) root.append(resultMetrics(definition.metrics, snapshot.metrics));
      root.append(resultAlerts(snapshot.alerts));
      if (definition.columns.length) root.append(resultRows(definition.columns, snapshot.rows));
    } catch (error) {
      root.replaceChildren(el('p', error.message, 'panel ht-section'));
    }
  }

  async function review(container, bytes) {
    if (bytes.byteLength > packageLimit) throw new Error('Choose a JSON package of 64 KiB or less.');
    // Both endpoints receive the exact file bytes so duplicate keys cannot disappear in a JS round trip.
    const body = bytes.slice();
    const {package: tool, installed} = await packageRequest('/preview', body);
    const definition = tool.definition;
    const preview = el('section', null, 'ht-package-review');
    preview.append(el('h3', definition.title), el('p', `Tool ID: ${definition.id}`, 'muted'));
    if (definition.description) preview.append(el('p', definition.description));
    for (const [label, fields] of [['Metrics', definition.metrics], ['Columns', definition.columns]]) {
      if (fields.length) preview.append(el('p', `${label}: ${fields.map(field => field.label).join(', ')}`));
    }
    preview.append(setupNotes(tool.setup));
    if (installed) {
      preview.append(el('p', 'A tab already uses this ID. Import cannot replace it.', 'muted'));
    } else {
      const status = liveStatus();
      const reviewed = el('input');
      reviewed.type = 'checkbox';
      const label = el('label', null, 'ht-review-check');
      label.append(reviewed, 'I have reviewed this package and its setup notes.');
      const install = button('Import tool', async () => {
        if (!reviewed.checked) return;
        install.disabled = reviewed.disabled = true;
        status.textContent = 'Importing…';
        try {
          const installedTool = await packageRequest('/import', body);
          status.textContent = `Imported ${installedTool.title}. Open its tab to see results once your Hermes publishes them.`;
          document.dispatchEvent(new CustomEvent('myplace:tools-changed', {detail: {id: installedTool.id}}));
        } catch (error) {
          status.textContent = error.message;
          install.disabled = reviewed.disabled = false;
        }
      });
      install.disabled = true;
      reviewed.addEventListener('change', () => { install.disabled = !reviewed.checked; });
      preview.append(label, install, status);
    }
    container.replaceChildren(preview);
  }

  async function renderCommunity(container) {
    const root = el('section', null, 'panel ht-section ht-community');
    const status = liveStatus();
    const output = el('div');
    const picker = el('input');
    picker.type = 'file';
    picker.accept = '.json,application/json';
    const label = el('label', null, 'ht-file');
    label.append('Tool package JSON', picker);
    picker.addEventListener('change', () => {
      output.replaceChildren();
      status.textContent = '';
    });
    const preview = button('Review package', async () => {
      output.replaceChildren();
      const file = picker.files[0];
      if (!file || file.size > packageLimit) {
        status.textContent = 'Choose a JSON package of 64 KiB or less.';
        return;
      }
      preview.disabled = picker.disabled = true;
      status.textContent = 'Checking package…';
      try {
        await review(output, new Uint8Array(await file.arrayBuffer()));
        status.textContent = '';
      } catch (error) {
        status.textContent = error.message;
      } finally {
        preview.disabled = picker.disabled = false;
      }
    });
    root.append(el('h2', 'Tool packages'),
      el('p', 'Import a shared tool or download one from its tab. Packages contain the layout and setup notes, not published results.', 'muted'),
      label, preview, status, output);
    container.replaceChildren(root);
  }

  window.MyPlaceHermesTools = Object.freeze({list, render, renderCommunity, review});
})();
