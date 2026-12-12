(() => {
  'use strict';

  const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  const array = value => Array.isArray(value) ? value : [];
  const text = value => typeof value === 'string' ? value : '';
  const number = value => Number.isFinite(value) ? value : 0;
  const euro = new Intl.NumberFormat(undefined, {style: 'currency', currency: 'EUR'});
  const decimal = new Intl.NumberFormat(undefined, {maximumFractionDigits: 2});
  const money = cents => euro.format(cents / 100);
  const dayFormat = new Intl.DateTimeFormat(undefined, {dateStyle: 'medium', timeZone: 'UTC'});
  const dayKey = (year, month, day) => new Date(Date.UTC(year, month, day)).toISOString().slice(0, 10);
  const today = () => {
    const now = new Date();
    return dayKey(now.getFullYear(), now.getMonth(), now.getDate());
  };
  const stamp = date => Date.parse(`${date}T00:00:00Z`);
  const dateLabel = date => Number.isFinite(stamp(date)) ? dayFormat.format(stamp(date)) : '';
  const previousDay = date => new Date(stamp(date) - 86400000).toISOString().slice(0, 10);
  const daysBetween = (start, end) => (stamp(end) - stamp(start)) / 86400000;
  const moveMonth = (date, offset, day = Number(date.slice(8))) => {
    const [year, month] = date.split('-').map(Number);
    return dayKey(year, month - 1 + offset, day);
  };
  const cycleFor = (date, payday) => moveMonth(date, Number(date.slice(8)) < payday ? -1 : 0, payday);
  const cents = value => value === '' ? null : Math.round(Number(value) * 100);
  const units = value => Number.isFinite(value) ? (value / 100).toFixed(2) : '';
  const id = () => Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join('');
  const elements = (tag, cls, ...children) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    node.append(...children);
    return node;
  };
  const note = value => elements('p', 'mpt-note', value);
  const panel = (title, ...children) => elements('section', 'mpt-panel', elements('h3', '', title), ...children);
  const action = (label, run, primary = false) => {
    const node = elements('button', primary ? 'mpt-primary' : '', label);
    node.type = run ? 'button' : 'submit';
    if (run) node.addEventListener('click', run);
    return node;
  };
  const liveRegion = () => {
    const node = elements('p', 'mpt-status');
    node.setAttribute('role', 'status');
    node.setAttribute('aria-atomic', 'true');
    return node;
  };

  function options(select, choices) {
    const previous = select.value;
    select.replaceChildren(...choices.map(choice => {
      const [value, label] = Array.isArray(choice) ? choice : [choice, choice];
      const option = elements('option', '', label);
      option.value = value;
      return option;
    }));
    if (choices.some(choice => (Array.isArray(choice) ? choice[0] : choice) === previous)) select.value = previous;
  }

  function field(label, spec = {}) {
    const isSelect = Array.isArray(spec.choices);
    const input = elements(isSelect ? 'select' : spec.type === 'textarea' ? 'textarea' : 'input');
    if (isSelect) options(input, spec.choices);
    else if (input.tagName === 'INPUT') input.type = spec.type || 'text';
    else input.rows = 2;
    for (const key of ['required', 'min', 'max', 'step', 'maxLength', 'inputMode']) {
      if (spec[key] !== undefined) input[key] = spec[key];
    }
    if (['text', 'search', 'textarea'].includes(spec.type || 'text') && !isSelect && spec.maxLength === undefined) {
      input.maxLength = spec.type === 'textarea' ? 1000 : 120;
    }
    const node = elements('label', spec.type === 'checkbox' ? 'mpt-check' : spec.type === 'textarea' ? 'mpt-wide' : '',
      elements('span', '', label), input);
    return {node, input};
  }

  const formState = inputs => JSON.stringify(Object.values(inputs).map(input =>
    [input.type === 'checkbox' ? input.checked : input.value, input.validity.badInput]));

  function editForm(ctx, noun, fields, submit, defaults = {}) {
    const form = elements('form', 'mpt-form');
    const grid = elements('div', 'mpt-fields');
    const inputs = Object.fromEntries(Object.entries(fields).map(([key, [label, spec]]) => {
      const {node, input} = field(label, spec);
      grid.append(node);
      return [key, input];
    }));
    const submitButton = action(`Add ${noun}`, null, true);
    let selected = null;
    let baseline;
    const dirty = () => formState(inputs) !== baseline;
    const cancel = action('Cancel edit', () => fill({}, true));
    form.append(grid, elements('div', 'mpt-actions', submitButton, cancel));
    function fill(values = {}, focus = false, row = null) {
      selected = row;
      for (const [key, input] of Object.entries(inputs)) {
        const value = values[key] ?? defaults[key];
        if (input.type === 'checkbox') input.checked = value === true;
        else if (input.tagName === 'SELECT' && !Array.from(input.options).some(option => option.value === value)) input.selectedIndex = 0;
        else input.value = value ?? '';
      }
      cancel.hidden = !row;
      submitButton.textContent = `${row ? 'Save' : 'Add'} ${noun}`;
      baseline = formState(inputs);
      if (focus) Object.values(inputs)[0].focus();
    }
    form.addEventListener('submit', event => {
      event.preventDefault();
      const values = Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key,
        input.type === 'checkbox' ? input.checked : input.value.trim()]));
      submit(values, selected);
    });
    fill();
    ctx.track(dirty);
    return {form, inputs, fill, dirty, editing: () => selected};
  }

  function settings(ctx, fields, current, label, submit) {
    const form = elements('form', 'mpt-form');
    const grid = elements('div', 'mpt-fields');
    const inputs = Object.fromEntries(Object.entries(fields).map(([key, [label, spec]]) => {
      const {node, input} = field(label, spec);
      input.value = current[key] ?? '';
      grid.append(node);
      return [key, input];
    }));
    let baseline = formState(inputs);
    ctx.track(() => formState(inputs) !== baseline);
    form.append(grid, elements('div', 'mpt-actions', action(label, null, true)));
    form.addEventListener('submit', async event => {
      event.preventDefault();
      const submitted = formState(inputs);
      const values = Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value]));
      if (await submit(values)) baseline = submitted;
    });
    return form;
  }

  const euroField = (min = 0, required = false) => ({type: 'number', inputMode: 'decimal', min, max: 10000000, step: '.01', required});
  const integer = (min, max, required = false) => ({type: 'number', inputMode: 'numeric', min, max, step: 1, required});
  const requiredText = {required: true};
  const date = {type: 'date', min: '1900-01-01', max: '9998-12-31'};
  const notes = {type: 'textarea'};

  function records(ctx, key, heading) {
    const list = elements('ul', 'mpt-list');
    list.setAttribute('role', 'list');
    list.setAttribute('aria-label', heading);
    const empty = note('');
    return {
      section: panel(heading, empty, list),
      rows: () => array(ctx.data[key]).filter(row => object(row) && typeof row.id === 'string'),
      show(rows, render, message) {
        list.replaceChildren(...rows.map(render));
        empty.textContent = message;
        empty.hidden = rows.length > 0;
        list.hidden = !rows.length;
      },
      async put(row) {
        const saved = array(ctx.data[key]);
        return ctx.save({[key]: saved.some(item => item?.id === row.id)
          ? saved.map(item => item?.id === row.id ? row : item) : [...saved, row]});
      },
      async remove(row) {
        return ctx.save({[key]: array(ctx.data[key]).filter(item => item?.id !== row.id)});
      }
    };
  }

  function card(title, details, editor, records, row, values, refresh) {
    const edit = action('Edit', () => editor.fill(values, true, row));
    edit.setAttribute('aria-label', `Edit ${title}`);
    const remove = action('Remove', async () => {
      if (!window.confirm(`Remove ${title}?`)) return;
      if (await records.remove(row)) {
        if (editor.editing()?.id === row.id) editor.fill();
        refresh();
        Object.values(editor.inputs)[0].focus();
      }
    });
    remove.setAttribute('aria-label', `Remove ${title}`);
    return elements('li', 'mpt-card', elements('div', 'mpt-card-body',
      elements('h4', '', title), ...details), elements('div', 'mpt-actions', edit, remove));
  }

  function stats(list, pairs) {
    list.replaceChildren(...pairs.map(([label, value]) => elements('div', 'mpt-stat',
      elements('dt', '', label), elements('dd', '', String(value)))));
  }

  function budget(ctx) {
    const payday = () => Number.isInteger(ctx.data.payday) && ctx.data.payday >= 1 && ctx.data.payday <= 28 ? ctx.data.payday : 1;
    const transactions = records(ctx, 'entries', 'Cycle entries');
    const categories = records(ctx, 'categories', 'Category plan');
    const summary = elements('dl', 'mpt-stats');
    const period = liveRegion();
    const currentDay = today();
    let cycle = cycleFor(currentDay, payday());
    const config = settings(ctx, {day: ['Payday', integer(1, 28, true)], income: ['Planned income (€)', euroField()]},
      {day: payday(), income: units(ctx.data.income)}, 'Save cycle settings', async values => {
        const saved = await ctx.save({payday: Number(values.day), income: cents(values.income)});
        if (saved) navigate(0);
        return saved;
      });
    const category = editForm(ctx, 'category', {name: ['Category', requiredText], plan: ['Planned amount (€)', euroField(0, true)]},
      async ({name, plan}, previous) => {
        if (!name) return ctx.message('Enter a category name.');
        if (categories.rows().some(row => row.id !== previous?.id && text(row.name).toLowerCase() === name.toLowerCase())) {
          return ctx.message('That category already exists.');
        }
        if (await categories.put({...previous, id: previous?.id ?? id(), name, plan: cents(plan)})) {
          category.fill({}, true);
          refresh();
        }
      });
    const entry = editForm(ctx, 'entry', {
      name: ['Entry name', requiredText], date: ['Date', {...date, required: true}],
      type: ['Entry type', {choices: ['Expense', 'Refund', 'Income', 'Transfer']}],
      amount: ['Amount (€)', euroField(.01, true)], category: ['Entry category', {choices: [['', 'None']]}]
    }, async (values, previous) => {
      if (!values.name) return ctx.message('Enter an entry name.');
      if (await transactions.put({...previous, ...values, id: previous?.id ?? id(), amount: cents(values.amount),
        category: ['Expense', 'Refund'].includes(values.type) ? values.category : ''})) {
        cycle = cycleFor(values.date, payday());
        entry.fill({date: values.date}, true);
        refresh();
      }
    }, {date: currentDay});
    function dependency() {
      entry.inputs.category.disabled = !['Expense', 'Refund'].includes(entry.inputs.type.value);
    }
    entry.inputs.type.addEventListener('change', dependency);
    entry.inputs.type.addEventListener('input', dependency);
    function navigate(offset) {
      const next = offset ? moveMonth(cycle, offset) : cycleFor(today(), payday());
      if (next < '1899-12-01' || next > '9998-12-28') return;
      cycle = next;
      if (!entry.editing() && !entry.dirty()) {
        entry.fill({date: cycle === cycleFor(today(), payday()) ? today() : cycle});
      }
      refresh();
    }
    function refresh() {
      const end = moveMonth(cycle, 1);
      period.textContent = `${dateLabel(cycle)} to ${dateLabel(previousDay(end))}`;
      const lines = categories.rows().sort((a, b) => text(a.name).localeCompare(text(b.name)));
      const rows = transactions.rows().filter(row => row.date >= cycle && row.date < end)
        .sort((a, b) => text(b.date).localeCompare(text(a.date)));
      const used = new Map();
      let net = 0;
      let income = 0;
      for (const row of rows) {
        if (row.type === 'Income') income += number(row.amount);
        if (row.type !== 'Expense' && row.type !== 'Refund') continue;
        const amount = number(row.amount) * (row.type === 'Refund' ? -1 : 1);
        net += amount;
        used.set(row.category, (used.get(row.category) || 0) + amount);
      }
      const planned = lines.reduce((sum, row) => sum + number(row.plan), 0);
      const pairs = [['Planned', money(planned)], ['Net spending', money(net)], ['Plan remaining', money(planned - net)],
        ['Income logged', money(income)]];
      if (Number.isFinite(ctx.data.income)) pairs.push(['Planned income not allocated', money(ctx.data.income - planned)]);
      stats(summary, pairs);
      const names = new Map(lines.map(row => [row.id, text(row.name)]));
      const select = entry.inputs.category;
      const choices = [['', 'None'], ...names];
      if (select.value && !names.has(select.value)) choices.push([select.value, 'Removed category']);
      options(select, choices);
      dependency();
      categories.show(lines, row => card(text(row.name) || 'Unnamed category', [note(`${money(used.get(row.id) || 0)} spent of ${money(number(row.plan))} planned`)],
        category, categories, row, {name: text(row.name), plan: units(row.plan)}, refresh), 'No categories yet. Add one to set a spending plan.');
      transactions.show(rows, row => {
        const meta = [dateLabel(row.date), text(row.type), row.category && (names.get(row.category) || 'Removed category')].filter(Boolean).join(' · ');
        return card(text(row.name) || 'Unnamed entry', [note(meta), elements('p', 'mpt-figure', money(number(row.amount)))],
          {fill(values = {}, focus, selected) {
            if (values.category && !names.has(values.category)) options(select, [...choices, [values.category, 'Removed category']]);
            entry.fill(values, focus, selected);
            dependency();
          }, inputs: entry.inputs, editing: entry.editing}, transactions, row, {...row, amount: units(row.amount)}, refresh);
      }, 'No entries in this cycle.');
    }
    ctx.main.append(panel('Pay cycle', period, elements('div', 'mpt-actions', action('Previous cycle', () => navigate(-1)),
      action('Current cycle', () => navigate(0)), action('Next cycle', () => navigate(1))), summary),
    panel('Cycle settings', note('Choose a payday from the 1st to the 28th. Your category plan repeats each cycle.'), config),
    panel('Set a category budget', category.form), categories.section,
    panel('Log an entry', note('Refunds reduce spending. Transfers do not count as spending or income.'), entry.form), transactions.section);
    refresh();
  }

  const gameStatuses = ['Backlog', 'Playing', 'Completed', 'Wishlist'];
  const gameSources = [['generic', 'Generic JSON'], ['steam', 'Steam'], ['psn', 'PlayStation'], ['guide', 'Trophy guides']];
  const defaultGameProfile = {id: 'local', name: 'My library'};
  const cleanGameText = (value, limit = 120) => Array.from(text(value).trim()).slice(0, limit).join('').replace(/[\uD800-\uDFFF]/gu, '\uFFFD');
  const gameKey = value => text(value).normalize('NFKC').trim().toLowerCase();
  const externalKey = value => cleanGameText(Number.isSafeInteger(value) ? String(value) : value);
  const gameNumber = (value, max = 100000) => typeof value === 'string' && /^\d+(?:\.\d+)?$/.test(value) ?
    gameNumber(Number(value), max) : Number.isFinite(value) && value >= 0 && value <= max ? value : undefined;
  const gameInteger = (value, max) => {
    const parsed = gameNumber(value, max);
    return Number.isInteger(parsed) ? parsed : undefined;
  };
  const supplied = row => Object.fromEntries(Object.entries(row).filter(([, value]) => value !== '' && value !== undefined));
  const completed = value => value === true || value === 1 || value === '1' ? true :
    value === false || value === 0 || value === '0' ? false : undefined;
  const trophyCount = counts => object(counts) && ['bronze', 'silver', 'gold', 'platinum'].some(key => gameInteger(counts[key]) !== undefined) ?
    ['bronze', 'silver', 'gold', 'platinum'].reduce((sum, key) => sum + (gameInteger(counts[key]) ?? 0), 0) : undefined;
  const cleanRelease = value => /^\d{4}-\d{2}-\d{2}$/.test(text(value)) && Number.isFinite(stamp(value)) &&
    new Date(stamp(value)).toISOString().slice(0, 10) === value ? value : undefined;

  function importTrophies(raw) {
    return array(raw).slice(0, 1000).filter(object).map(row => supplied({
      id: externalKey(row.id ?? row.trophyId ?? row.apiname),
      title: cleanGameText(row.title ?? row.name ?? row.trophyName ?? row.apiname),
      earned: completed(row.earned ?? row.achieved ?? row.unlocked),
      type: cleanGameText(row.type ?? row.trophyType, 32),
      description: cleanGameText(row.description ?? row.trophyDetail, 1000),
      tip: cleanGameText(row.tip, 3000),
    })).filter(row => row.title || row.id);
  }

  function gameImport(format, payload) {
    const root = object(payload) ? payload : {};
    if (root.schema !== undefined && root.schema !== 1 && ['generic', 'guide'].includes(format)) {
      throw new Error('Unsupported Games JSON schema. Use schema 1.');
    }
    let rows = Array.isArray(payload) ? payload : root.games;
    if (format === 'steam') {
      rows = Array.isArray(payload) ? payload : root.response?.games ?? root.games ?? root.rgGames ??
        (object(root.playerstats) && root.playerstats.success !== false ? [root.playerstats] : undefined);
      if (rows === undefined && root.response?.game_count === 0) rows = [];
    } else if (format === 'psn') {
      rows = Array.isArray(payload) ? payload : root.trophyTitles ?? root.titles ?? root.games;
    } else if (format === 'guide') {
      rows = Array.isArray(payload) ? payload : root.guides ?? root.games;
    }
    if (!Array.isArray(rows)) throw new Error('This file does not look like the selected JSON format.');
    if (rows.length > 10000) throw new Error('This file has too many games. Split it into smaller files.');
    const games = [];
    let skipped = 0;
    for (const raw of rows) {
      if (!object(raw)) { skipped++; continue; }
      const steam = format === 'steam';
      const psn = format === 'psn';
      const guide = format === 'guide';
      const source = steam || psn ? format : gameKey(cleanGameText(raw.source, 32));
      const sourceId = externalKey(steam ? raw.appid ?? raw.unAppID ?? raw.appId :
        psn ? raw.npCommunicationId ?? raw.titleId ?? raw.id : raw.sourceId ?? raw.id);
      const title = cleanGameText(steam ? raw.name ?? raw.strName ?? raw.gameName ?? raw.title :
        psn ? raw.trophyTitleName ?? raw.name ?? raw.titleName ?? raw.title : raw.title ?? raw.name);
      if (!title && !(sourceId && (steam || guide))) { skipped++; continue; }
      const psPlatform = Array.isArray(raw.platform) ? raw.platform.join(', ') : raw.platform;
      const platform = cleanGameText(steam ? 'Steam' : psn ?
        raw.trophyTitlePlatform ?? raw.titlePlatform ?? psPlatform ?? 'PlayStation' : raw.platform, 80);
      const minutes = steam ? gameNumber(raw.playtime_forever ?? raw.nPlaytimeForever, 6000000) : undefined;
      const hours = minutes === undefined ? gameNumber(raw.hours ?? raw.playtime_hours) : Math.round(minutes / 6) / 10;
      const earned = gameInteger(raw.earned) ?? (psn ? trophyCount(raw.earnedTrophies) : undefined);
      const total = gameInteger(raw.total) ?? (psn ? trophyCount(raw.definedTrophies) : undefined);
      const trophies = importTrophies(raw.trophies ?? raw.achievements);
      const tips = cleanGameText(raw.tips ?? raw.guide, 5000);
      if (guide && !tips && !trophies.some(trophy => trophy.tip)) { skipped++; continue; }
      games.push(supplied({title, source, sourceId, platform,
        ...(!guide && {hours, earned, total: total === undefined ? undefined : Math.max(earned ?? 0, total),
          status: gameStatuses.find(status => gameKey(status) === gameKey(raw.status)),
          notes: cleanGameText(raw.notes, 1000), pinned: typeof raw.pinned === 'boolean' ? raw.pinned : undefined,
          release: cleanRelease(raw.release), target: gameInteger(raw.target, 1000000000), seen: gameInteger(raw.seen, 1000000000)}),
        trophies: trophies.length ? trophies : undefined, tips,
      }));
    }
    return {games, skipped};
  }

  const sourceKey = row => row.source && row.sourceId ? `${row.source}\0${row.sourceId}` : '';
  function mergeTrophies(existing, incoming, guide) {
    const merged = array(existing).slice();
    for (const trophy of incoming) {
      if (guide && !trophy.tip) continue;
      const index = merged.findIndex(row => object(row) && (trophy.id && row.id === trophy.id ||
        gameKey(trophy.title) && gameKey(row.title) === gameKey(trophy.title) && (!trophy.id || !row.id)));
      const old = merged[index];
      const fields = guide ? supplied({id: trophy.id, title: trophy.title, tip: trophy.tip}) : trophy;
      const next = {...old, ...fields};
      if (old?.title) next.title = old.title;
      if (index < 0) merged.push(next);
      else merged[index] = next;
    }
    return merged;
  }

  function mergeGames(existing, incoming, profile, guide) {
    const merged = existing.slice();
    const bySource = new Map();
    const byTitle = new Map();
    const added = new Set(), updated = new Set();
    let unmatched = 0;
    function index(row, i) {
      const key = sourceKey(row);
      if (key) bySource.set(key, i);
      const title = gameKey(row.title);
      if (title) {
        if (!byTitle.has(title)) byTitle.set(title, new Set());
        byTitle.get(title).add(i);
      }
    }
    existing.forEach((row, i) => {
      if (object(row) && (row.profileId || defaultGameProfile.id) === profile) index(row, i);
    });
    for (const game of incoming) {
      const key = sourceKey(game);
      let i = key ? bySource.get(key) : undefined;
      if (i === undefined) {
        const candidates = [...(byTitle.get(gameKey(game.title)) ?? [])].filter(j => {
          const old = merged[j];
          return (!game.platform || !old.platform || gameKey(game.platform) === gameKey(old.platform)) &&
            (!key || !sourceKey(old) || sourceKey(old) === key);
        });
        if (candidates.length === 1) [i] = candidates;
      }
      if (i === undefined && guide) { unmatched++; continue; }
      const old = merged[i];
      const {trophies, ...fields} = game;
      const next = guide ? {...old, ...(game.tips && {tips: game.tips})} : {
        id: old?.id ?? id(), status: 'Backlog', ...old, ...fields,
        title: old?.title || game.title || `Steam app ${game.sourceId}`, profileId: profile,
      };
      // Keep local decisions. Imports update supplied playtime and progress, not the queue or personal notes.
      if (old && !guide) {
        if (sourceKey(old) && !key) {
          next.source = old.source;
          next.sourceId = old.sourceId;
        }
        for (const field of ['status', 'pinned', 'notes', 'target', 'seen', 'release']) {
          if (old[field] !== undefined) next[field] = old[field];
        }
      }
      if (trophies) next.trophies = mergeTrophies(old?.trophies, trophies, guide);
      if (!old) {
        added.add(merged.length);
        index(next, merged.length);
        merged.push(next);
      } else if (JSON.stringify(old) !== JSON.stringify(next)) {
        index(next, i);
        merged[i] = next;
        if (!added.has(i)) updated.add(i);
      }
    }
    return {games: merged, added: added.size, updated: updated.size, unmatched};
  }

  function gameProgress(row) {
    const trophies = array(row.trophies).filter(trophy => object(trophy) && trophy.earned !== undefined);
    const total = Math.max(number(row.total), trophies.length);
    const earned = Math.min(total, Math.max(number(row.earned), trophies.filter(trophy => trophy.earned === true).length));
    return {total, earned};
  }
  function games(ctx) {
    const library = records(ctx, 'games', 'Game library');
    const summary = elements('dl', 'mpt-stats');
    const suggestions = elements('ul', 'mpt-list');
    const noSuggestions = note('Pin a game as Play next, or add a game to your backlog.');
    const profileSelect = field('Profile', {choices: []});
    const search = field('Search games', {type: 'search'});
    const filter = field('Show games', {choices: ['All', 'Play next', ...gameStatuses]});
    const importSource = field('File format', {choices: gameSources});
    const importFile = field('JSON file', {type: 'file', required: true});
    importFile.input.accept = '.json,application/json';
    const watched = elements('a', 'mpt-games-link', 'Open Watched');
    watched.href = '#listings';
    const pageLabel = note('');
    const pageSize = 50;
    let profile = defaultGameProfile.id;
    let page = 0;

    const storedProfiles = () => array(ctx.data.gameProfiles);
    const profiles = () => {
      const valid = storedProfiles().filter(row => object(row) && text(row.id) && text(row.name));
      return [valid.find(row => row.id === defaultGameProfile.id) ?? defaultGameProfile,
        ...valid.filter(row => row.id !== defaultGameProfile.id)];
    };
    const currentProfile = () => profiles().find(row => row.id === profile) ?? defaultGameProfile;
    const profileForm = editForm(ctx, 'profile', {
      name: ['Profile name', requiredText], steamId: ['SteamID64 (optional)', {maxLength: 17, inputMode: 'numeric'}],
    }, async ({name, steamId}, previous) => {
      if (!name) return ctx.message('Enter a profile name.');
      if (steamId && !/^[0-9]{17}$/.test(steamId)) return ctx.message('Enter a 17-digit SteamID64.');
      if (profiles().some(row => row.id !== previous?.id && gameKey(row.name) === gameKey(name))) {
        return ctx.message('A profile already has that name.');
      }
      if (!previous && (editor.dirty() || importFile.input.files.length) && !window.confirm('Discard the unsaved game or file selection?')) return;
      if (!previous && profiles().length >= 100) return ctx.message('Games supports up to 100 profiles.');
      const row = {...previous, id: previous?.id ?? id(), name, steamId};
      const rows = storedProfiles();
      const next = rows.some(item => item?.id === row.id) ? rows.map(item => item?.id === row.id ? row : item) : [...rows, row];
      if (await ctx.save({gameProfiles: next})) {
        profileForm.fill();
        if (profile !== row.id) selectProfile(row.id);
        else refresh();
      }
    });
    const editor = editForm(ctx, 'game', {
      title: ['Title', requiredText], platform: ['Platform'], status: ['Game status', {choices: gameStatuses}],
      hours: ['Hours played', {type: 'number', min: 0, max: 100000, step: 'any'}],
      earned: ['Trophies or achievements earned', integer(0, 100000)], total: ['Trophies or achievements total', integer(0, 100000)],
      pinned: ['Play next', {type: 'checkbox'}], release: ['Release date', date],
      target: ['Target price (€)', euroField()], seen: ['Seen price (€)', euroField()], notes: ['Notes', notes],
      tips: ['Trophy tips or guide', {type: 'textarea', maxLength: 5000}],
    }, async (values, previous) => {
      if (!values.title) return ctx.message('Enter a game title.');
      if ((values.earned !== '' && values.total === '') || Number(values.earned) > Number(values.total)) {
        return ctx.message('Enter a trophy total at least as large as the number earned.');
      }
      const row = {...previous, ...values, id: previous?.id ?? id(), profileId: profile,
        hours: values.hours === '' ? null : Number(values.hours), earned: values.total === '' ? null : Number(values.earned),
        total: values.total === '' ? null : Number(values.total), target: cents(values.target), seen: cents(values.seen)};
      if (await library.put(row)) {
        editor.fill({}, true);
        refresh();
      }
    });
    const gameEditor = elements('details', 'mpt-game-details', elements('summary', '', 'Add or edit a game'), editor.form);
    const profileEditor = elements('details', 'mpt-game-details', elements('summary', '', 'Add or edit a profile'), profileForm.form);
    const editorForCard = {...editor, fill(...args) { gameEditor.open = true; editor.fill(...args); }};
    const prev = action('Previous page', () => { page--; refresh(); });
    const next = action('Next page', () => { page++; refresh(); });
    const paging = elements('div', 'mpt-actions mpt-game-paging', prev, pageLabel, next);
    const sync = action('Sync Steam library', syncSteam);
    const steamNote = note('');
    const importer = elements('form', 'mpt-form', elements('div', 'mpt-fields', importSource.node, importFile.node),
      elements('div', 'mpt-actions', action('Import JSON', null, true), action('Clear file', () => { importFile.input.value = ''; })));
    ctx.track(() => Boolean(importFile.input.files.length));

    function selectProfile(id) {
      profile = id;
      profileSelect.input.value = id;
      editor.fill();
      profileForm.fill();
      importFile.input.value = '';
      search.input.value = '';
      filter.input.value = 'All';
      page = 0;
      ctx.message('');
      refresh();
    }

    profileSelect.input.addEventListener('change', () => {
      if ((editor.dirty() || profileForm.dirty() || importFile.input.files.length) && !window.confirm('Discard unsaved Games changes?')) {
        profileSelect.input.value = profile;
        return;
      }
      selectProfile(profileSelect.input.value);
    });

    async function applyImport(format, payload) {
      if (!ctx.active()) return false;
      const incoming = gameImport(format, payload);
      const result = mergeGames(array(ctx.data.games), incoming.games, profile, format === 'guide');
      if ((result.added || result.updated) && !await ctx.save({games: result.games})) return false;
      const label = format === 'guide' ? 'guide import' : 'library import';
      const report = result.added || result.updated ? `${result.added} added, ${result.updated} updated` : 'No changes';
      ctx.message(`${report}${incoming.skipped ? `, ${incoming.skipped} unusable` : ''}${result.unmatched ?
        `, ${result.unmatched} guides without a unique game match` : ''} (${label}).`);
      refresh();
      return true;
    }

    importer.addEventListener('submit', async event => {
      event.preventDefault();
      const file = importFile.input.files[0];
      if (ctx.main.disabled || !file) return;
      if (editor.dirty()) return ctx.message('Save or cancel your game edit before importing.');
      if (file.size > 4 * 1024 * 1024) return ctx.message('That file is over 4 MB. Split it into smaller JSON files.');
      try {
        const format = importSource.input.value;
        ctx.main.disabled = true;
        let payload;
        try {
          payload = JSON.parse((await file.text()).replace(/^\uFEFF/, ''));
        } catch { throw new Error('Could not read the file as JSON.'); }
        finally { ctx.main.disabled = false; }
        if (await applyImport(format, payload)) {
          editor.fill();
          importFile.input.value = '';
        }
      } catch (error) {
        if (ctx.active()) ctx.message(error.message || 'Could not import this file.');
      }
    });

    async function syncSteam() {
      if (ctx.main.disabled || !currentProfile().steamId) return;
      if (editor.dirty() || profileForm.dirty()) return ctx.message('Save or cancel your edits before syncing Steam.');
      let payload;
      ctx.main.disabled = true;
      ctx.message('Reading Steam library…');
      try {
        const response = await fetch('/api/games/steam', {method: 'POST', signal: ctx.signal, mode: 'same-origin', cache: 'no-store',
          headers: {'Content-Type': 'application/json', Accept: 'application/json'},
          body: JSON.stringify({steam_id: currentProfile().steamId})});
        if (!response.ok) throw new Error(({
          503: 'Set MYPLACE_STEAM_API_KEY on the MyPlace host to sync Steam.',
          502: 'Steam could not provide this library. Check the API key and Steam game details privacy.',
          422: 'Edit the profile and enter a valid SteamID64.',
          409: 'Install and enable Games to sync Steam.',
        })[response.status] || 'Steam sync is unavailable here. Import a JSON file instead.');
        payload = await response.json();
      } catch (error) {
        if (ctx.active()) ctx.message(error.message || 'Could not sync Steam.');
        return;
      } finally { ctx.main.disabled = false; }
      try {
        if (await applyImport('steam', payload)) editor.fill();
      } catch (error) {
        if (ctx.active()) ctx.message(error.message || 'Could not read the Steam library.');
      }
    }

    function trophyDetails(row) {
      const trophies = array(row.trophies).filter(object);
      if (!trophies.length && !text(row.tips)) return null;
      const detail = elements('details', 'mpt-game-details', elements('summary', '', 'Trophies and tips'));
      // Do not build trophy DOM for unopened games in a large library.
      detail.addEventListener('toggle', () => {
        if (!detail.open || detail.childElementCount > 1) return;
        if (text(row.tips)) detail.append(elements('p', 'mpt-notes', row.tips));
        if (!trophies.length) return;
        const list = elements('ul', 'mpt-list');
        list.setAttribute('role', 'list');
        for (const trophy of trophies) {
          const title = text(trophy.title) || text(trophy.id) || 'Unnamed trophy';
          const meta = [trophy.earned === true ? 'Earned' : trophy.earned === false ? 'Not earned' : '', text(trophy.type)].filter(Boolean);
          const item = elements('li', '', trophy.tip || trophy.description ? elements('details', 'mpt-game-details',
            elements('summary', '', title), ...(meta.length ? [note(meta.join(' · '))] : []),
            ...(text(trophy.description) ? [elements('p', 'mpt-notes', trophy.description)] : []),
            ...(text(trophy.tip) ? [elements('p', 'mpt-notes', trophy.tip)] : [])) :
            elements('div', '', title, ...(meta.length ? [note(meta.join(' · '))] : [])));
          list.append(item);
        }
        detail.append(list);
      });
      return detail;
    }

    function refresh() {
      options(profileSelect.input, profiles().map(row => [row.id, row.name]));
      profileSelect.input.value = profile;
      sync.disabled = !currentProfile().steamId;
      steamNote.textContent = currentProfile().steamId ? 'Sync only when you click the button. The API key stays on the MyPlace host.' :
        'Add a SteamID64 to this profile to sync. You can import files without an API key.';
      const all = library.rows().filter(row => (row.profileId || defaultGameProfile.id) === profile);
      stats(summary, [['Playing', all.filter(row => row.status === 'Playing').length],
        ['Completed', all.filter(row => row.status === 'Completed').length],
        ['Hours played', decimal.format(all.reduce((sum, row) => sum + number(row.hours), 0))],
        ['Wishlist', all.filter(row => row.status === 'Wishlist').length]]);
      const candidates = all.filter(row => ['Backlog', 'Playing'].includes(row.status))
        .sort((a, b) => Number(b.pinned === true) - Number(a.pinned === true) ||
          Number(b.status === 'Playing') - Number(a.status === 'Playing') || text(a.title).localeCompare(text(b.title)));
      suggestions.replaceChildren(...candidates.slice(0, 3).map(row => elements('li', 'mpt-card',
        elements('h4', '', text(row.title) || 'Untitled game'),
        note(row.pinned ? 'Pinned as Play next' : row.status === 'Playing' ? 'Already in progress' : 'In your backlog'))));
      noSuggestions.hidden = Boolean(candidates.length);
      suggestions.hidden = !candidates.length;
      const query = gameKey(search.input.value);
      const visible = all.filter(row => gameKey(`${text(row.title)} ${text(row.platform)}`).includes(query) &&
        (filter.input.value === 'All' || (filter.input.value === 'Play next' ? row.pinned === true : row.status === filter.input.value)))
        .sort((a, b) => Number(b.pinned === true) - Number(a.pinned === true) || text(a.title).localeCompare(text(b.title)));
      const pages = Math.ceil(visible.length / pageSize);
      page = Math.max(0, Math.min(page, pages - 1));
      paging.hidden = pages < 2;
      prev.disabled = page === 0;
      next.disabled = page >= pages - 1;
      pageLabel.textContent = `Page ${page + 1} of ${pages}`;
      library.show(visible.slice(page * pageSize, (page + 1) * pageSize), row => {
        const details = [note([text(row.status), text(row.platform), row.pinned === true && 'Play next'].filter(Boolean).join(' · '))];
        if (Number.isFinite(row.hours)) details.push(note(`${decimal.format(row.hours)} h played`));
        const {earned, total} = gameProgress(row);
        if (total > 0) {
          const caption = `${earned} of ${total} trophies or achievements`;
          const progress = elements('progress');
          progress.max = total;
          progress.value = earned;
          progress.setAttribute('aria-label', caption);
          details.push(note(caption), progress);
        }
        if (row.status === 'Wishlist') {
          if (dateLabel(row.release)) {
            const days = daysBetween(today(), row.release);
            details.push(note(days > 0 ? `Out in ${days} ${days === 1 ? 'day' : 'days'} (${dateLabel(row.release)})` :
              days === 0 ? 'Scheduled for today' : `Scheduled release: ${dateLabel(row.release)}`));
          }
          if (Number.isFinite(row.target)) details.push(note(`Target price: ${money(row.target)}`));
          if (Number.isFinite(row.seen)) details.push(note(`Seen price: ${money(row.seen)}${Number.isFinite(row.target) && row.seen <= row.target ? ' · At or below target' : ''}`));
        }
        if (text(row.notes)) details.push(elements('p', 'mpt-notes', row.notes));
        const trophies = trophyDetails(row);
        if (trophies) details.push(trophies);
        return card(text(row.title) || 'Untitled game', details, editorForCard, library, row,
          {...row, target: units(row.target), seen: units(row.seen)}, refresh);
      }, all.length ? 'No games match this filter.' : 'No games in this profile yet. Add one or import a file.');
    }
    search.input.addEventListener('input', () => { page = 0; refresh(); });
    filter.input.addEventListener('change', () => { page = 0; refresh(); });
    ctx.main.classList.add('mpt-games');
    ctx.main.append(
      panel('Profiles', elements('div', 'mpt-fields', profileSelect.node),
        elements('div', 'mpt-actions', action('Edit selected profile', () => {
          if (profileForm.dirty() && !window.confirm('Discard the unsaved profile form?')) return;
          profileEditor.open = true;
          profileForm.fill(currentProfile(), true, currentProfile());
        })), profileEditor),
      panel('Library at a glance', summary),
      elements('div', 'mpt-stack mpt-games-library', panel('Filter the library', elements('div', 'mpt-fields', search.node, filter.node)),
        library.section, paging),
      elements('div', 'mpt-stack mpt-games-side', panel('Suggestions', noSuggestions, suggestions),
        panel('Add games', gameEditor),
        panel('Import from a file', note('Choose a Steam, PlayStation, generic JSON, or trophy guide file. Imports go into the selected profile.'), importer),
        panel('Steam sync', steamNote, elements('div', 'mpt-actions', sync)),
        panel('Wishlist', note('Use Watched to set up price monitoring. Wishlist entries stay in Games.'), watched)),
    );
    refresh();
  }
  const plugins = new Map([
    ['budget', ['Budget', 'Plan spending from payday to payday.', budget]],
    ['games', ['Games', 'Browse your game library, trophy progress and wishlist.', games]]
  ]);
  async function mount(root, tab, {signal, storage, watchDirty}) {
    if (!tab || tab.id !== tab.kind || !plugins.has(tab.id)) return;
    const [name, description, draw] = plugins.get(tab.id);
    let etag;
    let conflicted = false;
    const dirtyChecks = [];
    const status = liveRegion();
    const main = elements('fieldset', 'mpt-main');
    main.setAttribute('aria-label', `${name} controls`);
    const shell = elements('div', 'mpt', elements('header', 'mpt-head', elements('h2', '', name), note(description), status), main);
    root.replaceChildren(shell);
    const active = () => !signal.aborted && shell.parentNode === root;
    const ctx = {
      main, data: {}, signal, active,
      message: message => { if (!conflicted) status.textContent = message; },
      track: check => dirtyChecks.push(check),
    };
    watchDirty(() => active() && dirtyChecks.some(check => check()));
    ctx.save = async changes => {
      if (!active() || main.disabled || conflicted) return false;
      const data = {...ctx.data, ...changes};
      const focused = document.activeElement;
      main.disabled = true;
      ctx.message('Saving…');
      try {
        etag = await storage.save(data, etag);
        ctx.data = data;
        ctx.message('Saved.');
        return active();
      } catch (error) {
        if (error.status === 412) {
          conflicted = true;
          storage.conflict(status);
        } else {
          ctx.message(error.status === 413 ? 'Could not save. This tab has reached its storage limit.' : 'Could not save. Your input is still here. Try again.');
        }
        return false;
      } finally {
        main.disabled = false;
        if (active() && main.contains(focused) && (document.activeElement === document.body || document.activeElement === focused)) focused.focus();
      }
    };
    async function load() {
      const restoreFocus = main.contains(document.activeElement);
      main.replaceChildren();
      dirtyChecks.length = 0;
      ctx.message('Loading…');
      try {
        const snapshot = await storage.load();
        if (!active()) return;
        ctx.data = snapshot.data;
        etag = snapshot.etag;
        draw(ctx);
        ctx.message('');
        if (restoreFocus) main.querySelector('button')?.focus();
      } catch {
        if (!active()) return;
        dirtyChecks.length = 0;
        const retry = action('Retry', load);
        main.replaceChildren(retry);
        ctx.message('Could not load this tab. Try again.');
        if (restoreFocus) retry.focus();
      }
    }
    await load();
  }

  window.MyPlaceTools = {mount};
})();