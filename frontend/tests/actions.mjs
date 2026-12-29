import assert from 'node:assert/strict';
import { combinedConfig, mountCard, sampleHass, withCardBrowser } from './helpers.mjs';

const modern = {
  action: 'perform-action',
  perform_action: 'light.turn_on',
  data: { brightness_pct: 25 },
  target: { entity_id: ['light.hall', 'light.desk'] },
};
const legacy = {
  action: 'call-service',
  service: 'light.turn_off',
  service_data: { transition: 2 },
  target: { area_id: 'hall' },
};
const turnOn = ['light', 'turn_on', modern.data, modern.target];
const turnOff = ['light', 'turn_off', legacy.service_data, legacy.target];

await withCardBrowser(async (page) => {
  await page.clock.install({ time: new Date('2026-08-21T12:00:00Z') });
  await page.clock.pauseAt(new Date('2026-08-21T12:01:00Z'));
  const settle = () => page.clock.runFor(600);
  const mount = async (actions, denyFirst = false) => {
    const hass = sampleHass();
    hass.states[combinedConfig.entity].attributes.alerts[0].info.instruction = 'Follow the blue markers.';
    hass.services = { light: { turn_on: { target: {} }, turn_off: { target: {} } } };
    const card = await mountCard(page, { ...combinedConfig, ...actions }, hass);
    await card.evaluate((element, deny) => {
      window.calls = [];
      window.moreInfo = [];
      element.addEventListener('hass-more-info', (event) => {
        window.moreInfo.push(event.detail.entityId);
      });
      element.hass.callService = async (...args) => {
        window.calls.push(args);
        if (deny && window.calls.length === 1) throw new Error('Forbidden: private-token-123');
      };
    }, denyFirst);
    return card;
  };
  const calls = () => page.evaluate(() => window.calls);
  const moreInfo = () => page.evaluate(() => window.moreInfo);
  const row = (source) => page.locator(`.alert.source-${source} .row-action`);
  const vma = row('vma');
  const tap = async () => {
    await vma.click();
    await settle();
  };

  await mount({ tap_action: modern });
  assert.equal(await vma.evaluate((button) => button.tagName), 'BUTTON');
  assert.match(await vma.getAttribute('aria-label'), /Fictional drill/);
  await tap();
  assert.deepEqual(await calls(), [turnOn]);
  await mount({ tap_action: legacy });
  await tap();
  assert.deepEqual(await calls(), [turnOff]);
  const service_data = { entity_id: 'light.desk', transition: 2 };
  await mount({ tap_action: { action: 'call-service', service: legacy.service, service_data } });
  await tap();
  assert.deepEqual(await calls(), [['light', 'turn_off', service_data, undefined]]);

  // Use native Chromium dialogs. Even a rejected confirmation must be handled.
  const dialogs = [];
  let accept = false;
  page.on('dialog', (dialog) => {
    dialogs.push([dialog.type(), dialog.message()]);
    return accept ? dialog.accept() : dialog.dismiss();
  });
  const text = 'Switch on the exercise lights?';
  await mount({ tap_action: { ...modern, confirmation: { text } } });
  await tap();
  assert.deepEqual(dialogs, [['confirm', text]]);
  assert.deepEqual(await calls(), []);
  accept = true;
  await tap();
  assert.deepEqual(dialogs[1], ['confirm', text]);
  assert.deepEqual(await calls(), [turnOn]);
  await mount({ tap_action: { ...legacy, confirmation: true } });
  await tap();
  assert.equal(dialogs[2]?.[0], 'confirm');
  assert.ok(dialogs[2][1].trim());
  assert.deepEqual(await calls(), [turnOff]);

  for (const invalid of [
    { ...modern, action: 'unsupported' },
    { action: 'perform-action' },
    { action: 'call-service' },
    { ...legacy, service: 'light' },
    { ...modern, perform_action: 'light.turn_on.extra' },
    { action: 'perform-action', perform_action: 'light.turn_on' },
    { ...modern, service: 'light.turn_off' },
    { ...modern, data: { entity_id: 'light.hall' } },
    { ...modern, service_data: { brightness_pct: 75 } },
    { ...modern, target: 'light.hall' },
    { ...modern, target: { entity_id: [] } },
    { ...legacy, target: { entity_id: 123 } },
    { ...modern, confirmation: { text: 123 } },
    { ...modern, confirmation: { dismiss_text: 'Unsupported label' } },
    { ...modern, confirmation: 'Please confirm' },
    { ...modern, confirmation: { exemptions: [null] } },
    { ...modern, targte: { entity_id: 'light.desk' } },
    { action: 'perform-action', perform_action: 'unknown.do_something' },
  ]) {
    await mount({ tap_action: invalid });
    await tap();
    assert.deepEqual(await calls(), [], JSON.stringify(invalid));
  }

  const noSupport = await mount({ tap_action: modern });
  await noSupport.evaluate((element) => { delete element.hass.callService; });
  await tap();
  assert.equal(await noSupport.getByRole('alert').count(), 1);
  assert.deepEqual(await calls(), []);

  const reset = await mount({ tap_action: modern });
  await vma.click();
  await reset.evaluate((card) => card.setConfig({ ...card.config, tap_action: {action:'none'} }));
  await settle();
  assert.deepEqual(await calls(), [], 'config change cancels pending action');

  const denied = await mount({ tap_action: modern }, true);
  await tap();
  assert.deepEqual(await calls(), [turnOn]);
  const error = denied.getByRole('alert');
  await error.waitFor({ state: 'visible' });
  assert.ok((await error.innerText()).trim());
  assert.doesNotMatch(await denied.evaluate((element) => element.shadowRoot.innerHTML), /private-token/);
  await tap();
  assert.deepEqual(await calls(), [turnOn, turnOn], 'an error must not disable later actions');

  const gestures = { tap_action: modern, double_tap_action: legacy, hold_action: legacy };
  await mount({ ...gestures, tap_action: { action: 'more-info' } });
  await vma.click();
  await page.clock.runFor(40);
  await row('news').click();
  await settle();
  assert.deepEqual(await moreInfo(), [combinedConfig.entity, combinedConfig.news_entity]);
  assert.deepEqual(await calls(), [], 'two rows must not form a double tap');

  await mount(gestures);
  await vma.dblclick();
  await settle();
  assert.deepEqual(await calls(), [turnOff], 'suppress pending tap after a double tap');

  await mount(gestures);
  await vma.hover();
  await page.mouse.down();
  await page.clock.runFor(499);
  assert.deepEqual(await calls(), []);
  await page.clock.runFor(1);
  await page.mouse.up();
  await settle();
  assert.deepEqual(await calls(), [turnOff], 'hold must not trigger an extra tap');

  await mount(gestures);
  for (const key of ['Enter', 'Space']) {
    await vma.press(key);
    await settle();
  }
  assert.deepEqual(await calls(), [turnOn, turnOn]);

  await mount(gestures);
  const details = page.locator('.alert.source-vma .details-toggle');
  await details.click();
  assert.equal(await details.getAttribute('aria-expanded'), 'true');
  await details.press('Enter');
  assert.equal(await details.getAttribute('aria-expanded'), 'false');
  await settle();
  assert.deepEqual(await calls(), [], 'details must never run the row action');

  const pointer = { pointerId: 7, pointerType: 'touch', isPrimary: true, button: 0 };
  await vma.dispatchEvent('pointerdown', pointer);
  await vma.dispatchEvent('pointercancel', pointer);
  await settle();
  await vma.dispatchEvent('pointerup', pointer);
  await settle();
  assert.deepEqual(await calls(), [], 'canceled touches must not run a hold');

  // Release inside the same button to exercise drag cancellation even if a click follows.
  const { x, y, width, height } = await vma.boundingBox();
  await page.mouse.move(x + width / 2, y + height / 2);
  await page.mouse.down();
  await page.mouse.move(x + width / 2 + 60, y + height / 2, { steps: 3 });
  await settle();
  await page.mouse.up();
  await settle();
  assert.deepEqual(await calls(), [], 'drag must not run a hold or a tap');
  await tap();
  assert.deepEqual(await calls(), [turnOn], 'a later intentional tap must still work');
});

console.log('Offline Chromium card action checks passed');
