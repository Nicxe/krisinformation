import assert from 'node:assert/strict';
import { combinedConfig, mountCard, sampleHass, tag, withCardBrowser } from './helpers.mjs';
import { checkGestures } from './gestures.mjs';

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

  // The forms can emit all their displayed defaults even on a one-field edit.
  const modern = {
    action: 'perform-action', perform_action: 'light.turn_on',
    target: { entity_id: 'light.desk' }, data: { brightness: 100 },
  };
  const legacy = { action: 'call-service', service: 'light.turn_off', service_data: { entity_id: 'light.desk' } };
  const editActions = (config) => page.evaluate(async ({ tag, config, hass }) => {
    const editor = await customElements.get(tag).getConfigElement();
    editor.setConfig(config);
    editor.hass = hass;
    document.body.replaceChildren(editor);
    await editor.updateComplete;
    const changes = [];
    editor.addEventListener('config-changed', (event) => changes.push(structuredClone(event.detail.config)));
    const change = async (name, value) => {
      const form = [...editor.shadowRoot.querySelectorAll('ha-form')]
        .find((candidate) => candidate.schema.some((field) => field.name === name));
      form.dispatchEvent(new CustomEvent('value-changed', {
        detail: { value: { ...form.data, [name]: value } },
      }));
      await editor.updateComplete;
    };
    await change('title', 'Updated');
    await change('hold_action', { action: 'none' });
    const toggle = editor.shadowRoot.querySelector('ha-switch[data-confirm-action="tap_action"]');
    const checked = toggle?.checked;
    if (toggle) {
      toggle.checked = false;
      toggle.dispatchEvent(new Event('change', { bubbles: true }));
      await editor.updateComplete;
    }
    return { original: config, changes, checked, hasToggle: !!toggle };
  }, { tag, config, hass: sampleHass() });

  for (const double of [undefined, {}, { action: 'none' }, { action: 'more-info' }, legacy]) {
    const config = { ...saved, tap_action: modern };
    if (double !== undefined) config.double_tap_action = double;
    const { original, changes, checked } = await editActions(config);
    const [renamed, held, optedOut] = changes;
    assert.deepEqual(original, config);
    assert.equal(renamed.title, 'Updated');
    assert.equal(Object.hasOwn(renamed, 'hold_action'), false);
    assert.deepEqual(held.hold_action, { action: 'none' });
    for (const result of [renamed, held]) {
      assert.equal(Object.hasOwn(result, 'double_tap_action'), double !== undefined);
      assert.deepEqual(result.double_tap_action, double);
      assert.deepEqual(result.tap_action, modern, 'editing other fields does not choose a confirmation policy');
    }
    assert.equal(checked, true, 'newly effective targeted actions default to confirmation');
    assert.equal(changes.length, 3);
    assert.deepEqual(optedOut, { ...held, tap_action: { ...modern, confirmation: false } });
  }
  const custom = { ...modern, confirmation: { text: 'Proceed?', exemptions: [{ user: 'operator' }] } };
  const protectedEdit = await editActions({ ...saved, tap_action: custom });
  assert.equal(protectedEdit.hasToggle, false, 'a boolean switch cannot replace custom confirmation rules');
  assert.equal(protectedEdit.changes.length, 2);
  for (const result of protectedEdit.changes) assert.deepEqual(result.tap_action, custom);

  // Sections can put a very narrow card on a wide dashboard. Resize the same
  // card without updating hass so the layout must respond to its own width.
  for (const language of ['sv', 'en']) {
    const hass = sampleHass();
    hass.language = language;
    const info = hass.states[combinedConfig.entity].attributes.alerts[0].info;
    info.area[0].areaDesc = 'Övningskommun'.repeat(7);
    info.headline = 'Övningsmeddelande ' + info.area[0].areaDesc;
    info.instruction = 'Follow the blue markers.';
    info.web = 'https://example.org/' + 'exercise'.repeat(10);
    const labels = language === 'sv' ? ['VMA', 'Nyheter', 'Notiser'] : ['VMA', 'News', 'Notices'];
    for (const colorScheme of ['light', 'dark']) {
      await page.emulateMedia({ colorScheme });
      for (const compact of [false, true]) {
        const card = await mountCard(page, {
          ...combinedConfig,
          group_by: compact ? 'area' : 'source',
          show_icon: !compact,
          collapse_details: compact,
          ...(compact ? { meta_order: ['divider', 'text'] } : {}),
        }, hass);
        assert.deepEqual((await card.locator('.source-badge').allTextContents()).sort(), [...labels].sort());
        assert.equal(await card.locator('.icon-col .icon').count(), compact ? 0 : 3);
        assert.equal(await card.locator('.source-link').count(), compact ? 0 : 1);
        const feed = language === 'sv' ? 'Testflöde' : 'Test feed';
        assert.equal(await card.locator('.environment').textContent(), feed);
        assert.match(await card.locator('.message-kind').innerText(), language === 'sv' ? /Övning/ : /Exercise/);

        for (const viewport of [1280, 360]) {
          await page.setViewportSize({ width: viewport, height: 800 });
          const issues = await card.evaluate((element) => {
            const dark = matchMedia('(prefers-color-scheme: dark)').matches;
            element.style.cssText = `
              font: 16px Arial, sans-serif;
              --card-background-color: ${dark ? '#202124' : '#fff'};
              --primary-text-color: ${dark ? '#fff' : '#202124'};
              --secondary-text-color: ${dark ? '#ddd' : '#444'};
              --primary-color: ${dark ? '#90caf9' : '#005799'};
              --divider-color: ${dark ? '#555' : '#ccc'};
              color: var(--primary-text-color);
              background: var(--card-background-color);
            `;
            const root = element.shadowRoot;
            const problems = [];
            for (const width of [200, 240, 320, 480, 800]) {
              if (width > window.innerWidth) continue;
              element.style.width = width + 'px';
              const cardBox = element.getBoundingClientRect();
              if (element.scrollWidth > width + 1 || document.documentElement.scrollWidth > window.innerWidth) {
                problems.push([width, 'horizontal overflow']);
              }
              for (const node of root.querySelectorAll(
                '.alert, .meta, .title, .headline, .source-badge, .message-kind, .details-toggle, ' +
                '.source-filter, .source-chip, .source-status, .advice, .source-link'
              )) {
                const box = node.getBoundingClientRect();
                if (box.left < cardBox.left - 1 || box.right > cardBox.right + 1 ||
                    !box.width || !box.height || node.scrollWidth > node.clientWidth + 1) {
                  problems.push([width, node.className, 'clipped or outside card']);
                }
              }
              for (const row of root.querySelectorAll('.alert')) {
                const headline = row.querySelector('.headline');
                const title = row.querySelector('.title');
                if (headline.clientWidth < 100 ||
                    (width <= 480 && headline.clientWidth < title.clientWidth - 1)) {
                  problems.push([width, 'headline squeezed', headline.clientWidth]);
                }
                const action = row.querySelector('.row-action').getBoundingClientRect();
                if (action.bottom > row.querySelector('.content').getBoundingClientRect().top) {
                  problems.push([width, 'button overlaps selectable text']);
                }
                if (getComputedStyle(row.querySelector('.source-badge')).color !== getComputedStyle(row).color) {
                  problems.push([width, 'badge does not use theme text color']);
                }
              }
            }
            return problems;
          });
          assert.deepEqual(issues, [], JSON.stringify({ language, colorScheme, compact, viewport }));
        }
      }
    }
  }
});

await withCardBrowser(checkGestures);
console.log('Offline Chromium card and editor checks passed');
