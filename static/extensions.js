(() => {
  'use strict';
  const base = '/api/extensions';
  const metadataLimit = 64 * 1024;
  const sourceLimit = 1024 * 1024;
  const id = value => typeof value === 'string' && value.length <= 64 && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(value);
  const checksum = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
  const el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const button = (label, run) => {
    const node = el('button', label, 'button');
    node.type = 'button';
    node.addEventListener('click', run);
    return node;
  };
  const link = (label, path, filename) => {
    const node = el('a', label, 'button quiet');
    node.href = path;
    node.download = filename;
    return node;
  };
  const download = (bytes, entry) => {
    const url = URL.createObjectURL(new Blob([bytes], {type: 'application/octet-stream'}));
    const node = link('Download verified file', url, entry.file);
    document.body.append(node);
    node.click();
    node.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30_000);
  };
  const decode = bytes => JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(bytes));

  function pinnedUrl(value) {
    if (typeof value !== 'string' || value.length > 1024 ||
        !/^https:\/\/raw\.githubusercontent\.com\/[A-Za-z0-9_-]+\/[A-Za-z0-9_.-]+\/[a-f0-9]{40}(?:\/[A-Za-z0-9_.-]+)+$/.test(value) ||
        value.split('/').some(part => part === '.' || part === '..')) {
      throw new Error('Use a raw.githubusercontent.com URL pinned to a full commit SHA.');
    }
    return value;
  }

  function indexEntries(index) {
    if (index?.schema !== 1 || !Array.isArray(index.entries) || index.entries.length > 100) {
      throw new Error('Choose a version 1 community index with at most 100 entries.');
    }
    const seen = new Set();
    return index.entries.map(entry => {
      if (!id(entry?.id) || seen.has(entry.id) || !checksum(entry.sha256) ||
          typeof entry.name !== 'string' || !entry.name.trim() || entry.name.length > 100 ||
          typeof entry.description !== 'string' || entry.description.length > 1000 ||
          !['tracker', 'source', 'tool'].includes(entry.kind) ||
          typeof entry.file !== 'string' || !/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}$/.test(entry.file) ||
          !entry.file.endsWith(entry.kind === 'source' ? '.zip' : '.json')) {
        throw new Error('The index has an invalid entry or a duplicate tab ID.');
      }
      seen.add(entry.id);
      // Do not copy URLs or HTML from an index. Remote files are siblings of the pinned index.
      const {id: key, name, description, file, kind, sha256} = entry;
      return {id: key, name, description, file, kind, sha256};
    });
  }

  async function responseBytes(path, {method = 'GET', limit = metadataLimit, signal} = {}) {
    const response = await fetch(path, {method, signal, mode: 'same-origin', cache: 'no-store', redirect: 'error'});
    if (!response.ok) {
      const info = await response.json().catch(() => null);
      throw new Error(typeof info?.detail === 'string' ? info.detail : 'Could not load this file.');
    }
    const reader = response.body.getReader();
    const chunks = [];
    let size = 0;
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > limit) {
        await reader.cancel();
        throw new Error('This file is too large.');
      }
      chunks.push(value);
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.byteLength;
    }
    return bytes;
  }

  async function localBytes(file, limit) {
    if (!file || file.size > limit) throw new Error('Choose a file within the size limit.');
    return new Uint8Array(await file.arrayBuffer());
  }

  async function verify(bytes, entry) {
    const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
    const actual = Array.from(digest, byte => byte.toString(16).padStart(2, '0')).join('');
    if (actual !== entry.sha256) throw new Error('SHA-256 mismatch. This file does not match the index.');
    if (entry.kind === 'tracker') {
      const manifest = decode(bytes);
      if (manifest?.kind !== 'tracker' || manifest.id !== entry.id) throw new Error('The file is not the tracker listed in the index.');
    } else if (entry.kind === 'tool') {
      const pkg = decode(bytes);
      if (pkg?.format !== 'myplace-tool' || pkg.definition?.id !== entry.id) {
        throw new Error('The file is not the tool listed in the index.');
      }
    }
  }

  function github(url, kind, digest) {
    const params = new URLSearchParams({url: pinnedUrl(url), kind});
    if (digest) params.set('digest', digest);
    return responseBytes(`${base}/github?${params}`, {method: 'POST', limit: kind === 'source' ? sourceLimit : metadataLimit});
  }

  function entryCard(entry, load) {
    const card = el('article', null, 'panel ext-entry');
    const status = el('p', '', 'muted');
    status.setAttribute('role', 'status');
    const checksumLabel = el('code', entry.sha256, 'ext-digest');
    const actions = el('div', null, 'actions');
    const local = !load;
    const downloads = el('div', null, 'actions');
    const review = el('div');
    const chooser = el('input');
    chooser.type = 'file';
    chooser.accept = entry.kind === 'source' ? '.zip' : '.json';
    chooser.addEventListener('change', () => {
      status.textContent = '';
      downloads.replaceChildren();
      review.replaceChildren();
    });
    const verifyButton = button(local ? 'Verify selected file' : 'Fetch and verify', async () => {
      downloads.replaceChildren();
      review.replaceChildren();
      verifyButton.disabled = chooser.disabled = true;
      status.textContent = 'Checking SHA-256…';
      try {
        if (local && chooser.files[0]?.name !== entry.file) throw new Error(`Choose ${entry.file}.`);
        const bytes = local ? await localBytes(chooser.files[0], entry.kind === 'source' ? sourceLimit : metadataLimit) : await load(entry);
        await verify(bytes, entry);
        if (!card.isConnected) return;
        status.textContent = entry.kind === 'tracker'
          ? 'Hash matches. Save and review the JSON, then use Import tracker.'
          : entry.kind === 'tool'
            ? 'Hash matches. Review the tool before importing.'
            : 'Hash matches. Save and review the source. It has not been installed or run.';
        downloads.append(button('Download verified file', () => download(bytes, entry)));
        if (entry.kind === 'tool') {
          const reviewButton = button('Review tool package', async () => {
            reviewButton.disabled = true;
            const preview = el('div');
            review.replaceChildren(preview);
            try {
              if (!window.MyPlaceHermesTools) throw new Error('Tool import is unavailable.');
              await window.MyPlaceHermesTools.review(preview, bytes);
            } catch (error) {
              preview.append(el('p', error.message || 'Could not review this package.', 'muted'));
              reviewButton.disabled = false;
            }
          });
          downloads.append(reviewButton);
        }
      } catch (error) {
        status.textContent = error.message || 'Could not verify this file.';
      } finally {
        verifyButton.disabled = chooser.disabled = false;
      }
    });
    card.append(el('h3', entry.name), el('p', entry.description, 'muted'), checksumLabel);
    if (local) {
      const label = el('label', `Choose ${entry.file}`, 'ext-file');
      label.append(chooser);
      card.append(label);
    }
    actions.append(verifyButton);
    card.append(actions, status, downloads, review);
    return card;
  }

  function browser(view) {
    const panel = el('section', null, 'panel ext-market');
    const output = el('div', null, 'ext-entries');
    const status = el('p', '', 'muted');
    status.setAttribute('role', 'status');
    const remote = el('input');
    remote.type = 'url';
    remote.placeholder = 'https://raw.githubusercontent.com/…';
    remote.maxLength = 1024;
    const file = el('input');
    file.type = 'file';
    file.accept = '.json,application/json';
    let request = 0;
    const browse = async (read, load) => {
      const mine = ++request;
      output.replaceChildren();
      status.textContent = 'Reading index…';
      try {
        const entries = indexEntries(await read());
        if (!panel.isConnected || mine !== request) return;
        status.textContent = entries.length ? 'Choose a file to verify. Nothing has been installed.' : 'This index is empty.';
        output.replaceChildren(...entries.map(entry => entryCard(entry, load)));
      } catch (error) {
        if (mine === request) status.textContent = error.message || 'Could not read the index.';
      }
    };
    const local = el('div', null, 'ext-source-choice');
    const localLabel = el('label', 'Index JSON on this device', 'ext-file');
    localLabel.append(file);
    local.append(localLabel, button('Read local index', () => browse(async () => decode(await localBytes(file.files[0], metadataLimit)))));
    const hosted = el('div', null, 'ext-source-choice');
    const hostedLabel = el('label', 'Pinned GitHub index URL', 'ext-file');
    hostedLabel.append(remote);
    hosted.append(hostedLabel, button('Fetch GitHub index', () => {
      const url = remote.value.trim();
      return browse(async () => decode(await github(url, 'index')),
        entry => github(url.slice(0, url.lastIndexOf('/') + 1) + entry.file, entry.kind, entry.sha256));
    }));
    const intro = view.querySelector('.market-community');
    panel.append(el(intro ? 'h3' : 'h2', 'Browse a community index'),
      el('p', 'Nothing is fetched until you choose an index. GitHub receives requests only when you use its fetch buttons. A matching hash checks the file against the index, not its author.', 'muted'),
      button('Browse bundled examples', () => browse(async () => decode(await responseBytes(`${base}/community`)), entry => {
        const bundled = (entry.kind === 'tracker' && entry.file === 'garden.json') ||
          (entry.kind === 'tool' && entry.file === 'camera-prices.tool.json');
        if (!bundled) throw new Error('Unknown bundled example.');
        return responseBytes(`${base}/community/${entry.file}`);
      })), local, hosted, status, output);
    if (intro) intro.after(panel);
    else view.append(panel);
    return panel;
  }

  function packLinks(container, key, name) {
    const source = link('Download source', `${base}/${key}/source.zip`, `${key}-source.zip`);
    const context = link('Export AI context', `${base}/${key}/agent-context.json`, `${key}-agent-context.json`);
    source.setAttribute('aria-label', `Download ${name} source`);
    context.setAttribute('aria-label', `Export ${name} AI context`);
    container.append(source, context);
  }

  function market(view, _fetchTabs) {
    if (!view || view.querySelector('.ext-market')) return;
    const panel = browser(view);
    // Only the local inventory is automatic. Community indexes need a separate click.
    responseBytes(base).then(decode).then(result => {
      if (!panel.isConnected || !Array.isArray(result?.tabs)) return;
      for (const tab of result.tabs) {
        if (!id(tab?.id) || typeof tab.name !== 'string') continue;
        const card = document.getElementById(`market-${tab.id}`);
        const actions = card?.querySelector('.market-actions');
        if (actions && view.contains(actions)) packLinks(actions, tab.id, tab.name);
      }
    }).catch(() => {
      if (panel.isConnected) panel.append(el('p', 'Bundled source links are unavailable. Reload to try again.', 'muted'));
    });
  }

  async function mount(root, tab, context) {
    // The host renderer owns data and dirty-navigation checks. The extra view has no data bridge.
    const stock = el('div');
    root.replaceChildren(stock);
    const render = context.renderDefault(stock);
    const {signal} = context;
    responseBytes(`${base}/${tab.id}/local`, {signal}).then(decode).then(info => {
      if (signal.aborted || !root.isConnected || info?.active !== true || !checksum(info.sha256)) return;
      const framePath = `${base}/${tab.id}/frame/${info.sha256}`;
      if (info.frame !== framePath) return;
      const section = el('section', null, 'panel ext-local');
      let frame;
      const toggle = button('Run local customisation', () => {
        if (frame) {
          frame.remove();
          frame = null;
          toggle.textContent = 'Run local customisation';
        } else {
          frame = el('iframe', null, 'ext-frame');
          frame.title = `${tab.name} customisation with fictional data`;
          frame.setAttribute('sandbox', 'allow-scripts allow-forms');
          frame.referrerPolicy = 'no-referrer';
          frame.src = framePath;
          section.append(frame);
          toggle.textContent = 'Close local customisation';
        }
      });
      section.append(el('h2', 'Local customisation'),
        el('p', 'Runs in a separate frame with fictional data. It cannot change your saved tab.', 'muted'), toggle);
      root.prepend(section);
    }).catch(() => {}); // The stock tab works even when no extension backend is available.
    return render;
  }

  window.MyPlacePlugins = Object.freeze({has: id, mount, market});
})();
