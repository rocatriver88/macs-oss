// New-track Antigravity collab-relay sidecar entry.
// Antigravity starts it (restart_policy: always) with the language server address and
// CSRF token in the environment; they are passed only to the child `agentapi send-message`
// process and are never printed or written to disk.
// Multi-project mode (X4): set MACS_RELAY_CONFIG to watch.py's external config.json.
// Legacy single-project mode: set MACS_NOTICE_INBOX (and optional MACS_FIRST_MATE_INBOX).
import { execFile } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { createRelay, loadRelaySpecsFromConfig, startRelayGroup, targetFromFile } from './relay.mjs';

const exe = process.env.ANTIGRAVITY_AGENTAPI_EXE;
const secrets = [process.env.ANTIGRAVITY_CSRF_TOKEN, process.env.ANTIGRAVITY_SIDECAR_UI_TOKEN];

function send(target, message) {
  const file = exe || 'agentapi';
  const args = [...(exe ? ['agentapi'] : []), 'send-message', target, message];
  return new Promise((resolvePromise, reject) => {
    execFile(file, args, { env: process.env, timeout: 60_000, encoding: 'utf8' }, (error, stdout, stderr) => {
      if (error) reject(new Error(`send-message exit ${error.code ?? error.signal}: ${String(stderr).trim()}`));
      else resolvePromise(stdout);
    });
  });
}

let scanAll;
const configPath = (process.env.MACS_RELAY_CONFIG || '').trim();
if (configPath) {
  if (configPath.includes('<') || configPath.includes('>')) {
    console.error('MACS_RELAY_CONFIG must be set to a concrete config.json path without placeholders');
    process.exit(1);
  }
  let group;
  try {
    const resolvedConfig = resolve(configPath);
    const raw = readFileSync(resolvedConfig, 'utf8').replace(/^\ufeff/, '');
    const cfg = JSON.parse(raw);
    const specs = loadRelaySpecsFromConfig(cfg, dirname(resolvedConfig));
    group = startRelayGroup(specs, { send, secrets, pid: process.pid });
  } catch (error) {
    console.error(`MACS_RELAY_CONFIG load failed: ${String(error?.message || error)}`);
    process.exit(1);
  }
  const onExit = () => {
    group.cleanup();
  };
  process.on('exit', onExit);
  process.on('SIGINT', () => {
    group.cleanup();
    process.exit(0);
  });
  process.on('SIGTERM', () => {
    group.cleanup();
    process.exit(0);
  });
  scanAll = group.scanAll;
} else {
  const inbox = (process.env.MACS_NOTICE_INBOX || '').trim();
  if (!inbox || inbox.includes('<') || inbox.includes('>')) {
    console.error('MACS_NOTICE_INBOX must be set to a concrete directory path in sidecar.json');
    process.exit(1);
  }

  mkdirSync(join(inbox, 'delivered'), { recursive: true });
  writeFileSync(join(inbox, 'waiter.pid'), `${process.pid}\n`);

  const relay = createRelay({
    inbox,
    target: process.env.MACS_DISPATCHER,
    send,
    secrets,
  });
  relay.log(`STARTED pid ${process.pid}`);
  const relays = [relay];

  // Optional on-duty first-mate route: notices in MACS_FIRST_MATE_INBOX go to the
  // Antigravity conversation listed in <MACS_FIRST_MATE_INBOX>/antigravity-session.txt.
  // While that file is empty or missing, files are left for first-mate-wait.ps1.
  const firstMateInbox = (process.env.MACS_FIRST_MATE_INBOX || '').trim();
  if (firstMateInbox) {
    if (firstMateInbox.includes('<') || firstMateInbox.includes('>')) {
      console.error('MACS_FIRST_MATE_INBOX must not contain placeholder angle brackets');
      process.exit(1);
    }
    mkdirSync(join(firstMateInbox, 'delivered'), { recursive: true });
    relays.push(createRelay({
      inbox: firstMateInbox,
      target: targetFromFile(join(firstMateInbox, 'antigravity-session.txt')),
      quiet: true,
      send,
      secrets,
    }));
    relays[1].log(`STARTED pid ${process.pid}`);
  }

  scanAll = async () => {
    for (const r of relays) {
      try {
        await r.scan();
      } catch (error) {
        r.log(`SCAN_ERROR ${String(error?.message || error)}`);
      }
    }
  };
}

let busy = false;
setInterval(async () => {
  if (busy) return;
  busy = true;
  try {
    await scanAll();
  } finally {
    busy = false;
  }
}, 5_000);
