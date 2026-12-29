import assert from 'node:assert/strict';
import { combinedConfig, mountCard, sampleHass, withCardBrowser } from './helpers.mjs';

await withCardBrowser(async (page) => {
  await page.clock.install();
  const hass = sampleHass();
  const alerts = hass.states[combinedConfig.entity].attributes.alerts;
  alerts[0].info.web = 'https://example.org/vma';
  alerts.push({
    identifier: 'legacy-1', headline: 'Legacy message', areas: 'Testby',
    details: 'From the earlier integration.', url: 'https://example.org/legacy',
  });
  hass.states[combinedConfig.entity].state = '2';
  const news = hass.states[combinedConfig.news_entity].attributes.items[0];
  news.body_text = '<strong>Exercise</strong> [text](https://example.org/plain)';
  news.web_url = 'https://example.org/article';
  news.links = [
    { text: '<em>Programme</em>', url: 'https://example.org/programme' },
    { text: 'Duplicate', url: 'https://EXAMPLE.ORG/programme' },
    ...[
      'http://example.org', '//example.org', '/relative', 'https:example.org',
      'https:///example.org', 'https://name:password@example.org/', 'https://@example.org',
      'https://example.org/\npath', 'mailto:info@example.org', null, { invalid: true },
    ].map((url) => ({ url, text: 'Invalid' })),
    null,
  ];
  const notice = hass.states[combinedConfig.notices_entity].attributes.items[0];
  notice.body_text = '';
  notice.links = [{ url: 'https://example.org/notice' }];
  const card = await mountCard(page, { ...combinedConfig, collapse_details: false }, hass);
  await card.evaluate((element) => {
    window.activations = 0;
    element.addEventListener('hass-more-info', () => { window.activations++; });
    element.shadowRoot.addEventListener('click', (event) => {
      if (event.target.closest('a')) event.preventDefault();
    });
  });
  const anchors = card.locator('a');
  const urls = await anchors.evaluateAll((elements) => elements.map((a) => a.href));
  assert.deepEqual(urls.sort(), [
    'https://example.org/article', 'https://example.org/legacy', 'https://example.org/notice',
    'https://example.org/programme', 'https://example.org/vma',
  ]);
  await anchors.first().click();
  await anchors.first().press('Enter');
  await page.clock.runFor(600);
  assert.equal(await page.evaluate(() => window.activations), 0);
  assert.equal(await card.locator('ha-markdown, .details strong, em').count(), 0);
  assert.ok((await card.locator('.details-text').allTextContents()).includes(news.body_text));
  assert.equal(await card.getByText('Legacy message', { exact: true }).count(), 1);
  assert.equal(await card.getByText('<em>Programme</em>', { exact: true }).count(), 1);
  assert.ok(await anchors.evaluateAll((elements) =>
    elements.every((a) => a.target === '_blank' && a.relList.contains('noopener') && a.relList.contains('noreferrer'))));
});

console.log('Offline Chromium content and link checks passed');
