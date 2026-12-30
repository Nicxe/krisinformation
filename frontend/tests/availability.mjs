import assert from 'node:assert/strict';
import { combinedConfig, mountCard, sampleHass, tag, withCardBrowser } from './helpers.mjs';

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

// Keep the entity ID and the mounted card unchanged, as on a config entry reload.
async function setFeed(card, environment, user = 'first') {
  const state = sampleHass().states[entity];
  const alert = state.attributes.alerts[0];
  alert.status = 'Actual'; // Both feeds can carry this CAP status.
  if (environment === 'unavailable') {
    state.state = 'unavailable';
    state.attributes = {};
  } else if (environment) {
    state.attributes.environment = alert.environment = environment;
  } else {
    delete state.attributes.environment; // Older sensor with no environment metadata.
  }
  await card.evaluate(async (element, { entity, state, user }) => {
    element.hass = {
      ...element.hass,
      states: { [entity]: state },
      entities: { [entity]: { platform: 'krisinformation' } },
      user: { id: user },
      callWS: () => new Promise((resolve, reject) => {
        window.pendingHealth.push({ resolve, reject });
      }),
    };
    await element.updateComplete;
    await element.updateComplete;
  }, { entity, state, user });
}

async function pendingFeed(page, environment) {
  const card = await mountCard(page, vmaOnly);
  await page.evaluate(() => { window.pendingHealth = []; });
  await setFeed(card, environment);
  return card;
}

// Resolve the newest request first, leaving earlier replies under test control.
async function reply(card, environment, year = 2026) {
  await card.evaluate(async (element, { entity, environment, year }) => {
    const request = window.pendingHealth.pop();
    if (!request) throw new Error('Expected a pending health request');
    if (!environment) request.reject({ code: 'unknown_command' });
    else request.resolve({
      [entity]: { environment, last_success_at: `${year}-08-21T11:24:00Z` },
    });
    await Promise.resolve();
    await element.updateComplete;
  }, { entity, environment, year });
}

async function assertEnvironment(card, feed, message = feed) {
  const labels = { test: 'Test feed', production: 'Live feed', unknown: 'Unknown environment' };
  assert.equal((await status(card).locator('.environment').textContent()).trim(), labels[feed]);
  assert.equal((await card.locator('.message-kind strong').first().textContent()).trim(), labels[message]);
}

async function checkReconnect(page) {
  const pending = () => page.evaluate(() => window.pendingHealth.length);
  const card = await pendingFeed(page, 'test');
  await reply(card, null);
  await page.clock.runFor(122000);
  assert.equal(await pending(), 0, 'older backend stays quiet');
  // Keep the user, registry and state references identical.
  await card.evaluate(async (element) => {
    const connection = new EventTarget();
    window.healthListeners = new Set();
    for (const [method, operation] of [['addEventListener', 'add'], ['removeEventListener', 'delete']]) {
      connection[method] = (name, handler) => {
        window.healthListeners[operation](handler);
        EventTarget.prototype[method].call(connection, name, handler);
      };
    }
    element.hass = { ...element.hass, connection };
    await element.updateComplete;
  });
  assert.equal(await pending(), 1, 'a new connection retries the same ids');
  await reply(card, 'test', 2025);
  assert.match(await status(card).innerText(), /2025/);
  const signal = (name) => card.evaluate(async (element, name) => {
    element.hass.connection.dispatchEvent(new Event(name));
    await element.updateComplete;
  }, name);
  await signal('disconnected');
  await assertStatus(card, 'vma', 'offline');
  assert.equal(await card.locator('.checked').count(), 0);
  await page.clock.runFor(125000);
  assert.equal(await pending(), 0);
  await signal('ready');
  assert.equal(await pending(), 1);
  await signal('disconnected');
  await page.evaluate(() => Object.defineProperty(document, 'hidden', { configurable: true, value: true }));
  await signal('ready');
  await page.clock.runFor(61000);
  assert.equal(await pending(), 1, 'wait for a visible dashboard');
  await page.evaluate(() => {
    delete document.hidden;
    document.dispatchEvent(new Event('visibilitychange'));
  });
  assert.equal(await pending(), 2);
  await reply(card, 'test');
  await reply(card, null); // Unsupported result from the interrupted request.
  assert.match(await status(card).innerText(), /2026/);
  await assertStatus(card, 'vma', 'waiting');
  await page.clock.runFor(59999);
  assert.equal(await pending(), 0);
  await page.clock.runFor(10000);
  assert.equal(await pending(), 1);
  assert.match(await status(card).innerText(), /2026/);
  await page.clock.runFor(1);
  assert.equal(await card.locator('.checked').count(), 0, 'clear stale timestamps after ten seconds');
  await page.clock.runFor(60000);
  assert.equal(await pending(), 2, 'one retry on normal cadence');
  await reply(card, 'test', 2027);
  await reply(card, 'test', 2025);
  assert.match(await status(card).innerText(), /2027/, 'ignore replies after timeout');
  await page.clock.runFor(60000);
  await card.evaluate((element) => element.remove());
  assert.equal(await page.evaluate(() => window.healthListeners.size), 0);
  await page.clock.runFor(130000);
  assert.equal(await pending(), 1, 'no more requests after removal');
}

async function checkCachedStates(page) {
  for (const empty of [true, false]) {
    const hass = sampleHass();
    hass.connected = true;
    hass.language = empty ? 'sv' : 'en';
    if (empty) {
      hass.states[entity].state = '0';
      hass.states[entity].attributes.alerts = [];
    }
    // Older sensors have no registry or health command. Disconnecting must
    // still invalidate the status even with identical state references.
    const card = await mountCard(page, combinedConfig, hass);
    const connect = (connected) => card.evaluate(async (element, connected) => {
      element.hass = { ...element.hass, connected };
      await element.updateComplete;
    }, connected);
    await connect(false);
    await page.clock.fastForward(30 * 60 * 1000);
    await assertStatus(card, 'vma', 'offline');
    assert.match(await status(card).innerText(), empty ? /Frånkopplad/ : /Disconnected/);
    assert.doesNotMatch(await status(card).innerText(), /Inga aktiva VMA|Available/);
    assert.equal(await card.locator('.alert').count(), empty ? 2 : 3);
    assert.deepEqual(await card.locator('.source-count').allTextContents(), ['—', '—', '—', '—']);
    await connect(true);
    await assertStatus(card, 'vma', 'waiting');
    await card.evaluate(async (element, id) => {
      const { states } = element.hass;
      element.hass = { ...element.hass, states: { ...states, [id]: { ...states[id] } } };
      await element.updateComplete;
    }, news_entity);
    await assertStatus(card, 'news', 'available');
    await assertStatus(card, 'vma', 'waiting');
    await refresh(card, hass);
    await assertStatus(card, 'vma', empty ? 'empty' : 'available');
    await card.evaluate(async (element) => {
      element.hass = { ...element.hass, connection: new EventTarget() };
      await element.updateComplete;
      element.hass = { ...element.hass, connection: new EventTarget() };
      await element.updateComplete;
    });
    await assertStatus(card, 'vma', 'waiting');
    await card.evaluate(async (element) => {
      element.hass = { ...element.hass, states: structuredClone(element.hass.states) };
      await element.updateComplete;
      element.hass.connection.dispatchEvent(new Event('disconnected'));
      element.hass.connection.dispatchEvent(new Event('ready'));
      await element.updateComplete;
    });
    await assertStatus(card, 'vma', 'waiting');
    await card.evaluate(async (element) => {
      const { connection } = element.hass;
      connection.connected = false;
      connection.dispatchEvent(new Event('disconnected'));
      await element.updateComplete;
      element.remove();
      connection.connected = true;
      element.hass = { ...element.hass, states: structuredClone(element.hass.states) };
      document.body.replaceChildren(element);
      await element.updateComplete;
    });
    await assertStatus(card, 'vma', empty ? 'empty' : 'available');
  }
}

async function checkSourceFields(page) {
  const hass = sampleHass();
  const config = {
    type, entity: 'sensor.custom_a', news_entity: 'sensor.custom_b', notices_entity: 'sensor.custom_c',
  };
  for (const field of ['entity', 'news_entity', 'notices_entity']) {
    const old = combinedConfig[field];
    const id = config[field];
    hass.states[id] = { ...hass.states[old], entity_id: id };
    delete hass.states[old];
  }
  const registered = {
    ...hass,
    entities: {
      [config.entity]: { platform: 'krisinformation' }, // The VMA count sensor exposes alerts, no translation key.
      [config.news_entity]: { platform: 'krisinformation', translation_key: 'news' },
      [config.notices_entity]: { platform: 'krisinformation', translation_key: 'notices' },
    },
  };
  const headlines = { vma: 'Fictional drill', news: 'Exercise timetable', notices: 'Training venue' };
  const verify = async (card, expected, wrong, label) => {
    assert.equal(await card.locator('.alert').count(), Object.keys(expected).length);
    for (const [source, headline] of Object.entries(expected)) {
      await assertStatus(card, source, 'available');
      assert.deepEqual(await card.locator(`.alert.source-${source} .headline`).allTextContents(), [headline]);
    }
    for (const source of wrong) {
      await assertStatus(card, source, 'wrong_sensor');
      assert.ok((await status(card, source).innerText()).includes(label), source);
      assert.equal(await card.locator(`.alert.source-${source}`).count(), 0);
    }
  };
  const legacy = { ...hass, entities: {
    [config.news_entity]: { platform: 'krisinformation' },
    [config.notices_entity]: { platform: 'template', translation_key: 'news' },
  } };
  for (const current of [hass, legacy, registered]) {
    await verify(await mountCard(page, config, current), headlines, []);
  }

  const both = (id) => ({ type, news_entity: id, notices_entity: id });
  const repeated = both(config.notices_entity);
  const unverified = { ...hass, entities: {
    [config.notices_entity]: { platform: 'krisinformation' },
    [config.news_entity]: { platform: 'krisinformation' },
  } };
  // Saved dashboards can reuse a sensor in both slots. If its identity is
  // unknown, honor the only included slot, otherwise keep the first one.
  for (const [filter_sources, selected, counts] of [
    [['notices'], 'notices', []],
    [['NOTICES'], 'notices', []],
    [['vma', 'notices'], 'notices', []],
    [['news'], 'news', []],
    [['notices', 'news'], 'news', ['1', '1', '—']],
    [[], 'news', ['1', '1', '—']],
    [['vma'], 'news', []],
  ]) {
    const saved = { ...repeated, filter_sources };
    const card = await mountCard(page, saved, unverified);
    const excluded = selected === 'news' ? 'notices' : 'news';
    const hidden = filter_sources.length === 1 && filter_sources[0] === 'vma';
    await verify(card, hidden ? {} : { [selected]: headlines.notices }, [excluded], 'Wrong sensor');
    await assertStatus(card, selected, 'available');
    assert.deepEqual(await card.locator('.source-count').allTextContents(), counts);
    assert.equal(await card.locator('.empty.filtered').count(), hidden ? 1 : 0);
    if (counts.length) {
      await card.getByRole('button', { name: /^Notices\b/ }).click();
      await verify(card, {}, ['notices'], 'Wrong sensor');
      assert.deepEqual(await card.locator('.source-count').allTextContents(), counts);
      await card.getByRole('button', { name: /^News\b/ }).click();
      await verify(card, { news: headlines.notices }, ['notices'], 'Wrong sensor');
    }
  }

  // A later registry update can prove that the selected slot is wrong.
  // Keep the saved filter: never present verified news as notices or vice versa.
  for (const [actual, filtered] of [['news', 'notices'], ['notices', 'news']]) {
    const id = config[actual + '_entity'];
    const saved = { ...both(id), filter_sources: [filtered] };
    const card = await mountCard(page, saved, unverified);
    await verify(card, { [filtered]: headlines[actual] }, [actual], 'Wrong sensor');
    await card.evaluate(async (element, entities) => {
      element.hass = { ...element.hass, entities };
      await element.updateComplete;
    }, registered.entities);
    await verify(card, {}, [filtered], 'Wrong sensor');
    await assertStatus(card, actual, 'available');
    const corrected = { ...saved, filter_sources: [actual] };
    const original = await card.evaluate(async (element, next) => {
      element.setConfig(next);
      await element.updateComplete;
      return next;
    }, corrected);
    assert.deepEqual(original, corrected);
    await verify(card, { [actual]: headlines[actual] }, [filtered], 'Wrong sensor');
  }

  const savedNotice = { ...repeated, filter_sources: ['notices'], custom_setting: { keep: true } };
  const unavailable = { ...hass, states: { ...hass.states, [config.notices_entity]: {
    ...hass.states[config.notices_entity], state: 'unavailable',
  } } };
  const recovering = await mountCard(page, savedNotice, unavailable);
  await verify(recovering, {}, ['news'], 'Wrong sensor');
  await assertStatus(recovering, 'notices', 'unavailable');
  await recovering.evaluate(async (card, current) => {
    card.hass = current;
    await card.updateComplete;
  }, hass);
  await verify(recovering, { notices: headlines.notices }, ['news'], 'Wrong sensor');

  const editorResult = await page.evaluate(async ({ tag, saved, current }) => {
    const editor = await customElements.get(tag).getConfigElement();
    const changes = [];
    editor.addEventListener('config-changed', (event) => changes.push(event.detail.config));
    editor.setConfig(saved);
    editor.hass = current;
    document.body.replaceChildren(editor);
    await editor.updateComplete;
    const warning = () => editor.shadowRoot.querySelector('[role="alert"]')?.textContent;
    const before = warning();
    const form = editor.shadowRoot.querySelector('ha-form');
    form.dispatchEvent(new CustomEvent('value-changed', {
      detail: { value: { ...form.data, filter_sources: ['news'] } },
    }));
    await editor.updateComplete;
    return { before, after: warning(), saved, changes };
  }, { tag, saved: savedNotice, current: unverified });
  assert.match(editorResult.before, /News sensor/);
  assert.match(editorResult.after, /Notices sensor/);
  assert.deepEqual(editorResult.saved, savedNotice);
  assert.equal(editorResult.changes.length, 1, 'only a user edit may emit a configuration change');
  for (const [key, value] of Object.entries({ ...savedNotice, filter_sources: ['news'] })) {
    assert.deepEqual(editorResult.changes[0][key], value, `editor preserves ${key}`);
  }

  const late = await mountCard(page, repeated, hass);
  await verify(late, { news: headlines.notices }, ['notices'], 'Wrong sensor');
  // Only the registry changed. The actual notices sensor now takes precedence.
  await late.evaluate(async (card, entities) => {
    card.hass = { ...card.hass, entities };
    await card.updateComplete;
  }, registered.entities);
  await verify(late, { notices: headlines.notices }, ['news'], 'Wrong sensor');

  const swapped = { ...config, news_entity: config.notices_entity, notices_entity: config.news_entity };
  for (const [language, label] of [['en', 'Wrong sensor'], ['sv-SE', 'Fel sensor']]) {
    const current = { ...registered, language };
    for (const [saved, expected, wrong] of [
      [swapped, { vma: headlines.vma }, ['news', 'notices']],
      [{ type, entity: config.news_entity, notices_entity: config.entity }, {}, ['vma', 'notices']],
      [both(config.news_entity), { news: headlines.news }, ['notices']],
      [repeated, { notices: headlines.notices }, ['news']],
    ]) {
      await verify(await mountCard(page, saved, current), expected, wrong, label);
      const original = await page.evaluate(async ({ tag, saved, current }) => {
        const editor = await customElements.get(tag).getConfigElement();
        editor.setConfig(saved);
        editor.hass = current;
        document.body.replaceChildren(editor);
        await editor.updateComplete;
        return saved;
      }, { tag, saved, current });
      assert.deepEqual(original, saved, 'warning must not rewrite the saved sensors');
      const editor = page.locator(`${tag}-editor`);
      const warning = editor.locator('[role="alert"]');
      assert.ok(await warning.first().isVisible());
      assert.ok((await warning.first().innerText()).includes(label));
      await editor.evaluate(async (element, corrected) => {
        const form = element.shadowRoot.querySelector('ha-form');
        form.dispatchEvent(new CustomEvent('value-changed', {
          detail: { value: { ...form.data, ...corrected } },
        }));
        await element.updateComplete;
      }, config);
      assert.equal(await warning.count(), 0, 'correcting the source selection clears the warning');
    }
  }
}

await withCardBrowser(async (page) => {
  await checkSourceFields(page);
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

  await checkReconnect(page);
  await checkCachedStates(page);
  for (const [before, after] of [['test', 'production'], ['production', 'test']]) {
    for (const unavailable of [false, true]) {
      const current = await pendingFeed(page, before);
      await reply(current, before, 2025);
      await assertEnvironment(current, before);
      assert.match(await status(current).innerText(), /2025/);
      if (unavailable) {
        await setFeed(current, 'unavailable');
        await assertStatus(current, 'vma', 'unavailable');
        assert.equal(await current.locator('.alert').count(), 0);
      }
      await setFeed(current, after);
      await assertEnvironment(current, after);
      assert.equal(await current.locator('.checked').count(), 0, 'old check belongs to another feed');
      await page.clock.fastForward(9000);
      await assertEnvironment(current, after);
      await reply(current, after);
      await page.clock.fastForward(50000);
      assert.match(await status(current).innerText(), /2026/);
    }

    const conflicting = sampleHass();
    const attrs = conflicting.states[entity].attributes;
    attrs.environment = after;
    Object.assign(attrs.alerts[0], { environment: before, status: 'Actual' });
    await assertEnvironment(await mountCard(page, vmaOnly, conflicting), after, 'unknown');
  }

  for (const late of ['test', null]) {
    const current = await pendingFeed(page, 'test');
    await setFeed(current, 'production');
    await reply(current, 'production');
    assert.match(await status(current).innerText(), /2026/);
    await reply(current, late, 2025);
    await assertEnvironment(current, 'production');
    assert.match(await status(current).innerText(), /2026/, 'late success or failure cannot replace current health');
    await page.clock.fastForward(61000);
    await reply(current, 'production', 2027);
    assert.match(await status(current).innerText(), /2027/, 'old errors cannot disable future checks');
  }

  const older = await pendingFeed(page);
  await assertEnvironment(older, 'unknown');
  await reply(older, 'test', 2025);
  await assertEnvironment(older, 'test');
  assert.match(await status(older).innerText(), /2025/);
  await setFeed(older, undefined, 'second');
  await assertEnvironment(older, 'unknown');
  assert.equal(await older.locator('.checked').count(), 0, 'do not reuse a previous user’s snapshot');
  await reply(older, 'production');
  await assertEnvironment(older, 'production');
  assert.match(await status(older).innerText(), /2026/);

  await older.evaluate(async (card, id) => {
    const entities = { [id]: { platform: 'krisinformation', config_entry_id: 'replacement' } };
    card.hass = { ...card.hass, entities };
    await card.updateComplete;
  }, entity);
  await assertEnvironment(older, 'unknown');
  assert.equal(await older.locator('.checked').count(), 0);
  await reply(older, 'test');
  await assertEnvironment(older, 'test');
  await page.evaluate(() => Object.defineProperty(document, 'hidden', { configurable: true, value: true }));
  await page.clock.fastForward(61000);
  assert.equal(await page.evaluate(() => window.pendingHealth.length), 0);
  await page.evaluate(() => { delete document.hidden; });
  await page.clock.fastForward(61000);
  await reply(older, 'test', 2027);
  assert.match(await status(older).innerText(), /2027/);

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
