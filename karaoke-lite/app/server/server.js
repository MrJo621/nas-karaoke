#!/usr/bin/env node
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { URL } = require('node:url');
const { DatabaseSync } = require('node:sqlite');

const PORT = Number(process.env.PORT || 18081);
const DATA_DIR = process.env.DATA_DIR || path.join(process.cwd(), 'data');
const DB_PATH = path.join(DATA_DIR, 'karaoke-lite.db');
const PUBLIC_DIR = path.join(__dirname, 'public');
const DEFAULT_MEDIA_DIR = process.env.MEDIA_DIR || '/media';
const ALLOW_REGISTER = String(process.env.ALLOW_REGISTER || 'true').toLowerCase() === 'true';
const SCAN_ON_STARTUP = String(process.env.SCAN_ON_STARTUP || 'true').toLowerCase() === 'true';
const TOKEN_TTL_HOURS = Number(process.env.TOKEN_TTL_HOURS || 720);
const GATEWAY_PREFIX = normalizePrefix(process.env.GATEWAY_PREFIX || '');
const SOCKET_PATH = process.env.SOCKET_PATH || '';

const VIDEO_EXTS = new Set(['.mp4', '.mkv', '.mov', '.avi', '.webm', '.m4v']);
const AUDIO_EXTS = new Set(['.mp3', '.wav', '.flac', '.m4a', '.aac', '.ogg']);
const TYPE_ALIASES = new Map([
  ['mv', 'video_path'], ['video', 'video_path'], ['视频', 'video_path'],
  ['伴奏', 'accompaniment_path'], ['accompaniment', 'accompaniment_path'], ['acc', 'accompaniment_path'], ['instrumental', 'accompaniment_path'],
  ['人声', 'vocals_path'], ['vocal', 'vocals_path'], ['vocals', 'vocals_path']
]);

fs.mkdirSync(DATA_DIR, { recursive: true });
const db = new DatabaseSync(DB_PATH);
const SECRET = loadSecret();

function now() {
  const d = new Date();
  const pad = v => String(v).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function normalizePrefix(prefix) {
  const value = String(prefix || '').trim();
  if (!value || value === '/') return '';
  return value.startsWith('/') ? value.replace(/\/+$/, '') : `/${value.replace(/\/+$/, '')}`;
}

function stripGatewayPrefix(pathname) {
  if (!GATEWAY_PREFIX) return pathname;
  if (pathname === GATEWAY_PREFIX) return '/';
  if (pathname.startsWith(`${GATEWAY_PREFIX}/`)) return pathname.slice(GATEWAY_PREFIX.length) || '/';
  return pathname;
}

function publicPath(localPath) {
  if (!localPath.startsWith('/')) localPath = `/${localPath}`;
  return `${GATEWAY_PREFIX}${localPath}`;
}

function loadSecret() {
  const file = path.join(DATA_DIR, '.token-secret');
  if (!fs.existsSync(file)) fs.writeFileSync(file, crypto.randomBytes(32).toString('hex'));
  return fs.readFileSync(file, 'utf8').trim();
}

function initDb() {
  db.exec(`
    CREATE TABLE IF NOT EXISTS users (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      username TEXT NOT NULL UNIQUE,
      password_hash TEXT NOT NULL,
      role TEXT NOT NULL DEFAULT 'USER',
      enabled INTEGER NOT NULL DEFAULT 1,
      create_time TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS settings (
      key TEXT PRIMARY KEY,
      value TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS songs (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      file_key TEXT NOT NULL UNIQUE,
      song_title TEXT NOT NULL,
      singer_name TEXT NOT NULL,
      video_path TEXT,
      source_video_path TEXT,
      accompaniment_path TEXT,
      vocals_path TEXT,
      status INTEGER NOT NULL DEFAULT 0,
      create_time TEXT NOT NULL,
      update_time TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS song_queue (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      device_id TEXT NOT NULL DEFAULT '',
      song_id INTEGER NOT NULL,
      user_id INTEGER NOT NULL DEFAULT 0,
      sort_no INTEGER NOT NULL DEFAULT 0,
      create_time TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS song_play_log (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      device_id TEXT NOT NULL DEFAULT '',
      song_id INTEGER NOT NULL,
      user_id INTEGER NOT NULL DEFAULT 0,
      create_time TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS client_heartbeat (
      device_id TEXT PRIMARY KEY,
      last_seen TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS scan_log (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      media_dir TEXT NOT NULL,
      total_count INTEGER NOT NULL,
      success_count INTEGER NOT NULL,
      fail_count INTEGER NOT NULL,
      message TEXT,
      create_time TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_songs_title ON songs(song_title);
    CREATE INDEX IF NOT EXISTS idx_songs_singer ON songs(singer_name);
    CREATE INDEX IF NOT EXISTS idx_queue_device ON song_queue(device_id, sort_no);
    CREATE INDEX IF NOT EXISTS idx_play_user ON song_play_log(user_id, create_time);
    CREATE INDEX IF NOT EXISTS idx_play_song ON song_play_log(song_id, create_time);
  `);
  db.prepare('INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)').run('media_dir', DEFAULT_MEDIA_DIR);
  const count = db.prepare('SELECT COUNT(1) count FROM users').get().count;
  if (count === 0) {
    db.prepare('INSERT INTO users(username,password_hash,role,enabled,create_time) VALUES(?,?,?,?,?)')
      .run('admin', hashPassword('admin123'), 'ADMIN', 1, now());
  }
}

function hashPassword(password, salt = crypto.randomBytes(16).toString('hex')) {
  const hash = crypto.pbkdf2Sync(String(password), salt, 120000, 32, 'sha256').toString('base64');
  return `pbkdf2$${salt}$${hash}`;
}

function verifyPassword(password, hashed) {
  const parts = String(hashed || '').split('$');
  if (parts.length !== 3 || parts[0] !== 'pbkdf2') return false;
  return crypto.timingSafeEqual(Buffer.from(hashPassword(password, parts[1])), Buffer.from(hashed));
}

function base64url(input) {
  return Buffer.from(input).toString('base64url');
}

function createToken(user) {
  const payload = {
    id: user.id,
    username: user.username,
    role: user.role,
    exp: Math.floor(Date.now() / 1000) + TOKEN_TTL_HOURS * 3600
  };
  const raw = base64url(JSON.stringify(payload));
  const sig = crypto.createHmac('sha256', SECRET).update(raw).digest('hex');
  return `${raw}.${sig}`;
}

function parseToken(header) {
  let token = String(header || '');
  if (token.startsWith('Bearer ')) token = token.slice(7).trim();
  const [raw, sig] = token.split('.');
  if (!raw || !sig) return null;
  const expected = crypto.createHmac('sha256', SECRET).update(raw).digest('hex');
  if (!crypto.timingSafeEqual(Buffer.from(sig), Buffer.from(expected))) return null;
  const payload = JSON.parse(Buffer.from(raw, 'base64url').toString('utf8'));
  if (Number(payload.exp || 0) < Math.floor(Date.now() / 1000)) return null;
  return payload;
}

function currentUser(req) {
  const payload = parseToken(req.headers.authorization);
  if (!payload) return null;
  return db.prepare('SELECT id,username,role,enabled FROM users WHERE id=? AND enabled=1').get(payload.id) || null;
}

function setting(key, fallback = '') {
  const row = db.prepare('SELECT value FROM settings WHERE key=?').get(key);
  return row ? row.value : fallback;
}

function saveSetting(key, value) {
  db.prepare('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value').run(key, value);
}

function ok(data, msg = '操作成功', extra = {}) {
  const body = { code: 200, msg, ...extra };
  if (data !== undefined) body.data = data;
  return body;
}

function fail(msg = '操作失败', code = 500) {
  return { code, msg };
}

function sendJson(res, body, status = 200) {
  const raw = Buffer.from(JSON.stringify(body));
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': raw.length,
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Headers': 'Authorization, Content-Type',
    'Access-Control-Allow-Methods': 'GET, POST, OPTIONS'
  });
  res.end(raw);
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    req.on('data', chunk => chunks.push(chunk));
    req.on('end', () => {
      if (!chunks.length) return resolve({});
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString('utf8')));
      } catch (err) {
        reject(new Error('请求 JSON 格式错误'));
      }
    });
    req.on('error', reject);
  });
}

function mime(file) {
  const ext = path.extname(file).toLowerCase();
  return {
    '.html': 'text/html; charset=utf-8',
    '.js': 'application/javascript; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.svg': 'image/svg+xml',
    '.mp4': 'video/mp4',
    '.mkv': 'video/x-matroska',
    '.mp3': 'audio/mpeg',
    '.wav': 'audio/wav',
    '.flac': 'audio/flac',
    '.m4a': 'audio/mp4'
  }[ext] || 'application/octet-stream';
}

function staticFile(res, file) {
  if (!fs.existsSync(file) || !fs.statSync(file).isFile()) return sendJson(res, fail('文件不存在', 404), 404);
  const body = fs.readFileSync(file);
  res.writeHead(200, { 'Content-Type': mime(file), 'Content-Length': body.length });
  res.end(body);
}

function songToApi(row) {
  if (!row) return null;
  return {
    id: row.id,
    songTitle: row.song_title,
    title: row.song_title,
    singerName: row.singer_name,
    singerNames: row.singer_name,
    videoPath: row.video_path ? publicPath(`/media/${row.id}/mv`) : '',
    sourceVideoPath: row.video_path ? publicPath(`/media/${row.id}/mv`) : '',
    accompanimentPath: row.accompaniment_path ? publicPath(`/media/${row.id}/accompaniment`) : '',
    vocalsPath: row.vocals_path ? publicPath(`/media/${row.id}/vocals`) : '',
    status: row.status
  };
}

function parseMediaFile(file) {
  const ext = path.extname(file).toLowerCase();
  if (!VIDEO_EXTS.has(ext) && !AUDIO_EXTS.has(ext)) return null;
  const stem = path.basename(file, ext);
  const parts = stem.split('-');
  if (parts.length < 3) return null;
  const kind = parts.pop().trim();
  const singer = parts.pop().trim();
  const title = parts.join('-').trim();
  const column = TYPE_ALIASES.get(kind.toLowerCase()) || TYPE_ALIASES.get(kind);
  if (!title || !singer || !column) return null;
  if (column === 'video_path' && !VIDEO_EXTS.has(ext)) return null;
  if (column !== 'video_path' && !AUDIO_EXTS.has(ext)) return null;
  return { title, singer, column };
}

function walk(dir, files = []) {
  for (const name of fs.readdirSync(dir)) {
    const file = path.join(dir, name);
    const stat = fs.statSync(file);
    if (stat.isDirectory()) walk(file, files);
    else if (stat.isFile()) files.push(file);
  }
  return files;
}

function scanMedia(mediaDir) {
  if (!fs.existsSync(mediaDir)) {
    const message = `媒体目录不存在: ${mediaDir}`;
    db.prepare('INSERT INTO scan_log(media_dir,total_count,success_count,fail_count,message,create_time) VALUES(?,?,?,?,?,?)')
      .run(mediaDir, 0, 0, 1, message, now());
    return { total: 0, success: 0, fail: 1, message };
  }
  const groups = new Map();
  let total = 0;
  let skipped = 0;
  for (const file of walk(mediaDir)) {
    const parsed = parseMediaFile(file);
    if (!parsed) {
      skipped += 1;
      continue;
    }
    total += 1;
    const fileKey = `${parsed.title}-${parsed.singer}`;
    if (!groups.has(fileKey)) {
      groups.set(fileKey, {
        file_key: fileKey,
        song_title: parsed.title,
        singer_name: parsed.singer,
        video_path: null,
        source_video_path: null,
        accompaniment_path: null,
        vocals_path: null
      });
    }
    const item = groups.get(fileKey);
    item[parsed.column] = file;
    if (parsed.column === 'video_path') item.source_video_path = file;
  }
  let success = 0;
  const stmt = db.prepare(`
    INSERT INTO songs(file_key,song_title,singer_name,video_path,source_video_path,accompaniment_path,vocals_path,status,create_time,update_time)
    VALUES(?,?,?,?,?,?,?,?,?,?)
    ON CONFLICT(file_key) DO UPDATE SET
      song_title=excluded.song_title,
      singer_name=excluded.singer_name,
      video_path=excluded.video_path,
      source_video_path=excluded.source_video_path,
      accompaniment_path=excluded.accompaniment_path,
      vocals_path=excluded.vocals_path,
      status=excluded.status,
      update_time=excluded.update_time
  `);
  db.exec('BEGIN');
  try {
    for (const item of groups.values()) {
      const complete = item.video_path && item.accompaniment_path && item.vocals_path;
      if (complete) success += 1;
      stmt.run(item.file_key, item.song_title, item.singer_name, item.video_path, item.source_video_path, item.accompaniment_path, item.vocals_path, complete ? 1 : 0, now(), now());
    }
    db.exec('COMMIT');
  } catch (err) {
    db.exec('ROLLBACK');
    throw err;
  }
  const failCount = Math.max(0, groups.size - success);
  const message = `扫描文件 ${total} 个，识别歌曲 ${groups.size} 首，完整 ${success} 首，缺文件 ${failCount} 首，跳过 ${skipped} 个`;
  db.prepare('INSERT INTO scan_log(media_dir,total_count,success_count,fail_count,message,create_time) VALUES(?,?,?,?,?,?)')
    .run(mediaDir, total, success, failCount, message, now());
  return { total, success, fail: failCount, message };
}

function requireAdmin(user) {
  if (!user || user.role !== 'ADMIN') throw new Error('需要管理员权限');
}

async function handle(req, res) {
  if (req.method === 'OPTIONS') return sendJson(res, {}, 204);
  const url = new URL(req.url, `http://${req.headers.host || 'localhost'}`);
  const route = stripGatewayPrefix(decodeURIComponent(url.pathname));
  try {
    if (route === '/' || route === '/index.html') return staticFile(res, path.join(PUBLIC_DIR, 'index.html'));
    if (route.startsWith('/static/')) return staticFile(res, path.join(PUBLIC_DIR, route.slice('/static/'.length)));
    if (route === '/captchaImage') return sendJson(res, { code: 200, captchaEnabled: false, uuid: '', img: '' });
    if (route === '/login' && req.method === 'POST') return login(req, res);
    if (route === '/register' && req.method === 'POST') return register(req, res);
    if (route.startsWith('/media/')) return media(req, res, route);

    const user = currentUser(req);
    if (!user) return sendJson(res, fail('认证失败，无法访问系统资源', 401), 401);

    if (route === '/karaoke/client/mv/list') return clientMvList(res, url.searchParams, user);
    if (route === '/karaoke/client/song/list') return clientQueue(res, url.searchParams);
    if (route === '/karaoke/client/song/add') return clientAdd(res, url.searchParams, user);
    if (route === '/karaoke/client/song/remove') return clientRemove(res, url.searchParams);
    if (route === '/karaoke/client/song/top') return clientTop(res, url.searchParams);
    if (route === '/karaoke/client/song/cut') return clientCut(res, url.searchParams);
    if (route === '/karaoke/client/heartbeat') return clientHeartbeat(res, url.searchParams);

    if (route === '/api/me') return sendJson(res, ok({ id: user.id, username: user.username, role: user.role }));
    if (route === '/api/stats') return apiStats(res);
    if (route === '/api/songs') return apiSongs(res, url.searchParams);
    if (route === '/api/logs') return apiLogs(res);
    if (route === '/api/settings') return apiSettings(req, res, user);
    if (route === '/api/scan' && req.method === 'POST') return apiScan(res, user);
    if (route === '/api/users') return apiUsers(res, user);
    if (route === '/api/users/create' && req.method === 'POST') return apiUserCreate(req, res, user);

    return sendJson(res, fail('接口不存在', 404), 404);
  } catch (err) {
    return sendJson(res, fail(err.message || '服务异常', 500), 500);
  }
}

async function login(req, res) {
  const body = await readBody(req);
  const user = db.prepare('SELECT * FROM users WHERE username=? AND enabled=1').get(String(body.username || '').trim());
  if (!user || !verifyPassword(String(body.password || ''), user.password_hash)) return sendJson(res, fail('用户名或密码错误', 500));
  return sendJson(res, { code: 200, msg: '登录成功', token: createToken(user) });
}

async function register(req, res) {
  if (!ALLOW_REGISTER) return sendJson(res, fail('系统未开放注册', 500));
  const body = await readBody(req);
  const username = String(body.username || '').trim();
  const password = String(body.password || '');
  if (username.length < 3 || password.length < 6) return sendJson(res, fail('用户名至少3位，密码至少6位', 500));
  try {
    db.prepare('INSERT INTO users(username,password_hash,role,enabled,create_time) VALUES(?,?,?,?,?)').run(username, hashPassword(password), 'USER', 1, now());
    return sendJson(res, ok(undefined, '注册成功'));
  } catch (_) {
    return sendJson(res, fail('用户名已存在', 500));
  }
}

function clientMvList(res, params, user) {
  const search = String(params.get('searchQuery') || '').trim();
  const scope = String(params.get('scope') || '').trim().toLowerCase();
  const page = Math.max(1, Number(params.get('pageNum') || 1));
  const size = Math.min(100, Math.max(1, Number(params.get('pageSize') || 30)));
  const offset = (page - 1) * size;
  let rows;
  let total;
  if (scope === 'hot') {
    rows = db.prepare(`
      SELECT songs.*, COUNT(song_play_log.id) play_count FROM songs
      LEFT JOIN song_play_log ON song_play_log.song_id=songs.id
      WHERE songs.status=1 GROUP BY songs.id ORDER BY play_count DESC, songs.id DESC LIMIT ? OFFSET ?
    `).all(size, offset);
    total = db.prepare('SELECT COUNT(1) count FROM songs WHERE status=1').get().count;
  } else if (scope === 'frequent') {
    rows = db.prepare(`
      SELECT songs.*, COUNT(song_play_log.id) play_count FROM songs
      JOIN song_play_log ON song_play_log.song_id=songs.id
      WHERE songs.status=1 AND song_play_log.user_id=?
      GROUP BY songs.id ORDER BY play_count DESC, MAX(song_play_log.create_time) DESC LIMIT ? OFFSET ?
    `).all(user.id, size, offset);
    total = db.prepare(`
      SELECT COUNT(1) count FROM (
        SELECT songs.id FROM songs JOIN song_play_log ON song_play_log.song_id=songs.id
        WHERE songs.status=1 AND song_play_log.user_id=? GROUP BY songs.id
      )
    `).get(user.id).count;
  } else {
    const where = search ? 'WHERE status=1 AND (song_title LIKE ? OR singer_name LIKE ?)' : 'WHERE status=1';
    const values = search ? [`%${search}%`, `%${search}%`] : [];
    rows = db.prepare(`SELECT * FROM songs ${where} ORDER BY id DESC LIMIT ? OFFSET ?`).all(...values, size, offset);
    total = db.prepare(`SELECT COUNT(1) count FROM songs ${where}`).get(...values).count;
  }
  return sendJson(res, { code: 200, msg: '查询成功', rows: rows.map(songToApi), total });
}

function clientQueue(res, params) {
  const deviceId = String(params.get('deviceId') || '').trim();
  const rows = db.prepare(`
    SELECT songs.* FROM song_queue JOIN songs ON songs.id=song_queue.song_id
    WHERE song_queue.device_id=? ORDER BY song_queue.sort_no ASC, song_queue.id ASC
  `).all(deviceId).map(songToApi);
  return sendJson(res, ok(rows));
}

function clientAdd(res, params, user) {
  const songId = Number(params.get('songId') || 0);
  const deviceId = String(params.get('deviceId') || '').trim();
  const song = db.prepare('SELECT id FROM songs WHERE id=? AND status=1').get(songId);
  if (!song) return sendJson(res, fail('歌曲不存在或文件不完整', 500));
  const maxSort = db.prepare('SELECT COALESCE(MAX(sort_no),0) sort_no FROM song_queue WHERE device_id=?').get(deviceId).sort_no;
  db.prepare('INSERT INTO song_queue(device_id,song_id,user_id,sort_no,create_time) VALUES(?,?,?,?,?)').run(deviceId, songId, user.id, maxSort + 1, now());
  db.prepare('INSERT INTO song_play_log(device_id,song_id,user_id,create_time) VALUES(?,?,?,?)').run(deviceId, songId, user.id, now());
  return sendJson(res, ok(undefined, '添加成功'));
}

function clientRemove(res, params) {
  const songId = Number(params.get('songId') || 0);
  const deviceId = String(params.get('deviceId') || '').trim();
  const row = db.prepare('SELECT id FROM song_queue WHERE device_id=? AND song_id=? ORDER BY sort_no ASC, id ASC LIMIT 1').get(deviceId, songId);
  if (!row) return sendJson(res, fail('删除失败', 500));
  db.prepare('DELETE FROM song_queue WHERE id=?').run(row.id);
  return sendJson(res, ok(undefined, '删除成功'));
}

function clientTop(res, params) {
  const songId = Number(params.get('songId') || 0);
  const deviceId = String(params.get('deviceId') || '').trim();
  const row = db.prepare('SELECT id FROM song_queue WHERE device_id=? AND song_id=? ORDER BY sort_no ASC, id ASC LIMIT 1').get(deviceId, songId);
  if (!row) return sendJson(res, fail('置顶失败', 500));
  const minSort = db.prepare('SELECT COALESCE(MIN(sort_no),0) sort_no FROM song_queue WHERE device_id=?').get(deviceId).sort_no;
  db.prepare('UPDATE song_queue SET sort_no=? WHERE id=?').run(minSort - 1, row.id);
  return sendJson(res, ok(undefined, '置顶成功'));
}

function clientCut(res, params) {
  const deviceId = String(params.get('deviceId') || '').trim();
  const row = db.prepare(`
    SELECT song_queue.id queue_id, songs.* FROM song_queue JOIN songs ON songs.id=song_queue.song_id
    WHERE song_queue.device_id=? ORDER BY song_queue.sort_no ASC, song_queue.id ASC LIMIT 1
  `).get(deviceId);
  if (!row) return sendJson(res, fail('没有下一曲了', 500));
  db.prepare('DELETE FROM song_queue WHERE id=?').run(row.queue_id);
  return sendJson(res, ok(JSON.stringify(songToApi(row)), '切歌成功'));
}

function clientHeartbeat(res, params) {
  const deviceId = String(params.get('deviceId') || '').trim();
  if (deviceId) {
    db.prepare('INSERT INTO client_heartbeat(device_id,last_seen) VALUES(?,?) ON CONFLICT(device_id) DO UPDATE SET last_seen=excluded.last_seen').run(deviceId, now());
  }
  return sendJson(res, ok());
}

function media(req, res, route) {
  const match = route.match(/^\/media\/(\d+)\/(mv|accompaniment|vocals)$/);
  if (!match) return sendJson(res, fail('媒体地址错误', 404), 404);
  const column = { mv: 'video_path', accompaniment: 'accompaniment_path', vocals: 'vocals_path' }[match[2]];
  const row = db.prepare(`SELECT ${column} file_path FROM songs WHERE id=?`).get(Number(match[1]));
  if (!row || !row.file_path || !fs.existsSync(row.file_path)) return sendJson(res, fail('媒体文件不存在', 404), 404);
  streamFile(req, res, row.file_path);
}

function streamFile(req, res, file) {
  const stat = fs.statSync(file);
  let start = 0;
  let end = stat.size - 1;
  let status = 200;
  const range = req.headers.range;
  if (range && range.startsWith('bytes=')) {
    status = 206;
    const [left, right] = range.slice(6).split('-', 2);
    if (left) start = Number(left);
    if (right) end = Math.min(stat.size - 1, Number(right));
  }
  res.writeHead(status, {
    'Content-Type': mime(file),
    'Accept-Ranges': 'bytes',
    'Content-Length': Math.max(0, end - start + 1),
    ...(status === 206 ? { 'Content-Range': `bytes ${start}-${end}/${stat.size}` } : {})
  });
  fs.createReadStream(file, { start, end }).pipe(res);
}

function apiStats(res) {
  return sendJson(res, ok({
    songCount: db.prepare('SELECT COUNT(1) count FROM songs').get().count,
    readySongCount: db.prepare('SELECT COUNT(1) count FROM songs WHERE status=1').get().count,
    playCount: db.prepare('SELECT COUNT(1) count FROM song_play_log').get().count,
    userCount: db.prepare('SELECT COUNT(1) count FROM users').get().count,
    queueCount: db.prepare('SELECT COUNT(1) count FROM song_queue').get().count,
    mediaDir: setting('media_dir', DEFAULT_MEDIA_DIR)
  }));
}

function apiSongs(res, params) {
  const search = String(params.get('search') || '').trim();
  const where = search ? 'WHERE song_title LIKE ? OR singer_name LIKE ?' : '';
  const values = search ? [`%${search}%`, `%${search}%`] : [];
  const rows = db.prepare(`SELECT * FROM songs ${where} ORDER BY status DESC, id DESC LIMIT 200`).all(...values);
  return sendJson(res, ok(rows));
}

function apiLogs(res) {
  const rows = db.prepare(`
    SELECT song_play_log.id, song_play_log.device_id, song_play_log.create_time, users.username, songs.song_title, songs.singer_name
    FROM song_play_log LEFT JOIN users ON users.id=song_play_log.user_id LEFT JOIN songs ON songs.id=song_play_log.song_id
    ORDER BY song_play_log.id DESC LIMIT 200
  `).all();
  return sendJson(res, ok(rows));
}

async function apiSettings(req, res, user) {
  if (req.method === 'POST') {
    requireAdmin(user);
    const body = await readBody(req);
    const mediaDir = String(body.mediaDir || '').trim();
    if (mediaDir) saveSetting('media_dir', mediaDir);
  }
  return sendJson(res, ok({ mediaDir: setting('media_dir', DEFAULT_MEDIA_DIR), allowRegister: ALLOW_REGISTER }));
}

function apiScan(res, user) {
  requireAdmin(user);
  const result = scanMedia(setting('media_dir', DEFAULT_MEDIA_DIR));
  return sendJson(res, ok(result, result.message));
}

function apiUsers(res, user) {
  requireAdmin(user);
  const rows = db.prepare('SELECT id,username,role,enabled,create_time FROM users ORDER BY id DESC').all();
  return sendJson(res, ok(rows));
}

async function apiUserCreate(req, res, user) {
  requireAdmin(user);
  const body = await readBody(req);
  const username = String(body.username || '').trim();
  const password = String(body.password || '');
  const role = body.role === 'ADMIN' ? 'ADMIN' : 'USER';
  if (username.length < 3 || password.length < 6) return sendJson(res, fail('用户名至少3位，密码至少6位', 500));
  db.prepare('INSERT INTO users(username,password_hash,role,enabled,create_time) VALUES(?,?,?,?,?)').run(username, hashPassword(password), role, 1, now());
  return sendJson(res, ok(undefined, '用户已创建'));
}

initDb();
if (SCAN_ON_STARTUP) {
  try { scanMedia(setting('media_dir', DEFAULT_MEDIA_DIR)); } catch (err) { console.error('scan on startup failed:', err.message); }
}

const server = http.createServer(handle);
if (SOCKET_PATH) {
  try { fs.rmSync(SOCKET_PATH, { force: true }); } catch (_) {}
  server.listen(SOCKET_PATH, () => {
    try { fs.chmodSync(SOCKET_PATH, 0o666); } catch (_) {}
    console.log(`Karaoke Lite Node server listening on socket ${SOCKET_PATH}, prefix=${GATEWAY_PREFIX || '/'}, db=${DB_PATH}`);
  });
} else {
  server.listen(PORT, '0.0.0.0', () => {
    console.log(`Karaoke Lite Node server listening on :${PORT}, db=${DB_PATH}`);
  });
}
