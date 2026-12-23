// New-track Antigravity collab-relay sidecar tests (all 6 baseline cases + env guard).
// Run: node --test tools/collab/antigravity-sidecar/sidecars/collab_relay/relay.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRelay, loadRelaySpecsFromConfig, RELAY_PID_FILE, startRelayGroup, targetFromFile } from './relay.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const DISPATCHER = 'dispatcher-conversation-1';
const TOKEN = 'fake-csrf-token-0123456789';

function makeTempDir(t, prefix) {
  const dir = mkdtempSync(join(tmpdir(), prefix));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  return dir;
}

function setup(t, send, { retryMs = 60_000 } = {}) {
  const inbox = makeTempDir(t, 'collab-relay-');
  const clock = { now: 1_000_000 };
  const relay = createRelay({
    inbox,
    target: DISPATCHER,
    send,
    secrets: [TOKEN],
    retryMs,
    now: () => clock.now,
  });
  const log = () => (existsSync(join(inbox, 'sidecar.log')) ? readFileSync(join(inbox, 'sidecar.log'), 'utf8') : '');
  return { inbox, clock, relay, log };
}

test('success sends notice text to dispatcher and moves file to delivered/', async (t) => {
  const sent = [];
  const { inbox, relay, log } = setup(t, async (target, message) => { sent.push([target, message]); });
  writeFileSync(join(inbox, 'notice-a.txt'), 'GitHub 有更新\n#2001  新单\n');
  writeFileSync(join(inbox, '.notice-b.txt.tmp'), 'half written');
  await relay.scan();
  assert.deepEqual(sent, [[DISPATCHER, 'GitHub 有更新\n#2001  新单']]);
  assert.ok(existsSync(join(inbox, 'delivered', 'notice-a.txt')));
  assert.ok(!existsSync(join(inbox, 'notice-a.txt')));
  assert.ok(existsSync(join(inbox, '.notice-b.txt.tmp')));
  assert.match(log(), /DELIVERED notice-a\.txt/);
});

test('failure leaves file, retries after interval, gives up after 3 tries with token redacted', async (t) => {
  let calls = 0;
  const { inbox, clock, relay, log } = setup(t, async () => {
    calls += 1;
    throw new Error(`send-message exit 1 (x-codeium-csrf-token: ${TOKEN})`);
  });
  writeFileSync(join(inbox, 'notice-a.txt'), 'hello');
  await relay.scan();
  assert.equal(calls, 1);
  assert.ok(existsSync(join(inbox, 'notice-a.txt')));
  await relay.scan();
  assert.equal(calls, 1);
  clock.now += 60_000;
  await relay.scan();
  assert.equal(calls, 2);
  assert.ok(existsSync(join(inbox, 'notice-a.txt')));
  clock.now += 60_000;
  await relay.scan();
  assert.equal(calls, 3);
  assert.ok(existsSync(join(inbox, 'failed', 'notice-a.txt')));
  assert.ok(!existsSync(join(inbox, 'notice-a.txt')));
  clock.now += 600_000;
  await relay.scan();
  assert.equal(calls, 3);
  const text = log();
  assert.match(text, /FAILED notice-a\.txt attempt 1\/3/);
  assert.match(text, /GAVE_UP notice-a\.txt after 3 attempts/);
  assert.ok(!text.includes(TOKEN));
  assert.match(text, /<redacted>/);
});

test('a later notice still goes out while an earlier one is waiting to retry', async (t) => {
  const sent = [];
  const { inbox, relay } = setup(t, async (_target, message) => {
    if (message === 'first') throw new Error('busy');
    sent.push(message);
  });
  writeFileSync(join(inbox, 'notice-1.txt'), 'first');
  writeFileSync(join(inbox, 'notice-2.txt'), 'second');
  await relay.scan();
  assert.deepEqual(sent, ['second']);
  assert.ok(existsSync(join(inbox, 'notice-1.txt')));
});

test('missing dispatcher conversation is logged and nothing is sent', async (t) => {
  const inbox = makeTempDir(t, 'collab-relay-empty-');
  let calls = 0;
  const relay = createRelay({ inbox, target: '', send: async () => { calls += 1; }, secrets: [TOKEN] });
  writeFileSync(join(inbox, 'notice-a.txt'), 'hello');
  await relay.scan();
  assert.equal(calls, 0);
  assert.ok(existsSync(join(inbox, 'notice-a.txt')));
  assert.match(readFileSync(join(inbox, 'sidecar.log'), 'utf8'), /NO_DISPATCHER/);
});

test('first-mate inbox reads registration file per scan and stays quiet when empty', async (t) => {
  const inbox = makeTempDir(t, 'collab-relay-fm-');
  let target = '';
  const sent = [];
  const relay = createRelay({
    inbox,
    target: () => target,
    quiet: true,
    send: async (id, message) => { sent.push([id, message]); },
  });
  writeFileSync(join(inbox, 'notice-a.txt'), 'first-mate notice');
  await relay.scan();
  assert.deepEqual(sent, []);
  assert.ok(!existsSync(join(inbox, 'sidecar.log')));
  target = 'agy-first-mate-1';
  await relay.scan();
  assert.deepEqual(sent, [['agy-first-mate-1', 'first-mate notice']]);
  assert.ok(existsSync(join(inbox, 'delivered', 'notice-a.txt')));
});

test('targetFromFile strips UTF-8 BOM and treats missing file as empty', (t) => {
  const dir = makeTempDir(t, 'collab-relay-file-');
  const read = targetFromFile(join(dir, 'antigravity-session.txt'));
  assert.equal(read(), '');
  writeFileSync(join(dir, 'antigravity-session.txt'), '\ufeffagy-fm-1\r\n');
  assert.equal(read(), 'agy-fm-1');
});

test('main.mjs exits non-zero when MACS_NOTICE_INBOX is missing or placeholder', () => {
  const mainScript = join(HERE, 'main.mjs');
  for (const val of ['', 'C:\\Users\\<user>\\MACS\\antigravity']) {
    let failed = false;
    try {
      execFileSync(process.execPath, [mainScript], {
        env: { ...process.env, MACS_NOTICE_INBOX: val },
        stdio: 'pipe',
        timeout: 10_000,
      });
    } catch (err) {
      failed = true;
      assert.notEqual(err.status, 0);
      assert.match(String(err.stderr), /MACS_NOTICE_INBOX/);
    }
    assert.ok(failed, `expected main.mjs to fail for MACS_NOTICE_INBOX=${JSON.stringify(val)}`);
  }
});

test('loadRelaySpecsFromConfig builds multi-project dispatcher and first-mate relays and skips disabled ones', (t) => {
  const root = makeTempDir(t, 'macs-relay-cfg-');
  const cfg = {
    data_dir: root,
    projects: [
      {
        name: 'alpha',
        data_dir: '.',
        first_mate: { enabled: true },
        routes: {
          antigravity: {
            enabled: true,
            delivery: 'antigravity_relay',
            session_id: 'disp-alpha-1',
          },
          codex: {
            enabled: true,
            delivery: 'codex_queue',
            session_id: 'codex-alpha-1',
          },
        },
      },
      {
        name: 'beta',
        first_mate: { enabled: true },
        routes: {
          antigravity: {
            enabled: true,
            delivery: 'antigravity_relay',
            session_id: 'disp-beta-1',
            inbox_dir: 'agy-custom',
          },
        },
      },
      {
        name: 'gamma',
        enabled: false,
        first_mate: { enabled: true },
        routes: {
          antigravity: {
            enabled: true,
            delivery: 'antigravity_relay',
            session_id: 'disp-gamma-1',
          },
        },
      },
      {
        name: 'delta',
        first_mate: { enabled: false },
        routes: {
          antigravity: {
            enabled: false,
            delivery: 'antigravity_relay',
            session_id: 'disp-delta-1',
          },
        },
      },
    ],
  };

  const specs = loadRelaySpecsFromConfig(cfg, root);
  assert.equal(specs.length, 4);
  const byInbox = new Map(specs.map((s) => [s.inbox, s]));
  assert.equal(byInbox.get(join(root, 'antigravity')).target, 'disp-alpha-1');
  assert.equal(byInbox.get(join(root, 'first-mate')).quiet, true);
  assert.equal(byInbox.get(join(root, 'beta', 'agy-custom')).target, 'disp-beta-1');
  assert.equal(byInbox.get(join(root, 'beta', 'first-mate')).quiet, true);
});

test('loadRelaySpecsFromConfig rejects overlapping inboxes, placeholders, and zero relays', (t) => {
  const root = makeTempDir(t, 'macs-relay-bad-');
  assert.throws(
    () => loadRelaySpecsFromConfig({
      data_dir: root,
      projects: [
        { name: 'a', data_dir: '.', first_mate: { enabled: true }, routes: {} },
        { name: 'b', data_dir: '.', first_mate: { enabled: true }, routes: {} },
      ],
    }, root),
    /overlap|conflict/i,
  );
  assert.throws(
    () => loadRelaySpecsFromConfig({
      data_dir: root,
      projects: [
        {
          name: 'a',
          first_mate: { enabled: false },
          routes: { antigravity: { delivery: 'antigravity_relay', session_id: '<placeholder>' } },
        },
      ],
    }, root),
    /placeholder|session_id/i,
  );
  assert.throws(
    () => loadRelaySpecsFromConfig({
      data_dir: root,
      projects: [{ name: 'a', first_mate: { enabled: false }, routes: {} }],
    }, root),
    /no active/i,
  );
});

test('startRelayGroup writes waiter.pid for dispatcher and relay.pid for first-mate, routes without cross-talk, and rolls back on init failure', async (t) => {
  const root = makeTempDir(t, 'macs-relay-run-');
  const cfg = {
    data_dir: root,
    projects: [
      {
        name: 'alpha',
        data_dir: '.',
        first_mate: { enabled: true },
        routes: { antigravity: { delivery: 'antigravity_relay', session_id: 'disp-alpha-1' } },
      },
      {
        name: 'beta',
        first_mate: { enabled: true },
        routes: { antigravity: { delivery: 'antigravity_relay', session_id: 'disp-beta-1' } },
      },
    ],
  };
  const specs = loadRelaySpecsFromConfig(cfg, root);
  const sent = [];
  const group = startRelayGroup(specs, {
    pid: 42424,
    send: async (target, message) => { sent.push([target, message]); },
    secrets: [TOKEN],
  });

  // D1: dispatcher inboxes use waiter.pid; shared first-mate inboxes use relay.pid (never waiter.pid!)
  for (const spec of specs) {
    if (spec.kind === 'first_mate') {
      assert.equal(readFileSync(join(spec.inbox, RELAY_PID_FILE), 'utf8').trim(), '42424');
      assert.ok(!existsSync(join(spec.inbox, 'waiter.pid')), 'relay must not write first-mate/waiter.pid');
    } else {
      assert.equal(readFileSync(join(spec.inbox, 'waiter.pid'), 'utf8').trim(), '42424');
    }
  }

  // Write notices across all 4 inboxes; alpha first-mate has session, beta first-mate is empty (quiet)
  writeFileSync(join(root, 'antigravity', 'notice-1.txt'), '[alpha] #10  新单\n');
  writeFileSync(join(root, 'first-mate', 'antigravity-session.txt'), 'fm-alpha-1\n');
  writeFileSync(join(root, 'first-mate', 'notice-2.txt'), '[alpha] #10  大副通知\n');
  writeFileSync(join(root, 'beta', 'antigravity', 'notice-3.txt'), '[beta] #20  新单\n');
  writeFileSync(join(root, 'beta', 'first-mate', 'notice-4.txt'), '[beta] #20  留待别人\n');

  await group.scanAll();

  assert.deepEqual(sent, [
    ['disp-alpha-1', '[alpha] #10  新单'],
    ['fm-alpha-1', '[alpha] #10  大副通知'],
    ['disp-beta-1', '[beta] #20  新单'],
  ]);
  assert.ok(existsSync(join(root, 'beta', 'first-mate', 'notice-4.txt')));

  // Simulate another process overwriting one waiter.pid before cleanup
  writeFileSync(join(root, 'beta', 'antigravity', 'waiter.pid'), '99999\n');
  group.cleanup();
  assert.ok(!existsSync(join(root, 'antigravity', 'waiter.pid')));
  assert.ok(!existsSync(join(root, 'first-mate', RELAY_PID_FILE)));
  assert.ok(!existsSync(join(root, 'beta', 'first-mate', RELAY_PID_FILE)));
  assert.equal(readFileSync(join(root, 'beta', 'antigravity', 'waiter.pid'), 'utf8').trim(), '99999');

  // D1 rollback: if initializing a later inbox fails, earlier PID files written by this startup are removed
  const badRoot = makeTempDir(t, 'macs-relay-rollback-');
  const okInbox = join(badRoot, 'ok-disp');
  const blockedFile = join(badRoot, 'not-a-dir');
  writeFileSync(blockedFile, 'file-blocks-mkdir');
  assert.throws(() => startRelayGroup([
    { kind: 'dispatcher', project: 'a', route: 'antigravity', inbox: okInbox, target: 'disp-1', quiet: false },
    { kind: 'first_mate', project: 'b', route: 'first_mate', inbox: blockedFile, target: () => '', quiet: true },
  ], { pid: 51515, send: async () => {} }));
  assert.ok(!existsSync(join(okInbox, 'waiter.pid')), 'partial init failure must roll back earlier waiter.pid');
});

test('loadRelaySpecsFromConfig resolves symlinks/junctions to detect canonical inbox overlap (D4)', (t) => {
  const root = makeTempDir(t, 'macs-relay-link-');
  const realDir = join(root, 'real-proj');
  const linkDir = join(root, 'link-proj');
  mkdirSync(realDir, { recursive: true });
  symlinkSync(realDir, linkDir, process.platform === 'win32' ? 'junction' : 'dir');
  assert.throws(
    () => loadRelaySpecsFromConfig({
      data_dir: root,
      projects: [
        { name: 'alpha', data_dir: realDir, first_mate: { enabled: true }, routes: {} },
        { name: 'beta', data_dir: linkDir, first_mate: { enabled: true }, routes: {} },
      ],
    }, root),
    /overlap|conflict/i,
  );

  // D4 edge cases: (1) legitimate '..beta' subdir inside alpha's first-mate/; (2) uncreated AIR vs air
  assert.throws(
    () => loadRelaySpecsFromConfig({
      data_dir: root,
      projects: [
        { name: 'alpha', data_dir: join(root, 'proj-a'), first_mate: { enabled: true }, routes: {} },
        {
          name: 'beta',
          data_dir: join(root, 'proj-a', 'first-mate', '..beta'),
          first_mate: { enabled: true },
          routes: {},
        },
      ],
    }, root),
    /overlap|conflict/i,
  );
  assert.throws(
    () => loadRelaySpecsFromConfig({
      data_dir: root,
      projects: [
        { name: 'proj_upper', data_dir: join(root, 'uncreated', 'AIR'), first_mate: { enabled: true }, routes: {} },
        { name: 'proj_lower', data_dir: join(root, 'uncreated', 'air'), first_mate: { enabled: true }, routes: {} },
      ],
    }, root),
    /overlap|conflict/i,
  );
});

test('main.mjs exits non-zero when MACS_RELAY_CONFIG contains placeholder or missing file', () => {
  const mainScript = join(HERE, 'main.mjs');
  for (const val of ['C:\\Users\\<user>\\config.json', join(tmpdir(), 'nonexistent-macs-config-xyz.json')]) {
    let failed = false;
    try {
      execFileSync(process.execPath, [mainScript], {
        env: { ...process.env, MACS_RELAY_CONFIG: val, MACS_NOTICE_INBOX: '' },
        stdio: 'pipe',
        timeout: 10_000,
      });
    } catch (err) {
      failed = true;
      assert.notEqual(err.status, 0);
      assert.match(String(err.stderr), /MACS_RELAY_CONFIG/);
    }
    assert.ok(failed, `expected main.mjs to fail for MACS_RELAY_CONFIG=${JSON.stringify(val)}`);
  }
});
