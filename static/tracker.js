(() => {
  'use strict';

  const writes = new Map();
  const object = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
  const text = (value) => typeof value === 'string' || typeof value === 'number' ? String(value) : '';
  const valueOf = (record, key) => Object.hasOwn(record?.values ?? {}, key) ? record.values[key] : '';
  const same = (left, right) => {
    if (left === right) return true;
    if (!left || !right || typeof left !== 'object' || typeof right !== 'object' || Array.isArray(left) !== Array.isArray(right)) return false;
    const keys = Object.keys(left);
    return keys.length === Object.keys(right).length && keys.every((key) => Object.hasOwn(right, key) && same(left[key], right[key]));
  };

  function el(tag, className = '', content = '') {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content) node.textContent = content;
    return node;
  }

  function button(label, action, kind = '') {
    const node = el('button', `button${kind ? ` ${kind}` : ''}`, label);
    node.type = action ? 'button' : 'submit';
    if (action) node.addEventListener('click', action);
    return node;
  }

  function label(name, control, wide = false) {
    const node = el('label', `tracker-label${wide ? ' tracker-wide' : ''}`);
    node.append(el('span', '', name), control);
    return node;
  }

  function statusRegion() {
    const node = el('p', 'tracker-message');
    node.setAttribute('role', 'status');
    return node;
  }

  function option(select, value, caption) {
    select.add(new Option(caption, value));
  }

  function recordList(data) {
    if (object(data) && !Object.keys(data).length) return [];
    if (!Array.isArray(data?.records)) throw new Error('Invalid records');
    const ids = new Set();
    for (const record of data.records) {
      if (!object(record) || typeof record.id !== 'string' || !record.id || ids.has(record.id)
          || typeof record.status !== 'string' || !object(record.values)) throw new Error('Invalid record');
      ids.add(record.id);
    }
    return data.records;
  }

  async function request(path, data, etag) {
    const options = {mode: 'same-origin', cache: 'no-store', redirect: 'error'};
    if (data) Object.assign(options, {
      method: 'PUT', headers: {'Content-Type': 'application/json', 'If-Match': etag}, body: JSON.stringify(data),
    });
    const response = await fetch(path, options);
    if (!response.ok) throw Object.assign(new Error('Tracker request failed'), {status: response.status});
    const tag = response.headers.get('ETag');
    if (!tag || !/^"[^"\s]*"$/.test(tag)) throw new Error('Missing or invalid tracker ETag');
    return {records: recordList(await response.json()), etag: tag};
  }

  function serialize(path, write) {
    // Queue remounts in this page; the server's ETag protects writes from other instances.
    const job = Promise.resolve(writes.get(path)).then(write, write);
    writes.set(path, job);
    return job.finally(() => { if (writes.get(path) === job) writes.delete(path); });
  }

  async function mount(root, tab) {
    const fields = tab.fields ?? [];
    const titleField = fields.find((field) => field.type === 'text');
    const statuses = [...new Set(tab.statuses ?? [])];
    const path = `/api/data/${encodeURIComponent(tab.id)}`;
    const shell = el('section', 'tracker');
    shell.setAttribute('aria-label', 'Tracker records');
    const toolbar = el('div', 'panel tracker-toolbar');
    const search = el('input');
    search.type = 'search';
    const filter = el('select');
    option(filter, '', 'All statuses');
    option(filter, '-1', 'No status');
    statuses.forEach((status, index) => option(filter, String(index), status));
    const add = button('Add record', () => openDialog('add'), 'primary');
    const refresh = button('Refresh', () => load());
    const controls = el('div', 'tracker-actions');
    controls.append(refresh, add);
    toolbar.append(label('Search records', search));
    if (statuses.length) toolbar.append(label('Filter by status', filter));
    toolbar.append(controls);
    const notice = statusRegion();
    const count = el('p', 'tracker-count');
    count.setAttribute('aria-live', 'polite');
    const list = el('ul', 'tracker-list');
    list.setAttribute('role', 'list');
    const empty = el('p', 'panel tracker-empty');
    const retry = button('Retry', () => load());
    retry.classList.add('tracker-retry');
    retry.hidden = true;
    shell.append(toolbar, notice, retry, count, list, empty);
    root.replaceChildren(shell);

    const connected = root.isConnected;
    const active = () => shell.parentNode === root && (!connected || root.isConnected);
    const heading = (record) => text(valueOf(record, titleField?.key)).trim() || 'Untitled record';
    let records = [];
    let loaded = false;
    let loading = false;
    let modal;
    let nextDialog = 0;

    function setNotice(node, message, error = false) {
      node.classList.toggle('tracker-error', error);
      node.textContent = message;
    }

    function draw() {
      const query = search.value.trim().toLowerCase();
      const filterValue = filter.value;
      const status = filterValue === '-1' ? '' : statuses[Number(filterValue)];
      const visible = records.filter((record) => (filterValue === '' || record.status === status) &&
        (!query || [record.status, ...fields.map((field) => text(valueOf(record, field.key)))]
          .some((value) => value.toLowerCase().includes(query))));
      list.replaceChildren();
      empty.hidden = !loaded || !!visible.length;
      count.textContent = loaded ? `${visible.length} of ${records.length} ${records.length === 1 ? 'record' : 'records'}` : '';
      empty.textContent = records.length ? 'No records match your search and filters.' : 'No records yet. Add a record to get started.';
      for (const record of visible) {
        const card = el('li', 'panel tracker-card');
        const title = el('div', 'tracker-card-heading');
        const name = heading(record);
        title.append(el('h2', '', name));
        if (record.status) title.append(el('span', 'tracker-badge', record.status));
        const details = el('dl', 'tracker-details');
        for (const field of fields) {
          if (field === titleField) continue;
          const caption = text(valueOf(record, field.key));
          if (!caption) continue;
          const detail = el('div', field.type === 'textarea' || field.type === 'url' ? 'tracker-wide' : '');
          detail.append(el('dt', '', field.label), el('dd', '', caption));
          details.append(detail);
        }
        const actions = el('div', 'tracker-actions');
        const edit = button('Edit', () => openDialog('edit', record, edit));
        edit.setAttribute('aria-label', `Edit ${name}`);
        edit.dataset.recordId = record.id;
        const remove = button('Delete', () => openDialog('delete', record, remove), 'tracker-danger');
        remove.setAttribute('aria-label', `Delete ${name}`);
        actions.append(edit, remove);
        card.append(title);
        if (details.childElementCount) card.append(details);
        card.append(actions);
        list.append(card);
      }
    }

    async function load() {
      if (!active() || loading || modal) return;
      loading = true;
      const previousFocus = document.activeElement;
      retry.hidden = true;
      toolbar.inert = true;
      list.inert = true;
      setNotice(notice, 'Loading records…');
      try {
        await writes.get(path)?.catch(() => {});
        if (!active()) return;
        ({records} = await request(path));
        if (!active()) return;
        loaded = true;
        draw();
        setNotice(notice, '');
      } catch {
        if (!active()) return;
        retry.hidden = false;
        setNotice(notice, loaded ? 'Could not refresh records. The list may be out of date.' : 'Could not load records.', true);
      } finally {
        loading = false;
        if (active()) {
          toolbar.inert = !loaded;
          list.inert = false;
          if (document.activeElement === document.body && shell.contains(previousFocus)) {
            (retry.hidden ? refresh : retry).focus();
          }
        }
      }
    }

    function openDialog(mode, original, trigger = add) {
      if (!active() || !loaded || loading || modal) return;
      const deleting = mode === 'delete';
      const title = el('h2', '', deleting ? 'Delete record?' : original ? 'Edit record' : 'Add record');
      title.id = `tracker-${tab.id}-dialog-${++nextDialog}`;
      const dialog = el('dialog', 'tracker-dialog');
      dialog.setAttribute('aria-labelledby', title.id);
      const form = el('form');
      const body = el('fieldset');
      const feedback = statusRegion();
      const actions = el('div', 'tracker-actions');
      const cancel = button('Cancel', closeDialog);
      const submit = button(deleting ? 'Delete record' : 'Save record', null, deleting ? 'tracker-danger' : 'primary');
      actions.append(cancel, submit);
      const inputs = new Map();
      const status = el('select');
      const recordId = original?.id ?? crypto.randomUUID();
      let saving = false;
      let saved = false;
      let conflicted = false;

      if (deleting) {
        const confirm = el('p', '', `“${heading(original)}” will be deleted. This cannot be undone.`);
        confirm.id = `${title.id}-description`;
        dialog.setAttribute('aria-describedby', confirm.id);
        body.append(confirm);
      } else {
        const grid = el('div', 'tracker-form-fields');
        for (const field of fields) {
          const control = el(field.type === 'textarea' ? 'textarea' : 'input');
          if (field.type === 'textarea') control.rows = 4;
          else control.type = field.type;
          if (field.type === 'number') control.step = 'any';
          control.value = text(valueOf(original, field.key));
          if (field === titleField) control.required = true;
          control.addEventListener('input', () => control.setCustomValidity(''));
          inputs.set(field.key, control);
          grid.append(label(field.label, control, field.type === 'textarea' || field.type === 'url'));
        }
        if (statuses.length) {
          option(status, '', 'No status');
          statuses.forEach((item) => option(status, item, item));
          if (original?.status && !statuses.includes(original.status)) option(status, original.status, original.status);
          status.value = original?.status ?? '';
          grid.append(label('Status', status));
        }
        body.append(grid);
      }
      body.append(actions);
      form.append(body, feedback);
      dialog.append(title, form);
      shell.append(dialog);
      modal = dialog;
      function closeDialog() {
        dialog.close();
        modal = null;
        dialog.remove();
        if (!active()) return;
        const row = [...list.querySelectorAll('button[data-record-id]')].find((item) => item.dataset.recordId === recordId);
        const target = !saved && trigger.isConnected ? trigger : row ?? add;
        target.focus();
      }
      dialog.addEventListener('cancel', (event) => {
        event.preventDefault();
        if (!saving) closeDialog();
      });
      form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (!active() || saving || conflicted) return;
        const values = {...original?.values};
        for (const field of deleting ? [] : fields) {
          const control = inputs.get(field.key);
          const raw = control.value.trim();
          if (field === titleField && !raw) {
            control.setCustomValidity('Enter a title.');
            control.reportValidity();
            return;
          }
          if (field.type === 'url' && raw && !/^https?:\/\//i.test(raw)) {
            control.setCustomValidity('Enter an address starting with http:// or https://.');
            control.reportValidity();
            return;
          }
          Object.defineProperty(values, field.key, {
            value: field.type === 'number' && raw ? control.valueAsNumber : raw,
            enumerable: true, configurable: true, writable: true,
          });
        }
        const updated = deleting ? null : {...original, id: recordId, status: statuses.length ? status.value : original?.status ?? '', values};
        const focused = document.activeElement;
        saving = true;
        body.disabled = true;
        setNotice(feedback, deleting ? 'Deleting…' : 'Saving…');
        try {
          await serialize(path, async () => {
            for (let attempt = 0; attempt < 3 && active(); attempt++) {
              // Rebase on the latest collection, but never overwrite a change to this record.
              const {records: latest, etag} = await request(path);
              if (!active()) return;
              records = latest;
              const current = latest.find((record) => record.id === recordId);
              if (deleting ? !current : same(current, updated)) return;
              if ((original && !same(current, original)) || (!original && current)) {
                conflicted = true;
                return;
              }
              const replacement = deleting ? latest.filter((record) => record.id !== recordId)
                : original ? latest.map((record) => record.id === recordId ? updated : record) : [updated, ...latest];
              try {
                ({records} = await request(path, {records: replacement}, etag));
                return;
              } catch (error) {
                if (error.status !== 412 || attempt === 2) throw error;
              }
            }
          });
          if (!active()) return;
          draw();
          if (conflicted) {
            submit.disabled = true;
            setNotice(feedback, deleting ? 'This record changed while you were working. Close this dialog and review it before deleting.'
              : 'This record changed while you were working. Copy your draft before closing, then check the record list for the latest version.', true);
            return;
          }
          saved = true;
          setNotice(notice, deleting ? 'Record deleted.' : 'Record saved.');
          closeDialog();
        } catch (error) {
          if (!active()) return;
          draw();
          setNotice(feedback, error.status === 413 ? 'This tracker has reached its storage limit. Your changes were not saved.'
            : deleting ? 'Could not confirm deletion. Try again.' : 'Could not confirm the save. Your draft is still here. Try again.', true);
        } finally {
          saving = false;
          body.disabled = false;
          if (active() && dialog.open) {
            if (conflicted) cancel.focus();
            else if (body.contains(focused)) focused.focus();
          }
        }
      });
      dialog.showModal();
      (deleting ? cancel : inputs.get(titleField?.key) ?? inputs.values().next().value ?? submit).focus();
    }

    search.addEventListener('input', draw);
    filter.addEventListener('change', draw);
    empty.hidden = true;
    await load();
  }

  window.MyPlaceTracker = {mount};
})();
