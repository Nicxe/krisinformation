'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { notify, resolvedIssues } = require('./release-issues.cjs');

test('only explicit generated resolutions can trigger notifications', () => {
  const body = 'See #20 and Refs #21. [#23](https://github.com/Nicxe/example/pull/23)\n';
  assert.deepEqual(resolvedIssues(body + '<!-- ha-resolved-issues:v1:12,12,13 -->'), [12, 13]);
  assert.deepEqual(resolvedIssues(body + '<!-- ha-resolved-issues:v1: -->'), []);
  assert.deepEqual(resolvedIssues('Fixes #12'), []);
  for (const value of ['v1:0', 'v1:1,', 'v1:x', 'v2:12', 'v1:9007199254740992']) {
    assert.throws(() => resolvedIssues(body + '<!-- ha-resolved-issues:' + value + ' -->'));
  }
  const marker = '<!-- ha-resolved-issues:v1:12 -->';
  assert.throws(() => resolvedIssues(marker + '\n' + marker));
});

test('one comment per published release, including a manual retry', async () => {
  const release = { id: 1, tag_name: 'v2.0.0-beta.1', prerelease: true, draft: false,
    published_at: '2026-12-31', body: 'See #20\n<!-- ha-resolved-issues:v1:12,23 -->' };
  const comments = [];
  const context = { repo: { owner: 'Nicxe', repo: 'example' }, payload: { release } };
  const github = {
    paginate: async (_, key) => comments.filter(c => c.issue_number === key.issue_number),
    rest: {
      repos: { getRelease: async () => ({ data: release }), getReleaseByTag: async () => ({ data: release }) },
      issues: {
        get: async key => ({ data: { pull_request: key.issue_number === 23 } }),
        listComments() {},
        createComment: async comment => comments.push({ ...comment, user: { login: 'github-actions[bot]' } })
      }
    }
  };
  await notify({ github, context });
  await notify({ github, context: { ...context, payload: {} }, tag: release.tag_name });
  assert.equal(comments.length, 1);
  assert.equal(comments[0].issue_number, 12);
  assert.match(comments[0].body, /Included in beta release v2.0.0-beta.1/);
  release.id = 2;
  release.tag_name = 'v2.0.0';
  release.prerelease = false;
  await notify({ github, context });
  assert.equal(comments.length, 2);
  assert.match(comments[1].body, /Included in release v2.0.0/);
  release.draft = true;
  await assert.rejects(notify({ github, context }), /published/);
  assert.equal(comments.length, 2);
});
