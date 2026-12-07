// RedPhoto Studio tracker (6 Dec 2026, the owner: "we need a logger so we know everything is working ... connect to
// our website ... my Cloudflare", "auto update ... forceful update ... if I press update, the app should
// automatically update", "I should have the admin privileges. What all is happening in the app, I should know").
//
// One Cloudflare Worker on the owner's own account (never Red Dot's), a D1 database and the admin page in public/.
//
// The desktop app (desktop/tracker.cjs) calls, with its install id, its own key and the app key built into it:
//   POST /api/sync      every minute: version, computer, the studio's day, health checks, computers signed in, the
//                       new activity lines and error lines since the last sync, answers to commands. Gets back the
//                       owner's waiting commands (update, restart, logs, check), auto update on or off, the newest
//                       version on GitHub.
//   POST /api/update    the newest release and a fresh download address for its installer (GitHub, private repo;
//                       the Worker's GITHUB_TOKEN secret reads it, the app never holds a GitHub key)
//   POST /api/logs      the app's full recent logs, when the owner asks for them
//   POST /api/chat      the support chat between syncs, while a conversation is under way: the studio's new
//                       messages (staff, its agent, the agent's issue notes) in, the owner's new ones back out
//                       (the sync carries the same exchange every minute; see chatSwap)
// The owner's page (passcode, Bearer):
//   GET  /api/admin/installs            every install with its last report
//   GET  /api/admin/events?id=&before=  one install's activity, newest first
//   GET  /api/admin/errors?id=&before=  one install's error lines
//   GET  /api/admin/uploads?id=         logs sent on request (GET ...&n= one of them in full)
//   GET  /api/admin/commands?id=        commands and their answers
//   POST /api/admin/command   {id|'all', kind}    update | restart | logs | check
//   POST /api/admin/cancel    {cmd}
//   POST /api/admin/auto      {id, on}            automatic updates for that install
//   POST /api/admin/label     {id, label}         a name for the install ("Paramount front desk")
//   POST /api/admin/forget    {id}                takes an install and everything it sent off the list
//   GET  /api/admin/chat?id=          the support chat with that install (marks the studio's messages read)
//   POST /api/admin/chat      {id, text, to, name}  a message to that studio: to 'agent' (its agent answers, staff
//                                                   see it too) or 'staff' (the Support screen only)
//   GET  /api/admin/release?fresh=1               what GitHub has as the newest release
// The tables make themselves on first use. Only the passcode's SHA-256 is here; the Worker variable
// TRACKER_PASS_SHA256 replaces it. Five wrong passcodes an hour shut that address out for the hour.

interface Env {
  DB: D1Database;
  ASSETS: Fetcher;
  TRACKER_PASS_SHA256?: string;
  GITHUB_TOKEN?: string;      // secret: reads the private repo's releases
  GITHUB_REPO?: string;       // owner/name, default below
  GITHUB_API?: string;        // tests point this at a stand in for GitHub
}

const PASS_SHA256 = 'c424e3c5f124593efbfafde68f42fd77d14af1a467f49ef430f251336ef0fc4f';
const APP_KEY_SHA256 = '8dea4dff7426a4ad735b00026dc06d2f8cf86f2e1daedb21670a290d4934f4ac';
const REPO = 'EJ1307/redphoto-studio';
const KEEP_EVENTS_DAYS = 60;
const KEEP_ERRORS_DAYS = 30;
const KEEP_UPLOADS = 6;
const MAX_SYNC = 400_000;
const MAX_LOGS = 1_500_000;
const FEED_MINUTES = 5;
const KINDS = ['update', 'restart', 'logs', 'check'];
const KEEP_CHAT_DAYS = 365;
const MAX_MSG = 4000;
const MAX_CHAT = 200_000;

const TABLES = [
  `CREATE TABLE IF NOT EXISTS installs (
    id TEXT PRIMARY KEY, key_sha TEXT NOT NULL, version TEXT NOT NULL DEFAULT '', computer TEXT NOT NULL DEFAULT '',
    win_user TEXT NOT NULL DEFAULT '', os TEXT NOT NULL DEFAULT '', studio TEXT NOT NULL DEFAULT '', label TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '', country TEXT NOT NULL DEFAULT '', opened_at TEXT NOT NULL DEFAULT '',
    first_seen TEXT NOT NULL DEFAULT (datetime('now')), last_seen TEXT NOT NULL DEFAULT (datetime('now')),
    history TEXT NOT NULL DEFAULT '[]', syncs INTEGER NOT NULL DEFAULT 0, auto INTEGER NOT NULL DEFAULT 1,
    state TEXT NOT NULL DEFAULT '{}', last_seq INTEGER NOT NULL DEFAULT 0)`,
  `CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, install_id TEXT NOT NULL, seq INTEGER NOT NULL, at TEXT NOT NULL DEFAULT '',
    got TEXT NOT NULL DEFAULT (datetime('now')), kind TEXT NOT NULL DEFAULT '', text TEXT NOT NULL DEFAULT '',
    bill TEXT NOT NULL DEFAULT '', who TEXT NOT NULL DEFAULT '', UNIQUE(install_id, seq))`,
  `CREATE INDEX IF NOT EXISTS events_install ON events(install_id, id)`,
  `CREATE TABLE IF NOT EXISTS errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT, install_id TEXT NOT NULL, at TEXT NOT NULL DEFAULT '',
    got TEXT NOT NULL DEFAULT (datetime('now')), version TEXT NOT NULL DEFAULT '', text TEXT NOT NULL DEFAULT '')`,
  `CREATE INDEX IF NOT EXISTS errors_install ON errors(install_id, id)`,
  `CREATE TABLE IF NOT EXISTS commands (
    id INTEGER PRIMARY KEY AUTOINCREMENT, install_id TEXT NOT NULL, kind TEXT NOT NULL,
    made TEXT NOT NULL DEFAULT (datetime('now')), status TEXT NOT NULL DEFAULT 'waiting', detail TEXT NOT NULL DEFAULT '',
    updated TEXT NOT NULL DEFAULT (datetime('now')))`,
  `CREATE INDEX IF NOT EXISTS commands_install ON commands(install_id, id)`,
  `CREATE TABLE IF NOT EXISTS uploads (
    id INTEGER PRIMARY KEY AUTOINCREMENT, install_id TEXT NOT NULL, at TEXT NOT NULL DEFAULT (datetime('now')),
    version TEXT NOT NULL DEFAULT '', size INTEGER NOT NULL DEFAULT 0, body TEXT NOT NULL DEFAULT '')`,
  // the support chat (6 Dec 2026, the owner: "make a chat system where we can talk with their claude or their claude
  // can help us figure out their issue or just tell us the issue"): side 'owner' from this page, 'studio' from the
  // app (role staff, agent or app); uid is the sender's own id so a message sent twice is kept once
  `CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, install_id TEXT NOT NULL, uid TEXT NOT NULL, side TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '', who TEXT NOT NULL DEFAULT '', to_agent INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'chat', text TEXT NOT NULL DEFAULT '', at TEXT NOT NULL DEFAULT '',
    got TEXT NOT NULL DEFAULT (datetime('now')), delivered TEXT NOT NULL DEFAULT '', seen TEXT NOT NULL DEFAULT '',
    read_owner INTEGER NOT NULL DEFAULT 0, reply_to TEXT NOT NULL DEFAULT '', UNIQUE(install_id, uid))`,
  `CREATE INDEX IF NOT EXISTS messages_install ON messages(install_id, id)`,
  `CREATE TABLE IF NOT EXISTS chat_state (install_id TEXT PRIMARY KEY, owner_open TEXT NOT NULL DEFAULT '',
    agent_busy INTEGER NOT NULL DEFAULT 0, busy_at TEXT NOT NULL DEFAULT '')`,
  `CREATE TABLE IF NOT EXISTS feed (k TEXT PRIMARY KEY, v TEXT NOT NULL, at TEXT NOT NULL DEFAULT (datetime('now')))`,
  `CREATE TABLE IF NOT EXISTS bad_tries (ip TEXT NOT NULL, at TEXT NOT NULL DEFAULT (datetime('now')))`,
];

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', 'x-robots-tag': 'noindex' },
  });

async function makeTables(db: D1Database) {
  for (const sql of TABLES) await db.prepare(sql).run();
}
/** Runs `go`; if a table is not there yet, makes them all and runs `go` once more. */
async function withTables<T>(db: D1Database, go: () => Promise<T>): Promise<T> {
  try {
    return await go();
  } catch (err) {
    if (!/no such table/i.test(String(err))) throw err;
    await makeTables(db);
    return go();
  }
}

// the app blanks keys, phone numbers and email addresses (app/report.py); the same shapes are blanked here again
const SECRETS = [/\bEAA[A-Za-z0-9]{30,}/g, /\bAIza[0-9A-Za-z_-]{30,}/g, /\bgithub_pat_[A-Za-z0-9_]{20,}/g, /\bgh[pousr]_[A-Za-z0-9]{20,}/g,
  /\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}/g, /(Bearer\s+)[A-Za-z0-9._-]{20,}/g, /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g];
// a phone number: 10 or more digits, maybe in groups with spaces or dashes; a date and time (2026-12-06 10:20) is not one
const PHONE = /(?<![A-Za-z0-9])\+?\d[\d \-]{8,}\d(?![A-Za-z0-9])/g;
const phones = (t: string) => t.replace(PHONE, (m) => (/^\d{4}-\d\d-\d\d/.test(m) || (m.match(/\d/g) || []).length < 10 ? m : '[hidden]'));
const scrub = (t: string) => phones(SECRETS.reduce((x, r) => x.replace(r, (_m, a) => (typeof a === 'string' ? `${a}[hidden]` : '[hidden]')), t));
const cut = (v: unknown, max: number) => (typeof v === 'string' ? scrub(v.replace(/[\x00-\x08\x0b-\x1f]/g, ' ')).slice(0, max) : '');
const line = (v: unknown, max = 80) => cut(v, max * 3).replace(/[\r\n]+/g, ' ').trim().slice(0, max);
const ver = (v: unknown) => {
  const m = typeof v === 'string' ? v.match(/^v?(\d{1,3}\.\d{1,3}\.\d{1,4})/) : null;
  return m ? m[1] : '';
};
const newer = (a: string, b: string) => {
  const x = a.split('.').map(Number), y = b.split('.').map(Number);
  for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  return false;
};
const isId = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f-]{36}$/.test(v);

const ipOf = (req: Request) => req.headers.get('cf-connecting-ip') || 'unknown';
async function sha256Hex(s: string): Promise<string> {
  const d = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(s));
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, '0')).join('');
}
function sameHex(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

/** The owner's passcode; null when it passes. */
async function passFails(req: Request, env: Env): Promise<Response | null> {
  const db = env.DB;
  const ip = ipOf(req);
  const tries = await withTables(db, () =>
    db.prepare(`SELECT COUNT(*) AS n FROM bad_tries WHERE ip = ? AND at >= datetime('now', '-1 hour')`).bind(ip).first<{ n: number }>(),
  );
  if ((tries?.n || 0) >= 5) return json({ error: 'Too many attempts. Try again in an hour.' }, 429);
  const auth = req.headers.get('authorization') ?? '';
  const pass = auth.startsWith('Bearer ') ? auth.slice(7).trim() : '';
  const want = (env.TRACKER_PASS_SHA256 || PASS_SHA256).trim().toLowerCase();
  if (!pass || !sameHex(await sha256Hex(pass), want)) {
    await db.prepare(`INSERT INTO bad_tries (ip) VALUES (?)`).bind(ip).run();
    await db.prepare(`DELETE FROM bad_tries WHERE at < datetime('now', '-1 day')`).run();
    return json({ error: 'Wrong passcode' }, 401);
  }
  return null;
}

async function body(req: Request, max: number): Promise<Record<string, unknown> | Response> {
  if (req.method !== 'POST') return json({ error: 'Method not allowed' }, 405);
  if (Number(req.headers.get('content-length')) > max) return json({ error: 'Too large' }, 413);
  const raw = await req.text();
  if (raw.length > max) return json({ error: 'Too large' }, 413);
  try {
    const b = JSON.parse(raw);
    if (b && typeof b === 'object' && !Array.isArray(b)) return b as Record<string, unknown>;
  } catch { /* below */ }
  return json({ error: 'Invalid request' }, 400);
}

type Install = { id: string; key_sha: string; auto: number; version: string; history: string };
/** The app's own key and the install's key (kept from its first sync). Returns the install row, or null for a new one. */
async function appFails(b: Record<string, unknown>, env: Env, mayBeNew: boolean): Promise<Response | Install | null> {
  if (typeof b.appKey !== 'string' || !sameHex(await sha256Hex(b.appKey), APP_KEY_SHA256)) return json({ error: 'Not this app' }, 403);
  if (!isId(b.id) || typeof b.key !== 'string' || b.key.length < 24 || b.key.length > 100) return json({ error: 'Invalid request' }, 400);
  const row = await withTables(env.DB, () =>
    env.DB.prepare(`SELECT id, key_sha, auto, version, history FROM installs WHERE id = ?`).bind(b.id).first<Install>(),
  );
  if (!row) return mayBeNew ? null : json({ error: 'Unknown install: it has not reported yet' }, 404);
  if (!sameHex(await sha256Hex(b.key), row.key_sha)) return json({ error: 'Wrong install key' }, 403);
  return row;
}

// ---------------------------------------------------------------- the newest release on GitHub

type Release = { version: string; tag: string; name: string; notes: string; published: string; asset: { id: number; name: string; size: number; digest: string } | null };
type Feed = { release: Release | null; error: string; checked: string };

function gh(env: Env, path: string, init: RequestInit = {}) {
  const base = (env.GITHUB_API || 'https://api.github.com').replace(/\/$/, '');
  const headers: Record<string, string> = { 'user-agent': 'redphoto-tracker', 'x-github-api-version': '2022-11-28', accept: 'application/vnd.github+json' };
  if (env.GITHUB_TOKEN) headers.authorization = `Bearer ${env.GITHUB_TOKEN}`;
  return fetch(`${base}${path}`, { ...init, headers: { ...headers, ...((init.headers as Record<string, string>) || {}) } });
}

async function feed(env: Env, fresh = false): Promise<Feed> {
  const db = env.DB;
  const old = await withTables(db, () =>
    db.prepare(`SELECT v, at, (at >= datetime('now', ?)) AS recent FROM feed WHERE k = 'latest'`).bind(`-${FEED_MINUTES} minutes`).first<{ v: string; at: string; recent: number }>(),
  );
  let prev: Feed | null = null;
  try {
    prev = old ? JSON.parse(old.v) : null;
  } catch {
    prev = null;
  }
  if (prev && old?.recent && !fresh) return prev;
  const out: Feed = { release: prev?.release || null, error: '', checked: new Date().toISOString() };
  try {
    // a private repo needs the GITHUB_TOKEN secret (read only); a public one is read without it
    const r = await gh(env, `/repos/${env.GITHUB_REPO || REPO}/releases/latest`);
    if (r.status === 404) {
      out.release = null;
      // 7 Dec 2026: the repo is public, so no key is needed; a 404 means no release yet (or the repo went private again)
      out.error = env.GITHUB_TOKEN ? 'no release yet' : 'no release yet, or the repo EJ1307/redphoto-studio is not public';
    } else if (r.status === 401 || r.status === 403) {
      throw new Error(env.GITHUB_TOKEN ? `GitHub refused the GITHUB_TOKEN secret (${r.status}): make a new read only key (see tracker/README.md)`
        : `GitHub asked to slow down (${r.status}); it looks again in a few minutes`);
    } else if (!r.ok) {
      throw new Error(`GitHub answered ${r.status}`);
    } else {
      const j = (await r.json()) as Record<string, unknown>;
      const assets = Array.isArray(j.assets) ? (j.assets as Record<string, unknown>[]) : [];
      const a = assets.find((x) => /setup.*\.exe$/i.test(String(x.name || ''))) || null;
      out.release = {
        version: ver(j.tag_name), tag: line(j.tag_name, 40), name: line(j.name, 120), notes: cut(j.body, 3000),
        published: line(j.published_at, 30),
        asset: a ? { id: Number(a.id), name: line(a.name, 160), size: Number(a.size) || 0, digest: line(a.digest, 100) } : null,
      };
      if (!out.release.version) out.error = `the newest release's tag ${out.release.tag} is not a version`;
      else if (!a) out.error = 'the newest release has no Setup .exe yet';
    }
  } catch (e) {
    out.error = String((e as Error).message || e).slice(0, 200);
  }
  await db.prepare(`INSERT INTO feed (k, v, at) VALUES ('latest', ?, datetime('now')) ON CONFLICT(k) DO UPDATE SET v = excluded.v, at = excluded.at`)
    .bind(JSON.stringify(out)).run();
  return out;
}
const latestOf = (f: Feed) => (f.release && f.release.version && f.release.asset ? { version: f.release.version, notes: f.release.notes.slice(0, 600), size: f.release.asset.size, published: f.release.published } : null);

// ---------------------------------------------------------------- the support chat

const ROLES = ['staff', 'agent', 'app'];
const uidOk = (v: unknown): v is string => typeof v === 'string' && /^[A-Za-z0-9_-]{8,64}$/.test(v);
/** A message's text: control characters out, the studio's side blanked like every other line (owner's kept as typed). */
const msgText = (v: unknown, blank: boolean) => {
  if (typeof v !== 'string') return '';
  const t = v.replace(/\r\n?/g, '\n').replace(/[\x00-\x08\x0b-\x1f]/g, ' ').trim().slice(0, MAX_MSG);
  return blank ? scrub(t) : t;
};

/** The chat part of a sync or a /api/chat call. The app sends its new messages (chat), the newest owner message it
 *  has kept (chatSince: those are now delivered), the newest one a person at the studio has seen (chatSeen) and
 *  whether its agent is writing (agentBusy). It gets back the owner's messages after chatSince and `hot` (the owner
 *  has the chat open, or wrote in the last 10 minutes): the app then swaps every few seconds. Null for an app older
 *  than the chat (2.3.x), which sends none of this. */
async function chatSwap(db: D1Database, id: string, b: Record<string, unknown>) {
  if (typeof b.chatSince !== 'number') return null;
  const since = Number.isSafeInteger(b.chatSince) && (b.chatSince as number) > 0 ? (b.chatSince as number) : 0;
  const seen = Number.isSafeInteger(b.chatSeen) && (b.chatSeen as number) > 0 ? (b.chatSeen as number) : 0;
  const stmts: D1PreparedStatement[] = [];
  for (const m of (Array.isArray(b.chat) ? b.chat : []).slice(0, 50)) {
    if (!m || typeof m !== 'object') continue;
    const x = m as Record<string, unknown>;
    const text = msgText(x.text, true);
    if (!uidOk(x.uid) || !text) continue;
    const role = ROLES.includes(String(x.role)) ? String(x.role) : 'app';
    stmts.push(db.prepare(`INSERT OR IGNORE INTO messages (install_id, uid, side, role, who, to_agent, kind, text, at, reply_to)
                           VALUES (?, ?, 'studio', ?, ?, ?, ?, ?, ?, ?)`)
      .bind(id, x.uid, role, line(x.who, 60), x.to_agent ? 1 : 0, x.kind === 'issue' ? 'issue' : 'chat', text, line(x.at, 30),
        uidOk(x.reply_to) ? x.reply_to : ''));
  }
  if (since) stmts.push(db.prepare(`UPDATE messages SET delivered = datetime('now') WHERE install_id = ? AND side = 'owner' AND id <= ? AND delivered = ''`).bind(id, since));
  if (seen) stmts.push(db.prepare(`UPDATE messages SET seen = datetime('now') WHERE install_id = ? AND side = 'owner' AND id <= ? AND seen = ''`).bind(id, seen));
  stmts.push(db.prepare(`INSERT INTO chat_state (install_id, agent_busy, busy_at) VALUES (?, ?, datetime('now'))
                         ON CONFLICT(install_id) DO UPDATE SET agent_busy = excluded.agent_busy,
                           busy_at = CASE WHEN excluded.agent_busy = 1 THEN excluded.busy_at ELSE chat_state.busy_at END
                         WHERE chat_state.agent_busy != excluded.agent_busy`)
    .bind(id, b.agentBusy ? 1 : 0));
  await withTables(db, () => db.batch(stmts));
  const [out, st] = await Promise.all([
    db.prepare(`SELECT id, uid, who, to_agent, text, got FROM messages WHERE install_id = ? AND side = 'owner' AND id > ? ORDER BY id LIMIT 50`).bind(id, since)
      .all<{ id: number; uid: string; who: string; to_agent: number; text: string; got: string }>(),
    db.prepare(`SELECT (owner_open >= datetime('now', '-2 minutes')) AS open,
                  EXISTS (SELECT 1 FROM messages WHERE install_id = ? AND side = 'owner' AND got >= datetime('now', '-10 minutes')) AS recent
                FROM chat_state WHERE install_id = ?`).bind(id, id).first<{ open: number; recent: number }>(),
  ]);
  return { chat: out.results, hot: !!(st && (st.open || st.recent)) };
}

async function chatCall(req: Request, env: Env): Promise<Response> {
  const b = await body(req, MAX_CHAT);
  if (b instanceof Response) return b;
  const who = await appFails(b, env, false);
  if (who instanceof Response) return who;
  const r = await chatSwap(env.DB, who!.id, b);
  if (!r) return json({ error: 'Invalid request' }, 400);
  return json({ ok: true, ...r });
}

// ---------------------------------------------------------------- the app's calls

async function sync(req: Request, env: Env): Promise<Response> {
  const b = await body(req, MAX_SYNC);
  if (b instanceof Response) return b;
  const who = await appFails(b, env, true);
  if (who instanceof Response) return who;
  const version = ver(b.version);
  if (!version) return json({ error: 'Invalid request' }, 400);
  const id = b.id as string;
  const db = env.DB;
  const cf = (req as unknown as { cf?: { city?: string; country?: string } }).cf || {};
  let history: { v: string; at: string }[] = [];
  try {
    history = who ? JSON.parse(who.history) : [];
  } catch {
    history = [];
  }
  if (!who || who.version !== version) history = [...history, { v: version, at: new Date().toISOString() }].slice(-30);
  // the state is kept from the last sync that carried one
  let state = '';
  try {
    state = b.state && typeof b.state === 'object' && !Array.isArray(b.state) ? JSON.stringify(b.state) : '';
  } catch {
    state = '';
  }
  state = state ? scrub(state).slice(0, 60_000) : '';
  if (state && !state.endsWith('}')) state = '';
  const keySha = await sha256Hex(b.key as string);
  const stmts: D1PreparedStatement[] = [
    db.prepare(
      `INSERT INTO installs (id, key_sha, version, computer, win_user, os, studio, city, country, opened_at, history, syncs, state)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
       ON CONFLICT(id) DO UPDATE SET version = excluded.version, computer = excluded.computer, win_user = excluded.win_user,
         os = excluded.os, studio = excluded.studio, city = excluded.city, country = excluded.country,
         opened_at = excluded.opened_at, history = excluded.history, syncs = syncs + 1,
         state = CASE WHEN excluded.state = '' THEN installs.state ELSE excluded.state END,
         last_seen = datetime('now')`,
    ).bind(id, keySha, version, line(b.computer), line(b.user), line(b.os), line(b.studio, 120), line(cf.city), line(cf.country, 4),
      line(b.opened, 30), JSON.stringify(history), state || (who ? '' : '{}')),
  ];
  let top = 0;
  const events = (Array.isArray(b.events) ? b.events : []).slice(0, 400);
  for (const e of events) {
    if (!e || typeof e !== 'object') continue;
    const x = e as Record<string, unknown>;
    const seq = Number(x.seq);
    if (!Number.isSafeInteger(seq) || seq <= 0) continue;
    top = Math.max(top, seq);
    stmts.push(db.prepare(`INSERT OR IGNORE INTO events (install_id, seq, at, kind, text, bill, who) VALUES (?, ?, ?, ?, ?, ?, ?)`)
      .bind(id, seq, line(x.t, 30), line(x.kind, 30), line(x.text, 400), line(x.bill, 30), line(x.who, 60)));
  }
  if (top) stmts.push(db.prepare(`UPDATE installs SET last_seq = MAX(last_seq, ?) WHERE id = ?`).bind(top, id));
  for (const e of (Array.isArray(b.errors) ? b.errors : []).slice(0, 100)) {
    const x = (e && typeof e === 'object' ? e : { text: e }) as Record<string, unknown>;
    const text = cut(x.text, 2500).trim();
    if (text) stmts.push(db.prepare(`INSERT INTO errors (install_id, at, version, text) VALUES (?, ?, ?, ?)`).bind(id, line(x.t, 30), version, text));
  }
  for (const a of (Array.isArray(b.acks) ? b.acks : []).slice(0, 20)) {
    if (!a || typeof a !== 'object') continue;
    const x = a as Record<string, unknown>;
    const st = ['started', 'done', 'failed', 'waiting-idle'].includes(String(x.status)) ? String(x.status) : '';
    if (!st || !Number.isSafeInteger(Number(x.cmd))) continue;
    stmts.push(db.prepare(`UPDATE commands SET status = ?, detail = ?, updated = datetime('now') WHERE id = ? AND install_id = ? AND status NOT IN ('done', 'failed', 'cancelled')`)
      .bind(st, line(x.detail, 600), Number(x.cmd), id));
  }
  await withTables(db, () => db.batch(stmts));
  // commands waiting for this install: handed out once ("sent"); the app answers started, done or failed
  const cmds = await db.prepare(`SELECT id, kind, made FROM commands WHERE install_id = ? AND status = 'waiting' ORDER BY id`).bind(id).all<{ id: number; kind: string; made: string }>();
  if (cmds.results.length) {
    await db.batch(cmds.results.map((c) => db.prepare(`UPDATE commands SET status = 'sent', updated = datetime('now') WHERE id = ?`).bind(c.id)));
  }
  // a new install: commands made for "all" before it ever reported are not for it; the owner's switch starts on
  const auto = who ? who.auto : 1;
  if (Math.random() < 0.02) await tidy(db);
  const f = await feed(env).catch(() => null);
  const chat = await chatSwap(db, id, b);
  return json({ ok: true, got: top, commands: cmds.results, auto: !!auto, latest: f ? latestOf(f) : null, ...(chat || {}) });
}

async function tidy(db: D1Database) {
  await db.batch([
    db.prepare(`DELETE FROM events WHERE got < datetime('now', ?)`).bind(`-${KEEP_EVENTS_DAYS} days`),
    db.prepare(`DELETE FROM errors WHERE got < datetime('now', ?)`).bind(`-${KEEP_ERRORS_DAYS} days`),
    db.prepare(`DELETE FROM commands WHERE updated < datetime('now', '-90 days')`),
    db.prepare(`DELETE FROM messages WHERE got < datetime('now', ?)`).bind(`-${KEEP_CHAT_DAYS} days`),
  ]);
}

async function update(req: Request, env: Env): Promise<Response> {
  const b = await body(req, 4000);
  if (b instanceof Response) return b;
  const who = await appFails(b, env, false);
  if (who instanceof Response) return who;
  const f = await feed(env, b.fresh === true);
  const rel = f.release;
  if (!rel || !rel.asset || !rel.version) return json({ ok: false, error: f.error || 'no release yet', latest: null });
  const have = ver(b.version);
  const out = { ok: true, latest: latestOf(f), tag: rel.tag, asset: rel.asset, newer: have ? newer(rel.version, have) : true, url: '' };
  if (b.download !== true) return json(out);
  // a fresh address for the installer: GitHub hands out a signed link to its file store, good for a few minutes
  const r = await gh(env, `/repos/${env.GITHUB_REPO || REPO}/releases/assets/${rel.asset.id}`, { headers: { accept: 'application/octet-stream' }, redirect: 'manual' });
  const loc = r.headers.get('location');
  if (r.status >= 300 && r.status < 400 && loc) return json({ ...out, url: loc });
  return json({ ok: false, error: `GitHub did not give the installer (${r.status})`, latest: out.latest });
}

async function logsUp(req: Request, env: Env): Promise<Response> {
  const b = await body(req, MAX_LOGS);
  if (b instanceof Response) return b;
  const who = await appFails(b, env, false);
  if (who instanceof Response) return who;
  const text = cut(b.text, MAX_LOGS);
  const db = env.DB;
  await db.batch([
    db.prepare(`INSERT INTO uploads (install_id, version, size, body) VALUES (?, ?, ?, ?)`).bind(who!.id, ver(b.version), text.length, text),
    db.prepare(`DELETE FROM uploads WHERE install_id = ? AND id NOT IN (SELECT id FROM uploads WHERE install_id = ? ORDER BY id DESC LIMIT ?)`).bind(who!.id, who!.id, KEEP_UPLOADS),
  ]);
  return json({ ok: true });
}

// ---------------------------------------------------------------- the owner's page

async function admin(req: Request, env: Env, path: string): Promise<Response> {
  const no = await passFails(req, env);
  if (no) return no;
  const db = env.DB;
  const url = new URL(req.url);
  const idq = url.searchParams.get('id') || '';
  const before = Number(url.searchParams.get('before') || 0) || 0;
  const get = req.method === 'GET';

  if (path === '/api/admin/installs' && get) {
    const [rows, today, errs, cmds, unread] = await withTables(db, () =>
      Promise.all([
        db.prepare(`SELECT id, version, computer, win_user, os, studio, label, city, country, opened_at, first_seen, last_seen, history, syncs, auto, state, last_seq FROM installs ORDER BY last_seen DESC LIMIT 300`).all(),
        db.prepare(`SELECT install_id, COUNT(*) AS n, MAX(got) AS last FROM events WHERE got >= datetime('now', '-1 day') GROUP BY install_id`).all(),
        db.prepare(`SELECT install_id, COUNT(*) AS n, MAX(got) AS last FROM errors WHERE got >= datetime('now', '-1 day') GROUP BY install_id`).all(),
        db.prepare(`SELECT id, install_id, kind, made, status, detail, updated FROM commands WHERE status NOT IN ('done', 'failed', 'cancelled') OR updated >= datetime('now', '-1 day') ORDER BY id DESC LIMIT 400`).all(),
        db.prepare(`SELECT m.install_id, COUNT(*) AS n, SUM(m.kind = 'issue') AS issues,
                      (SELECT text FROM messages l WHERE l.install_id = m.install_id AND l.side = 'studio' AND l.read_owner = 0 ORDER BY l.id DESC LIMIT 1) AS last,
                      (SELECT role FROM messages l WHERE l.install_id = m.install_id AND l.side = 'studio' AND l.read_owner = 0 ORDER BY l.id DESC LIMIT 1) AS last_role,
                      (SELECT who FROM messages l WHERE l.install_id = m.install_id AND l.side = 'studio' AND l.read_owner = 0 ORDER BY l.id DESC LIMIT 1) AS last_who
                    FROM messages m WHERE m.side = 'studio' AND m.read_owner = 0 GROUP BY m.install_id`).all(),
      ]),
    );
    const by = (r: { results: Record<string, unknown>[] }) => new Map(r.results.map((x) => [String(x.install_id), x]));
    const ev = by(today), er = by(errs), un = by(unread);
    const cm = new Map<string, unknown[]>();
    for (const c of cmds.results) {
      const k = String(c.install_id);
      if (!cm.has(k)) cm.set(k, []);
      cm.get(k)!.push(c);
    }
    const f = await feed(env).catch(() => null);
    return json({
      now: new Date().toISOString(), release: f,
      installs: rows.results.map((r) => {
        let state: unknown = {};
        try {
          state = JSON.parse(String(r.state));
        } catch {
          state = {};
        }
        return { ...r, state, day: { events: ev.get(String(r.id)) || null, errors: er.get(String(r.id)) || null }, commands: cm.get(String(r.id)) || [],
          chat: un.get(String(r.id)) || null };
      }),
    });
  }
  if (path === '/api/admin/events' && get) {
    if (!isId(idq)) return json({ error: 'id must be an install id' }, 400);
    const kind = (url.searchParams.get('kind') || '').slice(0, 30);
    const rows = await withTables(db, () =>
      db.prepare(`SELECT id, seq, at, got, kind, text, bill, who FROM events WHERE install_id = ? AND (? = 0 OR id < ?) AND (? = '' OR kind = ?) ORDER BY id DESC LIMIT 200`)
        .bind(idq, before, before, kind, kind).all(),
    );
    return json({ events: rows.results });
  }
  if (path === '/api/admin/errors' && get) {
    if (!isId(idq)) return json({ error: 'id must be an install id' }, 400);
    const rows = await withTables(db, () =>
      db.prepare(`SELECT id, at, got, version, text FROM errors WHERE install_id = ? AND (? = 0 OR id < ?) ORDER BY id DESC LIMIT 100`).bind(idq, before, before).all(),
    );
    return json({ errors: rows.results });
  }
  if (path === '/api/admin/uploads' && get) {
    if (!isId(idq)) return json({ error: 'id must be an install id' }, 400);
    const n = Number(url.searchParams.get('n') || 0);
    if (n) {
      const one = await withTables(db, () => db.prepare(`SELECT id, at, version, size, body FROM uploads WHERE install_id = ? AND id = ?`).bind(idq, n).first());
      return one ? json({ upload: one }) : json({ error: 'Not found' }, 404);
    }
    const rows = await withTables(db, () => db.prepare(`SELECT id, at, version, size FROM uploads WHERE install_id = ? ORDER BY id DESC`).bind(idq).all());
    return json({ uploads: rows.results });
  }
  if (path === '/api/admin/commands' && get) {
    if (!isId(idq)) return json({ error: 'id must be an install id' }, 400);
    const rows = await withTables(db, () => db.prepare(`SELECT id, kind, made, status, detail, updated FROM commands WHERE install_id = ? ORDER BY id DESC LIMIT 100`).bind(idq).all());
    return json({ commands: rows.results });
  }
  if (path === '/api/admin/chat' && get) {
    if (!isId(idq)) return json({ error: 'id must be an install id' }, 400);
    const before2 = before;
    const [rows, st] = await withTables(db, () => Promise.all([
      db.prepare(`SELECT id, side, role, who, to_agent, kind, text, at, got, delivered, seen, reply_to FROM messages
                  WHERE install_id = ? AND (? = 0 OR id < ?) ORDER BY id DESC LIMIT 200`).bind(idq, before2, before2).all(),
      db.prepare(`SELECT agent_busy, busy_at, (busy_at >= datetime('now', '-5 minutes')) AS busy_recent FROM chat_state WHERE install_id = ?`).bind(idq)
        .first<{ agent_busy: number; busy_at: string; busy_recent: number }>(),
    ]));
    // the owner is looking: the studio's messages are read, and the app swaps every few seconds (chatSwap's hot)
    await db.batch([
      db.prepare(`UPDATE messages SET read_owner = 1 WHERE install_id = ? AND side = 'studio' AND read_owner = 0`).bind(idq),
      db.prepare(`INSERT INTO chat_state (install_id, owner_open) VALUES (?, datetime('now')) ON CONFLICT(install_id) DO UPDATE SET owner_open = excluded.owner_open`).bind(idq),
    ]);
    return json({ messages: rows.results.reverse(), more: rows.results.length === 200, agent_busy: !!(st && st.agent_busy && st.busy_recent) });
  }
  if (path === '/api/admin/chat' && req.method === 'POST') {
    const cb = await body(req, 20_000);
    if (cb instanceof Response) return cb;
    if (!isId(cb.id)) return json({ error: 'id must be an install id' }, 400);
    const text = msgText(cb.text, false);
    if (!text) return json({ error: 'Write a message first' }, 400);
    const known = await withTables(db, () => db.prepare(`SELECT id FROM installs WHERE id = ?`).bind(cb.id).first<{ id: string }>());
    if (!known) return json({ error: 'No such install' }, 404);
    const uid = crypto.randomUUID().replace(/-/g, '');
    await db.batch([
      db.prepare(`INSERT INTO messages (install_id, uid, side, role, who, to_agent, text, read_owner) VALUES (?, ?, 'owner', 'owner', ?, ?, ?, 1)`)
        .bind(cb.id, uid, line(cb.name, 60) || 'Red Dot', cb.to === 'staff' ? 0 : 1, text),
      db.prepare(`INSERT INTO chat_state (install_id, owner_open) VALUES (?, datetime('now')) ON CONFLICT(install_id) DO UPDATE SET owner_open = excluded.owner_open`).bind(cb.id),
    ]);
    return json({ ok: true, uid });
  }
  if (path === '/api/admin/release' && get) {
    return json({ release: await feed(env, url.searchParams.get('fresh') === '1') });
  }
  const b = await body(req, 4000);
  if (b instanceof Response) return b;
  if (path === '/api/admin/command') {
    const kind = String(b.kind || '');
    if (!KINDS.includes(kind)) return json({ error: `kind must be one of ${KINDS.join(', ')}` }, 400);
    let ids: string[] = [];
    if (b.id === 'all') {
      const r = await withTables(db, () => db.prepare(`SELECT id FROM installs WHERE last_seen >= datetime('now', '-30 days')`).all<{ id: string }>());
      ids = r.results.map((x) => x.id);
    } else if (isId(b.id)) {
      const r = await withTables(db, () => db.prepare(`SELECT id FROM installs WHERE id = ?`).bind(b.id).first<{ id: string }>());
      if (!r) return json({ error: 'No such install' }, 404);
      ids = [r.id];
    } else return json({ error: 'id must be an install id or all' }, 400);
    if (!ids.length) return json({ ok: true, made: 0 });
    // the same command still waiting for that install is not made twice
    const made = await db.batch(ids.map((i) =>
      db.prepare(`INSERT INTO commands (install_id, kind) SELECT ?, ? WHERE NOT EXISTS (SELECT 1 FROM commands WHERE install_id = ? AND kind = ? AND status IN ('waiting', 'sent', 'started', 'waiting-idle'))`).bind(i, kind, i, kind),
    ));
    return json({ ok: true, made: made.reduce((n, r) => n + (r.meta.changes || 0), 0) });
  }
  if (path === '/api/admin/cancel') {
    const n = Number(b.cmd);
    if (!Number.isSafeInteger(n)) return json({ error: 'cmd must be a command number' }, 400);
    const r = await withTables(db, () => db.prepare(`UPDATE commands SET status = 'cancelled', updated = datetime('now') WHERE id = ? AND status IN ('waiting', 'sent', 'started', 'waiting-idle')`).bind(n).run());
    return json({ ok: true, changed: r.meta.changes || 0 });
  }
  if (path === '/api/admin/auto' || path === '/api/admin/label' || path === '/api/admin/forget') {
    if (!isId(b.id)) return json({ error: 'id must be an install id' }, 400);
    if (path === '/api/admin/auto') await withTables(db, () => db.prepare(`UPDATE installs SET auto = ? WHERE id = ?`).bind(b.on ? 1 : 0, b.id).run());
    if (path === '/api/admin/label') await withTables(db, () => db.prepare(`UPDATE installs SET label = ? WHERE id = ?`).bind(line(b.label, 80), b.id).run());
    if (path === '/api/admin/forget') {
      await withTables(db, () => db.batch(['installs', 'events', 'errors', 'commands', 'uploads', 'messages', 'chat_state'].map((t) =>
        db.prepare(`DELETE FROM ${t} WHERE ${t === 'installs' ? 'id' : 'install_id'} = ?`).bind(b.id))));
    }
    return json({ ok: true });
  }
  return json({ error: 'Not found' }, 404);
}

export default {
  async fetch(req: Request, env: Env): Promise<Response> {
    const path = new URL(req.url).pathname;
    try {
      if (path === '/api/sync') return await sync(req, env);
      if (path === '/api/update') return await update(req, env);
      if (path === '/api/logs') return await logsUp(req, env);
      if (path === '/api/chat') return await chatCall(req, env);
      if (path.startsWith('/api/admin/')) return await admin(req, env, path);
    } catch (err) {
      console.log('tracker error', String(err).slice(0, 300));
      return json({ error: 'Something went wrong' }, 500);
    }
    if (path.startsWith('/api/')) return json({ error: 'Not found' }, 404);
    return env.ASSETS.fetch(req);
  },
} satisfies ExportedHandler<Env>;
