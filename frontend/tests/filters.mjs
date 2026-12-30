import assert from 'node:assert/strict';
import { combinedConfig, mountCard, sampleHass, tag, withCardBrowser } from './helpers.mjs';

await withCardBrowser(async (page) => {
  const config = { ...combinedConfig, max_items: 1, group_by: 'source' };
  const display = async (overrides = {}, hass) => mountCard(page, { ...config, ...overrides }, hass);
  const counts = (card) => card.locator('.source-count').allTextContents();
  const titles = (card) => card.locator('.headline').allTextContents();
  const limit = (card) => card.locator('.item-limit');
  const preferred = { vma_first: true };
  const old = await display();
  assert.deepEqual(await titles(old), ['Exercise timetable']);
  assert.deepEqual(await counts(old), ['3', '1', '1', '1']);
  assert.match(await limit(old).innerText(), /1 of 3/);

  const first = await display(preferred);
  assert.deepEqual(await titles(first), ['Fictional drill']);
  assert.deepEqual(await counts(first), ['3', '1', '1', '1']);
  await first.getByRole('button', { name: /^News\b/ }).click();
  assert.deepEqual(await titles(first), ['Exercise timetable']);
  assert.equal(await limit(first).count(), 0);
  assert.deepEqual(await counts(first), ['3', '1', '1', '1']);
  await first.evaluate(async (element, config) => {
    element.setConfig({ ...config, filter_sources: ['vma'] });
    await element.updateComplete;
  }, config);
  assert.equal(await first.locator('.source-chip').count(), 0);
  assert.deepEqual(await titles(first), ['Fictional drill']);

  for (const filter of [{ filter_sources: ['news', 'notices'] }, { filter_severities: ['Unknown'] }]) {
    const filtered = await display({ ...preferred, ...filter });
    assert.deepEqual(await titles(filtered), ['Exercise timetable']);
    assert.deepEqual(await counts(filtered), filter.filter_sources ? ['2', '1', '1'] : ['2', '0', '1', '1']);
    assert.match(await limit(filtered).innerText(), /1 of 2/);
  }
  const area = await display({ ...preferred, filter_areas: ['TESTBY'] });
  assert.deepEqual(await counts(area), ['1', '1', '0', '0']);
  await area.getByRole('button', { name: /^News\b/ }).click();
  assert.deepEqual(await titles(area), []);
  assert.match(await area.locator('.filtered').innerText(), /filter/i);
  await area.getByRole('button', { name: /^All\b/ }).click();
  assert.deepEqual(await titles(area), ['Fictional drill']);

  const empty = await display({ ...preferred, filter_areas: ['Elsewhere'] });
  assert.deepEqual(await counts(empty), ['0', '0', '0', '0']);
  assert.equal(await limit(empty).count(), 0);
  assert.match(await empty.locator('.filtered').innerText(), /clear/i);
  for (const [filter_areas, totals, labels] of [
    [['Testby', ''], ['1', '1', '0', '0'], ['Fictional drill']],
    [['Elsewhere', '   ', null], ['0', '0', '0', '0'], []],
    [['', '  '], ['3', '1', '1', '1'], ['Fictional drill']],
  ]) {
    const saved = await display({ ...preferred, filter_areas });
    assert.deepEqual(await counts(saved), totals);
    assert.deepEqual(await titles(saved), labels);
  }
  const broken = sampleHass();
  broken.language = 'sv';
  broken.states[config.entity].state = 'unavailable';
  const rest = await display(preferred, broken);
  assert.deepEqual(await counts(rest), ['2', '—', '1', '1']);
  assert.match(await limit(rest).innerText(), /1 av 2/);
  assert.deepEqual(await titles(rest), ['Exercise timetable']);
  for (const state of Object.values(broken.states)) state.state = 'unknown';
  const down = await display(preferred, broken);
  assert.deepEqual(await counts(down), ['—', '—', '—', '—']);
  assert.equal(await down.locator('.filtered, .item-limit').count(), 0);

  // A positive source with no usable rows must not look quiet or filtered.
  const badge = (card, source) => card.locator(`.source-status[data-source="${source}"]`);
  const unreadable = sampleHass();
  for (const [source, id, key, headline] of [
    ['vma', config.entity, 'alerts', 'Fictional drill'],
    ['news', config.news_entity, 'items', 'Exercise timetable'],
    ['notices', config.notices_entity, 'items', 'Training venue'],
  ]) {
    unreadable.states[id].attributes[key] = [{}];
    const mixed = sampleHass();
    const state = mixed.states[id];
    const valid = state.attributes[key][0];
    for (const invalid of [{}, null]) {
      state.state = '2';
      state.attributes[key] = [invalid, valid];
      const card = await display({ max_items: 0 }, mixed);
      assert.deepEqual(await card.locator(`.source-${source} .headline`).allTextContents(), [headline]);
      assert.equal(await card.locator('.alert').count(), 3, 'healthy sources stay visible');
      const warning = badge(card, source);
      assert.equal(await warning.getAttribute('data-status'), 'partial');
      assert.deepEqual(await counts(card), ['3', '1', '1', '1']);
      assert.ok(await warning.isVisible());
      assert.ok((await warning.locator('span:not(.environment, .checked)').innerText()).trim());
    }
  }
  const unusable = await display({}, unreadable);
  for (const source of ['vma', 'news', 'notices']) {
    assert.equal(await badge(unusable, source).getAttribute('data-status'), 'invalid');
    assert.match(await badge(unusable, source).innerText(), /invalid/i);
  }
  assert.deepEqual(await counts(unusable), ['—', '—', '—', '—']);
  assert.equal(await unusable.locator('.alert, .filtered, .item-limit').count(), 0);

  for (const [source, id, date, headline] of [
    ['news', config.news_entity, 'updated', 'Exercise timetable'],
    ['notices', config.notices_entity, 'changed', 'Training venue'],
  ]) {
    const mixed = sampleHass();
    const state = mixed.states[id];
    const valid = state.attributes.items[0];
    const newest = { identifier: 'metadata', [date]: '2026-08-21T13:00:00+02:00' };
    const onlySource = { filter_sources: ['vma', source], max_items: 1 };
    for (const row of [newest, {
      ...newest, headline: '  ', preamble: '\t', body_text: '\n',
      web_url: 'not-a-link', areas: [{ description: 'Testby' }],
    }]) {
      state.state = '2';
      state.attributes.latest = row;
      state.attributes.items = [row, valid];
      const card = await display(onlySource, mixed);
      assert.deepEqual(await titles(card), [headline], source + ' keeps the first readable item');
      assert.equal(await badge(card, source).getAttribute('data-status'), 'partial');
      assert.deepEqual(await counts(card), ['2', '1', '1']);
      assert.match(await limit(card).innerText(), /1 of 2/);
      assert.equal(await card.evaluate((card, id) => card.hass.states[id].attributes.items.length, id), 2);
    }

    state.state = '1';
    state.attributes.items = [newest];
    const invalid = await mountCard(page, { type: config.type, [source + '_entity']: id }, mixed);
    assert.equal(await badge(invalid, source).getAttribute('data-status'), 'invalid');
    assert.equal(await invalid.locator('.alert, .filtered').count(), 0);

    const url = 'https://example.org/information';
    state.attributes.items = [{ ...newest, links: [{ url }] }];
    const links = await display({ ...onlySource, collapse_details: false }, mixed);
    assert.equal(await badge(links, source).getAttribute('data-status'), 'available');
    assert.equal(await links.locator('.source-link').getAttribute('href'), url);

    const fallback = source === 'news' ? { push_message: 'Exercise' } : { mobile_body: 'Exercise' };
    state.attributes.items = [{ ...newest, preamble: ' ', body_text: ' ', ...fallback }];
    const text = await display({ ...onlySource, collapse_details: false }, mixed);
    assert.equal(await badge(text, source).getAttribute('data-status'), 'available');
    assert.equal(await text.locator('.details-text').innerText(), 'Exercise');
  }

  const binary = 'binary_sensor.local_active';
  const flat = { identifier: 'old', headline: 'Legacy drill', area: 'Testby' };
  const cap = { identifier: 'cap', info: [{ language: 'en', headline: 'CAP drill', area: 'Testby' }] };
  for (const [entity, state, alerts, expected, rows] of [
    [config.entity, '1', [{}], 'invalid', []],
    [config.entity, '0', [], 'empty', []],
    [binary, 'on', [{}], 'invalid', []],
    [binary, 'off', [], 'empty', []],
    [binary, 'on', [flat], 'available', ['Legacy drill']],
    [binary, 'on', [cap], 'available', ['CAP drill']],
  ]) {
    const hass = sampleHass();
    hass.states[entity] = { entity_id: entity, state, attributes: { alerts } };
    const card = await display({ entity, max_items: 0 }, hass);
    assert.equal(await badge(card, 'vma').getAttribute('data-status'), expected);
    assert.deepEqual(await card.locator('.source-vma .headline').allTextContents(), rows);
    assert.equal((await counts(card))[1], expected === 'invalid' ? '—' : String(rows.length));
    if (expected !== 'available') continue;
    const hidden = await display({ entity, filter_areas: ['Elsewhere'] }, hass);
    assert.equal(await badge(hidden, 'vma').getAttribute('data-status'), 'available');
    assert.deepEqual(await counts(hidden), ['0', '0', '0', '0']);
    assert.ok(await hidden.locator('.filtered').isVisible());
  }

  const multiple = sampleHass();
  const vma = multiple.states[config.entity];
  vma.state = '2';
  vma.attributes.alerts.push({
    identifier: 'vma-2', sent: '2026-08-21T10:30:00+02:00',
    info: { headline: 'Another drill', severity: 'Minor' },
  });
  for (const [sort_order, expected] of [['time_desc', 'Another drill'], ['severity_then_time', 'Fictional drill']]) {
    const list = await display({ ...preferred, sort_order }, multiple);
    assert.deepEqual(await titles(list), [expected]);
    assert.deepEqual(await counts(list), ['4', '2', '1', '1']);
  }
  const unlimited = await display({ ...preferred, max_items: 0, group_by: 'none' }, multiple);
  assert.deepEqual(await titles(unlimited), ['Another drill', 'Fictional drill', 'Exercise timetable', 'Training venue']);
  assert.equal(await limit(unlimited).count(), 0);

  // Open a fresh editor for every edit to exercise the saved dashboard format.
  const edit = (saved, patch, partial = false) => page.evaluate(async ({ saved, patch, partial, tag, hass }) => {
    const editor = await customElements.get(tag).getConfigElement();
    editor.setConfig(saved);
    editor.hass = hass;
    document.body.replaceChildren(editor);
    await editor.updateComplete;
    const form = editor.shadowRoot.querySelector('ha-form');
    const field = form.schema.find(({ name }) => name === 'filter_areas');
    const displayed = structuredClone(form.data.filter_areas);
    let updated;
    editor.addEventListener('config-changed', (event) => { updated = event.detail.config; });
    form.dispatchEvent(new CustomEvent('value-changed', {
      detail: { value: partial ? patch : { ...structuredClone(form.data), ...patch } },
    }));
    await editor.updateComplete;
    return { original: saved, updated, displayed, multiple: field.selector.text.multiple };
  }, { saved, patch, partial, tag, hass: sampleHass() });

  const actions = {
    tap_action: { action: 'call-service', service: 'light.turn_on', service_data: { entity_id: 'light.desk' } },
    double_tap_action: {},
  };
  const all = ['Fictional drill', 'Exercise timetable', 'Training venue'];
  // The multi-value selector emits a trailing blank when the user presses
  // Enter. Keep it editable locally while other fields and HA update.
  const draft = await page.evaluate(async ({ tag, config, hass }) => {
    const editor = await customElements.get(tag).getConfigElement();
    editor.setConfig({ ...config, filter_areas: ['Elsewhere'] });
    editor.hass = hass;
    document.body.replaceChildren(editor);
    await editor.updateComplete;
    const form = editor.shadowRoot.querySelector('ha-form');
    const changes = [];
    editor.addEventListener('config-changed', ({ detail }) => {
      changes.push(detail.config);
      editor.setConfig(structuredClone(detail.config));
    });
    const send = async (patch) => {
      form.dispatchEvent(new CustomEvent('value-changed', {
        detail: { value: { ...structuredClone(form.data), ...patch } },
      }));
      await editor.updateComplete;
      return form.data.filter_areas;
    };
    const added = await send({ filter_areas: ['Elsewhere', ''] });
    const renamed = await send({ title: 'Edited title' });
    await send({ filter_areas: ['Elsewhere', '    '] });
    await send({ filter_areas: ['Elsewhere', 'Testby, South', ''] });
    await send({ filter_areas: [] });
    return { added, renamed, changes };
  }, { tag, config, hass: sampleHass() });
  assert.deepEqual(draft.added, ['Elsewhere', '']);
  assert.deepEqual(draft.renamed, draft.added);
  assert.deepEqual(draft.changes.map((item) => item.filter_areas),
    [['Elsewhere'], ['Elsewhere', 'Testby, South'], []]);
  const reopenedDraft = await edit(draft.changes[0], { title: 'Reopened' });
  assert.deepEqual(reopenedDraft.displayed, ['Elsewhere']);
  assert.deepEqual(await titles(await mountCard(page, reopenedDraft.updated)), []);
  for (const [areas, expected] of [
    [['Testby, South'], []],
    [['Testby', 'South'], ['Fictional drill']],
    [[' Testby ', 'South '], []],
    [[], all],
    [undefined, all],
  ]) {
    const saved = { ...config, ...actions, max_items: 0 };
    if (areas !== undefined) saved.filter_areas = areas;
    assert.deepEqual(await titles(await mountCard(page, saved)), expected);
    const renamed = await edit(saved, { title: 'Updated title' });
    assert.deepEqual(renamed.original, saved);
    assert.equal(renamed.updated.title, 'Updated title');
    const reopened = await edit(renamed.updated, { show_icon: false });
    const partial = await edit(reopened.updated, {
      icon: 'mdi:alert', tap_action: {action:'none'}, hold_action: {},
    }, true);
    for (const { updated } of [renamed, reopened, partial]) {
      assert.equal(Object.hasOwn(updated, 'filter_areas'), areas !== undefined);
      assert.deepEqual(updated.filter_areas, areas, 'unrelated edits must preserve each area exactly');
      assert.deepEqual(updated.tap_action, actions.tap_action);
      assert.deepEqual(updated.double_tap_action, {});
      assert.equal(Object.hasOwn(updated, 'hold_action'), false);
      assert.deepEqual(await titles(await mountCard(page, updated)), expected);
    }
    assert.equal(partial.updated.show_icon, false);
    assert.equal(partial.updated.icon, 'mdi:alert');
    assert.equal(reopened.multiple, true);
    assert.deepEqual(reopened.displayed ?? [], areas ?? []);
  }

  let saved = { ...config, ...actions, max_items: 0 };
  for (const [areas, expected] of [
    [['Testby, South'], []],
    [['Testby', 'South'], ['Fictional drill']],
    [[], all],
  ]) {
    const { updated } = await edit(saved, { filter_areas: areas });
    assert.deepEqual(updated.filter_areas, areas);
    const reopened = await edit(updated, { title: 'After area edit' });
    assert.deepEqual(reopened.displayed, areas);
    assert.deepEqual(reopened.updated.filter_areas, areas);
    assert.deepEqual(await titles(await mountCard(page, reopened.updated)), expected);
    saved = reopened.updated;
  }
});

console.log('Offline Chromium card filtering and priority checks passed');
