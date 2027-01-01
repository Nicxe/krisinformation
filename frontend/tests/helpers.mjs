import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { chromium } from 'playwright';

export const tag = 'krisinformation-alert-card';
export const combinedConfig = {
  type: `custom:${tag}`,
  entity: 'sensor.local_warnings',
  news_entity: 'sensor.local_articles',
  notices_entity: 'sensor.local_notices',
};

// Each test receives its own editable sample of Home Assistant state.
export function sampleHass() {
  const news = {
    identifier: 'news-1', headline: 'Exercise timetable', body_text: 'Registration at noon.',
    updated: '2026-08-21T12:00:00+02:00', areas: [], links: [],
  };
  const notice = {
    identifier: 'notice-1', headline: 'Training venue', body_text: 'Use the east entrance.',
    changed: '2026-08-21T11:00:00+02:00', areas: [], links: [],
  };
  const state = (entity_id, attributes) => ({ entity_id, state: '1', attributes });
  return {
    language: 'en',
    states: {
      [combinedConfig.entity]: state(combinedConfig.entity, {
        friendly_name: 'Local warnings',
        environment: 'test',
        alerts: [{
          identifier: 'vma-1', sent: '2026-08-21T10:00:00+02:00',
          status: 'Exercise', msgType: 'Alert',
          info: {
            headline: 'Fictional drill', severity: 'Severe', description: 'Exercise only.',
            area: [{ areaDesc: 'Testby' }], language: 'en-US',
          },
        }],
      }),
      [combinedConfig.news_entity]: state(combinedConfig.news_entity, { items: [news], latest: news }),
      [combinedConfig.notices_entity]: state(combinedConfig.notices_entity, { items: [notice], latest: notice }),
    },
  };
}

export async function withCardBrowser(test) {
  const bundle = process.env.KRISINFORMATION_CARD_MODULE_PATH ||
    new URL('../../custom_components/krisinformation/www/krisinformation-alert-card.js', import.meta.url);
  const source = await readFile(bundle, 'utf8');
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext({ offline: true, serviceWorkers: 'block' });
    const requests = [];
    const errors = [];
    context.on('request', (request) => requests.push(request.url()));
    await context.route('**/*', (route) => route.abort());
    const page = await context.newPage();
    page.setDefaultTimeout(5000);
    page.on('pageerror', (error) => errors.push(error.message));
    await page.evaluate(() => {
      for (const name of ['ha-card', 'ha-icon', 'ha-switch', 'ha-form']) {
        customElements.define(name, class extends HTMLElement {});
      }
    });
    assert.equal(await page.evaluate(() => 'LitElement' in window || 'litHtml' in window), false);
    // A fresh object URL forces a new ESM evaluation even on a second import.
    const importBundle = () => page.evaluate(async (code) => {
      const url = URL.createObjectURL(new Blob([code], { type: 'text/javascript' }));
      try {
        await import(url);
      } finally {
        URL.revokeObjectURL(url);
      }
    }, source);
    await importBundle();
    await test(page, importBundle);
    assert.deepEqual(errors, [], 'no uncaught browser errors');
    assert.deepEqual(requests, [], 'card must not load external resources');
  } finally {
    await browser.close();
  }
}

export async function mountCard(page, config = combinedConfig, hass = sampleHass()) {
  const saved = await page.evaluate(async ({ tag, config, hass }) => {
    const card = document.createElement(tag);
    card.setConfig(config);
    card.hass = hass;
    document.body.replaceChildren(card);
    await card.updateComplete;
    return config;
  }, { tag, config, hass });
  assert.deepEqual(saved, config, 'rendering must preserve saved dashboard configuration');
  return page.locator(tag);
}
