(() => {
  'use strict';

  const labels = {ideas: 'Ideas', research: 'Research', idea: 'Idea', summary: 'Summary', report: 'Full report'};
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const button = (text, cls = '') => Object.assign(el('button', `button ${cls}`.trim(), text), {type: 'button'});
  const field = (label, control) => {
    const wrapper = el('label', 'ml-field');
    wrapper.append(el('span', null, label), control);
    return wrapper;
  };
  const select = (options) => {
    const node = el('select');
    for (const [value, name] of options) node.append(Object.assign(el('option', null, name), {value}));
    return node;
  };
  const status = (text = '') => {
    const node = el('p', 'ml-status muted', text);
    node.setAttribute('role', 'status');
    return node;
  };
  const message = (node, text, error = false) => {
    node.textContent = text;
    node.classList.toggle('ml-error', error);
  };
  const entryUrl = ({kind, id}) => {
    const url = new URL(location.href);
    url.searchParams.set('library', kind);
    url.searchParams.set('entry', id);
    url.hash = kind;
    return url;
  };
  const endpoint = (kind, suffix = '') => `/api/library/${kind}${suffix}`;
  const time = new Intl.DateTimeFormat(undefined, {dateStyle: 'medium'});

  async function request(url, signal, method = 'GET', body, revision) {
    const headers = {Accept: 'application/json'};
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    if (revision) headers['If-Match'] = revision;
    const response = await fetch(url, {method, signal, headers, body: body === undefined ? undefined : JSON.stringify(body)});
    const value = await response.json();
    if (!response.ok) {
      const error = new Error(typeof value.detail === 'string' ? value.detail : 'The library could not complete this request.');
      error.status = response.status;
      throw error;
    }
    return {value, etag: response.headers.get('ETag')};
  }

  // Render a small Markdown subset as DOM nodes only. No raw HTML, embeds, or automatic remote loads.
  function inline(node, value) {
    const tokens = /(`[^`\n]+`)|(!?\[([^\]\n]+)\]\(([^\s()]+)\))|(\*\*([^*\n]+)\*\*)|(\*([^*\n]+)\*)/g;
    let end = 0;
    for (const match of value.matchAll(tokens)) {
      node.append(value.slice(end, match.index));
      if (match[1]) node.append(el('code', null, match[1].slice(1, -1)));
      else if (match[2]) {
        let target;
        if (!match[2].startsWith('!') && /^https?:\/\//i.test(match[4])) {
          try { target = new URL(match[4]); } catch { /* Leave invalid URLs as text. */ }
        }
        if (target && ['https:', 'http:'].includes(target.protocol) && !target.username && !target.password) {
          const anchor = el('a', null, match[3]);
          Object.assign(anchor, {href: target.href, target: '_blank', rel: 'noopener noreferrer'});
          node.append(anchor);
        } else node.append(match[2]);
      } else if (match[6]) node.append(el('strong', null, match[6]));
      else node.append(el('em', null, match[8]));
      end = match.index + match[0].length;
    }
    node.append(value.slice(end));
  }

  function renderMarkdown(value) {
    const node = el('div', 'ml-markdown');
    let fence = '', code = null, block = null;
    for (const line of value.split(/\r\n?|\n/)) {
      const marker = line.match(/^ {0,3}(`{3,}|~{3,})(.*)$/);
      if (fence) {
        if (marker && marker[1][0] === fence[0] && marker[1].length >= fence.length && !marker[2].trim()) {
          fence = ''; code = null;
        } else code.append(line + '\n');
        continue;
      }
      if (marker) {
        fence = marker[1]; code = el('code'); block = null;
        const pre = el('pre');
        pre.append(code); node.append(pre);
        continue;
      }
      if (!line.trim()) { block = null; continue; }
      const heading = line.match(/^ {0,3}(#{1,6})[ \t]+(.+)$/);
      if (heading) {
        const title = el(`h${Math.min(6, heading[1].length + 2)}`);
        inline(title, heading[2].replace(/[ \t]+#+$/, ''));
        node.append(title); block = null;
        continue;
      }
      const bullet = line.match(/^ {0,3}(?:[-+*]|(\d{1,9})\.)\s+(.+)$/);
      const quote = line.match(/^ {0,3}>\s?(.*)$/);
      const type = bullet ? (bullet[1] ? 'OL' : 'UL') : quote ? 'BLOCKQUOTE' : 'P';
      if (block?.tagName !== type) {
        block = el(type.toLowerCase());
        if (bullet?.[1]) block.start = Number(bullet[1]);
        node.append(block);
      }
      if (bullet) { const item = el('li'); inline(item, bullet[2]); block.append(item); }
      else {
        if (block.hasChildNodes()) block.append('\n');
        inline(block, quote ? quote[1] : line);
      }
    }
    return node;
  }

  function mount(root, tab, context = {}) {
    if (!['ideas', 'research'].includes(tab.id) || tab.id !== tab.kind || context.signal?.aborted) return;
    const kind = tab.kind;
    const signal = context.signal;
    const peer = kind === 'ideas' ? 'research' : 'ideas';
    const createLabel = kind === 'ideas' ? 'New idea' : 'New research';
    const actions = el('div', 'ml-actions');
    const create = button(createLabel, 'primary');
    const importButton = button('Import Markdown');
    actions.append(create, importButton);
    (context.actions || root).append(actions);
    const grid = el('div', 'ml-grid');
    const browse = el('section', 'ml-panel panel');
    const pane = el('section', 'ml-panel panel ml-pane');
    pane.setAttribute('aria-label', 'Library entry');
    const browseTitle = el('h2', null, 'Library');
    const filters = el('form', 'ml-filters');
    const query = Object.assign(el('input'), {type: 'search', maxLength: 320, placeholder: 'Title, summary or text'});
    const tag = Object.assign(el('input'), {type: 'search', maxLength: 64, placeholder: 'Exact tag'});
    const searchScope = select([['view', labels[kind]], ['all', 'Ideas and Research']]);
    searchScope.lastChild.disabled = true;
    const scope = field('Search in', searchScope);
    const format = select([['', 'All formats'], ['summary', 'Summary'], ['report', 'Full report']]);
    const formatField = field('Format', format);
    formatField.hidden = kind === 'ideas';
    const search = button('Search');
    search.type = 'submit';
    filters.append(field('Search library', query), field('Tag', tag), scope, formatField, search);
    const results = el('ul', 'ml-results');
    const resultsStatus = status();
    const more = button('Load more');
    more.hidden = true;
    browse.append(browseTitle, filters, resultsStatus, results, more);
    grid.append(browse, pane);
    root.append(grid);

    let available = [kind], page = 0, currentId = '', readSerial = 0, searchSerial = 0;
    let formDirty = false, saving = false, lastSearch = new URLSearchParams();
    const stop = () => signal?.aborted;
    const dirty = () => formDirty || saving;
    context.watchDirty?.(dirty);
    const canSwitch = () => !saving && (!formDirty || window.confirm('Discard unsaved changes to this entry?'));

    function setEntry(entry) {
      const url = entry ? entryUrl(entry) : new URL(location.href);
      if (!entry && url.searchParams.get('library') === kind) {
        url.searchParams.delete('library');
        url.searchParams.delete('entry');
      }
      if (url.href !== location.href) history.replaceState(history.state, '', url.href);
    }
    function makeLink(entry) {
      const link = el('a', 'ml-entry-link', entry.title);
      link.href = entryUrl(entry).href;
      link.addEventListener('click', (event) => {
        if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        if (entry.kind !== kind) return; // Normal navigation keeps the link usable in a new tab or on reload.
        event.preventDefault();
        if (canSwitch()) void open(entry.id, {focus: true, updateUrl: true});
      });
      return link;
    }
    function result(entry) {
      const item = el('li', 'ml-row');
      item.append(el('span', 'ml-meta', `${labels[entry.format]} · ${time.format(new Date(entry.updated_at))}`), makeLink(entry));
      if (entry.summary) item.append(el('p', 'ml-excerpt muted', entry.summary));
      if (entry.tags.length) item.append(tagList(entry.tags, true));
      return item;
    }
    function tagList(tags, filter = false) {
      const list = el('ul', 'ml-tags');
      for (const name of tags) {
        const item = el('li');
        if (filter) {
          const chip = button(name, 'ml-tag');
          chip.setAttribute('aria-label', `Filter by ${name}`);
          chip.addEventListener('click', () => { tag.value = name; startSearch(); });
          item.append(chip);
        } else item.append(el('span', 'ml-tag', name));
        list.append(item);
      }
      return list;
    }
    async function loadResults(reset) {
      const serial = ++searchSerial;
      if (reset) { page = 0; results.replaceChildren(); }
      const params = new URLSearchParams(lastSearch);
      params.set('offset', page);
      more.hidden = true;
      message(resultsStatus, 'Searching…');
      try {
        const {value} = await request(`${endpoint(kind)}?${params}`, signal);
        if (stop() || serial !== searchSerial) return;
        available = value.available_kinds;
        searchScope.lastChild.disabled = !available.includes(peer);
        if (searchScope.lastChild.disabled && searchScope.value === 'all') {
          searchScope.value = 'view';
          if (kind === 'ideas') format.value = '';
          startSearch();
          return;
        }
        results.append(...value.items.map(result));
        page += value.items.length;
        more.hidden = !value.has_more;
        message(resultsStatus, page ? `${page} ${page === 1 ? 'entry' : 'entries'}${value.has_more ? ' shown' : ''}.` :
          params.has('q') || params.has('tag') || params.has('format') ? 'No entries match your search.' : 'No entries yet. Create one or import a Markdown file.');
      } catch (error) {
        if (stop() || serial !== searchSerial) return;
        message(resultsStatus, error.message, true);
        if (!reset) more.hidden = false;
      }
    }
    function startSearch() {
      lastSearch = new URLSearchParams();
      if (query.value.trim()) lastSearch.set('q', query.value.trim());
      if (tag.value.trim()) lastSearch.set('tag', tag.value.trim());
      if (searchScope.value === 'all') lastSearch.set('scope', 'all');
      const showFormat = kind === 'research' || searchScope.value === 'all';
      formatField.hidden = !showFormat;
      if (showFormat && format.value) lastSearch.set('format', format.value);
      void loadResults(true);
    }
    filters.addEventListener('submit', (event) => { event.preventDefault(); startSearch(); });
    searchScope.addEventListener('change', startSearch);
    format.addEventListener('change', startSearch);
    more.addEventListener('click', () => void loadResults(false));

    function empty() {
      readSerial++;
      currentId = '';
      formDirty = false;
      setEntry(null);
      pane.replaceChildren(el('p', 'muted', 'Open an entry to read it here.'));
    }
    function paneHeader(title, controls = []) {
      const header = el('div', 'ml-pane-header');
      const heading = el('h2', null, title);
      heading.tabIndex = -1;
      header.append(heading);
      if (controls.length) {
        const group = el('div', 'ml-actions');
        group.append(...controls); header.append(group);
      }
      return {header, heading};
    }
    function referenceList(title, entries) {
      const section = el('section', 'ml-references');
      const list = el('ul');
      for (const item of entries) {
        const li = el('li'); li.append(makeLink(item)); list.append(li);
      }
      section.append(el('h3', null, title), list);
      return section;
    }
    function reader(entry, etag, focus) {
      formDirty = false;
      const edit = button('Edit');
      const close = button('Close', 'quiet');
      const toggle = button('View Markdown source', 'quiet');
      const {header, heading} = paneHeader(entry.title, [edit, close]);
      const documentBody = renderMarkdown(entry.markdown);
      const source = el('pre', 'ml-source', entry.markdown);
      source.hidden = true;
      edit.addEventListener('click', () => editor({entry, etag}));
      close.addEventListener('click', () => { empty(); query.focus(); });
      toggle.addEventListener('click', () => {
        source.hidden = !source.hidden;
        documentBody.hidden = !source.hidden;
        toggle.textContent = source.hidden ? 'View Markdown source' : 'Read formatted text';
      });
      const body = [header, el('p', 'ml-meta', `${labels[entry.format]} · Updated ${time.format(new Date(entry.updated_at))}`)];
      if (entry.tags.length) body.push(tagList(entry.tags));
      if (entry.summary) {
        const summary = el('section', 'ml-summary');
        summary.append(el('h3', null, entry.format === 'summary' ? 'At a glance' : 'Summary'), renderMarkdown(entry.summary));
        body.push(summary);
      }
      if (entry.markdown) body.push(toggle, documentBody, source);
      if (entry.links.length) body.push(referenceList(`Linked ${peer === 'ideas' ? 'ideas' : 'research'}`, entry.links));
      if (entry.backlinks.length) body.push(referenceList('Links to this entry', entry.backlinks));
      pane.replaceChildren(...body);
      if (focus) heading.focus();
    }
    async function open(id, {focus = false, updateUrl = false} = {}) {
      currentId = id;
      formDirty = false;
      const serial = ++readSerial;
      if (updateUrl) setEntry({kind, id});
      pane.replaceChildren(status('Loading entry…'));
      try {
        const {value, etag} = await request(endpoint(kind, `/${encodeURIComponent(id)}`), signal);
        if (!stop() && serial === readSerial) reader(value, etag, focus);
      } catch (error) {
        if (stop() || serial !== readSerial) return;
        const note = status();
        const retry = button('Try again');
        const close = button('Close', 'quiet');
        message(note, error.message, true);
        retry.onclick = () => void open(id, {focus});
        close.onclick = () => { empty(); query.focus(); };
        pane.replaceChildren(note, retry, close);
        if (focus) retry.focus();
      }
    }

    function linkPicker(form, initially, onChange) {
      const fieldset = el('fieldset', 'ml-links');
      const selected = new Map(initially.map((entry) => [entry.id, entry]));
      const selectedList = el('ul', 'ml-linked-items');
      const choices = el('ul', 'ml-linked-items');
      const peerQuery = Object.assign(el('input'), {type: 'search', maxLength: 320});
      const find = button('Find entries');
      const note = status();
      let serial = 0;
      function drawSelected() {
        selectedList.replaceChildren(...[...selected.values()].map((item) => {
          const li = el('li');
          const remove = button('Remove', 'quiet');
          remove.setAttribute('aria-label', `Remove link to ${item.title}`);
          remove.onclick = () => { selected.delete(item.id); onChange(); drawSelected(); find.focus(); };
          li.append(el('span', null, item.title), remove);
          return li;
        }));
      }
      async function findEntries() {
        const searchId = ++serial;
        choices.replaceChildren();
        message(note, 'Searching…');
        const params = new URLSearchParams({q: peerQuery.value.trim(), limit: '12'});
        try {
          const {value} = await request(`${endpoint(peer)}?${params}`, signal);
          if (stop() || searchId !== serial || !form.isConnected) return;
          const matches = value.items.filter((item) => !selected.has(item.id));
          for (const item of matches) {
            const li = el('li');
            const add = button('Link');
            add.setAttribute('aria-label', `Link to ${item.title}`);
            add.onclick = () => {
              if (selected.size >= 24) { message(note, 'You can link up to 24 entries.', true); return; }
              selected.set(item.id, item); onChange(); drawSelected(); li.remove(); find.focus();
            };
            li.append(el('span', null, item.title), add); choices.append(li);
          }
          message(note, value.has_more ? 'Refine your search to see other entries.' : matches.length ? '' : 'No other entries match.');
        } catch (error) {
          if (!stop() && searchId === serial && form.isConnected) message(note, error.message, true);
        }
      }
      find.onclick = () => void findEntries();
      peerQuery.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' && !event.isComposing) { event.preventDefault(); void findEntries(); }
      });
      fieldset.append(el('legend', null, `Link to ${labels[peer]}`), selectedList,
        field(`Search ${labels[peer]}`, peerQuery), find, note, choices);
      drawSelected();
      return {fieldset, ids: () => [...selected.keys()]};
    }

    function editor({entry = null, etag = null, importing = false} = {}) {
      readSerial++;
      const previous = currentId;
      formDirty = false;
      const {header, heading} = paneHeader(entry ? 'Edit entry' : importing ? 'Import Markdown' : createLabel);
      const form = el('form', 'ml-editor');
      const group = el('fieldset', 'ml-fields');
      const title = Object.assign(el('input'), {maxLength: 200, required: !importing, value: entry?.title || ''});
      const summary = Object.assign(el('textarea'), {rows: 3, maxLength: 16384, value: entry?.summary || ''});
      const markdown = Object.assign(el('textarea', 'ml-markdown-input'), {rows: 12, value: entry?.markdown || ''});
      const tags = Object.assign(el('input'), {value: entry?.tags.join(', ') || ''});
      const initialTags = tags.value;
      const formatInput = select([['summary', 'Summary'], ['report', 'Full report']]);
      formatInput.value = entry?.format || (importing ? 'report' : 'summary');
      const file = Object.assign(el('input'), {type: 'file', accept: '.md,.markdown', required: importing});
      const feedback = status();
      const cancel = button('Cancel', 'quiet');
      const save = button(importing ? 'Import entry' : 'Save entry', 'primary');
      save.type = 'submit';
      const commands = el('div', 'ml-actions');
      commands.append(save, cancel);
      const markDirty = () => { formDirty = true; };
      const picker = (entry?.available_kinds || available).includes(peer) ? linkPicker(form, entry?.links || [], markDirty) : null;
      let fileName = '', fileSerial = 0;
      let rawMarkdown = entry?.markdown || '', initialMarkdown = markdown.value;
      const rawSummary = entry?.summary || '', initialSummary = summary.value;
      if (importing) {
        group.append(field('Markdown file', file), el('p', 'muted', 'Choose a UTF-8 .md or .markdown file up to 512 KiB.'));
        file.addEventListener('change', async () => {
          const readId = ++fileSerial;
          const picked = file.files[0];
          fileName = '';
          if (!picked) { save.disabled = false; return; }
          if (picked.size > 512 * 1024) { save.disabled = true; message(feedback, 'Choose a file up to 512 KiB.', true); return; }
          save.disabled = true;
          try {
            const bytes = await picked.arrayBuffer();
            if (readId !== fileSerial || !form.isConnected || stop()) return;
            rawMarkdown = new TextDecoder('utf-8', {fatal: true, ignoreBOM: true}).decode(bytes);
            markdown.value = rawMarkdown; initialMarkdown = markdown.value;
            fileName = picked.name;
            save.disabled = false;
            message(feedback, 'File loaded. Review it before importing.');
          } catch {
            if (readId === fileSerial && form.isConnected && !stop()) {
              message(feedback, 'Could not read the file as UTF-8 Markdown.', true);
            }
          }
        });
      }
      group.append(field(importing ? 'Title (optional)' : 'Title', title));
      if (kind === 'research') group.append(field('Format', formatInput));
      group.append(field('Short summary (optional)', summary), field('Markdown', markdown), field('Tags (comma separated)', tags));
      if (picker) group.append(picker.fieldset);
      form.append(group, commands, feedback);
      pane.replaceChildren(header, form);
      (importing ? file : title).focus();
      form.addEventListener('input', (event) => {
        if (event.target.type !== 'search') markDirty();
      });
      cancel.onclick = () => {
        if (!canSwitch()) return;
        if (previous) void open(previous, {focus: true});
        else { empty(); (importing ? importButton : create).focus(); }
      };
      form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (saving || (importing && !fileName)) return;
        const data = {
          title: title.value.trim(), format: kind === 'research' ? formatInput.value : 'idea',
          summary: summary.value === initialSummary ? rawSummary : summary.value,
          markdown: markdown.value === initialMarkdown ? rawMarkdown : markdown.value,
          tags: tags.value === initialTags ? (entry?.tags || []) : tags.value.split(',').map((item) => item.trim()).filter(Boolean),
        };
        if (picker) data.links = picker.ids();
        if (importing) data.filename = fileName;
        saving = true;
        group.disabled = save.disabled = cancel.disabled = true;
        message(feedback, importing ? 'Importing…' : 'Saving…');
        try {
          const suffix = importing ? '/import' : entry ? `/${entry.id}` : '';
          const {value} = await request(endpoint(kind, suffix), signal, entry ? 'PUT' : 'POST', data, etag);
          if (stop()) return;
          formDirty = false;
          void open(value.id, {focus: true, updateUrl: true});
          void loadResults(true);
        } catch (error) {
          if (!stop()) message(feedback, error.status === 412 ? 'This entry changed elsewhere. Copy your edits before reopening it.' : error.message, true);
        } finally {
          saving = false;
          group.disabled = save.disabled = cancel.disabled = false;
        }
      });
    }

    create.onclick = () => { if (canSwitch()) editor(); };
    importButton.onclick = () => { if (canSwitch()) editor({importing: true}); };
    const queryParams = new URL(location.href).searchParams;
    const deepLink = queryParams.get('entry');
    if (queryParams.get('library') === kind && /^[a-f0-9]{32}$/.test(deepLink || '')) void open(deepLink);
    else pane.append(el('p', 'muted', 'Open an entry to read it here.'));
    startSearch();
  }

  window.MyPlaceLibrary = {mount};
})();
