// Relay notice files written by tools/collab/watch.py to Antigravity conversations.
import {
  appendFileSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  realpathSync,
  renameSync,
  unlinkSync,
  writeFileSync,
} from 'node:fs';
import { homedir } from 'node:os';
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';

export const MAX_ATTEMPTS = 3;
export const RELAY_PID_FILE = 'relay.pid';

const PROJECT_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const SESSION_ID_RE = /^[A-Za-z0-9_-]{1,100}$/;
const ZERO_UUID = '00000000-0000-0000-0000-000000000000';
const LEGACY_PROJECT_KEYS = ['repository', 'duty_issue', 'managed_label', 'first_mate', 'routes'];

function hasPlaceholder(text) {
  return typeof text === 'string' && (text.includes('<') || text.includes('>'));
}

function expandEnvVars(raw) {
  let out = String(raw);
  out = out.replace(/%([^%]+)%/g, (m, key) => process.env[key] ?? m);
  out = out.replace(/\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)/g, (m, k1, k2) => {
    const key = k1 || k2;
    return process.env[key] ?? m;
  });
  if (out === '~') {
    out = homedir();
  } else if (out.startsWith('~/') || out.startsWith('~\\')) {
    out = join(homedir(), out.slice(2));
  }
  return out;
}

function resolveConfigPath(raw, baseDir) {
  const expanded = expandEnvVars(raw);
  return isAbsolute(expanded) ? resolve(expanded) : resolve(baseDir, expanded);
}

function canonicalizePath(dirPath) {
  let current = resolve(dirPath);
  const tail = [];
  while (!existsSync(current)) {
    const parent = dirname(current);
    if (parent === current) break;
    tail.unshift(basename(current));
    current = parent;
  }
  let realBase = current;
  if (existsSync(current)) {
    try {
      realBase = typeof realpathSync.native === 'function' ? realpathSync.native(current) : realpathSync(current);
    } catch {
      realBase = current;
    }
  }
  const canonical = tail.length ? join(realBase, ...tail) : realBase;
  // Fold case conservatively across all platforms/mounts (Windows, macOS APFS, WSL NTFS mounts)
  // so uncreated paths that collide on case-insensitive filesystems are always rejected.
  return canonical.toLowerCase();
}

function isInside(child, parent) {
  const rel = relative(canonicalizePath(parent), canonicalizePath(child));
  // Distinguish actual parent traversal ('..' or '../...') from legitimate names starting with '..' (e.g. '..beta').
  return rel === '' || (rel !== '..' && !rel.startsWith(`..${sep}`) && !isAbsolute(rel));
}

function pathsOverlap(a, b) {
  return isInside(a, b) || isInside(b, a);
}

export function targetFromFile(path) {
  return () => {
    try {
      return readFileSync(path, 'utf8').replace(/^\ufeff/, '').trim();
    } catch {
      return '';
    }
  };
}

// Parse watch.py's config.json (both multi-project `projects` array and legacy single-project layout)
// into a flat list of relay specs for a single sidecar instance (X4).
export function loadRelaySpecsFromConfig(cfg, baseDir) {
  if (!cfg || typeof cfg !== 'object' || Array.isArray(cfg)) {
    throw new Error('MACS_RELAY_CONFIG must contain a JSON object');
  }
  const base = resolve(baseDir);
  const rawDataDir = String(cfg.data_dir || '').trim();
  if (hasPlaceholder(rawDataDir)) {
    throw new Error('config data_dir still contains a placeholder');
  }
  const rootDataDir = rawDataDir ? resolveConfigPath(rawDataDir, base) : base;

  const projectItems = [];
  if (Object.prototype.hasOwnProperty.call(cfg, 'projects')) {
    const mixed = LEGACY_PROJECT_KEYS.filter((k) => Object.prototype.hasOwnProperty.call(cfg, k));
    if (mixed.length) {
      throw new Error(`config cannot mix projects with top-level keys: ${mixed.join(', ')}`);
    }
    if (!Array.isArray(cfg.projects) || cfg.projects.length === 0) {
      throw new Error('config projects must be a non-empty array');
    }
    const seenNames = new Map();
    for (const entry of cfg.projects) {
      if (!entry || typeof entry !== 'object' || Array.isArray(entry)) {
        throw new Error('each project entry must be a JSON object');
      }
      const name = String(entry.name || '').trim();
      if (!name || hasPlaceholder(name) || !PROJECT_NAME_RE.test(name)) {
        throw new Error(`invalid project name: ${JSON.stringify(entry.name)}`);
      }
      const key = name.toLowerCase();
      if (seenNames.has(key)) {
        throw new Error(`duplicate project name '${name}' (conflicts with '${seenNames.get(key)}')`);
      }
      seenNames.set(key, name);
      if (entry.enabled === false) continue;

      const rawPDir = entry.data_dir == null ? '' : String(entry.data_dir).trim();
      if (hasPlaceholder(rawPDir)) {
        throw new Error(`project '${name}' data_dir still contains a placeholder`);
      }
      const projectDir = rawPDir ? resolveConfigPath(rawPDir, rootDataDir) : resolve(rootDataDir, name);
      projectItems.push({ name, projectDir, entry });
    }
  } else {
    projectItems.push({ name: null, projectDir: rootDataDir, entry: cfg });
  }

  const specs = [];
  for (const { name, projectDir, entry } of projectItems) {
    const prefix = name ? `project '${name}' ` : '';
    const routes = entry.routes && typeof entry.routes === 'object' ? entry.routes : {};
    for (const [routeKey, routeCfg] of Object.entries(routes)) {
      if (!routeCfg || typeof routeCfg !== 'object' || routeCfg.enabled === false) continue;
      if (routeCfg.delivery !== 'antigravity_relay') continue;
      const sessionId = String(routeCfg.session_id || '').trim();
      if (!sessionId || hasPlaceholder(sessionId) || sessionId === ZERO_UUID || !SESSION_ID_RE.test(sessionId)) {
        throw new Error(`${prefix}route '${routeKey}' has invalid or placeholder session_id`);
      }
      const inboxRaw = String(routeCfg.inbox_dir || routeKey).trim();
      if (!inboxRaw || hasPlaceholder(inboxRaw)) {
        throw new Error(`${prefix}route '${routeKey}' has invalid inbox_dir`);
      }
      const inbox = resolveConfigPath(inboxRaw, projectDir);
      specs.push({
        kind: 'dispatcher',
        project: name,
        route: routeKey,
        inbox,
        target: sessionId,
        quiet: false,
      });
    }

    const fmEnabled = entry.first_mate?.enabled ?? true;
    if (fmEnabled !== false) {
      const fmInbox = resolve(projectDir, 'first-mate');
      specs.push({
        kind: 'first_mate',
        project: name,
        route: 'first_mate',
        inbox: fmInbox,
        target: targetFromFile(join(fmInbox, 'antigravity-session.txt')),
        quiet: true,
      });
    }
  }

  if (specs.length === 0) {
    throw new Error('no active antigravity relay routes or first-mate inboxes configured');
  }

  for (let i = 0; i < specs.length; i += 1) {
    for (let j = i + 1; j < specs.length; j += 1) {
      if (pathsOverlap(specs[i].inbox, specs[j].inbox)) {
        throw new Error(`relay inbox overlap/conflict between ${specs[i].inbox} and ${specs[j].inbox}`);
      }
    }
  }

  return specs;
}

// `target` is a conversation ID or a function returning one. With `quiet`, an empty target
// leaves files in place without logging (another receiver owns them).
export function createRelay({ inbox, target, send, secrets = [], retryMs = 60_000, now = Date.now, quiet = false }) {
  const attempts = new Map();

  function log(line) {
    let text = `${new Date(now()).toISOString()} ${line}`;
    for (const secret of secrets) {
      if (secret) text = text.split(secret).join('<redacted>');
    }
    appendFileSync(join(inbox, 'sidecar.log'), text.slice(0, 600) + '\n');
  }

  function move(name, folder) {
    mkdirSync(join(inbox, folder), { recursive: true });
    renameSync(join(inbox, name), join(inbox, folder, name));
    attempts.delete(name);
  }

  async function scan() {
    const names = readdirSync(inbox).filter((n) => /^notice-.+\.txt$/.test(n)).sort();
    const conversationId = typeof target === 'function' ? target() : target;
    if (names.length && !conversationId) {
      if (!quiet) log('NO_DISPATCHER MACS_DISPATCHER is not set; notices left in place');
      return;
    }
    for (const name of names) {
      const tried = attempts.get(name) || { count: 0, next: 0 };
      if (now() < tried.next) continue;
      const message = readFileSync(join(inbox, name), 'utf8').trim();
      try {
        await send(conversationId, message);
        move(name, 'delivered');
        log(`DELIVERED ${name}`);
      } catch (error) {
        const count = tried.count + 1;
        log(`FAILED ${name} attempt ${count}/${MAX_ATTEMPTS}: ${String(error?.message || error)}`);
        if (count >= MAX_ATTEMPTS) {
          move(name, 'failed');
          log(`GAVE_UP ${name} after ${count} attempts`);
        } else {
          attempts.set(name, { count, next: now() + retryMs });
        }
      }
    }
  }

  return { scan, log };
}

export function startRelayGroup(specs, { send, secrets = [], pid = process.pid, retryMs = 60_000, now = Date.now }) {
  const pidText = String(pid);
  const relays = [];
  const pidFiles = [];

  function cleanup() {
    for (const pidFile of pidFiles) {
      try {
        if (readFileSync(pidFile, 'utf8').trim() === pidText) {
          unlinkSync(pidFile);
        }
      } catch {
        // Ignore missing or already-removed pid files.
      }
    }
  }

  try {
    for (const spec of specs) {
      mkdirSync(join(spec.inbox, 'delivered'), { recursive: true });
      const pidFileName = spec.kind === 'first_mate' ? RELAY_PID_FILE : 'waiter.pid';
      const pidFile = join(spec.inbox, pidFileName);
      writeFileSync(pidFile, `${pidText}\n`);
      pidFiles.push(pidFile);
      const relay = createRelay({
        inbox: spec.inbox,
        target: spec.target,
        quiet: Boolean(spec.quiet),
        send,
        secrets,
        retryMs,
        now,
      });
      relay.log(`STARTED pid ${pidText}`);
      relays.push(relay);
    }
  } catch (error) {
    cleanup();
    throw error;
  }

  async function scanAll() {
    for (const r of relays) {
      try {
        await r.scan();
      } catch (error) {
        r.log(`SCAN_ERROR ${String(error?.message || error)}`);
      }
    }
  }

  return { relays, scanAll, cleanup };
}
