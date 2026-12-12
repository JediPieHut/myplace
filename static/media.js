(() => {
  'use strict';

  const services = {sonarr: 'Sonarr', radarr: 'Radarr', plex: 'Plex', qbittorrent: 'qBittorrent'};
  const arr = {radarr: 'Films · Radarr', sonarr: 'Series · Sonarr'};
  const number = new Intl.NumberFormat(undefined, {maximumFractionDigits: 1});

  function node(tag, className = '', text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function button(text, type = 'button') {
    const element = node('button', 'button', text);
    element.type = type;
    return element;
  }

  function rate(value) {
    if (!Number.isFinite(value)) return 'Unknown';
    const units = ['B/s', 'KiB/s', 'MiB/s', 'GiB/s', 'TiB/s'];
    let index = 0;
    while (value >= 1024 && index < units.length - 1) {
      value /= 1024;
      index++;
    }
    return `${number.format(value)} ${units[index]}`;
  }

  function statusHint(config) {
    return config?.status === 'invalid_config' ? 'Check the server settings.' : 'Not configured.';
  }

  function renderStatus(key, card, data) {
    if (key === 'plex') {
      card.replaceChildren(node('p', 'media-note', `${data.libraries} ${data.libraries === 1 ? 'library' : 'libraries'}`));
      return;
    }
    if (key === 'qbittorrent') {
      const metrics = node('dl', 'media-metrics');
      for (const [label, value] of [
        ['Connection', data.connection], ['Download', rate(data.download_bytes_per_second)],
        ['Upload', rate(data.upload_bytes_per_second)],
      ]) metrics.append(node('dt', '', label), node('dd', '', value));
      card.replaceChildren(metrics);
      return;
    }
    if (!data.total) {
      card.replaceChildren(node('p', 'media-note', 'Queue is empty.'));
      return;
    }
    const summary = data.items.length < data.total ? `Showing ${data.items.length} of ${data.total} queued` : `${data.total} queued`;
    const list = node('ul', 'media-queue');
    for (const item of data.items) {
      const row = node('li');
      const title = node('strong', '', item.title);
      const details = node('span', 'media-note', item.state.replace(/([a-z])([A-Z])/g, '$1 $2').toLowerCase());
      row.append(title, details);
      if (Number.isFinite(item.progress)) {
        const progress = node('progress');
        progress.max = 100;
        progress.value = item.progress;
        progress.setAttribute('aria-label', `Download progress for ${item.title}`);
        row.append(progress, node('span', 'media-note', `${number.format(item.progress)}%`));
      }
      list.append(row);
    }
    card.replaceChildren(node('p', 'media-note', summary), list);
  }

  function mount(root, _tab, context = {}) {
    const controller = new AbortController();
    const {signal} = controller;
    let config = {};
    let searchResults = null;
    let searching = false;
    const pending = new Set();
    const cards = {};
    const statusTokens = {};

    const view = node('div', 'media-view');
    const searchPanel = node('section', 'media-panel');
    const bar = node('form', 'media-search');
    const typeLabel = node('label', '', 'Type');
    const type = node('select');
    const titleLabel = node('label', '', 'Title');
    const title = node('input');
    title.type = 'search';
    title.minLength = 2;
    title.maxLength = 160;
    title.autocomplete = 'off';
    title.required = true;
    const submit = button('Search', 'submit');
    submit.classList.add('primary');
    typeLabel.append(type);
    titleLabel.append(title);
    bar.append(typeLabel, titleLabel, submit);
    const hint = node('p', 'media-note', 'Checking for Sonarr and Radarr settings…');
    const results = node('ul', 'media-results');
    const searchMessage = node('p', 'media-note');
    searchMessage.setAttribute('role', 'status');
    searchPanel.append(node('h2', '', 'Find a film or series'), bar, hint, searchMessage, results);

    const statusSection = node('section', 'media-services');
    const statusHeader = node('div', 'media-service-header');
    const refresh = button('Refresh status');
    const statusMessage = node('p', 'media-note');
    statusMessage.setAttribute('role', 'status');
    statusHeader.append(node('h2', '', 'Service status'));
    (context.actions || statusHeader).append(refresh);
    const statusGrid = node('div', 'media-grid');
    for (const [key, label] of Object.entries(services)) {
      const panel = node('section', 'media-panel');
      cards[key] = node('div', '', 'Checking settings…');
      panel.append(node('h3', '', label), cards[key]);
      statusGrid.append(panel);
    }
    statusSection.append(statusHeader, statusMessage, statusGrid);
    view.append(searchPanel, statusSection);
    root.replaceChildren(view);

    function dispose() {
      controller.abort();
      context.signal?.removeEventListener('abort', dispose);
      refresh.remove();
    }
    if (context.signal?.aborted) {
      dispose();
      return dispose;
    }
    context.signal?.addEventListener('abort', dispose, {once: true});

    async function api(path, method = 'GET') {
      const response = await fetch(`/api/media${path}`, {
        signal, method, cache: 'no-store', credentials: 'same-origin', redirect: 'error',
      });
      const data = await response.json();
      if (!response.ok) {
        const detail = typeof data?.detail === 'string' ? data.detail : 'Request failed. Try again.';
        const error = new Error(detail);
        error.status = response.status;
        throw error;
      }
      return data;
    }

    function updateControls() {
      const previous = type.value;
      type.replaceChildren();
      for (const [key, label] of Object.entries(arr)) {
        const option = node('option', '', label);
        option.value = key;
        option.disabled = config[key]?.status !== 'configured';
        type.append(option);
      }
      const available = Object.keys(arr).filter(key => config[key]?.status === 'configured');
      type.value = available.includes(previous) ? previous : (available[0] || Object.keys(arr)[0]);
      type.disabled = searching || !available.length;
      title.disabled = !available.length;
      submit.disabled = searching || !available.length;
      const current = config[type.value];
      hint.textContent = !available.length ? 'Configure Sonarr or Radarr on the MyPlace server to search.' :
        current?.can_add ? '' : `Set a quality profile and root folder for ${services[type.value]} to add titles.`;
    }

    function renderResults() {
      results.replaceChildren();
      if (!searchResults) return;
      const {key, items} = searchResults;
      for (const item of items) {
        const row = node('li', 'media-result');
        const name = node('strong', '', item.year ? `${item.title} (${item.year})` : item.title);
        row.append(name);
        if (item.already_added) {
          row.append(node('span', 'media-note', `In ${services[key]}`));
        } else if (config[key]?.can_add) {
          const add = button(`Add to ${services[key]}`);
          const requestKey = `${key}:${item.id}`;
          add.disabled = pending.has(requestKey);
          add.setAttribute('aria-label', `Add ${name.textContent} to ${services[key]}`);
          add.addEventListener('click', async () => {
            if (pending.has(requestKey)) return;
            pending.add(requestKey);
            add.disabled = true;
            add.textContent = 'Adding…';
            searchMessage.textContent = '';
            try {
              await api(`/${key}/add/${item.id}`, 'POST');
              if (signal.aborted) return;
              item.already_added = true;
              searchMessage.textContent = `Added ${name.textContent} to ${services[key]}.`;
              void refreshCard(key);
            } catch (error) {
              if (signal.aborted) return;
              searchMessage.textContent = error.status ? error.message : `Could not confirm the add. Check ${services[key]} before retrying.`;
            } finally {
              pending.delete(requestKey);
              if (!signal.aborted) {
                if (add.isConnected && item.already_added) {
                  const confirmed = node('span', 'media-note', `In ${services[key]}`);
                  confirmed.tabIndex = -1;
                  const focused = document.activeElement === add;
                  add.replaceWith(confirmed);
                  if (focused) confirmed.focus();
                } else if (add.isConnected) {
                  add.disabled = false;
                  add.textContent = `Add to ${services[key]}`;
                } else {
                  if (item.already_added && searchResults?.key === key) {
                    const matching = searchResults.items.find(entry => entry.id === item.id);
                    if (matching) matching.already_added = true;
                  }
                  renderResults();
                }
              }
            }
          });
          row.append(add);
        }
        results.append(row);
      }
    }

    async function refreshCard(key) {
      const token = (statusTokens[key] || 0) + 1;
      statusTokens[key] = token;
      const card = cards[key];
      if (config[key]?.status !== 'configured') {
        card.replaceChildren(node('p', 'media-note', statusHint(config[key])));
        return;
      }
      card.replaceChildren(node('p', 'media-note', 'Checking status…'));
      try {
        const data = await api(`/${key}/status`);
        if (!signal.aborted && statusTokens[key] === token) renderStatus(key, card, data);
      } catch {
        if (!signal.aborted && statusTokens[key] === token) {
          card.replaceChildren(node('p', 'media-note', 'Could not reach this service.'));
        }
      }
    }

    async function refreshAll() {
      refresh.disabled = true;
      statusMessage.textContent = 'Refreshing service status…';
      try {
        config = (await api('')).services;
        if (signal.aborted) return;
        updateControls();
        renderResults();
        await Promise.all(Object.keys(services).map(refreshCard));
        if (!signal.aborted) statusMessage.textContent = 'Service status refreshed.';
      } catch (error) {
        if (signal.aborted) return;
        config = {};
        updateControls();
        renderResults();
        for (const [key, card] of Object.entries(cards)) {
          statusTokens[key] = (statusTokens[key] || 0) + 1;
          card.replaceChildren(node('p', 'media-note', 'Status unknown.'));
        }
        statusMessage.textContent = error.status === 409 || error.status === 404 ?
          'Install and enable Media to use these services.' : 'Could not load service settings. Try refreshing.';
      } finally {
        refresh.disabled = false;
      }
    }

    bar.addEventListener('submit', async event => {
      event.preventDefault();
      const term = title.value.trim();
      const key = type.value;
      if (searching || config[key]?.status !== 'configured') return;
      if (term.length < 2) {
        searchMessage.textContent = 'Enter at least two characters.';
        return;
      }
      searching = true;
      updateControls();
      searchResults = null;
      renderResults();
      searchMessage.textContent = `Searching ${services[key]}…`;
      try {
        const data = await api(`/${key}/search?${new URLSearchParams({q: term})}`);
        if (signal.aborted) return;
        searchResults = {key, items: data.results};
        renderResults();
        const count = data.results.length;
        searchMessage.textContent = count ? `${count} ${count === 1 ? 'result' : 'results'} in ${services[key]}.` : 'No titles found.';
      } catch (error) {
        if (!signal.aborted) searchMessage.textContent = error.status ? error.message : 'Search failed. Try again.';
      } finally {
        searching = false;
        if (!signal.aborted) updateControls();
      }
    }, {signal});
    type.addEventListener('change', () => {
      searchResults = null;
      renderResults();
      searchMessage.textContent = '';
      updateControls();
    }, {signal});
    refresh.addEventListener('click', refreshAll, {signal});
    updateControls();
    void refreshAll();
    return dispose;
  }

  window.MyPlaceMedia = {mount};
})();