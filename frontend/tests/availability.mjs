import assert from 'node:assert/strict';
import { combinedConfig, mountCard, sampleHass, withCardBrowser } from './helpers.mjs';

const { type, entity, news_entity, notices_entity } = combinedConfig;
const vmaOnly = { type, entity };
const status = (card, source = 'vma') => card.locator(`.source-status[data-source="${source}"]`);
const assertStatus = async (card, source, expected) => {
  const badge = status(card, source);
  assert.equal(await badge.getAttribute('data-status'), expected, source);
  assert.ok(await badge.isVisible());
  assert.ok((await badge.innerText()).trim());
};

// Keep the same mounted card to exercise updates where the alert list is unchanged.
async function refresh(card, hass) {
  await card.evaluate(async (element, next) => {
    element.hass = next;
    await element.updateComplete;
  }, hass);
}

await withCardBrowser(async (page) => {
  const empty = sampleHass();
  empty.states[entity].state = '0';
  empty.states[entity].attributes.alerts = [];
  const quiet = await mountCard(page, vmaOnly, empty);
  await assertStatus(quiet, 'vma', 'empty');
  assert.match(await status(quiet).innerText(), /test/i);
  assert.equal(await quiet.locator('.alert, .empty.filtered').count(), 0);
  delete empty.states[entity].attributes.environment;
  await refresh(quiet, empty);
  assert.match(await status(quiet).innerText(), /unknown environment/i);
  empty.language = 'sv-SE';
  await refresh(quiet, empty);
  assert.match(await status(quiet).innerText(), /okänd miljö/i);

  const hass = sampleHass();
  const vma = hass.states[entity];
  const alert = vma.attributes.alerts[0];
  alert.info.senderName = 'Exercise coordinator';
  alert.info.instruction = 'Follow the blue markers.';
  const card = await mountCard(page, combinedConfig, hass);
  const row = card.locator('.alert.source-vma');
  const kind = row.locator('.message-kind');
  await assertStatus(card, 'vma', 'available');
  assert.match(await kind.innerText(), /exercise/i);
  assert.match(await kind.innerText(), /alert/i);
  assert.match(await row.locator('.issuer').innerText(), /Exercise coordinator/);
  assert.equal(await row.locator('.details-toggle').getAttribute('aria-expanded'), 'false');
  assert.match(await row.locator('.advice').innerText(), /Follow the blue markers/);
  assert.ok(await row.locator('.advice').isVisible());

  vma.attributes.friendly_name = 'Renamed warnings';
  await refresh(card, hass);
  assert.equal(await card.locator('ha-card').getAttribute('header'), 'Renamed warnings');
  alert.info.senderName = 'Updated issuer';
  await refresh(card, hass);
  assert.match(await row.locator('.issuer').innerText(), /Updated issuer/);
  alert.status = 'Actual';
  await refresh(card, hass);
  assert.doesNotMatch(await kind.innerText(), /exercise/i);
  assert.match(await status(card).innerText(), /test/i, 'message status cannot change the feed environment');
  alert.status = 'Exercise';
  for (const msgType of ['Update', 'Cancel']) {
    alert.msgType = msgType;
    await refresh(card, hass);
    assert.match(await kind.innerText(), /exercise/i);
    assert.match(await kind.innerText(), new RegExp(msgType, 'i'));
  }
  alert.msgType = 'Update';
  hass.language = 'sv';
  await refresh(card, hass);
  assert.match(await kind.innerText(), /övning/i);
  assert.match(await kind.innerText(), /uppdater/i);

  hass.language = 'en';
  alert.msgType = 'Alert';
  delete alert.info.instruction;
  await refresh(card, hass);
  assert.match(await row.locator('.advice').innerText(), /Message.*Exercise only/);
  assert.equal(await row.locator('.details-toggle').count(), 0);
  delete alert.info.headline;
  await refresh(card, hass);
  assert.match(await row.locator('.advice').innerText(), /Exercise only/);

  assert.equal((await row.innerText()).split('Exercise only').length, 2);

  // HA can keep the last attributes on a state that is no longer available.
  delete hass.states[notices_entity];
  for (const value of ['unknown', 'unavailable']) {
    vma.state = value;
    await refresh(card, hass);
    await assertStatus(card, 'vma', value);
    await assertStatus(card, 'news', 'available');
    await assertStatus(card, 'notices', 'missing');
    assert.deepEqual(await card.locator('.headline').allTextContents(), ['Exercise timetable']);
    assert.equal(await card.locator('.empty.filtered').count(), 0);
  }
  vma.state = '1';
  await refresh(card, hass);
  await assertStatus(card, 'vma', 'available');
  assert.equal(await row.count(), 1);
  vma.attributes.alerts = { invalid: true };
  await refresh(card, hass);
  await assertStatus(card, 'vma', 'invalid');
  assert.deepEqual(await card.locator('.headline').allTextContents(), ['Exercise timetable']);

  const filtered = await mountCard(page, { ...vmaOnly, filter_areas: ['Elsewhere'] });
  await assertStatus(filtered, 'vma', 'available');
  assert.equal(await filtered.locator('.alert').count(), 0);
  assert.match(await filtered.locator('.empty.filtered').innerText(), /filter/i);

  const legacy = { type, news_entity, show_description: false, collapse_details: false };
  const hidden = await mountCard(page, legacy);
  assert.equal(await hidden.locator('.headline').innerText(), 'Exercise timetable');
  assert.doesNotMatch(await hidden.locator('.alert').innerText(), /Registration at noon/);
  const explicit = await mountCard(page, { ...legacy, show_details: true });
  assert.match(await explicit.locator('.alert').innerText(), /Registration at noon/);

  // HA can supply the entity registry after the initial state. Only request
  // timestamps for this integration's entities, never for a similarly named sensor.
  await page.clock.install({ time: new Date('2026-08-21T12:00:00Z') });
  await page.clock.pauseAt(new Date('2026-08-21T12:01:00Z'));
  const mountHealth = async (failure) => {
    const health = await mountCard(page);
    assert.equal(await health.locator('.checked').count(), 0);
    await health.evaluate(async (element, { entity, other, failure }) => {
      window.healthRequests = [];
      element.hass = {
        ...element.hass,
        entities: {
          [entity]: { platform: 'krisinformation' },
          [other]: { platform: 'template' },
        },
        callWS: async (request) => {
          window.healthRequests.push(request);
          if (failure) throw { code: failure };
          return { [entity]: { environment: 'test', last_success_at: '2026-08-21T11:24:00Z' } };
        },
      };
      await element.updateComplete;
      await element.updateComplete;
    }, { entity, other: news_entity, failure });
    assert.deepEqual(await page.evaluate(() => window.healthRequests), [
      { type: 'krisinformation/card_health', entity_ids: [entity] },
    ]);
    return health;
  };
  const observed = await mountHealth();
  assert.equal(await observed.locator('.checked').count(), 1);
  assert.match(await status(observed).locator('.checked').innerText(), /2026/);
  await observed.evaluate((element) => element.remove());
  await page.clock.fastForward(125000);
  assert.equal(await page.evaluate(() => window.healthRequests.length), 1,
    'a disconnected card must not poll for timestamps');

  for (const failure of ['unauthorized', 'unknown_command']) {
    const fallback = await mountHealth(failure);
    assert.equal(await fallback.locator('.checked').count(), 0);
    await assertStatus(fallback, 'vma', 'available');
    assert.equal(await fallback.locator('.alert').count(), 3);
    if (failure === 'unknown_command') {
      await page.clock.fastForward(125000);
      assert.equal(await page.evaluate(() => window.healthRequests.length), 1,
        'unsupported HA versions must not retry on a timer');
    }
  }

  await page.setViewportSize({ width: 320, height: 720 });
  const phone = sampleHass();
  phone.language = 'sv';
  const info = phone.states[entity].attributes.alerts[0].info;
  info.headline = 'Övningsmeddelande ' + 'Långtplatsnamn'.repeat(6);
  info.web = 'https://example.org/exercise';
  const narrow = await mountCard(page, vmaOnly, phone);
  const headline = narrow.locator('.headline');
  assert.equal(await headline.innerText(), info.headline);
  assert.ok(await headline.evaluate((node) => node.scrollWidth <= node.clientWidth + 1),
    'long headlines must fit without clipping');
  const button = narrow.locator('.row-action');
  const toggle = narrow.locator('.details-toggle');
  await button.focus();
  await page.keyboard.press('Tab');
  assert.ok(await toggle.evaluate((node) => node.matches(':focus')));
  await page.keyboard.press('Enter');
  assert.equal(await toggle.getAttribute('aria-expanded'), 'true');
  await page.keyboard.press('Tab');
  assert.ok(await narrow.locator('.source-link').evaluate((node) => node.matches(':focus')));
  assert.equal(await narrow.locator(':is(button, [role=button]) :is(button, [role=button], a)').count(), 0);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    'expanded card must fit a 320px screen');
});

console.log('Offline Chromium card availability checks passed');
