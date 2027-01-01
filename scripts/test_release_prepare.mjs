// Exercise the real prepare hook in isolation, without calling publish or success.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { cp, mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { prepare } from '@semantic-release/exec';
import config from '../release.config.js';

const cwd = await mkdtemp(join(tmpdir(), 'kris-prepare-'));
try {
  const component = 'custom_components/krisinformation';
  for (const name of [component, 'scripts/release_package.py', 'hacs.json']) {
    await cp(name, join(cwd, name), { recursive: true });
  }
  const plugin = (name) => config.plugins.find((item) => item[0] === name)?.[1];
  assert.ok(plugin('@semantic-release/github').draftRelease);
  assert.equal(plugin('@semantic-release/npm'), undefined);
  const exec = plugin('@semantic-release/exec');
  assert.equal(exec.successCmd, undefined, 'notifications run only after publication');
  const manifest = join(cwd, component, 'manifest.json');
  const original = await readFile(manifest);
  for (const version of ['3.0.0-beta.1', '3.0.0']) {
    await prepare(exec, {
      nextRelease: { version }, cwd, env: { PATH: process.env.PATH },
      stdout: process.stdout, stderr: process.stderr, logger: console,
    });
    execFileSync('python3', ['scripts/release_package.py', version, '--verify-only'], { cwd });
    assert.deepEqual(await readFile(manifest), original);
  }
  console.log('Release preparation verified without publishing');
} finally {
  await rm(cwd, { recursive: true, force: true });
}
