import assert from 'node:assert/strict';
import { combinedConfig, mountCard, sampleHass, withCardBrowser } from './helpers.mjs';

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
});

console.log('Offline Chromium card filtering and priority checks passed');
