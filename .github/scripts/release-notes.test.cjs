'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { generateNotes, editorialFor, closingIssues } = require('./release-notes.cjs');
const { resolvedIssues } = require('./release-issues.cjs');
const config = require('../../release.config.cjs');
const [, options] = config.plugins.find(([name]) => name === './.github/scripts/release-notes.cjs');

test('only the exact same-repository promotion can supply the introduction', () => {
  const { repo } = options;
  const pr = { merged_at: '2026-12-31', merge_commit_sha: 'sha',
    base: { ref: 'beta', repo: { full_name: repo } }, head: { ref: 'dev', repo: { full_name: repo } },
    body: '<!-- release-editorial:start -->\n<!-- prompt -->\nTry the new card.\n<!-- release-editorial:end -->' };
  assert.equal(editorialFor([pr], repo, 'beta', 'sha'), 'Try the new card.');
  assert.equal(editorialFor([pr], repo, 'main', 'sha'), '');
  assert.equal(editorialFor([pr], repo, 'beta', 'other'), '');
  assert.equal(editorialFor([{ ...pr, head: { ref: 'dev', repo: { full_name: 'other/fork' } } }], repo, 'beta', 'sha'), '');
  assert.throws(() => editorialFor([{ ...pr, body: '<!-- release-editorial:start -->' }], repo, 'beta', 'sha'));
  assert.deepEqual(closingIssues('fix: Correct data\n\nFixes #12. Fixes other/repo#13.', repo), [12]);
  assert.deepEqual(closingIssues('fix: Correct data\n\nRefs #12', repo), []);
});

test('editorial comments cannot hide the following release notes', () => {
  const { repo } = options;
  const intro = text => editorialFor([{
    merged_at: '2026-12-31', merge_commit_sha: 'sha',
    base: { ref: 'main', repo: { full_name: repo } },
    head: { ref: 'beta', repo: { full_name: repo } },
    body: `<!-- release-editorial:start -->${text}<!-- release-editorial:end -->`
  }], repo, 'main', 'sha');

  assert.equal(intro('<!-- first -->\n<!-- second\nline -->'), '');
  assert.equal(intro('Try **thi<!-- prompt -->s** card.'), 'Try **this** card.');
  assert.throws(() => intro('Before <!-- unfinished'), /Invalid release editorial/);
  assert.throws(() => intro('Before <!-- outer <!-- inner --> after -->'), /Invalid release editorial/);
  assert.throws(() => intro('Before <!<!-- prompt -->-- after'), /Invalid release editorial/);
});

test('release notes keep old entries and separate new credits from resolved issues', async t => {
  const cwd = fs.mkdtempSync(path.join(os.tmpdir(), 'ha-notes-'));
  t.after(() => fs.rmSync(cwd, { recursive: true, force: true }));
  const git = (...args) => execFileSync('git', args, { cwd, encoding: 'utf8' }).trim();
  git('init', '-q');
  git('config', 'user.name', 'Test');
  git('config', 'user.email', 'test@example.invalid');
  const commit = message => {
    git('add', '.');
    git('commit', '-qm', message, '--allow-empty');
    return { hash: git('rev-parse', 'HEAD'), message };
  };
  fs.mkdirSync(path.join(cwd, 'translations'));
  const write = (name, value) => fs.writeFileSync(path.join(cwd, 'translations', name + '.json'), JSON.stringify({ label: value }));
  write('sv', 'Old');
  const previous = commit('feat: Original version');
  const old = commit('feat: Add the card\n\nRead the latest events.');
  const fix = commit('fix: Keep the card current\n\nFixes #12');
  write('sv', 'Updated');
  write('es-ES', 'New');
  const language = commit('chore(l10n): update Swedish translation\n\nLanguage: Swedish');
  const head = language.hash;
  const { repo } = options;
  const context = { cwd, env: {}, logger: console, branch: { name: 'beta' },
    options: { repositoryUrl: 'https://github.com/' + repo + '.git' },
    commits: [language, fix, old], lastRelease: { gitHead: previous.hash, version: '1.0.0' },
    nextRelease: { gitHead: head, version: '1.1.0-beta.1', gitTag: 'v1.1.0-beta.1' } };
  const request = endpoint => {
    if (endpoint.endsWith(head + '/pulls')) return [{ merged_at: '2026-12-31', merge_commit_sha: head,
      base: { ref: 'beta', repo: { full_name: repo } }, head: { ref: 'dev', repo: { full_name: repo } },
      body: '<!-- release-editorial:start -->\nTry the card. See #999.\n<!-- release-editorial:end -->' }];
    if (endpoint.endsWith(fix.hash)) return { sha: fix.hash, author: { login: 'Nicxe' } };
    if (endpoint.endsWith(fix.hash + '/pulls')) return [{ number: 73, merged_at: '2026-12-31',
      base: { ref: 'dev', repo: { full_name: repo } }, head: { ref: 'feature' }, user: { login: 'Nicxe' } }];
    throw new Error('Unexpected request');
  };
  const notes = await generateNotes({ ...options, since: old.hash, locales: { Integration: 'translations' }, request }, context);
  assert.match(notes, /Try the card. See #999/);
  assert.match(notes, /\*\*Add the card\*\*\n  Read the latest events/);
  assert.match(notes, /Keep the card current .*@Nicxe.*\/pull\/73.*\/issues\/12/);
  assert.match(notes, /### 🌍 Translations[\s\S]*🇪🇸[\s\S]*<summary>Updated languages · 1/);
  assert.deepEqual(resolvedIssues(notes), [12]);
  assert.doesNotMatch(notes, /release-editorial:start/);
  const exec = config.plugins.find(([name]) => name === '@semantic-release/exec')[1];
  assert.equal(exec.successCmd, undefined);
});
