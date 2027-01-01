import assert from 'node:assert/strict';
import { combinedConfig, mountCard } from './helpers.mjs';

// Lit can reuse a row between pointer down and release, and again while
// a single tap waits for the double-tap window to close.
export async function checkGestures(page) {
  await page.clock.install({ time: new Date('2026-08-21T12:00:00Z') });
  await page.clock.pauseAt(new Date('2026-08-21T12:01:00Z'));
  const action = {
    action: 'perform-action', perform_action: 'light.turn_on',
    target: { entity_id: 'light.example' }, confirmation: false,
  };
  const pointer = { pointerId: 7, pointerType: 'touch', isPrimary: true, button: 0 };
  for (const mode of ['press', 'pending', 'hold', 'double', 'touch', 'space']) {
    for (const change of ['unrelated', 'text', 'revision', 'target', 'back', 'connection', 'reconnect']) {
      const card = await mountCard(page, {
        ...combinedConfig, tap_action: action, hold_action: action, double_tap_action: action,
      });
      await card.evaluate(async (element) => {
        window.calls = [];
        element.hass = {
          ...element.hass, user: { id: 'same' }, connection: new EventTarget(),
          callService: async (...args) => window.calls.push(args[3].entity_id),
        };
        await element.updateComplete;
      });
      const row = card.locator('.source-vma .row-action');
      if (mode === 'space') {
        await row.focus();
        await page.keyboard.down('Space');
      } else if (mode === 'touch') {
        await row.dispatchEvent('pointerdown', pointer);
      } else {
        await row.hover();
        if (mode === 'double') await row.click();
        await page.mouse.down();
        if (mode === 'pending') await page.mouse.up();
        if (mode === 'hold') await page.clock.runFor(500);
      }
      await card.evaluate(async (element, change) => {
        const states = structuredClone(element.hass.states);
        const alert = states[element.config.entity].attributes.alerts[0];
        if (change === 'text') alert.info.headline = 'Corrected drill';
        if (change === 'revision') alert.revision = 'next';
        if (change === 'target') element.config.tap_action.target.entity_id = 'light.other';
        if (change === 'back') {
          const intermediate = structuredClone(states);
          intermediate[element.config.entity].attributes.alerts[0].identifier = 'other';
          element.hass = { ...element.hass, states: intermediate };
          await element.updateComplete;
        }
        if (change === 'connection') {
          element.hass = { ...element.hass, connection: new EventTarget() };
        }
        if (change === 'reconnect') {
          element.hass.connection.dispatchEvent(new Event('disconnected'));
          element.hass.connection.dispatchEvent(new Event('ready'));
        }
        if (change === 'unrelated') states[element.config.news_entity].attributes.items[0].headline = 'News';
        element.hass = { ...element.hass, states };
        await element.updateComplete;
      }, change);
      if (mode === 'space') await page.keyboard.up('Space');
      else if (mode === 'touch') await row.dispatchEvent('pointerup', pointer);
      else if (mode !== 'pending') await page.mouse.up();
      await page.clock.runFor(600);
      assert.deepEqual(await page.evaluate(() => window.calls),
        change === 'unrelated' ? ['light.example'] : [], mode + ' with ' + change);
    }
  }
}
