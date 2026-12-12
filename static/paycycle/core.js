'use strict';

/* MyPlace implementation of Paycycle's budgeting model. See docs/budget.md. */
((scope) => {
  const DAY = 86_400_000;
  const DATE_MIN = '1900-01-01', DATE_MAX = '9998-12-31';
  const MAX_CENTS = 99_999_999_999;
  const CURRENCIES = ['EUR', 'GBP', 'USD', 'CAD', 'AUD', 'NZD', 'CHF', 'PLN', 'SEK', 'NOK', 'DKK'];
  const toDay = (iso) => Date.parse(`${iso}T00:00:00Z`) / DAY;
  const toISO = (day) => new Date(day * DAY).toISOString().slice(0, 10);
  const advance = (iso, count) => toISO(toDay(iso) + count);
  const validDate = (s) => typeof s === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(s) &&
    s >= DATE_MIN && s <= DATE_MAX && Number.isFinite(toDay(s)) && toISO(toDay(s)) === s;
  function localToday(now = new Date()) {
    return [now.getFullYear(), now.getMonth() + 1, now.getDate()].map(x => String(x).padStart(2, '0')).join('-');
  }
  function monthDate(iso, offset, day) {
    const [y, m] = iso.split('-').map(Number);
    const last = new Date(Date.UTC(y, m + offset, 0)).getUTCDate();
    return toISO(Date.UTC(y, m - 1 + offset, Math.min(day, last)) / DAY);
  }
  function cycle(schedule, date) {
    if (schedule.cadence === 'monthly') {
      const current = monthDate(date, 0, schedule.day);
      return current <= date ? [current, monthDate(date, 1, schedule.day)] : [monthDate(date, -1, schedule.day), current];
    }
    const span = schedule.cadence === 'biweekly' ? 14 : 7;
    const index = Math.floor((toDay(date) - toDay(schedule.anchor)) / span);
    const start = advance(schedule.anchor, index * span);
    return [start, advance(start, span)];
  }
  function cents(input) {
    const match = /^([+-]?)(\d{1,9})(?:[.,](\d{1,2}))?$/.exec(String(input).trim());
    if (!match) throw new Error('Use an amount with at most two decimal places.');
    return (match[1] === '-' ? -1 : 1) * (Number(match[2]) * 100 + Number((match[3] || '').padEnd(2, '0')));
  }
  function merchantKey(value) {
    return String(value ?? '').normalize('NFKC').toLowerCase().replace(/\d{3,}/g, '#')
      .split(/[^\p{L}\p{M}\p{N}_#]+/u).filter(Boolean).join(' ');
  }
  const ranks = new Map([['exact', 0], ['starts', 1], ['contains', 2]]);
  function sortedRules(rules) {
    return [...rules].sort((a, b) => ranks.get(a.type) - ranks.get(b.type) || b.pattern.length - a.pattern.length);
  }
  function matchCategory(row, rules) {
    if (typeof row.category === 'string') return row.category;
    const name = merchantKey(row.name);
    return rules.find(r => r.type === 'exact' ? name === r.pattern :
      r.type === 'starts' ? name.startsWith(r.pattern) : name.includes(r.pattern))?.category ?? '';
  }
  const categoryOf = (row, rules) => matchCategory(row, sortedRules(rules));

  function csvRows(text) {
    const delimiter = text.slice(0, text.search(/[\r\n]/) < 0 ? text.length : text.search(/[\r\n]/))
      .replace(/"(?:[^"]|"")*"/g, '').includes(';') ? ';' : ',';
    const rows = [];
    let row = [], field = '', state = 'plain', line = 1, rowLine = 1;
    function pushField() { row.push(field); field = ''; state = 'plain'; }
    function pushRow() {
      pushField();
      if (row.length !== 1 || row[0].trim()) rows.push({ line: rowLine, cells: row });
      row = [];
    }
    for (let i = 0; i < text.length; i++) {
      let char = text[i];
      if (char === '\r') {
        if (text[i + 1] === '\n') i++;
        char = '\n';
      }
      if (state === 'quoted') {
        if (char === '"' && text[i + 1] === '"') { field += '"'; i++; }
        else if (char === '"') state = 'closed';
        else { field += char; if (char === '\n') line++; }
      } else if (char === delimiter) pushField();
      else if (char === '\n') { pushRow(); rowLine = ++line; }
      else if (state === 'closed') throw new Error(`CSV row ${line}: unexpected character after a quote.`);
      else if (char === '"') {
        if (field) throw new Error(`CSV row ${line}: unexpected quote.`);
        state = 'quoted';
      } else field += char;
    }
    if (state === 'quoted') throw new Error(`CSV row ${rowLine}: missing closing quote.`);
    pushRow();
    return rows;
  }
  async function review(text, schedule, existing) {
    if (text.length > 4_000_000) throw new Error('Choose a CSV smaller than 4 MB.');
    const [header, ...records] = csvRows(text.replace(/^\ufeff/, ''));
    const columns = header?.cells.map(cell => cell.trim().toLowerCase()) ?? [];
    const revolut = columns.includes('started date');
    const need = revolut ? ['started date', 'product', 'description', 'amount', 'fee', 'currency', 'state'] : ['date', 'description', 'amount'];
    if (need.some(key => !columns.includes(key)) || new Set(columns).size !== columns.length) {
      throw new Error('Use a Revolut statement or a CSV with date, description and amount columns. Column names must be unique.');
    }
    if (records.length > 15_000) throw new Error('Review at most 15,000 rows at a time.');
    const keys = new Map(columns.map((key, index) => [key, index]));
    const occurrences = new Map(), ids = new Set(existing.map(row => row.id));
    const explicit = new Map();
    const candidates = [];
    let skipped = 0, duplicates = 0;
    for (const { line, cells } of records) {
      const get = key => (cells[keys.get(key)] ?? '').trim();
      if (cells.length !== columns.length) throw new Error(`CSV row ${line}: wrong number of columns.`);
      if (keys.has('state') && !['COMPLETED', 'BOOKED', 'POSTED', 'SETTLED'].includes(get('state').toUpperCase())) { skipped++; continue; }
      const currency = get('currency').toUpperCase() || (keys.has('currency') ? '' : schedule.currency);
      if (!/^[A-Z]{3}$/.test(currency)) throw new Error(`CSV row ${line}: missing or invalid currency.`);
      if (currency !== schedule.currency) { skipped++; continue; }
      const timestamp = get(revolut ? 'started date' : 'date');
      const date = timestamp.slice(0, 10);
      if (!validDate(date) || !/^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$/.test(timestamp)) {
        throw new Error(`CSV row ${line}: use a valid date in YYYY-MM-DD format.`);
      }
      const name = get('description');
      if (!name || name.length > 500) throw new Error(`CSV row ${line}: enter 1 to 500 characters for the description.`);
      let amount, fee;
      try { amount = cents(get('amount')); fee = cents(get('fee') || '0'); }
      catch { throw new Error(`CSV row ${line}: invalid amount or fee. Use up to two decimal places.`); }
      if (fee < 0 || Math.abs(amount - fee) > MAX_CENTS) throw new Error(`CSV row ${line}: fee or amount is out of range.`);
      const account = get('product') || get('account');
      const suppliedId = get('id') || get('transaction id');
      const net = amount - fee;
      let fingerprint;
      if (suppliedId) {
        fingerprint = JSON.stringify(['id', account, currency, suppliedId]);
        const signature = JSON.stringify([timestamp, name, net]);
        if (explicit.has(fingerprint)) {
          if (explicit.get(fingerprint) !== signature) throw new Error(`CSV row ${line}: the same transaction ID has different details.`);
          duplicates++;
          continue;
        }
        explicit.set(fingerprint, signature);
      } else {
        const base = JSON.stringify([account, currency, timestamp, name, amount, fee]);
        const ordinal = (occurrences.get(base) ?? 0) + 1;
        occurrences.set(base, ordinal);
        fingerprint = JSON.stringify([base, ordinal]);
      }
      candidates.push({ fingerprint, date, name, net });
    }
    const rows = [];
    const encoder = new TextEncoder();
    for (let i = 0; i < candidates.length; i += 250) {
      const group = await Promise.all(candidates.slice(i, i + 250).map(async ({ fingerprint, ...row }) => {
        const digest = await scope.crypto.subtle.digest('SHA-256', encoder.encode(fingerprint));
        const id = 'csv-' + Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('');
        return { id, ...row };
      }));
      for (const row of group) {
        if (ids.has(row.id)) duplicates++;
        else { ids.add(row.id); rows.push(row); }
      }
    }
    return { rows, skipped, duplicates };
  }

  function dueDates(bill, start, end) {
    const first = bill.anchor;
    if (first >= end) return [];
    const through = bill.until ? advance(bill.until, 1) : end;
    const stop = end < through ? end : through;
    if (bill.cadence === 'once') return first >= start && first < stop ? [first] : [];
    const dates = [];
    if (bill.cadence === 'monthly') {
      const day = Number(first.slice(-2));
      for (let offset = 0; ; offset++) {
        const date = monthDate(start, offset, day);
        if (date >= stop) break;
        if (date >= start && date >= first) dates.push(date);
      }
    } else {
      const step = bill.cadence === 'biweekly' ? 14 : 7;
      const initial = Math.max(0, Math.ceil((toDay(start) - toDay(first)) / step));
      for (let date = advance(first, initial * step); date < stop; date = advance(date, step)) dates.push(date);
    }
    return dates;
  }
  function summary(schedule, date, today) {
    const [start, end] = cycle(schedule, date);
    const [previous] = cycle(schedule, advance(start, -1));
    const elapsed = Math.max(0, Math.min(toDay(end), toDay(today) + 1) - toDay(start));
    const currentEnd = advance(start, elapsed);
    const latest = schedule.rows.reduce((max, row) =>
      row.date >= start && row.date < currentEnd && row.date > max ? row.date : max, '');
    const covered = latest ? toDay(latest) - toDay(start) + 1 : 0;
    const comparableDays = Math.min(covered, toDay(start) - toDay(previous));
    const matchedEnd = advance(start, comparableDays), priorMatchedEnd = advance(previous, comparableDays);
    const isCurrent = start <= today && today < end;
    const categories = new Map(schedule.categories.map(c => [c.id, c]));
    const rules = sortedRules(schedule.rules);
    const byCategory = new Map();
    let spending = 0, income = 0, saved = 0, currentSame = 0, previousSame = 0, previousFull = 0;
    let currentCount = 0, previousCount = 0;
    for (const row of schedule.rows) {
      if (row.date < previous || row.date >= currentEnd) continue;
      const category = matchCategory(row, rules);
      const kind = categories.get(category)?.kind ?? row.kind ?? (row.net < 0 ? 'expense' : 'unknown');
      if (row.date < start) {
        previousCount++;
        if (kind === 'expense') {
          previousFull -= row.net;
          if (row.date < priorMatchedEnd) previousSame -= row.net;
        }
      } else {
        currentCount++;
        if (kind === 'expense') {
          spending -= row.net;
          byCategory.set(category, (byCategory.get(category) ?? 0) - row.net);
          if (row.date < matchedEnd) currentSame -= row.net;
        } else if (kind === 'income') income += row.net;
        else if (kind === 'savings') saved -= row.net;
      }
    }
    const bills = schedule.bills.flatMap(bill => dueDates(bill, start, end).map(date => ({
      id: bill.id, name: bill.name, date, amount: bill.amount, paid: bill.paid.includes(date),
    }))).sort((a, b) => a.date.localeCompare(b.date) || a.name.localeCompare(b.name));
    const billsDue = bills.reduce((sum, bill) => sum + (bill.paid ? 0 : bill.amount), 0);
    const daysLeft = isCurrent ? toDay(end) - toDay(today) : 0;
    const safe = isCurrent && schedule.income !== null ? schedule.income - spending - Math.max(0, saved) - schedule.reserve - billsDue : null;
    return { start, end, previous, isCurrent, elapsed, comparableDays, currentCount, previousCount, latest,
      spending, income, saved, currentSame, previousSame, previousFull, byCategory, bills, billsDue, daysLeft, safe,
      perDay: safe === null ? null : Math.floor(Math.max(0, safe) / daysLeft) };
  }

  function newSchedule(id = scope.crypto.randomUUID()) {
    return { id, name: 'Main schedule', cadence: 'monthly', day: 1, anchor: localToday(), currency: 'EUR',
      income: null, reserve: 0, categories: [], rules: [], rows: [], bills: [] };
  }
  const isAmount = (n) => Number.isSafeInteger(n) && Math.abs(n) <= MAX_CENTS;
  const isPlan = (n) => isAmount(n) && n >= 0;
  const isRecord = (x) => x && typeof x.id === 'string' && typeof x.name === 'string';
  const isKind = (kind) => ['expense', 'income', 'transfer', 'savings'].includes(kind);
  const isCadence = (cadence) => ['monthly', 'weekly', 'biweekly'].includes(cadence);
  function validSchedule(s) {
    return isRecord(s) && CURRENCIES.includes(s.currency) && isCadence(s.cadence) &&
      Number.isInteger(s.day) && s.day >= 1 && s.day <= 31 && validDate(s.anchor) &&
      (s.income === null || isPlan(s.income)) && isPlan(s.reserve) &&
      Array.isArray(s.categories) && s.categories.every(x => isRecord(x) && isKind(x.kind) && isPlan(x.plan)) &&
      Array.isArray(s.rules) && s.rules.every(x => x && typeof x.id === 'string' && ranks.has(x.type) &&
        typeof x.pattern === 'string' && x.pattern.length > 0 && typeof x.category === 'string') &&
      Array.isArray(s.rows) && s.rows.every(x => isRecord(x) && validDate(x.date) && isAmount(x.net) &&
        (x.kind === undefined || isKind(x.kind)) && (x.category === undefined || typeof x.category === 'string')) &&
      Array.isArray(s.bills) && s.bills.every(x => isRecord(x) && validDate(x.anchor) && isPlan(x.amount) &&
        (x.cadence === 'once' || isCadence(x.cadence)) && (!x.until || (validDate(x.until) && x.until >= x.anchor)) &&
        Array.isArray(x.paid) && x.paid.every(validDate));
  }
  function open(raw) {
    if (Object.hasOwn(raw, 'paycycle')) {
      const data = raw.paycycle;
      if (data?.version !== 1 || !Array.isArray(data.schedules) || !data.schedules.length ||
          !data.schedules.every(validSchedule) || new Set(data.schedules.map(s => s.id)).size !== data.schedules.length) {
        throw new Error('This Budget data is damaged or uses an unsupported version. Nothing was changed.');
      }
      return data;
    }
    // Validate the entire legacy budget before deriving a view. Loading never writes to storage.
    const invalid = (field) => {
      throw new Error(`Legacy Budget ${field} is invalid. Nothing was changed.`);
    };
    const list = (key) => {
      if (!Object.hasOwn(raw, key)) return [];
      if (!Array.isArray(raw[key])) invalid(key === 'entries' ? 'entries data' : 'categories data');
      return raw[key];
    };
    const s = newSchedule('main');
    if (Object.hasOwn(raw, 'payday')) {
      if (!Number.isInteger(raw.payday) || raw.payday < 1 || raw.payday > 31) invalid('payday');
      s.day = raw.payday;
    }
    if (Object.hasOwn(raw, 'income')) {
      if (raw.income !== null && !isPlan(raw.income)) invalid('planned income');
      s.income = raw.income;
    }
    s.categories = list('categories').map((c, i) => {
      if (!isRecord(c) || (c.plan != null && !isPlan(c.plan))) invalid(`category ${i + 1}`);
      return { id:c.id, name:c.name, kind:'expense', plan:c.plan ?? 0 };
    });
    const known = new Set(s.categories.map(c => c.id));
    s.rows = list('entries').map((row, i) => {
      if (!isRecord(row) || !validDate(row.date) || !isAmount(row.amount) || row.amount <= 0 ||
          !['Expense', 'Refund', 'Income', 'Transfer'].includes(row.type)) invalid(`entry ${i + 1}`);
      return { id: `old-${row.id}`, date: row.date, name: row.name,
        net: ['Expense', 'Transfer'].includes(row.type) ? -row.amount : row.amount,
        kind: row.type === 'Refund' ? 'expense' : row.type.toLowerCase(),
        category: known.has(row.category) ? row.category : '' };
    });
    return { version: 1, schedules: [s] };
  }
  function saveData(raw, next) {
    const body = { ...raw, paycycle:next };
    if (!Object.hasOwn(raw, 'paycycle')) {
      // Remove only the fields represented by the migrated schedule, in the same write.
      for (const key of ['payday', 'income', 'categories', 'entries']) delete body[key];
    }
    return body;
  }
  const engine = { CURRENCIES, DATE_MIN, DATE_MAX, advance, validDate, localToday, cents, cycle, merchantKey,
    categoryOf, sortedRules, matchCategory, review, summary, newSchedule, open, saveData };
  if (typeof module !== 'undefined' && module.exports) module.exports = engine;
  else scope.MyPlacePaycycle = engine;
})(globalThis);
