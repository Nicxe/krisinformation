import assert from 'node:assert/strict';
import { combinedConfig, mountCard, sampleHass, tag, withCardBrowser } from './helpers.mjs';

await withCardBrowser(async (page, importBundle) => {
  const registrations = () => page.evaluate((name) => ({
    card: !!customElements.get(name),
    editor: !!customElements.get(`${name}-editor`),
    pickerEntries: window.customCards.filter((entry) => entry.type === name).length,
  }), tag);
  const expected = { card: true, editor: true, pickerEntries: 1 };
  assert.deepEqual(await registrations(), expected);
  await importBundle();
  assert.deepEqual(await registrations(), expected, 'duplicate resource adds no second picker entry');

  const single = await mountCard(page, {
    type: combinedConfig.type, entity: combinedConfig.entity, show_areas: false,
  });
  assert.deepEqual(await single.locator('.headline').allTextContents(), ['Fictional drill']);
  assert.equal(await single.getByText('Testby', { exact: false }).count(), 0);

  const saved = {
    ...combinedConfig,
    title: 'Local information',
    group_by: 'source',
    sort_order: 'severity_then_time',
    tap_action: { action: 'more-info' },
    custom_setting: { keep: true },
  };
  const combined = await mountCard(page, saved);
  assert.deepEqual(await combined.locator('.headline').allTextContents(), [
    'Fictional drill', 'Exercise timetable', 'Training venue',
  ]);
  await combined.getByRole('button', { name: /^News\b/ }).click();
  assert.deepEqual(await combined.locator('.headline').allTextContents(), ['Exercise timetable']);

  const edited = await page.evaluate(async ({ tag, saved, hass }) => {
    const editor = await customElements.get(tag).getConfigElement();
    editor.setConfig(saved);
    editor.hass = hass;
    document.body.replaceChildren(editor);
    await editor.updateComplete;
    const form = editor.shadowRoot.querySelector('ha-form');
    let updated;
    editor.addEventListener('config-changed', (event) => { updated = event.detail.config; });
    form.dispatchEvent(new CustomEvent('value-changed', {
      detail: { value: { ...form.data, title: 'Revised title' } },
    }));
    await editor.updateComplete;
    return { original: saved, updated, title: form.data.title };
  }, { tag, saved, hass: sampleHass() });
  assert.deepEqual(edited.original, saved);
  assert.equal(edited.title, 'Revised title');
  for (const [key, value] of Object.entries({ ...saved, title: 'Revised title' })) {
    assert.deepEqual(edited.updated[key], value, `editor preserves ${key}`);
  }
  const preview = await mountCard(page, edited.updated);
  assert.equal(await preview.locator('ha-card').getAttribute('header'), 'Revised title');
  assert.equal(await preview.locator('.headline').count(), 3);
});

console.log('Offline Chromium card and editor checks passed');
