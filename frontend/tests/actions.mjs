import assert from 'node:assert/strict';
import { combinedConfig, mountCard, sampleHass, tag, withCardBrowser } from './helpers.mjs';

const savedModern = {
  action: 'perform-action',
  perform_action: 'light.turn_on',
  data: { brightness_pct: 25 },
  target: { entity_id: ['light.hall', 'light.desk'] },
};
const modern = { ...savedModern, confirmation: false };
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
    hass.services = {
      light: { turn_on: { target: {} }, turn_off: { target: {} } },
      script: { fake_evening: { fields: {} } },
      persistent_notification: { create: { fields: { message: { required: true } } } },
      homeassistant: { update_entity: { fields: { entity_id: { required: true, selector: { entity: { multiple: true } } } } } },
    };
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
  for (const action of [legacy, { ...legacy, perform_action: legacy.service }]) {
    await mount({ tap_action: action });
    await tap();
    assert.deepEqual(await calls(), [turnOff]);
  }
  const service_data = { entity_id: 'light.desk', transition: 2 };
  await mount({ tap_action: { action: 'call-service', service: legacy.service, service_data } });
  await tap();
  assert.deepEqual(await calls(), [['light', 'turn_off', service_data, undefined]]);

  const legacyList = (entity_id) => ({
    action: 'call-service', service: 'light.turn_on', service_data: { entity_id, transition: 3 },
  });
  for (const ids of [
    'light.fake, light.desk', 'light.fake,light.desk', ['light.fake', 'light.desk'],
    ' light.fake ', 'Light.Fake', 'Light.Fake, light.Desk', ['Light.Fake', 'LIGHT.desk'],
  ]) {
    const action = legacyList(ids);
    const saved = await mount({ tap_action: action, double_tap_action: {} });
    await tap();
    assert.deepEqual(await calls(), [['light', 'turn_on', action.service_data, undefined]]);
    assert.deepEqual(await saved.evaluate((card) => card.config.tap_action), action);
    await vma.dblclick();
    await settle();
    assert.equal((await calls()).length, 1);
    assert.deepEqual(await moreInfo(), [combinedConfig.entity]);
  }
  const savedList = legacyList('light.fake, light.desk');
  for (const invalid of [
    ...[',light.fake', 'light.fake,', 'light.fake, ,light.desk', 'light.fake, nope',
      'light.fake,light._desk', 'light.fake,light.desk__1', 'all,light.fake', 'light.fake,all',
      'Light.Fake, ', 'ALL,light.fake', [' Light.Fake '], ['Light.Fake', 12],
      ['all', 'light.fake'], ['light.fake,light.desk'], []].map(legacyList),
    { ...modern, target: { entity_id: ' Light.Fake ' } },
    { ...modern, target: { entity_id: 'Light.Fake' } },
    { action: 'perform-action', perform_action: 'light.turn_on', confirmation: false, data: { entity_id: 'Light.Fake' } },
    { ...savedList, target: { entity_id: 'light.other' } },
    { ...savedList, target: {} },
    { ...legacy, target: { entity_id: 'all', area_id: 'hall' } },
    { ...savedList, service_data: {entity_id:'all', device_id:'abc'} },
    { ...legacy, target: { entity_id: 'light.fake, light.desk' } },
    { ...legacy, target: { area_id: 'hall', exclude: { entity_id: 'light.fake' } } },
    { ...legacy, data: savedList.service_data },
    { action: 'call-service', service: legacy.service, data: savedList.service_data },
    { action: 'call-service', service: legacy.service, service_data: {} },
  ]) {
    const blocked = await mount({ tap_action: invalid });
    await tap();
    assert.deepEqual(await calls(), [], JSON.stringify(invalid));
    assert.equal(await blocked.getByRole('alert').count(), 1);
  }
  const unauthorized = await mount({ tap_action: savedList }, true);
  await tap();
  assert.deepEqual(await calls(), [['light', 'turn_on', savedList.service_data, undefined]]);
  assert.equal(await unauthorized.getByRole('alert').count(), 1);
  assert.doesNotMatch(await unauthorized.innerText(), /private-token/);

  // Older dashboard editors saved an empty target even for services without one.
  const message = { message: 'Test' };
  const update = { action: 'perform-action', perform_action: 'homeassistant.update_entity', confirmation: false };
  const entity = { entity_id: combinedConfig.entity };
  for (const [action, expected] of [
    [{ action: 'call-service', service: 'persistent_notification.create', service_data: message, target: {} },
      ['persistent_notification', 'create', message, undefined]],
    [{ action: 'perform-action', perform_action: 'persistent_notification.create', data: message, target: {}, confirmation: false },
      ['persistent_notification', 'create', message, undefined]],
    [{ ...update, data: entity }, ['homeassistant', 'update_entity', entity, undefined]],
    [{ ...update, data: entity, target: {} }, ['homeassistant', 'update_entity', entity, undefined]],
  ]) {
    await mount({ tap_action: action });
    await tap();
    assert.deepEqual(await calls(), [expected]);
  }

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

  for (const [action, expected] of [
    [savedModern, turnOn],
    [{ ...savedModern, action: 'call-service' }, turnOn],
    [{ action: 'perform-action', perform_action: 'persistent_notification.create', data: message, target: {} },
      ['persistent_notification', 'create', message, undefined]],
    [{ action:'perform-action', perform_action:'homeassistant.update_entity', data:entity },
      ['homeassistant', 'update_entity', entity, undefined]],
  ]) {
    const count = dialogs.length;
    await mount({tap_action:action});
    accept = false;
    await tap();
    assert.deepEqual(await calls(), []);
    assert.equal(dialogs.length, count + 1);
    assert.ok(dialogs.at(-1)[1].includes(action.perform_action));
    accept = true;
    await tap();
    assert.equal(dialogs.length, count + 2);
    assert.deepEqual(await calls(), [expected]);
  }
  // HA's action editor writes an empty target even when the service
  // requires entity IDs in data. Replay the form, save, reopen and rename.
  const nativeUpdate = {
    action: 'perform-action', perform_action: 'homeassistant.update_entity',
    target: {}, data: { entity_id: [combinedConfig.entity] },
  };
  const edit = (config, name, value) => page.evaluate(async ({ tag, config, hass, name, value }) => {
    const editor = await customElements.get(tag).getConfigElement();
    editor.setConfig(config);
    editor.hass = hass;
    document.body.replaceChildren(editor);
    await editor.updateComplete;
    const form = [...editor.shadowRoot.querySelectorAll('ha-form')]
      .find((candidate) => candidate.schema.some((field) => field.name === name));
    let updated;
    editor.addEventListener('config-changed', (event) => { updated = event.detail.config; });
    form.dispatchEvent(new CustomEvent('value-changed', { detail: { value: { ...form.data, [name]: value } } }));
    await editor.updateComplete;
    return updated;
  }, { tag, config, hass: sampleHass(), name, value });
  const written = await edit(combinedConfig, 'tap_action', nativeUpdate);
  const reopened = await edit(written, 'title', 'Reopened');
  assert.deepEqual(reopened, { ...combinedConfig, tap_action: nativeUpdate, title: 'Reopened' });
  const nativeCard = await mount(reopened);
  const beforeUpdate = dialogs.length;
  accept = false;
  await tap();
  assert.deepEqual(await calls(), []);
  assert.equal(dialogs.length, beforeUpdate + 1);
  assert.match(dialogs.at(-1)[1], /homeassistant\.update_entity/);
  accept = true;
  await tap();
  assert.equal(dialogs.length, beforeUpdate + 2);
  assert.deepEqual(await calls(), [['homeassistant', 'update_entity', nativeUpdate.data, undefined]]);
  assert.equal(await nativeCard.getByRole('alert').count(), 0);

  // 2.6.0 ignored these saved actions. Named scripts can run without a target.
  const script = { action: 'perform-action', perform_action: 'script.fake_evening' };
  const scriptCall = ['script', 'fake_evening', {}, undefined];
  const mixed = { ...script, action: 'call-service' };
  const emptyTarget = { ...script, target: {}, data: {} };
  for (const [name, trigger, saved] of [
    ['tap_action', tap, script],
    ['tap_action', tap, mixed],
    ['tap_action', tap, { ...mixed, target: {}, data: {} }],
    ['double_tap_action', async () => { await vma.dblclick(); await settle(); }, emptyTarget],
    ['hold_action', async () => {
      await vma.hover();
      await page.mouse.down();
      await settle();
      await page.mouse.up();
      await settle();
    }, emptyTarget],
  ]) {
    const { checked, edited } = await page.evaluate(async ({ tag, config, hass, name }) => {
      const editor = await customElements.get(tag).getConfigElement();
      editor.setConfig(config);
      editor.hass = hass;
      document.body.replaceChildren(editor);
      await editor.updateComplete;
      const toggle = editor.shadowRoot.querySelector('[data-confirm-action="' + name + '"]');
      const checked = toggle?.checked;
      let edited;
      editor.addEventListener('config-changed', (event) => { edited = event.detail.config; });
      if (toggle) {
        toggle.checked = false;
        toggle.dispatchEvent(new Event('change'));
        await editor.updateComplete;
      }
      return { checked, edited };
    }, { tag, config: { ...combinedConfig, [name]: saved }, hass: sampleHass(), name });
    assert.equal(checked, true, name);
    assert.deepEqual(edited, { ...combinedConfig, [name]: { ...saved, confirmation: false } });
    const count = dialogs.length;
    await mount({ [name]: saved });
    accept = false;
    await trigger();
    assert.deepEqual(await calls(), []);
    accept = true;
    await trigger();
    assert.deepEqual(await calls(), [scriptCall]);
    assert.equal(dialogs.length, count + 2);
    assert.ok(dialogs.slice(count).every(([type, label]) => type === 'confirm' && label.includes(script.perform_action)));
    await mount(edited);
    accept = false;
    await trigger();
    assert.equal(dialogs.length, count + 2);
    assert.deepEqual(await calls(), [scriptCall]);
  }
  const beforeExemption = dialogs.length;
  const exempt = await mount({tap_action: {...savedModern, confirmation:{exemptions:[{user:'operator'}]}}});
  await exempt.evaluate((card) => {card.hass = {...card.hass, user:{id:'operator'}};});
  await tap();
  assert.equal(dialogs.length, beforeExemption);
  assert.deepEqual(await calls(), [turnOn]);
  accept = false;
  await exempt.evaluate((card) => {card.hass = {...card.hass, user:{id:'other'}};});
  await tap();
  assert.equal(dialogs.length, beforeExemption + 1);
  assert.deepEqual(await calls(), [turnOn]);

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
    { ...modern, target: {} },
    { ...legacy, service_data, target: {} },
    { ...update, data: { entity_id: 'all' }, target: {} },
    { ...update, data: { entity_id: [] }, target: {} },
    { ...update, data: { entity_id: ['sensor.vma', 'invalid'] }, target: {} },
    { ...update, data: { ...entity, device_id: 'another' }, target: {} },
    { ...update, service_data: entity, target: {} },
    { action: 'call-service', service: update.perform_action, service_data: entity, target: {} },
    { ...update, perform_action: 'script.fake_evening', data: entity, target: {} },
    { ...update, perform_action: 'light.turn_on', data: entity, target: {} },
    { ...modern, perform_action: 'unknown.do_something', target: {} },
    { ...modern, perform_action: 'unknown.do_something', data: entity, target: {} },
    { ...legacy, service_data, target: null },
    { ...legacy, service_data, target: [] },
    { ...update, target: {} },
    { ...update, target: { area_id: 'hall' } },
    { ...update, data: entity, target: { entity_id: 'sensor.other' } },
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
  for (const group_by of ['none', 'source']) {
    const active = await mount({ group_by, tap_action: {action:'more-info'} });
    await row('news').focus();
    await page.keyboard.down('Space');
    await active.evaluate(async (card) => {
      const states = structuredClone(card.hass.states);
      states[card.config.entity].attributes.alerts[0].sent = '2026-08-21T17:00:00+02:00';
      card.hass = { ...card.hass, states };
      await card.updateComplete;
    });
    await page.keyboard.up('Space');
    await settle();
    const opened = await moreInfo();
    assert.ok(opened.length <= 1 && opened.every((id) => id === combinedConfig.news_entity),
      'a newly prioritised VMA cannot inherit Space from news');
  }

  for (const change of ['config', 'target', 'user', 'incident', 'text', 'revision', 'sent',
    'back', 'filter', 'focus', 'detach']) {
    const active = await mount({tap_action: change === 'config' ? {action:'none'} : modern});
    await active.evaluate(async (card) => {
      const states = structuredClone(card.hass.states);
      const message = states[card.config.entity].attributes.alerts[0];
      message.incident_id = 'first';
      states[card.config.news_entity].attributes.items[0].identifier = message.identifier;
      card.hass = {...card.hass, user:{id:'a'}, states};
      await card.updateComplete;
    });
    await vma.focus();
    await page.keyboard.down('Space');
    await active.evaluate(async (card, {change, modern}) => {
      const button = card.shadowRoot.activeElement;
      const states = structuredClone(card.hass.states);
      const alerts = states[card.config.entity].attributes.alerts;
      if (change === 'config') card.setConfig({...card.config, tap_action: modern});
      if (change === 'target') card.config.tap_action.target.entity_id = ['light.other'];
      if (change === 'user') card.hass = {...card.hass, user:{id:'b'}};
      if (change === 'focus') { button.blur(); button.focus(); }
      if (change === 'filter') card._activeSource = 'vma';
      if (change === 'detach') { card.remove(); document.body.append(card); button.focus(); }
      if (change === 'text') alerts[0].info.description = 'Corrected';
      if (change === 'revision') alerts[0].revision = 'next';
      if (change === 'sent') alerts[0].sent = '2026-08-21T10:01:00+02:00';
      if (change === 'incident') alerts.unshift({...alerts[0], incident_id:'second'});
      if (change === 'back') {
        const before = card.hass;
        card.hass = {...card.hass, states};
        alerts[0].sent = '2026-08-21T17:00:00+02:00';
        await card.updateComplete;
        card.hass = before;
      } else {
        card.hass = {...card.hass, states};
      }
      await card.updateComplete;
    }, {change, modern});
    await page.keyboard.up('Space');
    await settle();
    assert.deepEqual(await calls(), [], change + ' cancels Space');
    if (change === 'target') {
      await active.evaluate((card, action) => card.setConfig({...card.config, tap_action: action}), modern);
    }
    await vma.first().press('Space');
    assert.deepEqual(await calls(), [turnOn], change + ' allows a new activation');
  }

  const stable = await mount(gestures);
  await vma.focus();
  await page.keyboard.down('Space');
  await page.keyboard.down('Space');
  await stable.evaluate(async (card) => {
    card.hass = {...card.hass, states: structuredClone(card.hass.states)};
    await card.updateComplete;
  });
  await page.keyboard.up('Space');
  assert.deepEqual(await calls(), [turnOn], 'an unchanged focused row handles Space once');
  await vma.evaluate((button) => button.click());
  assert.deepEqual(await calls(), [turnOn, turnOn], 'standalone assistive click still works');
  await page.keyboard.down('Enter');
  await page.keyboard.down('Enter');
  await page.keyboard.up('Enter');
  assert.deepEqual(await calls(), [turnOn, turnOn, turnOn], 'ignore held Enter repeats');

  const userChange = await mount(gestures);
  await userChange.evaluate((card) => { card.hass.user = {id:'a'}; });
  await vma.click();
  await page.clock.runFor(90);
  await userChange.evaluate(async (card) => {
    card.hass = {...card.hass, user:{id:'b'}};
    await card.updateComplete;
  });
  await settle();
  assert.deepEqual(await calls(), [], 'pending tap cannot run as another user');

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

  // Measure from the first release to the next press, even if the second
  // release falls outside the double-tap window. Give hold its own outcome.
  const distinct = { ...gestures, hold_action: { action: 'more-info' } };
  const secondPress = async (gap) => {
    await vma.click();
    await page.clock.runFor(gap);
    await page.mouse.down();
  };
  for (const gap of [190, 249, 250, 251]) {
    await mount(distinct);
    await secondPress(gap);
    await page.clock.runFor(100);
    assert.deepEqual(await calls(), gap < 250 ? [] : [turnOn], `second press at ${gap} ms`);
    await page.mouse.up();
    await settle();
    assert.deepEqual(await calls(), gap < 250 ? [turnOff] : [turnOn, turnOn], `gap: ${gap} ms`);
    assert.deepEqual(await moreInfo(), []);
  }

  for (const [setting, services, info] of [
    [{}, [turnOff], []],
    [{double_tap_action:{}}, [], [combinedConfig.entity]],
    [{double_tap_action:{action:'more-info'}}, [], [combinedConfig.entity]],
    [{double_tap_action:{action:'none'}}, [], []],
    [{double_tap_action:modern}, [turnOn], []],
  ]) {
    const count = dialogs.length;
    await mount({tap_action:legacy, ...setting});
    await secondPress(190);
    await page.clock.runFor(100);
    await page.mouse.up();
    await settle();
    assert.deepEqual(await calls(), services);
    assert.deepEqual(await moreInfo(), info);
    assert.equal(dialogs.length, count);
  }
  await mount({ tap_action: legacy, double_tap_action: savedModern });
  accept = false;
  await vma.dblclick();
  await settle();
  assert.deepEqual(await calls(), [], 'declining a double action does not fall back to tap');
  accept = true;
  await vma.dblclick();
  await settle();
  assert.deepEqual(await calls(), [turnOn]);

  await mount(distinct);
  await secondPress(190);
  await page.clock.runFor(500);
  await page.mouse.up();
  await settle();
  assert.deepEqual(await calls(), [], 'a second press held for 500 ms suppresses both tap actions');
  assert.deepEqual(await moreInfo(), [combinedConfig.entity]);

  await mount(distinct);
  await vma.hover();
  await page.mouse.down();
  await page.clock.runFor(499);
  await page.mouse.up();
  await settle();
  assert.deepEqual(await calls(), [turnOn], 'a single 499 ms press is a tap');
  assert.deepEqual(await moreInfo(), []);

  for (const change of ['config', 'row']) {
    const active = await mount(distinct);
    await secondPress(190);
    await active.evaluate(async (card, change) => {
      if (change === 'config') {
        card.setConfig({ ...card.config, title: 'Reconfigured' });
      } else {
        const states = structuredClone(card.hass.states);
        states[card.config.entity].attributes.alerts[0].identifier = 'replacement';
        card.hass = { ...card.hass, states };
      }
      await card.updateComplete;
    }, change);
    await page.clock.runFor(100);
    await page.mouse.up();
    await settle();
    assert.deepEqual(await calls(), [], `a different ${change} cannot inherit the gesture`);
    assert.deepEqual(await moreInfo(), []);
  }

  await mount(distinct);
  await vma.press('Enter');
  await page.clock.runFor(190);
  await vma.press('Space');
  await settle();
  assert.deepEqual(await calls(), [turnOn, turnOn], 'rapid keyboard activations remain independent');
  assert.deepEqual(await moreInfo(), []);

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

  for (const cancel of ['pointercancel', 'pointerleave', 'lostpointercapture']) {
    await mount(distinct);
    await vma.dispatchEvent('pointerdown', pointer);
    await vma.dispatchEvent('pointerup', pointer);
    await page.clock.runFor(190);
    await vma.dispatchEvent('pointerdown', pointer);
    await vma.dispatchEvent(cancel, pointer);
    await page.clock.runFor(100);
    await vma.dispatchEvent('pointerup', pointer);
    await settle();
    assert.deepEqual(await calls(), [], `${cancel} must not revive the first tap`);
    assert.deepEqual(await moreInfo(), []);
  }

  await mount(gestures);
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

  await mount(gestures);
  const headline = page.locator('.alert.source-vma .headline');
  const textBox = await headline.evaluate((node) => {
    const range = document.createRange();
    range.selectNodeContents(node);
    const { x, y, width, height } = range.getBoundingClientRect();
    return { x, y, width, height };
  });
  const line = textBox.y + textBox.height / 2;
  await page.mouse.move(textBox.x + 1, line);
  await page.mouse.down();
  await page.mouse.move(textBox.x + textBox.width - 1, line, { steps: 10 });
  await page.mouse.up();
  await settle();
  assert.match(await page.evaluate(() => getSelection().toString()), /ictional dri/);
  assert.deepEqual(await calls(), [], 'selecting an alert must not run a service');
  await page.evaluate(() => getSelection().removeAllRanges());
  await headline.click();
  await settle();
  assert.deepEqual(await calls(), [turnOn], 'text remains a tap target');
  await headline.dblclick();
  await settle();
  assert.deepEqual(await calls(), [turnOn, turnOff], 'text supports one double tap');
});

console.log('Offline Chromium card action checks passed');
