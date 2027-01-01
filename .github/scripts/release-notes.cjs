'use strict';

const { execFileSync } = require('node:child_process');
const { resolvedIssues } = require('./release-issues.cjs');

const start = '<!-- release-editorial:start -->';
const end = '<!-- release-editorial:end -->';

function editorialFor(pulls, repo, branch, head) {
  const source = { beta: 'dev', main: 'beta' }[branch];
  const matches = pulls.filter(pr => pr.merged_at && pr.merge_commit_sha === head &&
    pr.base?.ref === branch && pr.head?.ref === source &&
    pr.base.repo?.full_name === repo && pr.head.repo?.full_name === repo);
  if (matches.length > 1) throw new Error('Ambiguous promotion PR');
  const body = matches[0]?.body || '';
  if (!body.includes(start) && !body.includes(end)) return '';
  const first = body.indexOf(start);
  const last = body.indexOf(end);
  if (first < 0 || last < first || first !== body.lastIndexOf(start) || last !== body.lastIndexOf(end)) {
    throw new Error('Invalid release editorial block');
  }
  const [opening, ...comments] = body.slice(first + start.length, last).split('<!--');
  let intro = opening;
  for (const comment of comments) {
    const close = comment.indexOf('-->');
    if (close < 0) throw new Error('Invalid release editorial comment');
    intro += comment.slice(close + 3);
  }
  // Removing a comment can join two fragments into a new comment opener.
  if (intro.includes('<!--')) throw new Error('Invalid release editorial comment');
  return intro.trim();
}

function closingIssues(message, repo) {
  const body = message.split(/\r?\n/).slice(1).join('\n')
    .split(/\n\s*BREAKING(?: |-)CHANGE:/, 1)[0].trim();
  const suffix = body.match(/(?:^|\s)((?:(?:Fixes|Closes|Resolves) (?:[\w.-]+\/[\w.-]+)?#\d+\.?\s*)+)$/i);
  if (!suffix) return [];
  return [...suffix[1].matchAll(/(?:([\w.-]+\/[\w.-]+))?#(\d+)/g)]
    .filter(match => !match[1] || match[1].toLowerCase() === repo.toLowerCase())
    .map(match => Number(match[2]));
}

async function generateNotes(config, context) {
  const shared = require('@nicxe/semantic-release-config');
  const { generateNotes: render } = await import('@semantic-release/release-notes-generator');
  const { repo, since, locales } = config;
  const { cwd, env, commits, lastRelease, nextRelease } = context;
  const head = nextRelease.gitHead;
  const compact = shared.prepareCompactNotes({
    cwd, since, head, previous: lastRelease.gitHead || lastRelease.gitTag, locales
  });
  const request = config.request || (endpoint => JSON.parse(execFileSync('gh', ['api', endpoint], {
    cwd, env, encoding: 'utf8', timeout: 15000, stdio: ['ignore', 'pipe', 'ignore']
  })));
  const branch = context.branch?.name || env.GITHUB_REF_NAME;
  let intro = '';
  if (config.request || env.GITHUB_REPOSITORY === repo) {
    if (!/^[a-f0-9]{40}$/.test(head)) throw new Error('Expected the release commit SHA');
    const pulls = request('repos/' + repo + '/commits/' + head + '/pulls');
    intro = editorialFor(pulls, repo, branch, head);
    const changes = commits.filter(commit => compact.hashes.has(commit.hash) &&
      /^(?:feat|fix|perf|docs|blue|chore\((?:translations|accessibility|a11y|compatibility|i18n)\))(?=[(:!])/.test(commit.message));
    compact.credits = shared.collectCredits({ repo, commits: changes, request });
  }
  const options = config.createOptions(compact);
  const finalize = options.writerOpts.finalizeContext;
  const messages = new Map(commits.map(commit => [commit.hash, commit.message]));
  const resolved = new Set();
  options.writerOpts.finalizeContext = (...args) => {
    const result = finalize(...args);
    for (const group of result.commitGroups) {
      for (const commit of group.commits) {
        for (const id of closingIssues(messages.get(commit.hash), repo)) resolved.add(id);
      }
    }
    return result;
  };
  const notes = await render(options, context);
  const first = notes.indexOf(start);
  const last = notes.indexOf(end);
  if (first < 0 || last < first) throw new Error('Missing release editorial block');
  const changes = notes.slice(last + end.length).trimStart();
  for (const id of resolved) {
    if (!new RegExp('#' + id + '\\b').test(changes)) throw new Error('Missing issue reference ' + id);
  }
  const marker = '<!-- ha-resolved-issues:v1:' + [...resolved].sort((a, b) => a - b).join(',') + ' -->';
  const body = notes.slice(0, first) + (intro ? intro + '\n\n' : '') + changes.trimEnd() + '\n\n' + marker + '\n';
  resolvedIssues(body);
  return body;
}

module.exports = { generateNotes, editorialFor, closingIssues };
