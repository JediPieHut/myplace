(() => {
  'use strict';

  const number = new Intl.NumberFormat();
  const month = new Intl.DateTimeFormat(undefined, {month: 'short', year: 'numeric', timeZone: 'UTC'});
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const svgEl = (tag, attrs = {}) => {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    return node;
  };
  const note = (text) => el('p', 'ml-note', text);
  const button = (text, type = 'button') => Object.assign(el('button', 'button', text), {type});
  const field = (label, node) => {
    const wrapper = el('label', 'ml-field');
    wrapper.append(el('span', null, label), node);
    return wrapper;
  };
  const control = (tag, attributes) => Object.assign(el(tag), attributes);
  function panel(title, ...children) {
    const section = el('section', 'ml-panel');
    section.append(el('h2', null, title), ...children);
    return section;
  }
  function disclosure(title, ...children) {
    const details = el('details', 'ml-panel ml-disclosure');
    details.append(el('summary', null, title), ...children);
    return details;
  }
  async function request(url, signal, method = 'GET', body, mime = 'application/json') {
    const response = await fetch(url, {method, signal, cache: 'no-store', credentials: 'same-origin',
      ...(body === undefined ? {} : {body, headers: {'Content-Type': mime}})});
    const result = await response.json().catch(() => null);
    if (!response.ok || !result) {
      throw new Error(typeof result?.detail === 'string' ? result.detail : 'Could not load this request. Try again.');
    }
    return result;
  }
  function fileForm({label, accept, limit, url, mime, env, afterward}) {
    const form = el('form', 'ml-form');
    const file = control('input', {type: 'file', accept, required: true});
    const submit = button('Import', 'submit');
    form.append(field(label, file), submit);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (!file.files[0] || submit.disabled) return;
      if (file.files[0].size > limit) return env.message(`Choose a file up to ${limit / 1024 / 1024} MiB.`);
      void env.run(submit, 'Importing…', async () => {
        const data = await request(url, env.signal, 'POST', file.files[0], mime);
        if (env.signal.aborted) return;
        form.reset();
        await afterward(data);
      });
    });
    return form;
  }
  function bars(rows, getLabel) {
    if (!rows.length) return note('No completions in this report.');
    const maximum = Math.max(1, ...rows.map(({completed}) => completed));
    const list = el('ul', 'ml-bars');
    for (const row of rows) {
      const item = el('li');
      const line = el('div', 'ml-barline');
      line.append(el('span', null, getLabel(row)), el('strong', null, number.format(row.completed)));
      const track = el('div', 'ml-track');
      const fill = el('span');
      fill.style.width = `${100 * row.completed / maximum}%`;
      track.setAttribute('aria-hidden', 'true');
      track.append(fill);
      item.append(line, track);
      list.append(item);
    }
    return list;
  }
  function progressReport(holder, data) {
    if (!data) {
      holder.replaceChildren(panel('No report yet', note('Import a completion export or sync Todoist to see your progress.')));
      return;
    }
    const stats = el('dl', 'ml-stats');
    for (const [label, value] of [['Completions', data.completed], ['Active days', data.active_days],
      ['Longest streak (days)', data.longest_streak_days], ['Marked achievements', data.marked_achievements]]) {
      const cell = el('div', 'ml-stat');
      cell.append(el('dt', null, label), el('dd', null, number.format(value)));
      stats.append(cell);
    }
    const milestones = el('ul', 'ml-milestones');
    for (const title of data.milestones) milestones.append(el('li', null, title));
    const recent = data.months.slice(-24);
    holder.replaceChildren(
      note(data.source === 'todoist' ? `Todoist · ${data.window?.since?.slice(0, 10) ?? ''} to ${data.window?.until?.slice(0, 10) ?? ''} (UTC)` : 'Local completion export · UTC'), stats,
      panel('Achievements', data.milestones.length ? milestones : note('Your first milestone appears when you complete a task.'),
        note('Label a task “achievement” before completing it to count it as a marked achievement.')),
      panel('Life areas', bars(data.areas, ({area}) => area)),
      panel('Completions by month', ...(data.months.length > recent.length ? [note('Showing the last 24 months with completions.')] : []),
        bars(recent, (row) => month.format(new Date(`${row.month}-01T00:00:00Z`)))),
    );
  }
  function progress(root, env) {
    const report = el('div', 'ml-stack');
    const refresh = button('Reload report');
    const sync = button('Sync last 30 days');
    const syncNote = note('Checking whether Todoist sync is available…');
    sync.disabled = true;
    const load = async () => {
      const data = await request('/api/todoist', env.signal);
      if (env.signal.aborted) return;
      progressReport(report, data.report);
      sync.disabled = !data.api_configured;
      syncNote.textContent = data.api_configured ? 'Sync only runs when you click. It replaces the current report.' :
        'API sync is off. Set MYPLACE_TODOIST_TOKEN on the server to enable it.';
    };
    const upload = fileForm({label: 'Completion export (JSON)', accept: '.json,application/json', limit: 4 * 1024 * 1024,
      url: '/api/todoist/import', mime: 'application/json', env,
      afterward: async () => { await load(); env.message('Progress report replaced with the local export.'); }});
    const sources = disclosure('Change progress source', note('Importing or syncing replaces your current report. Task names and notes are not kept.'),
      upload, el('hr'), syncNote, sync);
    sources.open = true;
    refresh.addEventListener('click', () => void env.run(refresh, 'Loading report…', load));
    sync.addEventListener('click', () => void env.run(sync, 'Syncing Todoist…', async () => {
      await request('/api/todoist/sync', env.signal, 'POST');
      await load();
      env.message('Progress report updated from Todoist.');
    }));
    root.append(sources, refresh, report);
    void env.run(refresh, 'Loading report…', load);
  }

  // Simplified 1:110m land from Natural Earth (public domain); plate carrée projection.
  const landPath = 'M270 336L273 340L252 341ZM223 322L210 323L219 318ZM243 308L229 316L238 327L206 333L213 336L204 338L244 346L303 341L288 337L325 330L346 322L414 321L428 317L437 320L469 312L498 316L496 324L500 325L536 312L600 315L630 311L702 323L687 332L694 338L680 342L720 349L720 360L0 360L2 348L74 350L53 347L54 344L46 342L67 341L43 334L90 329L160 330L153 325L210 328L225 325L225 315L246 307ZM224 288L230 289L222 291L211 286ZM651 262L657 262L656 266L652 267ZM706 262L706 268L693 272ZM709 252L717 255L710 263L705 249ZM460 207L454 230L448 230L449 212L458 204ZM647 208L666 232L660 255L653 258L641 256L636 249L634 251L636 246L632 250L623 243L590 248L588 224L602 219L611 208L619 210L625 202L633 204L631 210L640 215L645 201ZM577 194L591 197L571 194ZM628 182L631 187L637 183L649 188L661 201L649 195L645 199L635 197L636 191L626 188L624 186L627 184L621 182ZM610 177L600 180L602 183L607 181L603 184L606 191L602 185L599 191L600 179ZM572 192L551 169L568 180ZM596 176L592 188L580 186L578 181L579 176L593 166L598 169ZM613 163L611 169L604 166L611 160ZM603 143L603 151L608 155L600 150ZM215 140L223 143L211 143ZM201 134L212 139L190 136ZM642 106L632 113L622 112L620 117L619 113L631 109L643 97ZM648 92L651 93L640 97L644 89ZM248 79L254 87L241 85ZM647 79L649 82L644 88L644 72ZM346 75L340 76L341 72L347 70ZM354 63L354 68L363 77L350 80L354 72L348 66ZM190 49L200 53L186 53ZM331 47L333 50L323 53L311 49ZM10 47L20 48L14 51L0 50L0 42ZM179 41L185 46L189 40L195 41L197 45L174 56L171 62L175 66L195 70L200 78L200 71L207 67L204 55L212 55L225 64L231 59L249 76L227 80L218 86L230 82L231 88L240 88L229 93L231 89L226 90L209 101L208 106L207 102L209 109L197 117L199 130L192 120L167 123L164 135L167 141L176 143L186 137L182 148L193 149L192 158L197 162L206 163L216 155L217 162L220 156L236 159L246 168L257 172L259 180L280 186L291 195L283 206L278 224L265 230L252 249L243 248L246 254L230 262L233 265L225 271L228 276L218 288L210 285L212 274L209 273L215 265L211 266L220 220L198 192L198 182L206 172L204 163L198 166L185 153L153 143L130 116L141 134L136 131L111 99L111 84L115 86L114 82L105 78L92 64L66 58L57 62L59 57L30 71L46 62L36 63L28 57L38 50L24 49L37 48L26 43L47 37L87 42L104 39L142 45L148 42L168 45L172 42L167 40L170 36ZM132 34L144 37L147 34L158 41L133 43L125 40L135 39L121 37ZM187 34L216 37L236 46L232 50L224 47L231 53L222 53L228 56L205 52L214 45L180 38L181 34ZM159 32L165 32L167 37L155 35ZM174 34L168 33L179 32ZM119 37L108 36L110 31L129 33ZM163 27L164 30L155 29ZM144 28L149 29L125 30ZM475 39L463 36L471 30L498 27L477 31L471 35ZM171 26L200 30L180 31L166 26ZM574 26L588 28L579 32L614 33L623 38L641 34L699 43L711 40L720 42L720 50L715 51L718 55L687 60L684 70L674 78L672 66L689 55L680 59L673 57L670 62L644 62L630 71L643 76L636 87L615 100L618 110L613 111L611 101L602 102L603 98L596 102L605 105L598 110L604 117L603 124L592 134L572 140L579 153L570 163L560 153L558 162L568 177L557 164L554 146L548 148L543 134L521 148L520 159L515 164L505 137L501 138L493 129L475 129L456 120L464 132L473 127L480 135L471 146L447 155L430 121L428 125L425 120L445 157L449 159L462 156L462 159L438 189L442 209L430 220L431 227L425 231L424 238L412 248L397 248L384 216L387 201L378 182L379 173L369 167L342 170L327 156L326 136L348 108L379 105L382 106L381 112L398 119L403 114L428 118L432 107L415 107L412 101L427 96L443 96L433 90L438 85L428 91L421 87L415 95L418 98L405 99L408 105L405 107L399 97L386 89L385 92L397 100L392 104L378 91L366 94L356 107L342 106L341 94L357 92L351 83L376 73L377 66L381 65L382 72L399 71L403 65L408 66L407 62L418 60L403 59L403 54L411 50L404 49L396 55L398 60L392 68L386 69L381 61L371 63L370 56L409 38L442 45L426 47L434 52L448 48L447 43L453 47L480 43L481 40L497 44L493 38L505 34L505 48L510 44L506 37L509 34L513 38L523 36L521 33L534 30ZM397 21L403 22L392 26L381 21ZM411 19L415 20L395 19ZM560 22L542 19L552 17ZM186 21L178 24L167 20ZM223 14L236 15L206 21L209 23L199 28L181 27L190 25L184 23L190 21L186 19L196 19L177 16ZM306 13L318 15L296 16L336 17L320 20L325 20L321 22L323 26L317 27L321 31L310 35L316 39L307 40L315 40L280 49L273 60L257 53L252 46L258 40L251 41L257 39L248 37L251 35L243 29L213 24L235 16Z';
  function originsMap(origins, selected, choose) {
    if (!origins.length) return panel('Recipe origins', note('Add a place and coordinates to a recipe to pin it here.'));
    const view = svgEl('svg', {viewBox: '0 0 720 360', class: 'ml-map', 'aria-hidden': 'true', focusable: 'false'});
    const grid = svgEl('path', {class: 'ml-grid', d: 'M0 60H720M0 120H720M0 180H720M0 240H720M0 300H720M120 0V360M240 0V360M360 0V360M480 0V360M600 0V360'});
    view.append(grid, svgEl('path', {class: 'ml-land', d: landPath}));
    const locations = el('ul', 'ml-places');
    for (const origin of origins) {
      const active = selected?.lat === origin.lat && selected?.lon === origin.lon;
      const label = `${origin.name} (${number.format(origin.count)})`;
      const marker = svgEl('circle', {cx: 360 + origin.lon * 2, cy: 180 - origin.lat * 2,
        r: active ? 9 : 6, class: active ? 'ml-pin ml-pin-active' : 'ml-pin'});
      const tooltip = svgEl('title');
      tooltip.textContent = label;
      marker.append(tooltip);
      marker.addEventListener('click', () => choose(active ? null : origin));
      view.append(marker);
      const item = el('li');
      const select = button(label);
      select.setAttribute('aria-pressed', String(active));
      select.addEventListener('click', () => choose(active ? null : origin, true));
      item.append(select);
      locations.append(item);
    }
    const all = button('Show all origins');
    all.hidden = !selected;
    all.addEventListener('click', () => choose(null, true));
    return panel('Recipe origins', view, locations, all);
  }
  function originFields(origin) {
    const name = control('input', {maxLength: 100, value: origin?.name ?? ''});
    const lat = control('input', {type: 'number', min: '-90', max: '90', step: 'any', value: origin?.lat ?? ''});
    const lon = control('input', {type: 'number', min: '-180', max: '180', step: 'any', value: origin?.lon ?? ''});
    const wrapper = el('fieldset', 'ml-origin');
    wrapper.append(el('legend', null, 'Origin (optional)'), field('Place', name), field('Latitude', lat), field('Longitude', lon));
    return {wrapper, inputs: [name, lat, lon], read: () => {
      if (!name.value.trim() && !lat.value && !lon.value) return null;
      if (!name.value.trim() || !lat.value || !lon.value) throw new Error('Enter all three origin fields or leave them blank.');
      return {name: name.value.trim(), lat: lat.valueAsNumber, lon: lon.valueAsNumber};
    }};
  }
  function asBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(',', 2)[1]);
      reader.onerror = () => reject(new Error('Could not read the photo.'));
      reader.readAsDataURL(file);
    });
  }
  function personalForm(env, done) {
    const form = el('form', 'ml-form');
    const title = control('input', {maxLength: 160, required: true});
    const ingredients = control('textarea', {maxLength: 16000, rows: 4});
    const directions = control('textarea', {maxLength: 16000, rows: 4});
    const notes = control('textarea', {maxLength: 5000, rows: 2});
    const servings = control('input', {maxLength: 80});
    const photo = control('input', {type: 'file', accept: 'image/png,image/jpeg'});
    const origin = originFields(null);
    const save = button('Add recipe', 'submit');
    const fields = [title, ingredients, directions, notes, servings, photo, ...origin.inputs];
    env.watchDirty?.(() => fields.some((input) => input.value));
    form.append(field('Name', title), field('Ingredients (one per line)', ingredients), field('Directions', directions),
      field('Servings', servings), field('Notes', notes), field('Photo (PNG or JPEG, up to 2 MiB)', photo), origin.wrapper, save);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (save.disabled) return;
      void env.run(save, 'Saving recipe…', async () => {
        const payload = {name: title.value, ingredients: ingredients.value, directions: directions.value,
          notes: notes.value, servings: servings.value, origin: origin.read()};
        if (photo.files[0]) {
          if (photo.files[0].size > 2 * 1024 * 1024) throw new Error('Choose a photo up to 2 MiB.');
          payload.photo_data = await asBase64(photo.files[0]);
        }
        await request('/api/recipes', env.signal, 'POST', JSON.stringify(payload));
        if (env.signal.aborted) return;
        form.reset();
        await done();
        env.message('Recipe added.');
      });
    });
    return form;
  }
  function recipeCard(recipe, env, reload) {
    const card = el('article', 'ml-recipe');
    if (recipe.photo_path) {
      const img = control('img', {src: recipe.photo_path, alt: '', loading: 'lazy', decoding: 'async'});
      img.addEventListener('error', () => img.remove(), {once: true});
      card.append(img);
    }
    const body = el('div', 'ml-recipe-body');
    body.append(el('h3', null, recipe.name));
    const details = el('details');
    details.append(el('summary', null, 'View recipe'));
    const meta = [recipe.collection === 'paprika' ? 'Paprika' : 'Personal', recipe.origin?.name, recipe.servings && `Servings: ${recipe.servings}`,
      recipe.total_time && `Total time: ${recipe.total_time}`].filter(Boolean);
    body.append(note(meta.join(' · ')));
    if (recipe.description) details.append(note(recipe.description));
    for (const [title, items] of [['Ingredients', recipe.ingredients], ['Directions', recipe.directions]]) {
      if (!items.length) continue;
      const list = el(title === 'Ingredients' ? 'ul' : 'ol', 'ml-step-list');
      for (const text of items) list.append(el('li', null, text));
      details.append(el('h4', null, title), list);
    }
    if (recipe.notes) details.append(el('h4', null, 'Notes'), el('p', 'ml-pre', recipe.notes));
    if (recipe.source_url) {
      const link = el('a', null, recipe.source || 'Original recipe');
      link.href = recipe.source_url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      details.append(link);
    } else if (recipe.source) details.append(note(recipe.source));
    const origin = originFields(recipe.origin);
    const originForm = el('form', 'ml-form');
    const save = button('Save origin', 'submit');
    originForm.append(origin.wrapper, save);
    originForm.addEventListener('submit', (event) => {
      event.preventDefault();
      if (save.disabled) return;
      void env.run(save, 'Saving origin…', async () => {
        await request(`/api/recipes/${recipe.id}/origin`, env.signal, 'PUT', JSON.stringify({origin: origin.read()}));
        await reload(recipe.id);
        env.message('Origin saved.');
      });
    });
    details.append(disclosure('Edit origin', originForm));
    body.append(details);
    card.append(body);
    card.dataset.recipeId = recipe.id;
    return card;
  }
  function recipes(root, env) {
    const pageSize = 24;
    let offset = 0;
    let location = null;
    let q = '';
    let loadID = 0;
    const searchForm = el('form', 'ml-toolbar');
    const search = control('input', {type: 'search', maxLength: 160, placeholder: 'For example: lemon beans'});
    const submit = button('Search', 'submit');
    const exportLink = el('a', 'button', 'Export recipes (JSON)');
    exportLink.href = '/api/recipes/export';
    const map = el('div');
    const library = el('div', 'ml-stack');
    const resetFilters = () => { search.value = ''; q = ''; offset = 0; location = null; };
    const load = async (keepRecipe = null, focusMap = false) => {
      const id = ++loadID;
      const params = new URLSearchParams({q, offset, limit: pageSize});
      if (location) { params.set('lat', location.lat); params.set('lon', location.lon); }
      const result = await request(`/api/recipes?${params}`, env.signal);
      if (env.signal.aborted || id !== loadID) return;
      const {recipes: rows, origins, total} = result;
      if (!rows.length && offset > 0) { offset = 0; return load(keepRecipe, focusMap); }
      const choose = (origin, keyboard) => {
        if (submit.disabled) return;
        offset = 0;
        location = origin;
        void env.run(submit, 'Loading recipes…', () => load(null, keyboard));
      };
      map.replaceChildren(originsMap(origins, location, choose));
      if (focusMap) (map.querySelector('[aria-pressed="true"]') ?? map.querySelector('.ml-places button'))?.focus();
      const gallery = el('div', 'ml-gallery');
      for (const row of rows) gallery.append(recipeCard(row, env, load));
      library.replaceChildren(el('h2', null, location ? `Recipes near ${location.name}` : 'Recipe gallery'));
      if (!total) library.append(note(q || location ? 'No matching recipes.' : 'No recipes yet. Import an archive or add a recipe.'));
      else library.append(note(`${number.format(offset + 1)}–${number.format(offset + rows.length)} of ${number.format(total)} recipes`), gallery);
      if (total > pageSize) {
        const paging = el('div', 'ml-toolbar');
        for (const [label, delta, disabled] of [['Previous page', -pageSize, offset === 0], ['Next page', pageSize, offset + pageSize >= total]]) {
          const next = button(label);
          next.disabled = disabled;
          next.addEventListener('click', () => {
            if (submit.disabled) return;
            offset += delta;
            void env.run(submit, 'Loading recipes…', () => load());
          });
          paging.append(next);
        }
        library.append(paging);
      }
      if (keepRecipe) {
        const updated = [...gallery.children].find((item) => item.dataset.recipeId === keepRecipe);
        const details = updated?.querySelector('details');
        if (details) { details.open = true; details.querySelector('summary')?.focus({preventScroll: true}); }
      }
    };
    searchForm.append(field('Search names, ingredients or origins', search), submit, exportLink);
    searchForm.addEventListener('submit', (event) => {
      event.preventDefault();
      if (submit.disabled) return;
      q = search.value.trim();
      offset = 0;
      location = null;
      void env.run(submit, 'Searching…', () => load());
    });
    const importer = fileForm({label: 'Paprika export (.paprikarecipes)', accept: '.paprikarecipes', limit: 24 * 1024 * 1024,
      url: '/api/recipes/import', mime: 'application/octet-stream', env, afterward: async ({added, skipped}) => {
        resetFilters();
        await load();
        env.message(`${number.format(added)} added. ${number.format(skipped)} already in the library.`);
      }});
    root.append(searchForm, disclosure('Import from Paprika', note('Export using Paprika Recipe Format. Photos embedded in the archive can appear in the gallery.'), importer),
      disclosure('Add a personal recipe', personalForm(env, () => { resetFilters(); return load(); })), map, library);
    void env.run(submit, 'Loading recipes…', () => load());
  }

  function mount(root, tab, context = {}) {
    const controller = new AbortController();
    const dispose = () => controller.abort();
    if (context.signal?.aborted) { dispose(); return dispose; }
    context.signal?.addEventListener('abort', dispose, {once: true});
    const status = el('p', 'ml-status');
    status.setAttribute('role', 'status');
    const section = el('div', 'ml-life ml-stack');
    const body = el('div', 'ml-stack');
    root.replaceChildren(section);
    section.append(status, body);
    const env = {
      signal: controller.signal,
      watchDirty: context.watchDirty,
      message(text) { if (!controller.signal.aborted) status.textContent = text; },
      async run(control, pending, operation) {
        control.disabled = true;
        env.message(pending);
        try {
          await operation();
          if (status.textContent === pending) env.message('');
        } catch (error) {
          env.message(error instanceof TypeError ? 'Could not reach MyPlace. Try again.' : error.message);
        } finally {
          if (!controller.signal.aborted) control.disabled = false;
        }
      },
    };
    if (tab.kind === 'todoist') progress(body, env);
    if (tab.kind === 'recipes') recipes(body, env);
    return dispose;
  }

  window.MyPlaceLife = {mount};
})();
