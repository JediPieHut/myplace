'use strict';

const $ = (id) => document.getElementById(id);
const view = $('view');
const nav = $('navigation');
const notice = $('announcement');
const dialog = $('confirm-dialog');
const tools = new Set(['budget', 'games']);
const supported = new Set(['system', 'tracker', 'agents', 'media', 'listings', 'ideas', 'research', 'todoist', 'recipes', ...tools]);
const suggested = [
  ['system', 'Open System', 'See this host’s CPU, memory and disk use. No settings needed.'],
  ['budget', 'Open Budget', 'Choose your pay schedule and enter your income.'],
  ['games', 'Open Games', 'Add a game or import your library.'],
];
const isAgents = (tab) => tab?.id === 'agents' && tab.kind === 'agents';
const market = { id: '/marketplace', name: 'Marketplace', kind: 'marketplace' };
const iconPaths = {
  system: 'M3 12h4l3-7 4 14 3-7h4',
  agents: 'M12 3v4 M10 3h4 M5 7h14v12H5z M2 11v4 M22 11v4 M9 11v2 M15 11v2 M9 16h6',
  'custom-tool': 'M12 3v6 M9 6h6 M4 10h16v10H4z M8 15h2 M14 14l2 2-2 2',
  tracker: 'M3 5h2 M9 5h12 M3 12h2 M9 12h12 M3 19h2 M9 19h12',
  budget: 'M3 7h18v13H3z M16 12h5v4h-5z M3 7l13-4 2 4',
  games: 'M7 8h10c2 0 3 2 4 8 .3 2-1 3-3 2l-3-3H9l-3 3c-2 1-3.3 0-3-2 1-6 2-8 4-8z M7 12h4 M9 10v4 M16 12h.01 M19 12h.01',
  marketplace: 'M4 10h16v11H4z M3 10l2-6h14l2 6 M8 4l-1 6 M16 4l1 6 M9 21v-6h6v6',
  tab: 'M4 4h16v16H4z M4 8h16',
  refresh: 'M20 11a8 8 0 1 0-2 7 M20 5v6h-6',
};

let tabs = [];
let customTools = [];
let toolRequest = 0;
let route;
let implicitRoute = !location.hash;
let routeEntry = history.state?.myplaceEntry ?? 0;
let currentView;
let viewIsDirty;
let mutating = false;
let loadingTabs = false;
const pendingWrites = new Map();
const themes = { aurora: '#060918', midnight: '#101216', daylight: '#f0f3f9' };

function el(tag, className = '', text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function icon(type) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  const path = document.createElementNS(svg.namespaceURI, 'path');
  svg.setAttribute('class', 'icon');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  path.setAttribute('d', Object.hasOwn(iconPaths, type) ? iconPaths[type] : iconPaths.tab);
  svg.append(path);
  return svg;
}

function button(label, fn, className = 'button', iconType) {
  const node = el('button', className, label);
  node.type = 'button';
  if (iconType) node.prepend(icon(iconType));
  if (fn) node.addEventListener('click', fn);
  return node;
}

function announce(message, error = false) {
  notice.classList.toggle('is-error', error);
  notice.textContent = message;
}

function message(root, text, retry) {
  const box = el('div', 'empty-state');
  box.append(el('p', 'muted', text));
  if (retry) box.append(button('Try again', retry));
  root.replaceChildren(box);
}

async function api(path, { method = 'GET', body, signal, etag, raw = false } = {}) {
  const options = { method, signal, mode: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' } };
  if (etag !== undefined) options.headers['If-Match'] = etag;
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  if (!response.ok) throw Object.assign(new Error(`Request failed (${response.status})`), { status: response.status });
  if (raw) return response;
  if (method !== 'GET' || response.status === 204) return null;
  return response.json();
}

function applyTheme(theme) {
  const value = Object.hasOwn(themes, theme) ? theme : 'aurora';
  document.documentElement.dataset.theme = value;
  $('theme').value = value;
  document.querySelector('meta[name="theme-color"]').content = themes[value];
}

try { applyTheme(localStorage.getItem('myplace-theme')); } catch { applyTheme('aurora'); }
$('theme').addEventListener('change', (event) => {
  applyTheme(event.target.value);
  try { localStorage.setItem('myplace-theme', event.target.value); } catch { /* The theme still works for this visit. */ }
});

const enabled = (tab) => tab.installed && tab.enabled;
const hashFor = (id) => id === market.id ? '#/marketplace' : id.startsWith('tool:') ? `#tool:${encodeURIComponent(id.slice(5))}` : `#${encodeURIComponent(id)}`;
const tabName = (tab) => isAgents(tab) ? 'Hermes' : tab.name;
const fallbackTab = () => tabs.find((tab) => isAgents(tab) && enabled(tab)) ??
  tabs.find((tab) => tab.kind === 'system' && enabled(tab)) ?? tabs.find(enabled) ?? customTools[0] ?? market;
const dataPath = (tab) => `/api/data/${encodeURIComponent(tab.id)}`;

function link(tab, className, label = tab.name, withIcon = false, beforeFollow) {
  const node = el('a', className, label);
  node.href = hashFor(tab.id);
  if (withIcon) node.prepend(icon(tab.kind));
  node.addEventListener('click', (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    implicitRoute = false;
    beforeFollow?.();
    renderRoute({ focus: true, hash: node.hash });
  });
  return node;
}

function renderNav() {
  const rank = (tab) => isAgents(tab) ? 0 : tab.kind === 'system' ? 1 : 2;
  const active = tabs.filter(enabled).sort((a, b) => rank(a) - rank(b));
  const group = el('div', 'workspace-links');
  const itemFor = (tab) => {
    const item = link(tab, `nav-link${tab === market ? ' nav-market' : ''}`, tabName(tab), true);
    if (tab.id === route) item.setAttribute('aria-current', 'page');
    return item;
  };
  const old = nav.querySelector('.workspace-links');
  const left = old?.scrollLeft ?? 0;
  const top = old?.scrollTop ?? 0;
  group.append(...active.map(itemFor));
  if (customTools.length) {
    const label = el('p', 'nav-group-label', 'Your tools');
    label.setAttribute('aria-hidden', 'true');
    group.append(label, ...customTools.map(itemFor));
  }
  nav.replaceChildren(group, itemFor(market));
  group.scrollLeft = left;
  group.scrollTop = top;
  const selected = group.querySelector('[aria-current="page"]');
  if (selected) {
    const item = selected.getBoundingClientRect();
    const list = group.getBoundingClientRect();
    if (item.right > list.right) group.scrollLeft += item.right - list.right + 4;
    else if (item.left < list.left) group.scrollLeft -= list.left - item.left + 4;
    if (item.bottom > list.bottom) group.scrollTop += item.bottom - list.bottom + 4;
    else if (item.top < list.top) group.scrollTop -= list.top - item.top + 4;
  }
}

function viewHeader(title, description = '') {
  $('view-title').textContent = title;
  $('view-description').textContent = description;
  $('view-description').hidden = !description;
  $('view-actions').replaceChildren();
  document.title = `${title} · MyPlace`;
}

function renderRoute({ focus = false, force = false, hash = location.hash } = {}) {
  if (loadingTabs) return;
  const fragment = hash.slice(1);
  let requested;
  try { requested = decodeURIComponent(fragment); } catch { requested = fragment; }
  if (requested === 'marketplace' && !tabs.some((item) => item.id === requested)) requested = market.id;
  const fallback = fallbackTab();
  const next = requested || fallback.id;
  if ((route !== next || force) && viewIsDirty?.() &&
      !window.confirm('This tab has unsaved changes. Leave and discard them?')) {
    if (location.hash !== hashFor(route)) {
      const entry = history.state?.myplaceEntry;
      // Undo Back/Forward without replacing the destination's history entry.
      if (Number.isInteger(entry) && entry !== routeEntry) history.go(routeEntry - entry);
      else history.replaceState({ myplaceEntry: ++routeEntry }, '', hashFor(route));
    }
    return;
  }
  if (requested && location.hash !== hash) {
    history.pushState({ myplaceEntry: ++routeEntry }, '', hash);
  } else {
    const entry = history.state?.myplaceEntry;
    if (Number.isInteger(entry)) routeEntry = entry;
    else if (route !== undefined) routeEntry++;
    if (!requested || entry !== routeEntry) history.replaceState({ myplaceEntry: routeEntry }, '', requested ? hash : hashFor(next));
  }
  if (route === next && !force) {
    if (focus) $('view-title').focus();
    return;
  }
  route = next;
  currentView?.abort();
  viewIsDirty = undefined;
  const controller = new AbortController();
  currentView = controller;
  announce('');
  renderNav();
  const tab = tabs.find((item) => item.id === next);
  const tool = customTools.find((item) => item.id === next);
  if (tool) {
    viewHeader(tool.name, tool.description);
    renderCustomTool(tool, controller.signal);
  } else if (next === market.id) {
    viewHeader('Marketplace', 'Add bundled tabs, import trackers or share tools you built with Hermes.');
    renderMarket();
  } else if (!tab || !enabled(tab)) {
    viewHeader(tab ? tabName(tab) : 'Tab not found');
    message(view, tab?.installed ? 'This tab is disabled.' : tab ? 'This tab is not installed.' : 'This tab is not in the catalogue.');
    view.firstElementChild.append(link(market, 'button primary', 'Open marketplace'));
  } else {
    viewHeader(tabName(tab), isAgents(tab) ? 'Local processes, sessions, models, skills and scheduled work.' :
      tab.kind === 'system' ? 'Resource use on this host.' : tab.description);
    const root = el('div', 'tab-content');
    view.replaceChildren(root);
    const context = {
      signal: controller.signal,
      actions: $('view-actions'),
      openBuildGuide: openAiGuide,
      watchDirty(check) { if (!controller.signal.aborted) viewIsDirty = check; },
    };
    // Optional tab overrides share the route signal for cleanup when the view changes.
    const plugins = window.MyPlacePlugins;
    if (plugins?.has(tab.id)) {
      const renderDefault = (target = root) => renderBuiltin(target, tab, context);
      Promise.resolve().then(() => !context.signal.aborted && plugins.mount(root, tab, { ...context, renderDefault })).catch(() => {
        if (!context.signal.aborted) message(root, 'The tab could not load.', () => renderRoute({ force: true }));
      });
    } else renderBuiltin(root, tab, context);
  }
  if (focus) $('view-title').focus();
}

function renderBuiltin(root, tab, context) {
  if (context.signal.aborted) return;
  if (['system','agents'].includes(tab.kind)) return window.MyPlaceTelemetry.mount(root,tab,context);
  if (tab.kind === 'media') return window.MyPlaceMedia.mount(root,tab,context);
  if (tab.kind === 'listings') return window.MyPlaceWatches.mount(root,tab,context);
  if (['research','ideas'].includes(tab.kind)) return window.MyPlaceLibrary.mount(root,tab,context);
  if (['todoist','recipes'].includes(tab.kind)) return window.MyPlaceLife.mount(root,tab,context);
  if (tab.kind === 'budget') return window.MyPlaceBudget.mount(root,tab,context);
  if (tab.kind === 'tracker') {
    return Promise.resolve().then(() => !context.signal.aborted && window.MyPlaceTracker.mount(root, tab)).catch(() => {
      if (!context.signal.aborted) message(root, 'Could not open this tracker. Reload to try again.');
    });
  }
  if (!tools.has(tab.kind)) return message(root, 'This tab type is not supported.');
  if (typeof window.MyPlaceTools?.mount !== 'function') return message(root, 'The tab could not load. Reload the page to try again.');
  const storage = {
    load: () => getData(tab, context.signal),
    save: (data, etag) => putData(tab, data, etag),
    conflict: (status) => showDataConflict(status, tab),
  };
  return Promise.resolve().then(() => !context.signal.aborted && window.MyPlaceTools.mount(root, tab, { ...context, storage })).catch(() => {
    if (!context.signal.aborted) message(root, 'The tab could not load.', () => renderRoute({ force: true }));
  });
}

// Keep the fragment for navigation; the skip link moves focus without changing it.
document.querySelector('.skip-link').addEventListener('click', (event) => {
  event.preventDefault();
  $('workspace').focus();
});
window.addEventListener('hashchange', () => {
  implicitRoute = !location.hash;
  renderRoute({ focus: true });
});
window.addEventListener('beforeunload', (event) => {
  if (pendingWrites.size || viewIsDirty?.()) {
    event.preventDefault();
    event.returnValue = true;
  }
});

async function fetchTabs() {
  const result = await api('/api/tabs');
  if (!Array.isArray(result?.tabs)) throw new Error('Invalid catalogue');
  tabs = result.tabs.filter((tab) => supported.has(tab?.kind) && typeof tab.id === 'string' && tab.id &&
    tab.id !== market.id && typeof tab.name === 'string');
}

async function fetchCustomTools() {
  const loader = window.MyPlaceHermesTools;
  if (!loader) return;
  const request = ++toolRequest;
  const definitions = await loader.list();
  if (request !== toolRequest) return;
  customTools = definitions.filter((item) => typeof item?.id === 'string' && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(item.id) &&
    typeof item.title === 'string').map((item) => ({ id: `tool:${item.id}`, key: item.id, name: item.title,
    description: typeof item.description === 'string' ? item.description : '', kind: 'custom-tool' }));
}

document.addEventListener('myplace:tools-changed', async () => {
  try {
    await fetchCustomTools();
    if (!loadingTabs) {
      renderNav();
      renderMarketTools($('market-tools'));
    }
  } catch { announce('Could not refresh your tools. Reload the page to try again.', true); }
});

function renderCustomTool(tool, signal) {
  const root = el('div', 'tab-content');
  view.replaceChildren(root);
  Promise.resolve().then(() => !signal.aborted && window.MyPlaceHermesTools.render(root, tool.key)).catch(() => {
    if (!signal.aborted) message(root, 'Could not open this tool.', () => renderCustomTool(tool, signal));
  });
}

async function loadTabs() {
  if (loadingTabs) return;
  loadingTabs = true;
  view.replaceChildren(el('p', 'muted', 'Loading tabs…'));
  try {
    await Promise.all([fetchTabs(), fetchCustomTools().catch(() => {})]);
    loadingTabs = false;
    renderRoute({ force: true });
    void checkSetup(true);
  } catch {
    loadingTabs = false;
    message(view, 'Could not load tabs.', loadTabs);
  }
}

function marketCard(tab) {
  const card = el('article', 'panel market-card');
  card.id = `market-${tab.id}`;
  const cardTop = el('div', 'market-top');
  const mark = el('span', 'tile-icon');
  mark.append(icon(tab.kind));
  const status = el('span', `badge${enabled(tab) ? ' active' : ''}`, enabled(tab) ? 'Active' : tab.installed ? 'Installed' : 'Available');
  cardTop.append(mark, status);
  const title = el('h3', '', tabName(tab));
  title.tabIndex = -1;
  const version = el('span', 'version', tab.version ? `v${tab.version}` : '');
  const description = el('p', 'muted', isAgents(tab) ? 'See local processes, sessions, models, skills and scheduled work.' : tab.description ?? '');
  const actions = el('div', 'actions market-actions');
  if (isAgents(tab)) {
    const detection = el('p', 'muted market-detection', 'Checking for Hermes…');
    detection.setAttribute('role', 'status');
    const controls = el('div', 'actions');
    actions.append(controls);
    queueMicrotask(() => updateMarketHermes(tab, detection, controls));
    card.append(cardTop, title, version, description, detection, actions);
    return card;
  }
  if (!tab.installed) actions.append(actionButton(tab, 'install', 'Install', 'button primary'));
  else {
    if (enabled(tab)) {
      const open = link(tab, 'button primary', 'Open');
      open.setAttribute('aria-label', `Open ${tab.name}`);
      actions.append(open, actionButton(tab, 'disable', 'Disable'));
    } else actions.append(actionButton(tab, 'enable', 'Activate', 'button primary'));
    actions.append(actionButton(tab, 'uninstall', 'Uninstall', 'button quiet'));
  }
  if (tab.kind === 'tracker') {
    const download = el('a', 'button quiet', 'Download manifest');
    download.href = `/api/tabs/${encodeURIComponent(tab.id)}/manifest`;
    download.download = `${tab.id}.json`;
    download.setAttribute('aria-label', `Download ${tab.name} manifest`);
    actions.append(download);
  }
  if (tab.available_version) description.append(el('span', 'market-update', `Available: v${tab.available_version}`));
  card.append(cardTop, title, version, description, actions);
  return card;
}

function marketSection(title, entries) {
  const section = el('section', 'market-section');
  section.append(el('h2', '', title));
  if (entries.length) {
    const list = el('div', 'catalogue');
    list.append(...entries.map(marketCard));
    section.append(list);
  }
  return section;
}

function renderMarketTools(root) {
  if (!root) return;
  const cards = customTools.map((tool) => {
    const card = el('article', 'panel market-card');
    const actions = el('div', 'actions market-actions');
    const download = el('a', 'button', 'Download package');
    download.href = `/api/hermes-tools/${encodeURIComponent(tool.key)}/export`;
    download.download = `${tool.key}.tool.json`;
    download.setAttribute('aria-label', `Download ${tool.name} package`);
    actions.append(link(tool, 'button primary', `Open ${tool.name}`), download);
    card.append(el('h3', '', tool.name), el('p', 'muted', tool.description), actions);
    return card;
  });
  const list = el('div', 'catalogue');
  list.append(...cards);
  const intro = el('div', 'market-tools-intro');
  intro.append(el('p', 'muted', cards.length ? 'Packages include the layout and setup notes, not published results.' :
    'No custom tools yet. Import a package or ask Hermes to build a tab.'), button('Build a tab with Hermes', openAiGuide));
  root.replaceChildren(el('h2', '', 'Your tools'), intro, ...(cards.length ? [list] : []));
}

function renderMarket(focusTab) {
  const builtin = tabs.filter((tab) => tab.community !== true && !isAgents(tab));
  const hermes = marketSection('Local Hermes', tabs.filter(isAgents));
  const localTools = el('section', 'market-section');
  localTools.id = 'market-tools';
  renderMarketTools(localTools);
  const packages = el('section', 'market-section');
  const packageHost = el('div');
  packages.append(packageHost);
  const loadPackages = () => {
    const failure = (text, retry) => {
      message(packageHost, text, retry);
      packageHost.prepend(el('h2', '', 'Tool packages'));
    };
    if (!window.MyPlaceHermesTools) return failure('Tool packages are unavailable.');
    Promise.resolve().then(() => window.MyPlaceHermesTools.renderCommunity(packageHost)).catch(() => {
      if (packageHost.isConnected) failure('Could not load tool packages.', loadPackages);
    });
  };
  const imported = tabs.filter((tab) => tab.community === true);
  const bundled = marketSection('Bundled tabs', builtin);
  if (!builtin.length) bundled.append(el('p', 'muted', 'No bundled tabs are available.'));
  const community = marketSection('Community', imported);
  const example = el('a', 'button', 'Download garden tracker example');
  example.href = '/static/garden.json';
  example.download = 'garden.json';
  const intro = el('div', 'empty-state market-community');
  intro.append(el('p', 'muted', imported.length ? 'Trackers you import appear here.' : 'No imported trackers yet. Choose a tracker JSON file or try the bundled example.'));
  const actions = el('div', 'actions');
  const importButton = button('Import tracker', openImport, 'button primary');
  importButton.disabled = mutating;
  actions.append(importButton, example);
  intro.append(actions);
  community.firstChild.after(intro);
  view.replaceChildren(...(tabs.some(isAgents) ? [hermes] : []), localTools, packages, bundled, community);
  loadPackages();
  window.MyPlacePlugins?.market(view, fetchTabs);
  if (focusTab) document.getElementById(`market-${focusTab}`)?.querySelector('h3').focus({ preventScroll: true });
}

async function updateMarketHermes(tab, detection, controls) {
  if (!detection.isConnected) return;
  detection.textContent = 'Checking for Hermes…';
  controls.replaceChildren();
  try {
    const status = await api('/api/hermes/status', { signal: currentView.signal });
    if (!detection.isConnected) return;
    const connected = status.enabled && status.opted_in;
    if (connected || status.detected) {
      detection.textContent = connected ? status.status === 'connected' ? 'Connected. MyPlace can read local Hermes activity.' :
        status.detected ? 'Access is allowed, but no readable Hermes profile is selected.' :
          'Access is allowed, but Hermes was not found on this host.' :
        'Hermes detected. Connecting activates Agents and allows MyPlace to read local activity.';
      if (connected) {
        controls.append(link(tab, 'button primary', 'Open Hermes'));
        const disconnect = button('Disconnect Hermes', () => changeHermes(false));
        disconnect.disabled = mutating;
        controls.append(disconnect);
      } else {
        const connect = button('Connect Hermes', () => changeHermes(true), 'button primary');
        connect.disabled = mutating;
        controls.append(connect);
      }
    } else {
      detection.textContent = 'Hermes was not found on this host.';
      controls.append(button('Check again', () => updateMarketHermes(tab, detection, controls)));
    }
    if (tab.installed) controls.append(actionButton(tab, 'uninstall', 'Uninstall', 'button quiet'));
  } catch {
    if (!detection.isConnected) return;
    detection.textContent = 'Could not check for Hermes.';
    controls.append(button('Try again', () => updateMarketHermes(tab, detection, controls)));
  }
}

async function changeHermes(connect) {
  if (mutating) return;
  mutating = true;
  view.querySelectorAll('#market-agents button').forEach((control) => { control.disabled = true; });
  try {
    if (connect) {
      await enableAgents();
      await saveSetupConsent(true);
      setupControl.hidden = true;
    } else {
      await saveSetupConsent(false);
      await api('/api/tabs/agents/disable', { method: 'POST' });
    }
    await fetchTabs();
    const status = await api('/api/hermes/status');
    if (status.opted_in !== connect || status.enabled !== connect) throw new Error('Connection change not confirmed');
    announce(connect ? 'Hermes connected.' : 'Hermes disconnected.');
  } catch {
    await fetchTabs().catch(() => {});
    announce('Could not confirm the Hermes connection change. Try again.', true);
  } finally {
    mutating = false;
    renderNav();
    if (route === market.id) renderMarket('agents');
    else if (route === 'agents') renderRoute({ force: true });
  }
}

function openImport() {
  const modal = $('import-dialog');
  const form = $('import-form');
  const file = $('manifest-file');
  const feedback = $('import-feedback');
  const submit = $('import-submit');
  if (mutating || modal.open) return;
  form.reset();
  feedback.textContent = '';
  modal.showModal();
  $('import-cancel').onclick = () => modal.close();
  form.onsubmit = async (event) => {
    event.preventDefault();
    const manifest = file.files[0];
    if (mutating || !manifest) return;
    mutating = true;
    file.disabled = submit.disabled = true;
    feedback.textContent = 'Importing…';
    let imported = false;
    try {
      if (manifest.size > 64 * 1024) throw new Error('Choose a manifest of 64 KiB or less.');
      const body = await manifest.text();
      let candidate;
      try { candidate = JSON.parse(body); } catch { throw new Error('Choose a valid JSON file.'); }
      if (candidate?.kind !== 'tracker') throw new Error('Only tracker JSON files can be imported.');
      const response = await fetch('/api/import', {
        method: 'POST', mode: 'same-origin', headers: { 'Content-Type': 'application/json' }, body,
      });
      if (!response.ok) {
        const error = await response.json().catch(() => null);
        throw new Error(typeof error?.detail === 'string' ? error.detail : 'Could not import this manifest.');
      }
      imported = true;
      const result = await response.json();
      await fetchTabs();
      if (!tabs.some((item) => item.id === result.id)) throw new Error('Import not in the catalogue');
      modal.close();
      renderNav();
      mutating = false;
      if (route === market.id) renderMarket(result.id);
      announce(`Imported ${result.name}.`);
    } catch (error) {
      const text = imported ? 'Imported the manifest, but could not refresh the marketplace. Reload the page.' : error.message;
      if (modal.open) feedback.textContent = text;
      else announce(text, true);
    } finally {
      mutating = false;
      file.disabled = submit.disabled = false;
    }
  };
}

function actionButton(tab, action, label, style) {
  const control = button(label, () => changeTab(tab, action), style);
  control.setAttribute('aria-label', `${label} ${tab.name}`);
  control.dataset.tabAction = action;
  control.disabled = mutating;
  return control;
}

function confirmUninstall(tab) {
  $('confirm-description').textContent = `Remove ${tab.name} from this workspace? Saved data is kept.`;
  const form = dialog.querySelector('form');
  dialog.returnValue = 'cancel';
  dialog.showModal();
  return new Promise((resolve) => {
    const listeners = new AbortController();
    const finish = (confirmed) => {
      listeners.abort();
      dialog.close();
      resolve(confirmed);
    };
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      finish(event.submitter?.value === 'uninstall');
    }, { signal: listeners.signal });
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      finish(false);
    }, { signal: listeners.signal });
  });
}

async function changeTab(tab, action) {
  if (mutating) return;
  if (pendingWrites.has(tab.id)) {
    announce('Save or discard your changes before changing this tab.', true);
    return;
  }
  if (action === 'uninstall' && !await confirmUninstall(tab)) return;
  mutating = true;
  view.querySelectorAll('[data-tab-action]').forEach((item) => { item.disabled = true; });
  const verbs = { install: 'Installed', enable: 'Activated', disable: 'Disabled', uninstall: 'Uninstalled' };
  try {
    if (isAgents(tab) && action === 'uninstall' && (await setupState()).hermes_opt_in) await saveSetupConsent(false);
    await api(`/api/tabs/${encodeURIComponent(tab.id)}/${action}`, { method: 'POST' });
    await fetchTabs();
    const updated = tabs.find((item) => item.id === tab.id);
    const confirmed = action === 'uninstall' ? !updated?.installed : action === 'install' ? updated?.installed
      : action === 'enable' ? enabled(updated ?? {}) : updated?.installed && !updated.enabled;
    if (!confirmed) throw new Error('Tab change not confirmed');
    renderNav();
    if (route === tab.id && !enabled(updated ?? {})) renderRoute({ force: true });
    announce(`${verbs[action]} ${tab.name}.`);
  } catch {
    announce('Could not confirm the change. Try again or reload the page.', true);
  } finally {
    mutating = false;
    if (route === market.id) renderMarket(tab.id);
  }
}

async function getData(tab, signal) {
  await pendingWrites.get(tab.id)?.catch(() => {});
  const response = await api(dataPath(tab), { signal, raw: true });
  const data = await response.json();
  if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Error('Invalid tab data');
  return { data, etag: dataETag(response) };
}

const validETag = (etag) => typeof etag === 'string' && /^"[^"\s]*"$/.test(etag);

function dataETag(response) {
  const etag = response.headers.get('ETag');
  if (!validETag(etag)) throw new Error('Missing or invalid tab ETag');
  return etag;
}

async function putData(tab, data, etag) {
  if (!validETag(etag)) throw new Error('Missing or invalid tab ETag');
  if (pendingWrites.has(tab.id)) throw new Error('Another save is in progress');
  const write = (async () => {
    const response = await api(dataPath(tab), { method: 'PUT', body: data, etag, raw: true });
    return dataETag(response);
  })();
  pendingWrites.set(tab.id, write);
  try { return await write; }
  finally { pendingWrites.delete(tab.id); }
}

function showDataConflict(status, tab) {
  const latest = el('a', '', 'Open latest in a new tab');
  latest.href = hashFor(tab.id);
  latest.target = '_blank';
  latest.rel = 'noopener noreferrer';
  status.replaceChildren('Not saved: this tab changed in another window. Keep this tab open, review the latest version, and reapply your changes there. ', latest);
}

const setupDialog = $('setup-dialog');
const setupControl = $('open-setup');
const setupFeedback = $('setup-feedback');
const aiDialog = $('ai-guide-dialog');
const setupSelection = new Set();
let setupStep = 1;
let checkingSetup = false;
let setupHermes;
let connectDuringSetup = false;

async function setupState() {
  const state = await api('/api/setup');
  if (typeof state?.completed !== 'boolean') throw new Error('Invalid setup state');
  return state;
}

async function checkSetup(automatic = false) {
  if (checkingSetup || setupDialog.open || mutating) return;
  checkingSetup = true;
  try {
    setupControl.hidden = (await setupState()).completed;
    if (setupControl.hidden || document.querySelector('dialog[open]')) return;
    renderSetup();
    setupDialog.showModal();
    $('setup-title').focus();
    if (setupStep === 1) void detectForSetup();
  } catch {
    setupControl.hidden = false;
    if (!automatic) announce('Could not check setup. Try again.', true);
  } finally {
    checkingSetup = false;
  }
}

const suggestedTabs = () => suggested.flatMap(([id, label, detail]) => {
  const tab = tabs.find((entry) => entry.id === id && entry.kind === id);
  return tab ? [{ tab, label, detail }] : [];
});

function renderSetupHermes(panel) {
  const { detected, status } = setupHermes ?? {};
  const summary = status === 'connected' ? 'Hermes is connected.' : detected ? 'Hermes detected on this host.' :
    status === 'not_detected' ? 'Hermes was not found on this host.' : setupHermes ? 'Could not check for Hermes.' : 'Checking for Hermes…';
  const label = el('p', '', summary);
  label.setAttribute('role', 'status');
  panel.replaceChildren(label);
  const tab = tabs.find(isAgents);
  if (detected && tab && status !== 'connected') {
    const choice = el('label', 'setup-choice');
    const check = el('input');
    check.type = 'checkbox';
    check.checked = connectDuringSetup;
    check.addEventListener('change', () => { connectDuringSetup = check.checked; });
    const copy = el('span');
    copy.append(el('strong', '', 'Connect Hermes'), el('span', 'setup-detail muted',
      'Activate Agents and allow MyPlace to read local Hermes activity. Chats and prompts are not shown.'));
    choice.append(check, icon('agents'), copy);
    panel.append(choice);
  } else if (status !== 'connected') {
    panel.append(el('p', 'muted', 'You can use MyPlace without Hermes and connect later from the Marketplace.'));
    if (setupHermes && !detected) panel.append(button('Check again', detectForSetup, 'button quiet'));
  }
}

let detectionRequest = 0;
async function detectForSetup() {
  const request = ++detectionRequest;
  setupHermes = undefined;
  const panel = $('setup-hermes');
  if (panel) renderSetupHermes(panel);
  const result = await api('/api/hermes/status').catch(() => ({}));
  if (request !== detectionRequest) return;
  setupHermes = result;
  if (panel?.isConnected && !mutating) renderSetupHermes(panel);
}

function renderSetup() {
  const choosing = setupStep === 1;
  const title = $('setup-title');
  $('setup-step').textContent = `Step ${setupStep} of 2`;
  title.textContent = choosing ? 'Welcome to MyPlace' : 'Set up your tabs';
  $('setup-description').textContent = choosing
    ? 'Connect Hermes to see what is running, or choose the tabs you want to use on their own.'
    : 'Open a tab to set it up, or do it later. You can return here from Setup.';
  const options = $('setup-options');
  const actions = $('setup-actions');
  options.replaceChildren();
  actions.replaceChildren();
  setupFeedback.textContent = '';
  if (choosing) {
    const panel = el('div', 'setup-hermes');
    panel.id = 'setup-hermes';
    renderSetupHermes(panel);
    options.append(panel);
    const available = suggestedTabs();
    if (available.length) {
      const fieldset = el('fieldset', 'setup-choices');
      fieldset.append(el('legend', '', 'Suggested tabs'));
      for (const { tab } of available) {
        const label = el('label', 'setup-choice');
        const checkbox = el('input');
        checkbox.type = 'checkbox';
        checkbox.checked = enabled(tab) || setupSelection.has(tab.id);
        checkbox.disabled = enabled(tab);
        const copy = el('span');
        copy.append(el('strong', '', tab.name));
        if (enabled(tab)) copy.append(el('span', 'setup-detail muted', 'Already active'));
        else if (tab.description) copy.append(el('span', 'setup-detail muted', tab.description));
        checkbox.addEventListener('change', () => {
          if (checkbox.checked) setupSelection.add(tab.id);
          else setupSelection.delete(tab.id);
        });
        label.append(checkbox, icon(tab.kind), copy);
        fieldset.append(label);
      }
      options.append(fieldset);
    } else options.append(el('p', 'muted', 'No suggested tabs are available.'));
    actions.append(button('Continue', installSuggested, 'button primary'), button('Skip setup', () => finishSetup(false)));
  } else {
    const active = suggestedTabs().filter(({ tab }) => enabled(tab) && setupSelection.has(tab.id));
    for (const { tab, label, detail } of active) {
      const row = el('div', 'setup-target');
      row.append(link(tab, 'button', label, true, () => setupDialog.close()), el('p', 'muted', detail));
      options.append(row);
    }
    if (connectDuringSetup) options.prepend(el('p', 'muted', 'Finishing setup will activate Agents and connect Hermes.'));
    else if (!active.length) options.append(el('p', 'muted', 'No tabs added.'));
    options.append(link(market, 'button', 'Browse Marketplace', true, () => setupDialog.close()));
    actions.append(button('Finish setup', () => finishSetup(connectDuringSetup), 'button primary'));
  }
  actions.append(button('Build a tab with Hermes', openAiGuide, 'button quiet'));
  if (setupDialog.open) title.focus();
}

function setSetupBusy(busy) {
  mutating = busy;
  for (const control of setupDialog.querySelectorAll('button, input')) {
    if (busy) {
      if (!control.disabled) control.dataset.setupBusy = '';
      control.disabled = true;
    } else if (Object.hasOwn(control.dataset, 'setupBusy')) {
      delete control.dataset.setupBusy;
      control.disabled = false;
    }
  }
  $('setup-options').inert = busy;
}

function closeCompletedSetup() {
  setupDialog.close();
  setupControl.hidden = true;
  $('view-title').focus();
}

async function installSuggested() {
  if (mutating) return;
  setSetupBusy(true);
  setupFeedback.textContent = 'Checking your tabs…';
  try {
    if ((await setupState()).completed) {
      closeCompletedSetup();
      return;
    }
    await fetchTabs();
    for (const { tab } of suggestedTabs()) {
      if (!setupSelection.has(tab.id) || enabled(tab)) continue;
      setupFeedback.textContent = `Adding ${tab.name}…`;
      const path = `/api/tabs/${encodeURIComponent(tab.id)}`;
      if (!tab.installed) await api(`${path}/install`, { method: 'POST' });
      await api(`${path}/enable`, { method: 'POST' });
    }
    await fetchTabs();
    const byId = new Map(tabs.map((tab) => [tab.id, tab]));
    if ([...setupSelection].some((id) => !enabled(byId.get(id) ?? {}))) throw new Error('Tab change not confirmed');
    for (const { tab } of suggestedTabs()) if (enabled(tab)) setupSelection.add(tab.id);
    setupStep = 2;
    renderSetup();
  } catch {
    await fetchTabs().catch(() => {});
    setupFeedback.textContent = 'Could not add all selected tabs. Continue to try again, or skip setup.';
  } finally {
    setSetupBusy(false);
    renderNav();
    if (route === market.id) renderMarket();
  }
}

async function saveSetupConsent(optIn) {
  await api('/api/setup', { method: 'PUT', body: { completed: true, ...(optIn === undefined ? {} : { hermes_opt_in: optIn }) } });
  const verified = await setupState();
  if (!verified.completed || (optIn !== undefined && verified.hermes_opt_in !== optIn)) throw new Error('Setup not confirmed');
}

async function enableAgents() {
  const tab = tabs.find(isAgents);
  if (!tab) throw new Error('Agents is unavailable');
  if (!tab.installed) await api('/api/tabs/agents/install', { method: 'POST' });
  if (!enabled(tab)) await api('/api/tabs/agents/enable', { method: 'POST' });
}

async function finishSetup(connect = false) {
  if (mutating) return;
  setSetupBusy(true);
  setupFeedback.textContent = 'Saving setup…';
  try {
    if (connect) {
      await enableAgents();
      await fetchTabs();
      if (!tabs.some((tab) => isAgents(tab) && enabled(tab))) throw new Error('Activation not confirmed');
    }
    await saveSetupConsent(connect ? true : undefined);
    closeCompletedSetup();
    renderNav();
    if (connect && implicitRoute) renderRoute({ hash: '#agents', force: route === 'agents', focus: true });
    else if (route === market.id) {
      setSetupBusy(false);
      renderMarket();
    }
  } catch {
    setupFeedback.textContent = 'Could not save your setup status. Try again.';
  } finally {
    setSetupBusy(false);
  }
}

function openAiGuide() {
  if (aiDialog.open) return;
  $('ai-guide-feedback').textContent = '';
  aiDialog.showModal();
}

setupControl.addEventListener('click', () => checkSetup());
setupDialog.addEventListener('cancel', (event) => { if (mutating) event.preventDefault(); });
$('open-ai-guide').addEventListener('click', openAiGuide);
$('close-ai-guide').addEventListener('click', () => aiDialog.close());
$('copy-ai-prompt').addEventListener('click', async () => {
  const prompt = $('ai-prompt');
  const feedback = $('ai-guide-feedback');
  try {
    await navigator.clipboard.writeText(prompt.value);
    feedback.textContent = 'Prompt copied.';
  } catch {
    prompt.focus();
    prompt.select();
    feedback.textContent = 'Copy the selected text with your keyboard or the selection menu.';
  }
});

loadTabs();