import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';

// Load the shipped bundle with its own Lit. Keep elements disconnected here
// so the logic tests can inspect template values without a rendering engine.
globalThis.window = globalThis;
globalThis.HTMLElement = class extends EventTarget {};
globalThis.CSSStyleSheet = class {};
globalThis.document = {
  createElement: (name) => ({ name }),
  createTreeWalker: () => ({}),
};
const registry = new Map();
globalThis.customElements = {
  define(name, constructor) {
    assert.ok(!registry.has(name), `duplicate custom element: ${name}`);
    // Browsers read this getter at registration. Lit finalizes properties here.
    void constructor.observedAttributes;
    registry.set(name, constructor);
  },
  get: (name) => registry.get(name),
};
window.customCards = [];
window.open = () => {};
globalThis.history = { pushState: () => {} };

const cardModuleUrl = process.env.KRISINFORMATION_CARD_MODULE_PATH
  ? pathToFileURL(process.env.KRISINFORMATION_CARD_MODULE_PATH)
  : new URL('../www/krisinformation-alert-card.js', import.meta.url);
await import(cardModuleUrl);

const Card = customElements.get('krisinformation-alert-card');
assert.ok(Card, 'card should register as a custom element');

const card = new Card();
card.hass = {
  language: 'en',
  states: {
    'sensor.vma': {
      attributes: {
        friendly_name: 'VMA',
        alerts: [
          {
            identifier: 'vma-1',
            sent: '2026-08-21T10:00:00+02:00',
            info: {
              language: 'sv-SE',
              event: 'Viktigt meddelande',
              severity: 'Severe',
              headline: 'VMA headline',
              description: 'VMA details',
              area: [{ areaDesc: 'Göteborg' }],
            },
          },
        ],
      },
    },
    'sensor.news': {
      attributes: {
        items: [
          {
            identifier: 'news-1',
            headline: 'News headline',
            preamble: 'News preamble',
            body_text: 'News body',
            updated: '2026-08-21T12:00:00+02:00',
            sender_name: 'Krisinformation.se',
            web_url: 'https://example.com/news',
            areas: [{ type: 'County', description: 'Västra Götalands län' }],
            links: [{ text: 'Read more', url: 'https://example.com/source' }],
          },
        ],
      },
    },
    'sensor.notices': {
      attributes: {
        items: [
          {
            identifier: 'notice-1',
            headline: 'Notice headline',
            preamble: 'Notice preamble',
            body_text: 'Notice body',
            changed: '2026-08-21T11:00:00+02:00',
            notice_type: 1,
            areas: [],
            links: [],
            layout: { icon: 'notices_announcement' },
          },
        ],
      },
    },
  },
};

card.setConfig({
  entity: 'sensor.vma',
  news_entity: 'sensor.news',
  notices_entity: 'sensor.notices',
  group_by: 'source',
});

const combined = card._alerts();
// Keep the browser zone different from the server and use distinct day/month values.
const originalZone = process.env.TZ;
process.env.TZ = 'UTC';
const dateCard = new Card();
dateCard.setConfig(card.config);
const stamp = '2026-11-17T23:37:43Z';
const profile = { language: 'en-GB', date_format: 'YMD', time_format: '24', time_zone: 'server' };
const changeProfile = (options = {}, serverZone = 'Europe/Stockholm') => {
  const previous = dateCard.hass;
  dateCard.hass = {
    ...card.hass,
    locale: { ...profile, ...options },
    config: { time_zone: serverZone },
  };
  return dateCard.shouldUpdate(new Map([['hass', previous]]));
};
assert.ok(changeProfile());
assert.match(dateCard._fmtTs(stamp), /^2026\/11\/18.*00:37:43$/);
assert.equal(changeProfile(), false, 'unrelated HA updates skip rendering');
for (const item of dateCard._alerts()) {
  assert.match(dateCard._fmtTs(item.sent), /^2026\/08\/21/, item.source_type);
}
assert.ok(changeProfile({ date_format: 'MDY' }));
assert.match(dateCard._fmtTs(stamp), /^11\/18\/2026/);
assert.ok(changeProfile({ date_format: 'DMY' }));
assert.match(dateCard._fmtTs(stamp), /^18\/11\/2026/);
assert.ok(changeProfile({ date_format: 'language' }));
assert.match(dateCard._fmtTs(stamp), /^18\/11\/2026/);
assert.ok(changeProfile({ date_format: 'system', time_format: 'system' }));
assert.ok(dateCard._fmtTs(stamp).startsWith(new Date(stamp).toLocaleDateString(undefined, {
  timeZone: 'Europe/Stockholm',
})));
assert.ok(changeProfile({ language: 'sv-SE' }));
assert.match(dateCard._fmtTs(stamp), /^2026-11-18.*00:37:43$/);
assert.ok(changeProfile({ time_zone: 'local' }));
assert.match(dateCard._fmtTs(stamp), /^2026\/11\/17.*23:37:43$/);
assert.ok(changeProfile({ time_zone: 'local', time_format: '12' }));
assert.match(dateCard._fmtTs(stamp), /11:37:43\s*pm/i);
assert.ok(changeProfile());
assert.ok(changeProfile({}, 'America/New_York'));
assert.match(dateCard._fmtTs(stamp), /^2026\/11\/17.*18:37:43$/);
assert.equal(dateCard._fmtTs('bad timestamp'), 'bad timestamp');
assert.equal(dateCard._fmtTs(null), '');
dateCard.hass = { ...card.hass, language: 'en-GB' };
assert.equal(dateCard._fmtTs(stamp), new Date(stamp).toLocaleString('en-GB'));
for (const [format, expected] of [
  ['weekday_time', 'Tuesday 23:37'],
  ['day_month_time', '17 November 23:37'],
  ['day_month_time_year', '17 November 2026 23:37'],
]) {
  dateCard.setConfig({ ...card.config, date_format: format });
  assert.equal(dateCard._fmtTs(stamp), expected);
}
dateCard.hass = { ...dateCard.hass, locale: profile, config: { time_zone: 'Europe/Stockholm' } };
for (const [format, expected] of [
  ['weekday_time', 'Tuesday 00:15'],
  ['day_month_time', '1 January 00:15'],
  ['day_month_time_year', '1 January 2041 00:15'],
]) {
  dateCard.setConfig({ ...card.config, date_format: format });
  assert.equal(dateCard._fmtTs('2040-12-31T23:15:00Z'), expected, format);
}
if (originalZone === undefined) delete process.env.TZ;
else process.env.TZ = originalZone;

assert.deepEqual(combined.map((item) => item.source_type), ['vma', 'news', 'notices']);
assert.equal(combined[1].area, 'Västra Götalands län');
assert.equal(combined[1].details, 'News body');
assert.deepEqual(combined[1].links, [
  { text: 'Read more', url: 'https://example.com/source' },
  { text: 'https://example.com/news', url: 'https://example.com/news' },
]);
assert.equal(combined[2]._source_icon, 'mdi:bullhorn-outline');
assert.deepEqual(card._visibleAlerts().map((item) => item.identifier), [
  'news-1',
  'notice-1',
  'vma-1',
]);
const sourceGroups = card._renderGrouped(combined);
assert.deepEqual(sourceGroups.map((group) => group.values[0]), ['VMA', 'News', 'Notices']);

const Editor = customElements.get('krisinformation-alert-card-editor');
const scriptCard = new Card();
const scriptCalls = [];
scriptCard.hass = {
  ...card.hass,
  user: { id: 'operator' },
  services: { script: { fake_evening: { fields: {} } } },
  callService: async (...args) => { scriptCalls.push(args); },
};
const scriptAction = Object.freeze({ action: 'perform-action', perform_action: 'script.fake_evening' });
let asked = 0;
window.confirm = () => { asked++; return false; };
scriptCard.setConfig({ entity: 'sensor.vma', tap_action: scriptAction });
await scriptCard._activate('tap', scriptCard._visibleAlerts()[0]);
assert.equal(asked, 1, 'saved scripts require a choice even without any target fields');
assert.deepEqual(scriptCalls, []);
const exemptScript = { ...scriptAction, confirmation: { exemptions: [{ user: 'operator' }] } };
scriptCard.setConfig({ entity: 'sensor.vma', tap_action: exemptScript });
await scriptCard._activate('tap', scriptCard._visibleAlerts()[0]);
assert.deepEqual(scriptCalls, [['script', 'fake_evening', {}, undefined]]);
assert.equal(asked, 1);
scriptCard.hass = { ...scriptCard.hass, user: { id: 'another' } };
await scriptCard._activate('tap', scriptCard._visibleAlerts()[0]);
assert.equal(asked, 2);
assert.equal(scriptCalls.length, 1);
delete window.confirm;

// Core splits and trims scalar legacy entity IDs, but never trims array entries.
const legacyActionCard = new Card();
const legacyCalls = [];
legacyActionCard.hass = { ...card.hass, callService: async (...args) => { legacyCalls.push(args); } };
for (const entity_id of [' Light.Hall ', 'Light.Hall, LIGHT.Desk', Object.freeze(['Light.Hall', 'LIGHT.Desk'])]) {
  const service_data = Object.freeze({ entity_id });
  const tap_action = Object.freeze({ action: 'call-service', service: 'light.turn_on', service_data });
  legacyActionCard.setConfig({ entity: 'sensor.vma', tap_action });
  await legacyActionCard._activate('tap', legacyActionCard._visibleAlerts()[0]);
  assert.deepEqual(legacyCalls.pop(), ['light', 'turn_on', service_data, undefined]);
}

const updateCard = new Card();
const updateCalls = [];
const editorData = Object.freeze({ entity_id: Object.freeze(['sensor.vma']) });
const editorAction = Object.freeze({
  action: 'perform-action', perform_action: 'homeassistant.update_entity',
  data: editorData, target: Object.freeze({}), confirmation: false,
});
updateCard.setConfig({ entity: 'sensor.vma', tap_action: editorAction });
const requiredField = { fields: { entity_id: { required: true } } };
for (const description of [
  undefined, {}, { fields: { entity_id: {} } },
  { ...requiredField, target: {} }, { ...requiredField, target: null }, requiredField,
]) {
  updateCard.hass = {
    ...card.hass,
    services: { homeassistant: { update_entity: description } },
    callService: async (...args) => { updateCalls.push(args); },
  };
  await updateCard._activate('tap', updateCard._visibleAlerts()[0]);
  assert.equal(updateCalls.length, description === requiredField ? 1 : 0);
}
assert.deepEqual(updateCalls, [['homeassistant', 'update_entity', editorData, undefined]]);

const priorityEditor = new Editor();
priorityEditor.hass = card.hass;
const savedOrder = Object.freeze({
  entity: 'sensor.vma',
  news_entity: 'sensor.news',
  notices_entity: 'sensor.notices',
  filter_sources: ['vma', 'news'],
  max_items: 1,
  sort_order: 'time_desc',
  group_by: 'source',
  hold_action: { action: 'more-info' },
  custom_setting: 'keep',
});
priorityEditor.setConfig(savedOrder);
const priorityField = { name: 'vma_first' };
const formData = () => priorityEditor.render().values.find((value) => value?.entity === savedOrder.entity);
const schema = priorityEditor.render().values.find((value) =>
  Array.isArray(value) && value.some((field) => field?.name === 'max_items'));
assert.deepEqual(schema.find((field) => field.name === 'vma_first')?.selector, { boolean: {} });
assert.equal(formData().vma_first, false, 'saved dashboards keep their existing order by default');
assert.match(priorityEditor._computeHelper(priorityField), /filter.*sort.*group/i);
priorityEditor.hass = { ...card.hass, language: 'sv-SE' };
assert.match(priorityEditor._computeLabel(priorityField), /VMA/);
assert.match(priorityEditor._computeHelper(priorityField), /filter.*sort.*grupper/i);

let emitted;
priorityEditor.addEventListener('config-changed', (event) => { emitted = event.detail.config; });
const preview = new Card();
preview.hass = card.hass;
for (const enabled of [true, false]) {
  priorityEditor._valueChanged({ detail: { value: { vma_first: enabled } } });
  assert.deepEqual(emitted, { ...savedOrder, vma_first: enabled });
  priorityEditor.setConfig(emitted);
  assert.equal(formData().vma_first, enabled);
  preview.setConfig(emitted);
  assert.deepEqual(preview._visibleAlerts().map((item) => item.identifier), [enabled ? 'vma-1' : 'news-1']);
}

const editor = new Editor();
editor.hass = card.hass;
editor.setConfig({ ...card.config, custom_setting: 'keep' });
const feed = () => {
  card.setConfig(editor._config);
  return card._visibleAlerts().map((item) => item.source_type);
};
assert.match(editor._computeHelper({ name: 'filter_severities' }), /Unknown/);
assert.match(editor._computeHelper({ name: 'filter_sources' }), /all/i);
assert.equal(editor._labelForMeta('area'), 'Area');
editor.hass = { ...card.hass, language: 'sv-SE' };
assert.match(editor._computeHelper({ name: 'filter_areas' }), /kortet/);
assert.equal(editor._labelForMeta('area'), 'Område');
assert.equal(editor._computeLabel({ name: 'news_entity' }), 'Nyhetssensor');
// The switch's internal input gets its accessible name from the default slot.
const switchLabels = (part) => {
  if (Array.isArray(part)) return part.flatMap(switchLabels);
  if (!part?.strings) return [];
  if (part.strings[0].includes('<ha-switch')) {
    const labelIndex = part.strings.findIndex((s) => s.includes('<span'));
    return [part.values[labelIndex]];
  }
  return part.values.flatMap(switchLabels);
};
assert.deepEqual(switchLabels(editor.render()), [
  'Område', 'Typ', 'Allvarlighetsgrad', 'Skickat / uppdaterat', 'Text',
]);
editor._valueChanged({ detail: { value: { filter_areas: ' Göteborg, , Stockholm ' } } });
assert.deepEqual(editor._config.filter_areas, ['Göteborg', 'Stockholm']);
assert.deepEqual(feed(), ['vma']);
editor._valueChanged({ detail: { value: { filter_areas: ['Göteborg, South'] } } });
assert.deepEqual(editor._config.filter_areas, ['Göteborg, South']);
assert.deepEqual(feed(), []);
editor._valueChanged({ detail: { value: { filter_areas: undefined } } });
assert.deepEqual(editor._config.filter_areas, []);
assert.deepEqual(feed(), ['news', 'notices', 'vma']);
editor._valueChanged({ detail: { value: { filter_areas: '', filter_severities: ['Unknown'] } } });
assert.deepEqual(feed(), ['news', 'notices']);
editor._valueChanged({ detail: { value: { filter_severities: [], filter_sources: ['news'] } } });
assert.deepEqual(feed(), ['news']);
editor._valueChanged({ detail: { value: { filter_sources: [] } } });
assert.deepEqual(feed(), ['news', 'notices', 'vma']);
editor._moveMeta('area', 1);
editor._toggleMeta('sent', { target: { checked: false } });
assert.deepEqual(editor._config.meta_order, ['type', 'area', 'severity', 'sent', 'divider', 'text']);
assert.equal(editor._isMetaShown('sent'), false);
assert.equal(editor._config.custom_setting, 'keep');
assert.equal(editor._config.date_format, 'locale');

card._activeSource = 'news';
assert.deepEqual(card._visibleAlerts().map((item) => item.identifier), ['news-1']);

card.setConfig({ entity: 'sensor.vma' });
assert.equal(card._alerts().length, 1, 'legacy single-entity configuration should remain valid');
assert.equal(card._alerts()[0].source_type, 'vma');
assert.throws(() => card.setConfig({}), /at least one Krisinformation entity/);

// Saved dashboard YAML reaches setConfig before Home Assistant may provide hass.
const legacyConfig = Object.freeze({
  type: 'custom:krisinformation-alert-card',
  entity: 'sensor.local_warnings',
  show_areas: false,
  show_description: false,
  filter_areas: ['Göteborg'],
});
const legacyCard = new Card();
legacyCard.setConfig(legacyConfig);
assert.ok(legacyCard.getCardSize() > 0);
assert.equal(legacyCard.config.show_area, false);
assert.equal(legacyCard.config.show_details, false);
legacyCard.hass = {
  states: {
    'sensor.local_warnings': {
      state: '2',
      attributes: {
        alerts: [
          { areas: 'Göteborg', severity: 'Severe', headline: 'Local warning' },
          { areas: 'Lund', severity: 'Severe', headline: 'Other warning' },
        ],
      },
    },
  },
};
assert.deepEqual(legacyCard._visibleAlerts().map((item) => item.headline), ['Local warning']);
legacyCard.setConfig({ ...legacyConfig, show_area: true, show_details: true });
assert.equal(legacyCard.config.show_area, true, 'explicit show_area overrides show_areas');
assert.equal(legacyCard.config.show_details, true, 'explicit show_details overrides show_description');

const legacyEditor = new Editor();
legacyEditor.hass = legacyCard.hass;
legacyEditor.setConfig(legacyConfig);
assert.equal(legacyEditor._isMetaShown('area'), false);
assert.equal(legacyEditor._isMetaShown('text'), false);
legacyEditor._valueChanged({ detail: { value: { title: 'Updated' } } });
assert.deepEqual(legacyEditor._config.filter_areas, ['Göteborg']);
assert.equal(legacyEditor._config.show_details, false);
legacyEditor.setConfig({ ...legacyConfig, show_area: true, show_details: true });
assert.equal(legacyEditor._isMetaShown('area'), true);
assert.equal(legacyEditor._isMetaShown('text'), true);

// Keep custom entity IDs and explicit sorting when editing a combined card.
const savedFeed = Object.freeze({
  type: 'custom:krisinformation-alert-card',
  entity: 'sensor.local_warnings',
  news_entity: 'sensor.bulletins',
  notices_entity: 'sensor.updates',
  sort_order: 'severity_then_time',
});
const contentState = (items) => ({
  state: String(items.length),
  attributes: { items, latest: items[0] ?? null },
});
const savedCard = new Card();
savedCard.hass = {
  ...card.hass,
  states: {
    'sensor.local_warnings': { ...card.hass.states['sensor.vma'], state: '1' },
    'sensor.bulletins': contentState([
      ...card.hass.states['sensor.news'].attributes.items,
      { identifier: 'news-2', headline: 'Earlier news', updated: '2026-08-21T09:00:00+02:00' },
    ]),
    'sensor.updates': contentState(card.hass.states['sensor.notices'].attributes.items),
  },
};
const savedEditor = new Editor();
savedEditor.hass = savedCard.hass;
savedEditor.setConfig(savedFeed);
savedEditor._valueChanged({ detail: { value: { title: 'Local information' } } });
savedCard.setConfig(savedEditor._config);
assert.equal(savedCard.config.title, 'Local information');
assert.deepEqual(savedCard._visibleAlerts().map((item) => [item.identifier, item._entity_id]), [
  ['vma-1', 'sensor.local_warnings'],
  ['news-1', 'sensor.bulletins'],
  ['notice-1', 'sensor.updates'],
  ['news-2', 'sensor.bulletins'],
], 'read all items once even when latest is present');
savedCard.hass = {
  ...savedCard.hass,
  states: { ...savedCard.hass.states, 'sensor.bulletins': contentState([]) },
};
assert.deepEqual(savedCard._visibleAlerts().map((item) => item.identifier), ['vma-1', 'notice-1']);

// Suggested entities must be sensors from one identifiable integration entry.
const suggestions = (...args) => {
  const { entity, news_entity, notices_entity } = Card.getStubConfig(...args);
  return [entity, news_entity, notices_entity];
};
const empty = ['', '', ''];
const candidates = {
  states: {
    ...savedCard.hass.states,
    'sensor.other_warnings': { attributes: { alerts: [] } },
    'sensor.temperature': { attributes: {} },
    'binary_sensor.active': { attributes: { alerts: [] } },
  },
  entities: {
    'sensor.local_warnings': { platform: 'krisinformation', device_id: 'vma' },
    'sensor.bulletins': { platform: 'krisinformation', device_id: 'content', translation_key: 'news' },
    'sensor.updates': { platform: 'krisinformation', device_id: 'content', translation_key: 'notices' },
    'sensor.other_warnings': { platform: 'other' },
    'binary_sensor.active': { platform: 'krisinformation', device_id: 'vma' },
  },
  devices: {
    vma: { config_entry_id: 'local' },
    content: { config_entries: ['local'] },
  },
};
const recommended = ['sensor.local_warnings', 'sensor.bulletins', 'sensor.updates'];
assert.deepEqual(suggestions(candidates), recommended);
assert.deepEqual(suggestions(candidates, ['sensor.bulletins'], recommended), recommended);
assert.deepEqual(suggestions(candidates, [], ['sensor.local_warnings']), [recommended[0], '', '']);
const olderRegistry = {
  states: candidates.states,
  entities: {
    'sensor.bulletins': { platform: 'krisinformation', device_id: 'content' },
    'sensor.updates': { platform: 'krisinformation', device_id: 'content' },
  },
};
assert.deepEqual(suggestions(olderRegistry), ['', '', 'sensor.updates'], 'empty items give no role');
assert.deepEqual(suggestions({
  ...olderRegistry,
  states: { ...olderRegistry.states, 'sensor.bulletins': card.hass.states['sensor.news'] },
}), ['', 'sensor.bulletins', 'sensor.updates']);
assert.deepEqual(suggestions(candidates, ['sensor.other_warnings', 'sensor.temperature', 'binary_sensor.active']), empty);
assert.deepEqual(suggestions({ states: candidates.states }), empty, 'missing ownership metadata');
assert.deepEqual(suggestions({
  ...candidates, devices: { ...candidates.devices, content: { config_entry_id: 'another' } },
}), empty, 'never combine sensors from different locations');
assert.deepEqual(suggestions({
  ...candidates,
  entities: { ...candidates.entities, 'sensor.other_warnings': { platform: 'krisinformation' } },
}), empty, 'duplicate VMA candidates require manual selection');

assert.equal(window.customCards[0].type, 'krisinformation-alert-card');
// Existing dashboards can still reference a second versioned resource URL.
await import(new URL('?v=second-load', cardModuleUrl));
assert.equal(customElements.get('krisinformation-alert-card'), Card);
assert.equal(customElements.get('krisinformation-alert-card-editor'), Editor);
assert.equal(window.customCards.length, 1, 'show the card once in the picker');

const styles = Card.styles.cssText;
assert.match(styles, /--kris-alert-item-gap:\s*8px/);
assert.match(styles, /\.area-group\s*>\s*\.alert\s*\+\s*\.alert/);
console.log('Krisinformation card tests passed');
