'use strict';

function resolvedIssues(body) {
  const text = body || '';
  const markers = text.match(/<!-- ha-resolved-issues:/g);
  // Older releases use the original semantic-release notification hook.
  if (!markers) return [];
  const match = text.match(/^<!-- ha-resolved-issues:v1:(\d+(?:,\d+)*)? -->[ \t]*$/m);
  if (markers.length !== 1 || !match) throw new Error('Invalid release issue metadata');
  const ids = match[1] ? match[1].split(',').map(Number) : [];
  if (ids.some(id => !Number.isSafeInteger(id) || id < 1)) throw new Error('Invalid issue number');
  return [...new Set(ids)];
}

async function notify({ github, context, tag }) {
  const event = context.payload.release;
  if (!event && !tag) throw new Error('Expected a published release or a replay tag');
  const { repos, issues } = github.rest;
  const { data: release } = event
    ? await repos.getRelease({ ...context.repo, release_id: event.id })
    : await repos.getReleaseByTag({ ...context.repo, tag });
  if (release.draft !== false || !release.published_at ||
      (event ? release.id !== event.id || release.tag_name !== event.tag_name : release.tag_name !== tag)) {
    throw new Error('Expected the exact published release');
  }
  const numbers = resolvedIssues(release.body);
  const marker = '<!-- ha-release:' + release.id + ' -->';
  const message = 'Included in ' + (release.prerelease ? 'beta ' : '') + 'release ' + release.tag_name + '.';
  for (const issue_number of numbers) {
    const key = { ...context.repo, issue_number };
    const { data: issue } = await issues.get(key);
    if (issue.pull_request) continue;
    const comments = await github.paginate(issues.listComments, { ...key, per_page: 100 });
    if (comments.some(comment => comment.user?.login === 'github-actions[bot]' &&
        (comment.body?.includes(marker) || comment.body?.trim() === message))) continue;
    await issues.createComment({ ...key, body: marker + '\n' + message });
  }
}

module.exports = { notify, resolvedIssues };
