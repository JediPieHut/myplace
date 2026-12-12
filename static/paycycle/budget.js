'use strict';

(() => {
  const P = window.MyPlacePaycycle;
  const node = (tag, cls, ...children) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    el.append(...children);
    return el;
  };
  const p = (text) => node('p', 'pc-note', text);
  const button = (text, fn, primary = false) => {
    const el = node('button', `button${primary ? ' primary' : ''}`, text);
    el.type = 'button';
    if (fn) el.addEventListener('click', fn);
    return el;
  };
  function input(type, value = '', attrs = {}) {
    const el = node('input');
    el.type = type;
    el.value = value;
    Object.assign(el, attrs);
    return el;
  }
  function select(options, value) {
    const el = node('select');
    for (const [key, label] of options) {
      const option = node('option', '', label);
      option.value = key;
      el.append(option);
    }
    if (value !== undefined) el.value = value;
    return el;
  }
  const field = (label, el) => node('label', 'pc-field', node('span', '', label), el);
  const actions = (...items) => node('div', 'pc-actions', ...items);
  const card = (title, ...content) => node('section', 'pc-card', node('h2', '', title), ...content);
  const units = (amount) => amount === null ? '' : (amount / 100).toFixed(2);
  const cashInput = (amount, required = true) => input('text', units(amount), { required, inputMode: 'decimal', maxLength: 13 });
  const dateInput = (value) => input('date', value, {required:true, min:P.DATE_MIN, max:P.DATE_MAX});
  const textInput = (value, maxLength = 100) => input('text', value, {required:true, maxLength});
  const pageSize = 25;
  const cadenceOptions = [['monthly', 'Monthly'], ['weekly', 'Weekly'], ['biweekly', 'Every two weeks']];
  const kindOptions = [['expense', 'Expense'], ['income', 'Income'], ['transfer', 'Transfer'], ['savings', 'Savings']];
  const ruleOptions = [['exact', 'Exact merchant'], ['starts', 'Starts with'], ['contains', 'Contains']];
  const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle:'medium', timeZone:'UTC' });
  const prettyDate = (iso) => dateFormat.format(new Date(`${iso}T00:00:00Z`));
  function table(heads, rows, label) {
    const header = heads.map(title => {
      const th = node('th', '', title);
      th.scope = 'col';
      return th;
    });
    const list = rows.map(row => node('tr', '', ...row.map(value => node('td', '', value))));
    const grid = node('table', '', node('thead', '', node('tr', '', ...header)), node('tbody', '', ...list));
    const scroll = node('div', 'pc-table', grid);
    scroll.tabIndex = 0;
    scroll.setAttribute('role', 'region');
    scroll.setAttribute('aria-label', label);
    return scroll;
  }
  function requiredText(el) {
    const text = el.value.trim();
    if (!text) throw new Error('Enter a name or pattern.');
    return text;
  }
  function positive(el, min = 0) {
    const n = P.cents(el.value);
    if (n < min) throw new Error(min ? 'Enter an amount greater than zero.' : 'Enter a non-negative amount.');
    return n;
  }
  function fallbackStorage(tab, signal) {
    const path = `/api/data/${encodeURIComponent(tab.id)}`;
    async function request(options) {
      const response = await fetch(path, { mode:'same-origin', cache:'no-store', ...options });
      if (!response.ok) throw Object.assign(new Error('Budget storage request failed.'), { status:response.status });
      const etag = response.headers.get('ETag');
      if (!etag || !/^"[^"\s]*"$/.test(etag)) throw new Error('The saved data did not include a revision.');
      return { response, etag };
    }
    return {
      async load() {
        const { response, etag } = await request({ signal });
        return { data:await response.json(), etag };
      },
      async save(data, etag) {
        return (await request({ method:'PUT', headers:{ 'Content-Type':'application/json', 'If-Match':etag },
          body:JSON.stringify(data) })).etag;
      },
    };
  }

  async function mount(root, tab, context = {}) {
    const { signal, watchDirty } = context;
    const storage = context.storage ?? fallbackStorage(tab, signal);
    const app = node('div', 'pc-app');
    const status = node('p', 'pc-status');
    status.setAttribute('role', 'status');
    const content = node('div', 'pc-content');
    app.append(status, content);
    root.replaceChildren(app);
    let raw, state, etag, currentId;
    let section = 'overview', viewedDate = P.localToday();
    let preview, filePending = false, busy = false, stale = false, viewForms = [];
    let listPage = 0, reviewPage = 0, rowFilter = 'cycle';
    let editingRow, editingCategory, editingBill, editingSchedule = false;
    const active = () => !signal?.aborted;
    const current = () => state.schedules.find(item => item.id === currentId);
    const money = (amount) => amount === null ? '—' : new Intl.NumberFormat(undefined,
      {style:'currency', currency:current().currency}).format(amount / 100);
    function notice(text, error = false) {
      status.classList.toggle('pc-error', error);
      status.replaceChildren(text);
    }
    function dirtyForms(except) { return viewForms.some(x => x.form !== except && x.dirty()); }
    function canDiscard(except, ignorePreview = false) {
      if (busy || filePending) return false;
      return (!dirtyForms(except) && (ignorePreview || !preview?.rows.length)) ||
        window.confirm('Discard unsaved Budget changes?');
    }
    watchDirty?.(() => !!(busy || filePending || preview?.rows.length || dirtyForms()));
    function resetActivity() {
      preview = editingRow = editingCategory = editingBill = undefined;
      editingSchedule = false;
      listPage = reviewPage = 0;
    }
    async function load() {
      if (busy || !active()) return;
      busy = true;
      notice('Loading Budget…');
      try {
        const snapshot = await storage.load();
        if (!active()) return;
        let opened;
        try { opened = P.open(snapshot.data); }
        catch (error) {
          notice(error.message, true);
          if (!state) content.replaceChildren(button('Try again', load));
          return;
        }
        ({ data:raw, etag } = snapshot);
        state = opened;
        if (!current()) currentId = state.schedules[0].id;
        stale = false;
        resetActivity();
        notice('');
        render();
      } catch {
        if (!active()) return;
        notice('Could not load Budget. Nothing was changed.', true);
        if (!state) content.replaceChildren(button('Try again', load));
      } finally { busy = false; }
    }
    async function save(change, message, done) {
      if (!active() || busy || filePending || stale) return;
      busy = true;
      content.inert = true;
      try {
        const next = structuredClone(state);
        change(next, next.schedules.find(item => item.id === currentId));
        const body = P.saveData(raw, next);
        if (new Blob([JSON.stringify(body)]).size > 1024 * 1024) {
          throw Object.assign(new Error(), { status:413 });
        }
        const tag = await storage.save(body, etag);
        if (!active()) return;
        raw = body;
        state = next;
        etag = tag;
        done?.();
        notice(message);
        content.inert = false;
        render(true);
      } catch (error) {
        if (!active()) return;
        if (error.status === 412) {
          stale = true;
          notice('Not saved. Budget changed in another window. Copy your edits before reloading.', true);
          status.append(' ', button('Reload saved Budget', () => {
            if (canDiscard()) void load();
          }));
        } else if (error.status === 413) {
          notice('Not saved. Budget has reached MyPlace’s 1 MiB storage limit. No changes were made.', true);
        } else if (error instanceof Error && error.message && !error.status) {
          notice(error.message, true);
        } else notice('Could not save Budget. Your edits are still on this screen.', true);
      } finally {
        busy = false;
        content.inert = false;
      }
    }
    function showPane(name) {
      if (name === section || !canDiscard()) return;
      resetActivity();
      section = name;
      if (!stale) notice('');
      render(true);
    }
    function edit(start, keepDrafts = false) {
      if (!canDiscard(undefined, keepDrafts)) return;
      if (!keepDrafts) resetActivity();
      start();
      render(true);
    }
    function formBox(fields, label, onSubmit, cancel) {
      const submit = button(label, null, true);
      submit.type = 'submit';
      const form = node('form', 'pc-form', node('div', 'pc-form-grid', ...fields), actions(submit,
        ...(cancel ? [button('Cancel', cancel)] : [])));
      const controls = Array.from(form.querySelectorAll('input, select'));
      const values = () => JSON.stringify(controls.map(el => el.value));
      const initial = values();
      viewForms.push({ form, dirty:() => values() !== initial });
      form.addEventListener('submit', event => {
        event.preventDefault();
        if (!canDiscard(form) || stale) return;
        try { onSubmit(); }
        catch (error) { notice(error.message, true); }
      });
      return form;
    }
    function stats(pairs) {
      return node('dl', 'pc-stats', ...pairs.map(([label, amount, hint]) => node('div', 'pc-stat',
        node('dt', '', label), node('dd', amount !== null && amount < 0 ? 'pc-negative' : '', money(amount)),
        ...(hint ? [node('dd', 'pc-note', hint)] : []))));
    }
    function overview(s) {
      const now = P.localToday(), r = P.summary(s, viewedDate, now);
      const totalPlan = s.categories.reduce((total, c) => total + (c.kind === 'expense' ? c.plan : 0), 0);
      function step(target) {
        if (!P.validDate(target)) return;
        viewedDate = target;
        render(true);
      }
      const pager = actions(button('Previous cycle', () => step(P.advance(r.start, -1))),
        button('Current cycle', () => step(now)), button('Next cycle', () => step(r.end)));
      const coverage = r.latest ? `Latest recorded transaction: ${prettyDate(r.latest)}.` : 'No transactions recorded in this cycle.';
      const hero = card('Pay cycle', node('p', 'pc-period', `${prettyDate(r.start)} – ${prettyDate(P.advance(r.end, -1))}`),
        pager, stats([['Safe to spend', r.safe, r.safe === null ? (r.isCurrent ? 'Set planned income to get an estimate.' : 'Shown for the current cycle.') :
          `${money(r.perDay)} per day for ${r.daysLeft} ${r.daysLeft === 1 ? 'day' : 'days'}`],
        ['Recorded spending', r.spending], ['Unpaid bills in cycle', r.billsDue], ['Planned income', s.income],
        ['Recorded income', r.income], ['Moved to savings', r.saved]]),
        p('Safe to spend is an estimate, not your bank balance. It subtracts recorded spending, savings moved, your extra reserve and unpaid bills from planned income.'), p(coverage));
      const bills = card('Bills in this cycle', r.bills.length ? table(['Due', 'Bill', 'Amount', 'Payment'], r.bills.map(bill => {
        const canPay = bill.paid || bill.date <= now;
        const label = bill.paid ? 'Mark unpaid' : 'Mark paid';
        const pay = button(label, () => {
          if (!bill.paid && !window.confirm('Mark this bill paid? Log or import the payment separately so it counts as spending.')) return;
          void save((_, next) => {
            const item = next.bills.find(x => x.id === bill.id);
            item.paid = bill.paid ? item.paid.filter(d => d !== bill.date) : [...item.paid, bill.date];
          }, bill.paid ? 'Bill marked unpaid.' : 'Bill marked paid.');
        });
        pay.setAttribute('aria-label', `${label}: ${bill.name}, ${prettyDate(bill.date)}`);
        return [prettyDate(bill.date), bill.name, money(bill.amount), node('div', 'pc-payment',
          bill.paid ? 'Paid' : bill.date < now ? 'Overdue' : bill.date === now ? 'Due today' : 'Upcoming', ...(canPay ? [pay] : []))];
      }), 'Bills in this cycle') : p('No bills due. Add bills in Plan.'));
      const comparisons = r.comparableDays ? card('Spending comparison',
        p(`Recorded spending in the first ${r.comparableDays} days of both cycles.`), stats([
          ['This cycle, same days', r.currentSame],
          ['Previous cycle, same days', r.previousCount ? r.previousSame : null],
          ['Previous cycle, full', r.previousCount ? r.previousFull : null],
        ])) : card('Spending comparison', p('Add transactions in this cycle to compare spending.'));
      const lines = s.categories.filter(x => x.kind === 'expense').map(x => {
        const spent = r.byCategory.get(x.id) ?? 0;
        return [x.name, money(x.plan), money(spent), money(x.plan - spent)];
      });
      const unfiled = r.byCategory.get('') ?? 0;
      if (unfiled) lines.push(['Uncategorised', '—', money(unfiled), '—']);
      const plan = card('Category spending', p(`${money(totalPlan)} planned for expenses in each cycle.`),
        lines.length ? table(['Category', 'Planned', 'Spent', 'Left'], lines, 'Category spending') : p('No spending categories yet. Add them in Plan.'));
      return [hero, bills, comparisons, plan];
    }

    const categoryChoices = (s) => [['__auto', 'Apply rules automatically'], ['', 'No category'], ...s.categories.map(c => [c.id, c.name])];
    function transactionEditor(s) {
      const existing = s.rows.find(x => x.id === editingRow);
      const name = textInput(existing?.name ?? '', 500), when = dateInput(existing?.date ?? P.localToday());
      const amount = cashInput(existing?.net ?? null);
      const category = select(categoryChoices(s), existing?.category ?? '__auto');
      const kind = select([['auto', 'Expense for negative amounts'], ...kindOptions], existing?.kind ?? 'auto');
      return card(existing ? 'Edit transaction' : 'Log a transaction', p('Use a negative amount for money out and a positive amount for money in. Choose Income for pay or Expense for a refund.'),
        formBox([field('Description', name), field('Date', when), field('Signed amount', amount), field('Category', category),
          field('Without a category, count as', kind)], existing ? 'Save transaction' : 'Add transaction', () => {
          const newName = requiredText(name), net = P.cents(amount.value);
          void save((_, next) => {
            const row = { ...existing, id:existing?.id ?? crypto.randomUUID(), name:newName, date:when.value, net };
            if (category.value === '__auto') delete row.category;
            else row.category = category.value;
            if (kind.value === 'auto') delete row.kind;
            else row.kind = kind.value;
            next.rows = existing ? next.rows.map(x => x.id === existing.id ? row : x) : [...next.rows, row];
          }, existing ? 'Transaction saved.' : 'Transaction added.', () => {
            viewedDate = when.value;
            rowFilter = 'cycle';
            listPage = 0;
            editingRow = undefined;
          });
        }, existing ? () => edit(() => { editingRow = undefined; }) : undefined));
    }
    function range(list, page, change) {
      const last = Math.max(0, Math.ceil(list.length / pageSize) - 1);
      const position = Math.min(page, last);
      const prior = button('Previous page', () => change(position - 1));
      const next = button('Next page', () => change(position + 1));
      prior.disabled = position === 0;
      next.disabled = position === last;
      return { rows:list.slice(position * pageSize, (position + 1) * pageSize),
        controls:last ? actions(prior, node('span', 'pc-note', `Page ${position + 1} of ${last + 1}`), next) : p('') };
    }
    function rowsView(s, rules) {
      const selectedCycle = P.cycle(s, viewedDate);
      const filters = select([['cycle', 'Selected cycle'], ['review', 'Uncategorised (all cycles)'], ['all', 'All transactions']], rowFilter);
      filters.addEventListener('change', () => {
        const value = filters.value;
        if (!canDiscard(undefined, true)) { filters.value = rowFilter; return; }
        rowFilter = value;
        listPage = 0;
        render(true);
      });
      const names = new Map(s.categories.map(c => [c.id, c.name]));
      const mapped = s.rows.map(row => [row, P.matchCategory(row, rules)]).filter(([row, category]) => rowFilter === 'all' ||
        (rowFilter === 'review' ? !category && !row.kind : row.date >= selectedCycle[0] && row.date < selectedCycle[1]))
        .sort(([a], [b]) => b.date.localeCompare(a.date));
      const slice = range(mapped, listPage, page => {
        if (!canDiscard(undefined, true)) return;
        listPage = page;
        render(true);
      });
      return card('Transactions', field('Show', filters), ...(rowFilter === 'cycle' ? [p(`${prettyDate(selectedCycle[0])} – ${prettyDate(P.advance(selectedCycle[1], -1))}`)] : []),
        mapped.length ? table(['Date', 'Description', 'Amount', 'Category', 'Actions'], slice.rows.map(([row, category]) => {
          const change = button('Edit', () => edit(() => { editingRow = row.id; }));
          change.setAttribute('aria-label', `Edit ${row.name}`);
          const del = button('Remove', () => {
            if (canDiscard() && window.confirm('Remove this transaction?')) void save((_, next) => {
              next.rows = next.rows.filter(x => x.id !== row.id);
            }, 'Transaction removed.', resetActivity);
          });
          del.setAttribute('aria-label', `Remove ${row.name}`);
          return [prettyDate(row.date), row.name, money(row.net), names.get(category) ??
            (kindOptions.find(([key]) => key === row.kind)?.[1] || 'Uncategorised'), actions(change, del)];
        }), 'Transaction list') : p('No transactions in this view.'), slice.controls);
    }
    function importBox(s, rules) {
      const file = input('file');
      file.accept = '.csv,text/csv';
      const pick = button('Review CSV', async () => {
        if (!canDiscard() || stale) return;
        const selected = file.files[0];
        if (!selected) { notice('Choose a CSV to review.', true); return; }
        if (selected.size > 4_000_000) { notice('Choose a CSV smaller than 4 MB.', true); return; }
        const replacingDrafts = dirtyForms();
        filePending = true;
        content.inert = true;
        notice('Reading CSV…');
        try {
          const result = await P.review(await selected.text(), s, s.rows);
          if (!active()) return;
          preview = { ...result, choices:new Map() };
          reviewPage = 0;
          editingRow = undefined;
          notice(result.rows.length ? 'CSV ready to review. Nothing has been saved.' : 'No new transactions to import.');
          content.inert = false;
          render(true);
        } catch (error) {
          if (!active()) return;
          notice(error.message, true);
          if (replacingDrafts) file.value = '';
        } finally { content.inert = false; filePending = false; }
      });
      const box = card('Import a statement', p('Choose a Revolut statement or a CSV with date, description and signed amount columns. The file is read in your browser.'),
        node('div', 'pc-import-fields', field('Statement CSV', file), pick));
      if (!preview) return box;
      const { rows, choices, skipped, duplicates } = preview;
      box.append(node('h3', '', 'CSV review'), p(`${rows.length} new · ${duplicates} already seen · ${skipped} skipped (currency or status).`));
      if (!rows.length) return box;
      const included = (row) => choices.get(row.id)?.included !== false;
      const selectedCount = () => rows.reduce((count, row) => count + Number(included(row)), 0);
      const importButton = button('', () => {
        if (!canDiscard(undefined, true) || stale) return;
        const accepted = rows.filter(included).map(row => {
          const category = choices.get(row.id)?.category;
          return typeof category === 'string' ? { ...row, category } : row;
        });
        if (!accepted.length) return;
        void save((_, next) => { next.rows.push(...accepted); }, `${accepted.length} ${accepted.length === 1 ? 'transaction' : 'transactions'} imported.`, () => {
          resetActivity();
          rowFilter = 'all';
        });
      }, true);
      const updateCount = () => {
        const count = selectedCount();
        importButton.textContent = `Import ${count} ${count === 1 ? 'transaction' : 'transactions'}`;
        importButton.disabled = !count;
      };
      updateCount();
      const categoryNames = new Map(s.categories.map(c => [c.id, c.name]));
      function go(page) {
        if (!canDiscard(undefined, true)) return;
        reviewPage = page;
        render(true);
      }
      const slice = range(rows, reviewPage, go);
      box.append(table(['Include', 'Date', 'Description', 'Amount', 'Category'], slice.rows.map(row => {
        const toggle = input('checkbox');
        toggle.checked = included(row);
        toggle.setAttribute('aria-label', `Include ${row.name}, ${prettyDate(row.date)}, ${money(row.net)}`);
        toggle.addEventListener('change', () => {
          choices.set(row.id, { ...choices.get(row.id), included:toggle.checked });
          updateCount();
        });
        const list = categoryChoices(s);
        const auto = categoryNames.get(P.matchCategory(row, rules));
        list[0][1] = auto ? `Rule: ${auto}` : 'Automatic: no match';
        const category = select(list, choices.get(row.id)?.category ?? '__auto');
        category.setAttribute('aria-label', `Category for ${row.name}`);
        category.addEventListener('change', () => choices.set(row.id, { ...choices.get(row.id), category:category.value === '__auto' ? undefined : category.value }));
        return [toggle, prettyDate(row.date), row.name, money(row.net), category];
      }), 'CSV transactions to review'), slice.controls, actions(importButton, button('Discard review', () => {
        if (!canDiscard(undefined, true) || !window.confirm('Discard the CSV review?')) return;
        preview = undefined;
        render(true);
      })));
      return box;
    }
    function scheduleEditor(s) {
      const draft = editingSchedule ? P.newSchedule('draft') : s;
      if (editingSchedule) draft.name = '';
      const name = textInput(draft.name), cadence = select(cadenceOptions, draft.cadence);
      const currency = select(P.CURRENCIES.map(code => [code, code]), draft.currency);
      const day = input('number', draft.day, { required:true, min:1, max:31 });
      const anchor = dateInput(draft.anchor);
      const income = cashInput(draft.income, false), reserve = cashInput(draft.reserve);
      const dayField = field('Payday of the month', day), anchorField = field('A known payday', anchor);
      const align = () => {
        const monthly = cadence.value === 'monthly';
        day.disabled = dayField.hidden = !monthly;
        anchor.disabled = anchorField.hidden = monthly;
      };
      cadence.addEventListener('change', align);
      align();
      currency.disabled = !!(draft.rows.length || draft.bills.length || draft.categories.some(c => c.plan));
      const saveSchedule = () => {
        const label = requiredText(name);
        if (state.schedules.some(other => other.name.toLowerCase() === label.toLowerCase() && (editingSchedule || other.id !== s.id))) {
          throw new Error('Choose a different schedule name.');
        }
        const monthly = cadence.value === 'monthly';
        const values = { name:label, cadence:cadence.value, day:monthly ? Number(day.value) : draft.day,
          anchor:monthly ? draft.anchor : anchor.value,
          currency:currency.value, income:income.value.trim() ? positive(income) : null, reserve:positive(reserve) };
        const creating = editingSchedule;
        const id = creating ? crypto.randomUUID() : s.id;
        void save((next, old) => {
          if (creating) next.schedules.push({ ...P.newSchedule(id), ...values });
          else Object.assign(old, values);
        }, creating ? 'Pay schedule added.' : 'Pay schedule saved.', () => {
          currentId = id;
          viewedDate = P.localToday();
          resetActivity();
        });
      };
      return card(editingSchedule ? 'Add a pay schedule' : 'Pay schedule',
        p('Each schedule keeps its own transactions, categories, rules and bills. Monthly dates that do not exist fall on the last day of the month.'),
        ...(currency.disabled ? [p('Currency is fixed once this schedule has transactions, bills or planned category amounts.')] : []),
        formBox([field('Schedule name', name), field('Pay frequency', cadence), dayField, anchorField,
          field('Currency', currency), field('Planned income per cycle', income), field('Extra reserve per cycle', reserve)],
        editingSchedule ? 'Add schedule' : 'Save schedule', saveSchedule,
        editingSchedule ? () => edit(() => { editingSchedule = false; }) : undefined),
        ...(!editingSchedule ? [actions(button('Add a pay schedule', () => edit(() => { editingSchedule = true; })))] : []));
    }
    function categoryEditor(s) {
      const old = s.categories.find(x => x.id === editingCategory);
      const name = textInput(old?.name ?? ''), kind = select(kindOptions, old?.kind ?? 'expense');
      const plan = cashInput(old?.plan ?? 0), planField = field('Planned per cycle', plan);
      const align = () => { plan.disabled = planField.hidden = kind.value !== 'expense'; };
      kind.addEventListener('change', align);
      align();
      const form = formBox([field('Category name', name), field('Counts as', kind), planField], old ? 'Save category' : 'Add category', () => {
        const label = requiredText(name);
        if (s.categories.some(c => c.id !== old?.id && c.name.toLowerCase() === label.toLowerCase())) throw new Error('That category already exists.');
        const entry = { id:old?.id ?? crypto.randomUUID(), name:label, kind:kind.value, plan:kind.value === 'expense' ? positive(plan) : 0 };
        void save((_, next) => {
          next.categories = old ? next.categories.map(c => c.id === old.id ? entry : c) : [...next.categories, entry];
        }, 'Category saved.', resetActivity);
      }, old ? () => edit(() => { editingCategory = undefined; }) : undefined);
      return card('Categories', p('File transfers and savings separately so they do not count as spending.'), form,
        ...(s.categories.length ? [table(['Name', 'Kind', 'Planned', 'Edit'], s.categories.map(c => {
          const change = button('Edit', () => edit(() => { editingCategory = c.id; }));
          change.setAttribute('aria-label', `Edit category: ${c.name}`);
          const remove = button('Remove', () => {
            if (!canDiscard()) return;
            if (s.rules.some(r => r.category === c.id) || s.rows.some(r => r.category === c.id)) {
              notice('Move transactions and remove rules that use this category first.', true);
              return;
            }
            if (window.confirm('Remove this category?')) void save((_, next) => {
              next.categories = next.categories.filter(item => item.id !== c.id);
            }, 'Category removed.', resetActivity);
          });
          remove.setAttribute('aria-label', `Remove category: ${c.name}`);
          return [c.name, kindOptions.find(([key]) => key === c.kind)?.[1] ?? c.kind,
            c.kind === 'expense' ? money(c.plan) : '—', actions(change, remove)];
        }), 'Budget categories')] : []));
    }
    function ruleEditor(s) {
      if (!s.categories.length) return card('Category rules', p('Add a category before making a rule.'));
      const type = select(ruleOptions), pattern = textInput('', 500), category = select(s.categories.map(c => [c.id, c.name]));
      const form = formBox([field('Match type', type), field('Merchant text', pattern), field('Assign category', category)], 'Save rule', () => {
        const key = P.merchantKey(requiredText(pattern));
        if (!key) throw new Error('Use letters, numbers or # in the rule.');
        const existing = s.rules.find(r => r.type === type.value && r.pattern === key);
        const row = { id:existing?.id ?? crypto.randomUUID(), type:type.value, pattern:key, category:category.value };
        void save((_, next) => {
          next.rules = existing ? next.rules.map(r => r.id === row.id ? row : r) : [...next.rules, row];
        }, 'Rule saved. Rows without a manual category now use the updated rules.', resetActivity);
      });
      return card('Category rules', p('Exact merchant beats starts with, which beats contains. Longer matches win within a type. Manual categories stay as set.'), form,
        ...(s.rules.length ? [table(['Match', 'Text', 'Category', 'Remove'], P.sortedRules(s.rules).map(rule => {
          const remove = button('Remove', () => {
            if (canDiscard() && window.confirm('Remove this rule? Automatic categories will be recalculated.')) void save((_, next) => {
              next.rules = next.rules.filter(r => r.id !== rule.id);
            }, 'Rule removed.', resetActivity);
          });
          remove.setAttribute('aria-label', `Remove rule: ${rule.pattern}`);
          return [ruleOptions.find(([key]) => key === rule.type)?.[1] ?? rule.type, rule.pattern,
            s.categories.find(c => c.id === rule.category)?.name ?? 'Unknown category', remove];
        }), 'Category rules')] : []));
    }
    function billEditor(s) {
      const old = s.bills.find(x => x.id === editingBill);
      const available = [['once', 'One time'], ...cadenceOptions];
      const name = textInput(old?.name ?? ''), amount = cashInput(old?.amount ?? null);
      const anchor = dateInput(old?.anchor ?? P.localToday()), type = select(available, old?.cadence ?? 'monthly');
      const until = dateInput(old?.until ?? '');
      until.required = false;
      const form = formBox([field('Bill name', name), field('Amount per payment', amount), field('First due date', anchor),
        field('Repeats', type), field('Last date (optional)', until)], old ? 'Save bill' : 'Add bill', () => {
        if (until.value && until.value < anchor.value) throw new Error('The last date must be on or after the first due date.');
        const row = { id:old?.id ?? crypto.randomUUID(), name:requiredText(name), amount:positive(amount, 1),
          anchor:anchor.value, cadence:type.value, until:until.value, paid:old?.paid ?? [] };
        void save((_, next) => {
          next.bills = old ? next.bills.map(b => b.id === old.id ? row : b) : [...next.bills, row];
        }, 'Bill saved.', resetActivity);
      }, old ? () => edit(() => { editingBill = undefined; }) : undefined);
      return card('Bills', p('Enter the amount you expect to pay. Unpaid bills due in the current cycle stay reserved, even after their due date.'), form,
        ...(s.bills.length ? [table(['Name', 'Amount', 'First due', 'Repeats', 'Actions'], s.bills.map(bill => {
          const change = button('Edit', () => edit(() => { editingBill = bill.id; }));
          change.setAttribute('aria-label', `Edit bill: ${bill.name}`);
          const remove = button('Remove', () => {
            if (canDiscard() && window.confirm('Remove this bill and its payment marks?')) void save((_, next) => {
              next.bills = next.bills.filter(item => item.id !== bill.id);
            }, 'Bill removed.', resetActivity);
          });
          remove.setAttribute('aria-label', `Remove bill: ${bill.name}`);
          return [bill.name, money(bill.amount), prettyDate(bill.anchor),
            available.find(([key]) => key === bill.cadence)?.[1] ?? bill.cadence, actions(change, remove)];
        }), 'Bills plan')] : []));
    }
    function render(focus = false) {
      const s = current();
      viewForms = [];
      const schedules = select(state.schedules.map(item => [item.id, item.name]), currentId);
      schedules.addEventListener('change', () => {
        if (!canDiscard()) { schedules.value = currentId; return; }
        currentId = schedules.value;
        viewedDate = P.localToday();
        resetActivity();
        if (!stale) notice('');
        render(true);
      });
      const nav = node('nav', 'pc-actions');
      nav.setAttribute('aria-label', 'Budget views');
      const sections = [['overview', 'Overview'], ['transactions', 'Activity'], ['plan', 'Plan']];
      for (const [key, label] of sections) {
        const control = button(label, () => showPane(key), section === key);
        control.setAttribute('aria-pressed', String(section === key));
        nav.append(control);
      }
      const toolbar = node('div', 'pc-toolbar', field('Pay schedule', schedules), nav);
      const rules = P.sortedRules(s.rules);
      const items = section === 'overview' ? overview(s) : section === 'transactions' ?
        [importBox(s, rules), transactionEditor(s), rowsView(s, rules)] :
        [scheduleEditor(s), ...(!editingSchedule ? [categoryEditor(s), ruleEditor(s), billEditor(s)] : [])];
      content.replaceChildren(toolbar, ...items);
      if (focus) {
        const editForm = editingRow ? items[1].querySelector('form') :
          editingCategory ? items[1].querySelector('form') : editingBill ? items[3].querySelector('form') :
          editingSchedule ? items[0].querySelector('form') : null;
        if (editForm) editForm.querySelector('input').focus();
        else {
          const heading = items[0].querySelector('h2');
          heading.tabIndex = -1;
          heading.focus({ preventScroll:true });
        }
      }
    }
    await load();
  }
  window.MyPlaceBudget = { mount };
})();
