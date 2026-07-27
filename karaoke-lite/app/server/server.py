#!/usr/bin/env python3
import base64
import hashlib
import hmac
import json
import mimetypes
import os
import queue
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import tempfile
from datetime import datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse


PORT = int(os.environ.get("PORT", "18081"))
DATA_DIR = Path(os.environ.get("DATA_DIR", Path.cwd() / "data"))
DB_PATH = DATA_DIR / "karaoke-lite.db"
PUBLIC_DIR = Path(__file__).resolve().parent / "public"
DEFAULT_MEDIA_DIR = os.environ.get("MEDIA_DIR", "/media")
DEFAULT_PENDING_DIR = os.environ.get("PENDING_DIR", str(Path(DEFAULT_MEDIA_DIR) / "pending"))
DEFAULT_PARSED_DIR = os.environ.get("PARSED_DIR", str(Path(DEFAULT_MEDIA_DIR) / "parsed"))
ALLOW_REGISTER = os.environ.get("ALLOW_REGISTER", "true").lower() == "true"
SCAN_ON_STARTUP = os.environ.get("SCAN_ON_STARTUP", "true").lower() == "true"
TOKEN_TTL_HOURS = int(os.environ.get("TOKEN_TTL_HOURS", "720"))
FFMPEG_BIN = os.environ.get("FFMPEG_BIN", "ffmpeg")
PARSE_MODE = os.environ.get("PARSE_MODE", "center").lower()
PARSE_ENGINE = os.environ.get("PARSE_ENGINE", "auto").lower()
SEPARATOR_CMD = os.environ.get("SEPARATOR_CMD", "").strip()
SEPARATOR_GPU_CMD = os.environ.get("SEPARATOR_GPU_CMD", "").strip()
SEPARATOR_CPU_CMD = os.environ.get("SEPARATOR_CPU_CMD", "").strip()
PARSE_ACCELERATOR = os.environ.get("PARSE_ACCELERATOR", "auto").lower()
PARSE_PAUSED = os.environ.get("PARSE_PAUSED", "true").lower() == "true"
AUTO_PARSE_ON_SCAN = os.environ.get("AUTO_PARSE_ON_SCAN", "true").lower() == "true"
ALLOW_FFMPEG_FALLBACK = os.environ.get("ALLOW_FFMPEG_FALLBACK", "false").lower() == "true"
DEMUCS_PIP_PACKAGE = os.environ.get("DEMUCS_PIP_PACKAGE", "demucs==4.0.1").strip()
PIP_INDEX_URL = os.environ.get("PIP_INDEX_URL", "https://pypi.tuna.tsinghua.edu.cn/simple").strip()
PIP_EXTRA_ARGS = os.environ.get("PIP_EXTRA_ARGS", "").strip()

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v"}
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg"}
TYPE_ALIASES = {
    "mv": "video_path",
    "video": "video_path",
    "视频": "video_path",
    "伴奏": "accompaniment_path",
    "accompaniment": "accompaniment_path",
    "acc": "accompaniment_path",
    "instrumental": "accompaniment_path",
    "人声": "vocals_path",
    "vocal": "vocals_path",
    "vocals": "vocals_path",
}
SEED_SINGERS = [
    ("周杰伦", "Jay Chou", "港台", "国语", "男", "测试数据"),
    ("林俊杰", "JJ Lin", "港台", "国语", "男", "测试数据"),
    ("王力宏", "Leehom Wang", "港台", "国语", "男", "测试数据"),
    ("陈奕迅", "Eason Chan", "港台", "粤语", "男", "测试数据"),
    ("张学友", "Jacky Cheung", "港台", "粤语", "男", "测试数据"),
    ("刘德华", "Andy Lau", "港台", "粤语", "男", "测试数据"),
    ("郭富城", "Aaron Kwok", "港台", "粤语", "男", "测试数据"),
    ("黎明", "Leon Lai", "港台", "粤语", "男", "测试数据"),
    ("Beyond", "", "港台", "粤语", "组合", "测试数据"),
    ("五月天", "Mayday", "港台", "国语", "组合", "测试数据"),
    ("王菲", "Faye Wong", "港台", "国语", "女", "测试数据"),
    ("邓丽君", "Teresa Teng", "港台", "国语", "女", "测试数据"),
    ("蔡依林", "Jolin Tsai", "港台", "国语", "女", "测试数据"),
    ("张惠妹", "A-Mei", "港台", "国语", "女", "测试数据"),
    ("孙燕姿", "Stefanie Sun", "港台", "国语", "女", "测试数据"),
    ("梁静茹", "Fish Leong", "港台", "国语", "女", "测试数据"),
    ("容祖儿", "Joey Yung", "港台", "粤语", "女", "测试数据"),
    ("杨千嬅", "Miriam Yeung", "港台", "粤语", "女", "测试数据"),
    ("莫文蔚", "Karen Mok", "港台", "国语", "女", "测试数据"),
    ("李宗盛", "Jonathan Lee", "港台", "国语", "男", "测试数据"),
    ("那英", "", "内地", "国语", "女", "测试数据"),
    ("韩红", "", "内地", "国语", "女", "测试数据"),
    ("李宇春", "", "内地", "国语", "女", "测试数据"),
    ("张靓颖", "Jane Zhang", "内地", "国语", "女", "测试数据"),
    ("汪峰", "", "内地", "国语", "男", "测试数据"),
    ("许巍", "", "内地", "国语", "男", "测试数据"),
    ("朴树", "", "内地", "国语", "男", "测试数据"),
    ("薛之谦", "", "内地", "国语", "男", "测试数据"),
    ("毛不易", "", "内地", "国语", "男", "测试数据"),
    ("凤凰传奇", "", "内地", "国语", "组合", "测试数据"),
    ("张碧晨", "", "内地", "国语", "女", "测试数据"),
    ("刀郎", "", "内地", "国语", "男", "测试数据"),
]
SEED_SINGER_META = {item[0]: item for item in SEED_SINGERS}

DATA_DIR.mkdir(parents=True, exist_ok=True)
PYTHON_PACKAGE_DIR = DATA_DIR / "python-packages"
PYTHON_CACHE_DIR = DATA_DIR / "python-cache"
TORCH_HOME_DIR = DATA_DIR / "torch-cache"
DB_LOCK = threading.RLock()
PARSE_QUEUE = queue.Queue()
PARSE_WAKE = threading.Event()
PACKAGE_AVAILABLE_CACHE = {}
DEPENDENCY_LOCK = threading.RLock()
DEPENDENCY_INSTALL_JOB = {
    "running": False,
    "status": "idle",
    "message": "未安装",
    "log": "",
    "startTime": "",
    "endTime": "",
}


def activate_python_package_dir():
    PYTHON_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    TORCH_HOME_DIR.mkdir(parents=True, exist_ok=True)
    os.environ["HOME"] = str(DATA_DIR)
    os.environ["XDG_CACHE_HOME"] = str(PYTHON_CACHE_DIR)
    os.environ["TORCH_HOME"] = str(TORCH_HOME_DIR)
    os.environ["MPLCONFIGDIR"] = str(PYTHON_CACHE_DIR / "matplotlib")
    if PYTHON_PACKAGE_DIR.exists():
        package_path = str(PYTHON_PACKAGE_DIR)
        if package_path not in sys.path:
            sys.path.insert(0, package_path)
        current = os.environ.get("PYTHONPATH", "")
        paths = [item for item in current.split(os.pathsep) if item]
        if package_path not in paths:
            os.environ["PYTHONPATH"] = package_path + (os.pathsep + current if current else "")


activate_python_package_dir()


def ensure_demucs_runtime_patch():
    PYTHON_PACKAGE_DIR.mkdir(parents=True, exist_ok=True)
    patch_file = PYTHON_PACKAGE_DIR / "sitecustomize.py"
    patch_content = r'''
import wave
from pathlib import Path


def _save_wav_with_wave(uri, src, sample_rate, *args, **kwargs):
    path = Path(str(uri))
    if path.suffix.lower() != ".wav":
        raise ImportError("TorchCodec is required for non-wav torchaudio.save fallback")
    try:
        import numpy as _np
    except Exception as exc:
        raise ImportError("numpy is required for wav fallback") from exc
    data = src.detach().cpu().float().numpy() if hasattr(src, "detach") else _np.asarray(src, dtype=_np.float32)
    if data.ndim == 1:
        data = data.reshape(1, -1)
    if data.shape[0] > data.shape[1]:
        data = data.T
    data = _np.clip(data, -1.0, 1.0)
    pcm = (data.T * 32767.0).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(int(data.shape[0]))
        wav_file.setsampwidth(2)
        wav_file.setframerate(int(sample_rate))
        wav_file.writeframes(pcm.tobytes())


try:
    import torchaudio as _torchaudio
    _original_save = _torchaudio.save

    def _safe_save(uri, src, sample_rate, *args, **kwargs):
        try:
            return _original_save(uri, src, sample_rate, *args, **kwargs)
        except ImportError as exc:
            if "TorchCodec" not in str(exc):
                raise
            return _save_wav_with_wave(uri, src, sample_rate, *args, **kwargs)

    _torchaudio.save = _safe_save
except Exception:
    pass
'''.lstrip()
    current = patch_file.read_text(encoding="utf-8") if patch_file.exists() else ""
    if current != patch_content:
        patch_file.write_text(patch_content, encoding="utf-8")


ensure_demucs_runtime_patch()


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


DB = connect()


def load_secret():
    secret_file = DATA_DIR / ".token-secret"
    if not secret_file.exists():
        secret_file.write_text(secrets.token_hex(32), encoding="utf-8")
    return secret_file.read_text(encoding="utf-8").strip()


SECRET = load_secret()


def ensure_column(table_name, column_name, definition):
    columns = [row["name"] for row in DB.execute(f"PRAGMA table_info({table_name})").fetchall()]
    if column_name not in columns:
        DB.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}")


def init_db():
    with DB_LOCK:
        DB.executescript(
            """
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
              singer_id INTEGER NOT NULL DEFAULT 0,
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
            CREATE TABLE IF NOT EXISTS parse_jobs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              song_id INTEGER NOT NULL,
              status TEXT NOT NULL DEFAULT 'pending',
              progress INTEGER NOT NULL DEFAULT 0,
              force_parse INTEGER NOT NULL DEFAULT 0,
              message TEXT,
              create_time TEXT NOT NULL,
              update_time TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS singers (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              singer_name TEXT NOT NULL UNIQUE,
              alias TEXT,
              region TEXT NOT NULL DEFAULT '',
              language TEXT NOT NULL DEFAULT '',
              gender TEXT NOT NULL DEFAULT '',
              remark TEXT,
              create_time TEXT NOT NULL,
              update_time TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_songs_title ON songs(song_title);
            CREATE INDEX IF NOT EXISTS idx_songs_singer ON songs(singer_name);
            CREATE INDEX IF NOT EXISTS idx_songs_singer_id ON songs(singer_id);
            CREATE INDEX IF NOT EXISTS idx_queue_device ON song_queue(device_id, sort_no);
            CREATE INDEX IF NOT EXISTS idx_play_user ON song_play_log(user_id, create_time);
            CREATE INDEX IF NOT EXISTS idx_play_song ON song_play_log(song_id, create_time);
            CREATE INDEX IF NOT EXISTS idx_parse_status ON parse_jobs(status, create_time);
            """
        )
        ensure_column("songs", "singer_id", "INTEGER NOT NULL DEFAULT 0")
        ensure_column("singers", "region", "TEXT NOT NULL DEFAULT ''")
        ensure_column("singers", "language", "TEXT NOT NULL DEFAULT ''")
        ensure_column("singers", "gender", "TEXT NOT NULL DEFAULT ''")
        DB.execute("UPDATE parse_jobs SET status='failed', progress=0, message='服务重启，任务已中断', update_time=? WHERE status='running'", (now(),))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("media_dir", DEFAULT_PARSED_DIR))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("pending_dir", DEFAULT_PENDING_DIR))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("parsed_dir", DEFAULT_PARSED_DIR))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("ffmpeg_bin", FFMPEG_BIN))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("parse_mode", PARSE_MODE))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("parse_engine", PARSE_ENGINE))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("separator_cmd", SEPARATOR_CMD))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("separator_gpu_cmd", SEPARATOR_GPU_CMD))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("separator_cpu_cmd", SEPARATOR_CPU_CMD))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("parse_accelerator", PARSE_ACCELERATOR))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("parse_paused", "true" if PARSE_PAUSED else "false"))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("auto_parse_on_scan", "true" if AUTO_PARSE_ON_SCAN else "false"))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("allow_ffmpeg_fallback", "true" if ALLOW_FFMPEG_FALLBACK else "false"))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("demucs_pip_package", DEMUCS_PIP_PACKAGE))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("pip_index_url", PIP_INDEX_URL))
        DB.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("pip_extra_args", PIP_EXTRA_ARGS))
        count = DB.execute("SELECT COUNT(1) count FROM users").fetchone()["count"]
        if count == 0:
            DB.execute(
                "INSERT INTO users(username,password_hash,role,enabled,create_time) VALUES(?,?,?,?,?)",
                ("admin", hash_password("admin123"), "ADMIN", 1, now()),
            )
        seed_singers()
        for row in DB.execute("SELECT id,singer_name FROM songs WHERE singer_id=0 OR singer_id IS NULL").fetchall():
            DB.execute("UPDATE songs SET singer_id=? WHERE id=?", (upsert_singer(row["singer_name"]), row["id"]))
        DB.commit()


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", str(password).encode(), salt.encode(), 120000, 32)
    return f"pbkdf2${salt}${base64.b64encode(digest).decode()}"


def verify_password(password, stored):
    parts = str(stored or "").split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2":
        return False
    return hmac.compare_digest(hash_password(password, parts[1]), stored)


def base64url(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def base64url_decode(data):
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + padding).encode("ascii"))


def create_token(user):
    payload = {
        "id": user["id"],
        "username": user["username"],
        "role": user["role"],
        "exp": int(datetime.now().timestamp()) + TOKEN_TTL_HOURS * 3600,
    }
    raw = base64url(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    sig = hmac.new(SECRET.encode(), raw.encode(), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def parse_token(header):
    token = str(header or "")
    if token.startswith("Bearer "):
        token = token[7:].strip()
    try:
        raw, sig = token.split(".", 1)
        expected = hmac.new(SECRET.encode(), raw.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(base64url_decode(raw).decode("utf-8"))
        if int(payload.get("exp") or 0) < int(datetime.now().timestamp()):
            return None
        return payload
    except Exception:
        return None


def current_user(headers):
    payload = parse_token(headers.get("Authorization"))
    if not payload:
        return None
    with DB_LOCK:
        return DB.execute(
            "SELECT id,username,role,enabled FROM users WHERE id=? AND enabled=1",
            (payload.get("id"),),
        ).fetchone()


def setting(key, fallback=""):
    with DB_LOCK:
        row = DB.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else fallback


def save_setting(key, value):
    with DB_LOCK:
        DB.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        DB.commit()


def setting_bool(key, fallback=False):
    value = str(setting(key, "true" if fallback else "false")).strip().lower()
    return value in ("1", "true", "yes", "on")


def save_bool_setting(key, value):
    save_setting(key, "true" if bool(value) else "false")


def ok(data=None, msg="操作成功", extra=None):
    body = {"code": 200, "msg": msg}
    if extra:
        body.update(extra)
    if data is not None:
        body["data"] = data
    return body


def fail(msg="操作失败", code=500):
    return {"code": code, "msg": msg}


def song_to_api(row):
    if not row:
        return None
    region = row_value(row, "region", "")
    language = row_value(row, "language", "")
    gender = row_value(row, "gender", "")
    play_count = row_value(row, "play_count", 0)
    queue_id = row_value(row, "queue_id", row_value(row, "queueId", 0))
    sort_no = row_value(row, "sort_no", row_value(row, "sortNo", 0))
    return {
        "id": row["id"],
        "songId": row["id"],
        "songTitle": row["song_title"],
        "title": row["song_title"],
        "name": row["song_title"],
        "mvName": row["song_title"],
        "singerName": row["singer_name"],
        "singerNames": row["singer_name"],
        "singer": row["singer_name"],
        "artist": row["singer_name"],
        "singerId": row_value(row, "singer_id", 0),
        "region": region,
        "language": language,
        "gender": gender,
        "videoPath": f"/media/{row['id']}/mv" if row["video_path"] else "",
        "sourceVideoPath": f"/media/{row['id']}/mv" if row["video_path"] else "",
        "accompanimentPath": f"/media/{row['id']}/accompaniment" if row["accompaniment_path"] else "",
        "vocalsPath": f"/media/{row['id']}/vocals" if row["vocals_path"] else "",
        "mvUrl": f"/media/{row['id']}/mv" if row["video_path"] else "",
        "url": f"/media/{row['id']}/mv" if row["video_path"] else "",
        "filePath": f"/media/{row['id']}/mv" if row["video_path"] else "",
        "status": row["status"],
        "playCount": play_count or 0,
        "queueId": queue_id or 0,
        "sortNo": sort_no or 0,
    }


def parse_media_file(file_path):
    ext = file_path.suffix.lower()
    if ext not in VIDEO_EXTS and ext not in AUDIO_EXTS:
        return None
    parts = file_path.stem.split("-")
    if len(parts) < 3:
        return None
    kind = parts.pop().strip()
    singer = parts.pop().strip()
    title = "-".join(parts).strip()
    column = TYPE_ALIASES.get(kind.lower()) or TYPE_ALIASES.get(kind)
    if not title or not singer or not column:
        return None
    if column == "video_path" and ext not in VIDEO_EXTS:
        return None
    if column != "video_path" and ext not in AUDIO_EXTS:
        return None
    return {"title": title, "singer": singer, "column": column}


def upsert_singer(singer_name, alias="", region="", language="", gender="", remark=""):
    name = str(singer_name or "").strip() or "未知歌手"
    meta = SEED_SINGER_META.get(name)
    if meta:
        _, default_alias, default_region, default_language, default_gender, default_remark = meta
        alias = alias or default_alias
        region = region or default_region
        language = language or default_language
        gender = gender or default_gender
        remark = remark or default_remark
    row = DB.execute("SELECT id FROM singers WHERE singer_name=?", (name,)).fetchone()
    if row:
        updates = []
        values = []
        if alias:
            updates.append("alias=?")
            values.append(alias)
        if region:
            updates.append("region=?")
            values.append(region)
        if language:
            updates.append("language=?")
            values.append(language)
        if gender:
            updates.append("gender=?")
            values.append(gender)
        if remark:
            updates.append("remark=?")
            values.append(remark)
        if updates:
            updates.append("update_time=?")
            values.extend([now(), row["id"]])
            DB.execute(f"UPDATE singers SET {','.join(updates)} WHERE id=?", values)
        return row["id"]
    cur = DB.execute(
        "INSERT INTO singers(singer_name,alias,region,language,gender,remark,create_time,update_time) VALUES(?,?,?,?,?,?,?,?)",
        (name, alias, region, language, gender, remark, now(), now()),
    )
    return cur.lastrowid


def seed_singers():
    for singer_name, alias, region, language, gender, remark in SEED_SINGERS:
        upsert_singer(singer_name, alias, region, language, gender, remark)


def song_complete(row_or_item):
    video = row_or_item["video_path"]
    acc = row_or_item["accompaniment_path"]
    vocals = row_or_item["vocals_path"]
    return bool(video and acc and vocals and Path(video).exists() and Path(acc).exists() and Path(vocals).exists())


def scan_media(media_dir):
    media_path = Path(media_dir)
    if not media_path.exists():
        message = f"媒体目录不存在: {media_dir}"
        with DB_LOCK:
            DB.execute(
                "INSERT INTO scan_log(media_dir,total_count,success_count,fail_count,message,create_time) VALUES(?,?,?,?,?,?)",
                (media_dir, 0, 0, 1, message, now()),
            )
            DB.commit()
        return {"total": 0, "success": 0, "fail": 1, "message": message}

    groups = {}
    total = 0
    skipped = 0
    for file_path in media_path.rglob("*"):
        if not file_path.is_file():
            continue
        parsed = parse_media_file(file_path)
        if not parsed:
            skipped += 1
            continue
        total += 1
        file_key = f"{parsed['title']}-{parsed['singer']}"
        item = groups.setdefault(
            file_key,
            {
                "file_key": file_key,
                "song_title": parsed["title"],
                "singer_name": parsed["singer"],
                "video_path": None,
                "source_video_path": None,
                "accompaniment_path": None,
                "vocals_path": None,
            },
        )
        item[parsed["column"]] = str(file_path)
        if parsed["column"] == "video_path":
            item["source_video_path"] = str(file_path)

    success = 0
    with DB_LOCK:
        for item in groups.values():
            complete = bool(item["video_path"] and item["accompaniment_path"] and item["vocals_path"])
            if complete:
                success += 1
            singer_id = upsert_singer(item["singer_name"])
            DB.execute(
                """
                INSERT INTO songs(file_key,singer_id,song_title,singer_name,video_path,source_video_path,accompaniment_path,vocals_path,status,create_time,update_time)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(file_key) DO UPDATE SET
                  singer_id=excluded.singer_id,
                  song_title=excluded.song_title,
                  singer_name=excluded.singer_name,
                  video_path=excluded.video_path,
                  source_video_path=excluded.source_video_path,
                  accompaniment_path=excluded.accompaniment_path,
                  vocals_path=excluded.vocals_path,
                  status=excluded.status,
                  update_time=excluded.update_time
                """,
                (
                    item["file_key"],
                    singer_id,
                    item["song_title"],
                    item["singer_name"],
                    item["video_path"],
                    item["source_video_path"],
                    item["accompaniment_path"],
                    item["vocals_path"],
                    1 if complete else 0,
                    now(),
                    now(),
                ),
            )
        fail_count = max(0, len(groups) - success)
        message = f"扫描文件 {total} 个，识别歌曲 {len(groups)} 首，完整 {success} 首，缺文件 {fail_count} 首，跳过 {skipped} 个"
        DB.execute(
            "INSERT INTO scan_log(media_dir,total_count,success_count,fail_count,message,create_time) VALUES(?,?,?,?,?,?)",
            (media_dir, total, success, fail_count, message, now()),
        )
        DB.commit()
    return {"total": total, "success": success, "fail": fail_count, "message": message}


def scan_pending_media(pending_dir):
    pending_path = Path(pending_dir)
    if not pending_path.exists():
        return {"total": 0, "success": 0, "fail": 1, "message": f"待解析目录不存在: {pending_dir}"}

    total = 0
    created_or_updated = 0
    skipped = 0
    with DB_LOCK:
        for file_path in pending_path.rglob("*"):
            if not file_path.is_file() or file_path.suffix.lower() not in VIDEO_EXTS:
                continue
            parsed = parse_media_file(file_path)
            if not parsed or parsed["column"] != "video_path":
                skipped += 1
                continue
            total += 1
            file_key = f"{parsed['title']}-{parsed['singer']}"
            singer_id = upsert_singer(parsed["singer"])
            row = DB.execute("SELECT * FROM songs WHERE file_key=?", (file_key,)).fetchone()
            if row and row["status"] == 1 and row["accompaniment_path"] and row["vocals_path"]:
                skipped += 1
                continue
            if row:
                DB.execute(
                    """
                    UPDATE songs SET singer_id=?, song_title=?, singer_name=?, video_path=?, source_video_path=?, status=0, update_time=?
                    WHERE file_key=?
                    """,
                    (singer_id, parsed["title"], parsed["singer"], str(file_path), str(file_path), now(), file_key),
                )
            else:
                DB.execute(
                    """
                    INSERT INTO songs(file_key,singer_id,song_title,singer_name,video_path,source_video_path,status,create_time,update_time)
                    VALUES(?,?,?,?,?,?,?,?,?)
                    """,
                    (file_key, singer_id, parsed["title"], parsed["singer"], str(file_path), str(file_path), 0, now(), now()),
                )
            created_or_updated += 1
        DB.commit()

    message = f"待解析目录扫描 MV {total} 个，加入媒体库 {created_or_updated} 个，跳过 {skipped} 个"
    return {"total": total, "success": created_or_updated, "fail": 0, "message": message}


def scan_library_dirs(parsed_dir, pending_dir):
    Path(parsed_dir).mkdir(parents=True, exist_ok=True)
    Path(pending_dir).mkdir(parents=True, exist_ok=True)
    parsed_result = scan_media(parsed_dir)
    pending_result = scan_pending_media(pending_dir)
    return {
        "total": parsed_result["total"] + pending_result["total"],
        "success": parsed_result["success"] + pending_result["success"],
        "fail": parsed_result["fail"] + pending_result["fail"],
        "parsed": parsed_result,
        "pending": pending_result,
        "message": f"{parsed_result['message']}；{pending_result['message']}",
    }


def list_pending_files():
    pending_dir = Path(setting("pending_dir", DEFAULT_PENDING_DIR))
    parsed_dir = Path(setting("parsed_dir", DEFAULT_PARSED_DIR))
    rows = []
    if not pending_dir.exists():
        return rows
    with DB_LOCK:
        for file_path in sorted(pending_dir.rglob("*")):
            if not file_path.is_file() or file_path.suffix.lower() not in VIDEO_EXTS:
                continue
            parsed = parse_media_file(file_path)
            if parsed and parsed["column"] == "video_path":
                title = parsed["title"]
                singer = parsed["singer"]
                file_key = f"{title}-{singer}"
            else:
                title = file_path.stem
                singer = ""
                file_key = file_path.stem
            song = DB.execute("SELECT * FROM songs WHERE file_key=?", (file_key,)).fetchone()
            job = DB.execute(
                "SELECT status,progress,message FROM parse_jobs WHERE song_id=? ORDER BY id DESC LIMIT 1",
                (song["id"],),
            ).fetchone() if song else None
            base = f"{safe_name(title)}-{safe_name(singer)}"
            expected_video = parsed_dir / f"{base}-mv{file_path.suffix.lower()}"
            expected_acc = parsed_dir / f"{base}-伴奏.mp3"
            expected_vocals = parsed_dir / f"{base}-人声.mp3"
            parsed_ready = bool(
                (song and song["status"] == 1)
                or (expected_video.exists() and expected_acc.exists() and expected_vocals.exists())
            )
            rows.append({
                "filePath": str(file_path),
                "fileName": file_path.name,
                "title": title,
                "singerName": singer,
                "fileKey": file_key,
                "songId": song["id"] if song else 0,
                "parsed": parsed_ready,
                "jobStatus": job["status"] if job else "",
                "jobProgress": job["progress"] if job else 0,
                "jobMessage": job["message"] if job else "",
            })
    return rows


def ensure_pending_song(file_path):
    path_obj = Path(file_path)
    if not path_obj.exists() or path_obj.suffix.lower() not in VIDEO_EXTS:
        raise RuntimeError("待解析 MV 文件不存在")
    parsed = parse_media_file(path_obj)
    if not parsed or parsed["column"] != "video_path":
        raise RuntimeError("文件名不符合 歌名-歌手-mv 格式")
    file_key = f"{parsed['title']}-{parsed['singer']}"
    with DB_LOCK:
        singer_id = upsert_singer(parsed["singer"])
        row = DB.execute("SELECT id FROM songs WHERE file_key=?", (file_key,)).fetchone()
        if row:
            DB.execute(
                "UPDATE songs SET singer_id=?, song_title=?, singer_name=?, video_path=?, source_video_path=?, status=0, update_time=? WHERE id=?",
                (singer_id, parsed["title"], parsed["singer"], str(path_obj), str(path_obj), now(), row["id"]),
            )
            song_id = row["id"]
        else:
            cur = DB.execute(
                """
                INSERT INTO songs(file_key,singer_id,song_title,singer_name,video_path,source_video_path,status,create_time,update_time)
                VALUES(?,?,?,?,?,?,?,?,?)
                """,
                (file_key, singer_id, parsed["title"], parsed["singer"], str(path_obj), str(path_obj), 0, now(), now()),
            )
            song_id = cur.lastrowid
        DB.commit()
    return song_id


def ffmpeg_available():
    bin_name = setting("ffmpeg_bin", FFMPEG_BIN)
    if Path(bin_name).is_file():
        return True
    return shutil.which(bin_name) is not None


def command_available(command):
    return shutil.which(command) is not None


def python_package_available(package_name):
    cached = PACKAGE_AVAILABLE_CACHE.get(package_name)
    if cached is not None:
        return cached
    try:
        result = subprocess.run(
            [sys.executable, "-c", f"import {package_name}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
        available = result.returncode == 0
    except Exception:
        available = False
    PACKAGE_AVAILABLE_CACHE[package_name] = available
    return available


def demucs_available():
    return python_package_available("demucs")


def pip_available():
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "--version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return result.returncode == 0
    except Exception:
        return False


def python_version_text():
    return sys.version.split()[0]


def append_dependency_log(text):
    with DEPENDENCY_LOCK:
        current = DEPENDENCY_INSTALL_JOB.get("log") or ""
        current += text
        DEPENDENCY_INSTALL_JOB["log"] = current[-16000:]


def set_dependency_job(**kwargs):
    with DEPENDENCY_LOCK:
        DEPENDENCY_INSTALL_JOB.update(kwargs)


def dependency_status():
    with DEPENDENCY_LOCK:
        job = dict(DEPENDENCY_INSTALL_JOB)
    return {
        "pythonExecutable": sys.executable,
        "pythonVersion": python_version_text(),
        "packageDir": str(PYTHON_PACKAGE_DIR),
        "cacheDir": str(PYTHON_CACHE_DIR),
        "torchHome": str(TORCH_HOME_DIR),
        "demucsPipPackage": setting("demucs_pip_package", DEMUCS_PIP_PACKAGE),
        "pipIndexUrl": setting("pip_index_url", PIP_INDEX_URL),
        "pipExtraArgs": setting("pip_extra_args", PIP_EXTRA_ARGS),
        "pipAvailable": pip_available(),
        "ffmpegAvailable": ffmpeg_available(),
        "demucsAvailable": demucs_available(),
        "accelerators": detect_accelerators(),
        "installJob": job,
    }


def install_demucs_worker():
    set_dependency_job(running=True, status="running", message="正在安装 Demucs", log="", startTime=now(), endTime="")
    try:
        if not pip_available():
            raise RuntimeError("当前 Python 环境没有 pip，无法自动安装 Demucs")
        PYTHON_PACKAGE_DIR.mkdir(parents=True, exist_ok=True)
        pip_cache_dir = DATA_DIR / "pip-cache"
        pip_cache_dir.mkdir(parents=True, exist_ok=True)
        package_name = setting("demucs_pip_package", DEMUCS_PIP_PACKAGE).strip() or DEMUCS_PIP_PACKAGE
        pip_index_url = setting("pip_index_url", PIP_INDEX_URL).strip()
        extra_args = setting("pip_extra_args", PIP_EXTRA_ARGS).strip().split()
        command = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--upgrade",
            "--prefer-binary",
            "--timeout",
            "180",
            "--retries",
            "10",
            "--target",
            str(PYTHON_PACKAGE_DIR),
        ]
        if pip_index_url:
            command.extend(["--index-url", pip_index_url])
        command.extend(extra_args)
        command.append(package_name)
        append_dependency_log("$ " + " ".join(command) + "\n")
        env = command_env({"PIP_CACHE_DIR": str(pip_cache_dir)})
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=env,
        )
        assert process.stdout is not None
        for line in process.stdout:
            append_dependency_log(line)
        code = process.wait()
        if code != 0:
            raise RuntimeError(f"pip install {package_name} 失败，退出码 {code}")
        PACKAGE_AVAILABLE_CACHE.clear()
        activate_python_package_dir()
        ensure_demucs_runtime_patch()
        if not demucs_available():
            raise RuntimeError("Demucs 安装完成但当前进程仍无法导入，请重启应用后再检测")
        set_dependency_job(running=False, status="success", message="Demucs 安装完成", endTime=now())
    except Exception as exc:
        append_dependency_log("\nERROR: " + str(exc) + "\n")
        PACKAGE_AVAILABLE_CACHE.clear()
        set_dependency_job(running=False, status="failed", message=str(exc), endTime=now())


def start_demucs_install():
    with DEPENDENCY_LOCK:
        if DEPENDENCY_INSTALL_JOB.get("running"):
            return False
        DEPENDENCY_INSTALL_JOB.update({
            "running": True,
            "status": "starting",
            "message": "准备安装 Demucs",
            "log": "",
            "startTime": now(),
            "endTime": "",
        })
    threading.Thread(target=install_demucs_worker, daemon=True).start()
    return True


def detect_accelerators():
    items = []
    if command_available("nvidia-smi"):
        items.append({"type": "cuda", "vendor": "nvidia", "name": "NVIDIA CUDA"})
    if command_available("rocm-smi") or command_available("rocminfo"):
        items.append({"type": "rocm", "vendor": "amd", "name": "AMD ROCm"})
    if Path("/dev/dri").exists():
        items.append({"type": "vaapi", "vendor": "intel/amd", "name": "VAAPI / DRI"})
    if sys.platform == "darwin":
        items.append({"type": "mps", "vendor": "apple", "name": "Apple Metal"})
    return items


def safe_name(value):
    text = str(value or "").strip() or "unknown"
    for ch in '<>:"/\\|?*\n\r\t':
        text = text.replace(ch, "_")
    return text.strip(". ") or "unknown"


def parse_output_paths(song):
    video_path = Path(song["video_path"])
    base = f"{safe_name(song['song_title'])}-{safe_name(song['singer_name'])}"
    output_dir = Path(setting("parsed_dir", DEFAULT_PARSED_DIR))
    return (
        output_dir / f"{base}-mv{video_path.suffix.lower()}",
        output_dir / f"{base}-伴奏.mp3",
        output_dir / f"{base}-人声.mp3",
    )


def copy_video_to_parsed(source_path, target_path):
    target_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if source_path.resolve() == target_path.resolve():
            return
    except Exception:
        pass
    if target_path.exists() and target_path.stat().st_size == source_path.stat().st_size:
        return
    shutil.copy2(source_path, target_path)


def update_song_status(song_id, video_path=None, accompaniment_path=None, vocals_path=None):
    with DB_LOCK:
        row = DB.execute("SELECT * FROM songs WHERE id=?", (song_id,)).fetchone()
        if not row:
            return
        video = video_path if video_path is not None else row["video_path"]
        acc = accompaniment_path if accompaniment_path is not None else row["accompaniment_path"]
        vocals = vocals_path if vocals_path is not None else row["vocals_path"]
        status = 1 if video and acc and vocals and Path(video).exists() and Path(acc).exists() and Path(vocals).exists() else 0
        DB.execute(
            "UPDATE songs SET video_path=?, accompaniment_path=?, vocals_path=?, status=?, update_time=? WHERE id=?",
            (video, acc, vocals, status, now(), song_id),
        )
        DB.commit()


def command_env(extra=None):
    activate_python_package_dir()
    ensure_demucs_runtime_patch()
    env = os.environ.copy()
    env["HOME"] = str(DATA_DIR)
    env["XDG_CACHE_HOME"] = str(PYTHON_CACHE_DIR)
    env["TORCH_HOME"] = str(TORCH_HOME_DIR)
    env["MPLCONFIGDIR"] = str(PYTHON_CACHE_DIR / "matplotlib")
    if extra:
        env.update(extra)
    return env


def run_command(args, timeout=None, shell=False, env=None):
    result = subprocess.run(args, shell=shell, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, env=env or command_env())
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(detail[-500:] or f"命令执行失败: {result.returncode}")


def convert_audio_to_mp3(source_path, target_path):
    bin_name = setting("ffmpeg_bin", FFMPEG_BIN)
    if not ffmpeg_available():
        raise RuntimeError("Demucs 已分离音频，但未找到 ffmpeg，无法转换为 mp3")
    run_command([
        bin_name, "-y", "-i", str(source_path), "-vn", "-acodec", "libmp3lame", "-q:a", "2", str(target_path)
    ])


def demucs_device_for_accelerator(accelerator):
    acc_type = (accelerator or {}).get("type", "cpu")
    if acc_type == "mps":
        return "mps"
    if acc_type in ("cuda", "rocm", "gpu"):
        return "cuda"
    return "cpu"


def separate_with_demucs(video_path, accompaniment_path, vocals_path, accelerator=None):
    if not demucs_available():
        raise RuntimeError("未安装 Demucs，无法进行真正的人声/伴奏分离")
    ensure_demucs_runtime_patch()
    device = demucs_device_for_accelerator(accelerator)
    accompaniment_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="karaoke-demucs-") as temp_dir:
        command = [
            sys.executable,
            "-m",
            "demucs",
            "-n",
            "htdemucs",
            "--two-stems",
            "vocals",
            "-d",
            device,
            "-o",
            temp_dir,
            str(video_path),
        ]
        run_command(command, timeout=None)
        output_root = Path(temp_dir) / "htdemucs"
        vocal_candidates = list(output_root.rglob("vocals.wav"))
        acc_candidates = list(output_root.rglob("no_vocals.wav"))
        if not vocal_candidates or not acc_candidates:
            raise RuntimeError("Demucs 未输出 vocals.wav / no_vocals.wav")
        convert_audio_to_mp3(acc_candidates[0], accompaniment_path)
        convert_audio_to_mp3(vocal_candidates[0], vocals_path)
    return str(accompaniment_path), str(vocals_path)


def render_separator_command(template, video_path, accompaniment_path, vocals_path, accelerator=None):
    accelerator = accelerator or {}
    return template.format(
        input=str(video_path),
        accompaniment=str(accompaniment_path),
        vocals=str(vocals_path),
        output=str(accompaniment_path.parent),
        accel=accelerator.get("type", "cpu"),
        gpu=accelerator.get("type", "cpu"),
        gpuVendor=accelerator.get("vendor", "cpu"),
        gpuName=accelerator.get("name", "CPU"),
    )


def extract_with_ffmpeg(video_path, accompaniment_path, vocals_path):
    bin_name = setting("ffmpeg_bin", FFMPEG_BIN)
    parse_mode = setting("parse_mode", PARSE_MODE).lower()
    if not ffmpeg_available():
        raise RuntimeError("未找到 ffmpeg，请在 NAS 上安装 ffmpeg 或配置 SEPARATOR_CMD")
    accompaniment_path.parent.mkdir(parents=True, exist_ok=True)
    if parse_mode == "extract":
        run_command([
            bin_name, "-y", "-i", str(video_path), "-vn", "-acodec", "libmp3lame", "-q:a", "2", str(accompaniment_path)
        ])
        return str(accompaniment_path), None
    if parse_mode != "center":
        raise RuntimeError(f"不支持的解析模式: {parse_mode}")
    run_command([
        bin_name, "-y", "-i", str(video_path), "-vn",
        "-af", "pan=stereo|c0=c0-c1|c1=c1-c0,volume=1.6",
        "-acodec", "libmp3lame", "-q:a", "2", str(accompaniment_path)
    ])
    run_command([
        bin_name, "-y", "-i", str(video_path), "-vn",
        "-af", "pan=mono|c0=0.5*c0+0.5*c1",
        "-acodec", "libmp3lame", "-q:a", "2", str(vocals_path)
    ])
    return str(accompaniment_path), str(vocals_path)


def separate_with_command(command_template, video_path, accompaniment_path, vocals_path, accelerator=None):
    if not command_template:
        raise RuntimeError("未配置外部分离命令")
    command = render_separator_command(command_template, video_path, accompaniment_path, vocals_path, accelerator)
    accompaniment_path.parent.mkdir(parents=True, exist_ok=True)
    run_command(command, shell=True)
    if not accompaniment_path.exists():
        raise RuntimeError(f"分离命令未生成伴奏文件: {accompaniment_path}")
    if not vocals_path.exists():
        raise RuntimeError(f"分离命令未生成人声文件: {vocals_path}")
    return str(accompaniment_path), str(vocals_path)


def separate_with_fallback(video_path, accompaniment_path, vocals_path):
    parse_engine = setting("parse_engine", PARSE_ENGINE).lower()
    accelerator_mode = setting("parse_accelerator", PARSE_ACCELERATOR).lower()
    gpu_cmd = setting("separator_gpu_cmd", SEPARATOR_GPU_CMD).strip()
    cpu_cmd = setting("separator_cpu_cmd", SEPARATOR_CPU_CMD).strip()
    legacy_cmd = setting("separator_cmd", SEPARATOR_CMD).strip()
    accelerators = detect_accelerators()
    errors = []

    if parse_engine in ("auto", "command") and accelerator_mode in ("auto", "gpu") and gpu_cmd:
        candidates = accelerators or [{"type": "gpu", "vendor": "unknown", "name": "GPU"}]
        for accelerator in candidates:
            try:
                acc, vocals = separate_with_command(gpu_cmd, video_path, accompaniment_path, vocals_path, accelerator)
                return acc, vocals, f"GPU解析完成: {accelerator.get('name')}"
            except Exception as exc:
                errors.append(f"GPU({accelerator.get('name')}): {exc}")
                if accompaniment_path.exists():
                    accompaniment_path.unlink()
                if vocals_path.exists():
                    vocals_path.unlink()
        if accelerator_mode == "gpu":
            raise RuntimeError("; ".join(errors) or "GPU解析失败")

    if parse_engine in ("auto", "command") and accelerator_mode in ("auto", "cpu") and cpu_cmd:
        try:
            acc, vocals = separate_with_command(cpu_cmd, video_path, accompaniment_path, vocals_path, {"type": "cpu", "vendor": "cpu", "name": "CPU"})
            return acc, vocals, "CPU解析完成"
        except Exception as exc:
            errors.append(f"CPU: {exc}")
            if accompaniment_path.exists():
                accompaniment_path.unlink()
            if vocals_path.exists():
                vocals_path.unlink()
        if accelerator_mode == "cpu":
            raise RuntimeError("; ".join(errors) or "CPU解析失败")

    if parse_engine in ("auto", "command") and legacy_cmd:
        try:
            acc, vocals = separate_with_command(legacy_cmd, video_path, accompaniment_path, vocals_path, {"type": "auto", "vendor": "unknown", "name": "外部分离命令"})
            return acc, vocals, "外部分离完成"
        except Exception as exc:
            errors.append(f"外部分离命令: {exc}")
            if accompaniment_path.exists():
                accompaniment_path.unlink()
            if vocals_path.exists():
                vocals_path.unlink()

    if parse_engine in ("auto", "demucs"):
        candidates = []
        if accelerator_mode in ("auto", "gpu"):
            candidates.extend([item for item in accelerators if item.get("type") in ("cuda", "rocm", "mps", "gpu")])
        if accelerator_mode in ("auto", "cpu"):
            candidates.append({"type": "cpu", "vendor": "cpu", "name": "CPU"})
        elif accelerator_mode == "gpu" and not candidates:
            candidates.append({"type": "cuda", "vendor": "unknown", "name": "GPU"})
        for accelerator in candidates:
            try:
                acc, vocals = separate_with_demucs(video_path, accompaniment_path, vocals_path, accelerator)
                return acc, vocals, f"Demucs解析完成: {accelerator.get('name')}"
            except Exception as exc:
                errors.append(f"Demucs({accelerator.get('name')}): {exc}")
                if accompaniment_path.exists():
                    accompaniment_path.unlink()
                if vocals_path.exists():
                    vocals_path.unlink()
        if parse_engine == "demucs":
            raise RuntimeError("; ".join(errors) or "Demucs解析失败")

    if parse_engine != "ffmpeg" and not setting_bool("allow_ffmpeg_fallback", ALLOW_FFMPEG_FALLBACK):
        detail = "; ".join(errors[-3:])
        suffix = f"。最近错误：{detail}" if detail else ""
        raise RuntimeError("未找到可用的真实人声分离器。请安装 Demucs，或在解析配置里填写 GPU/CPU/外部分离命令；ffmpeg轻量声道方案默认关闭，因为它不能真正拆分人声和伴奏" + suffix)

    acc, vocals = extract_with_ffmpeg(video_path, accompaniment_path, vocals_path)
    if vocals:
        return acc, vocals, "ffmpeg轻量声道解析完成（非AI分离，效果有限）"
    return acc, vocals, "ffmpeg已提取MV音轨为伴奏，未生成人声"


def set_parse_job(job_id, status, progress=None, message=None):
    fields = ["status=?", "update_time=?"]
    values = [status, now()]
    if progress is not None:
        fields.append("progress=?")
        values.append(max(0, min(100, int(progress))))
    if message is not None:
        fields.append("message=?")
        values.append(str(message)[:1000])
    values.append(job_id)
    with DB_LOCK:
        DB.execute(f"UPDATE parse_jobs SET {','.join(fields)} WHERE id=?", values)
        DB.commit()


def process_parse_job(job_id):
    with DB_LOCK:
        job = DB.execute("SELECT * FROM parse_jobs WHERE id=?", (job_id,)).fetchone()
        song = DB.execute("SELECT * FROM songs WHERE id=?", (job["song_id"],)).fetchone() if job else None
    if not job or not song:
        set_parse_job(job_id, "failed", 0, "任务或歌曲不存在")
        return
    if job["status"] != "pending":
        return
    set_parse_job(job_id, "running", 5, "开始解析")
    if not song["video_path"] or not Path(song["video_path"]).exists():
        set_parse_job(job_id, "failed", 0, "MV 文件不存在")
        return
    if not job["force_parse"] and song["accompaniment_path"] and song["vocals_path"]:
        acc_exists = Path(song["accompaniment_path"]).exists()
        vocals_exists = Path(song["vocals_path"]).exists()
        if acc_exists and vocals_exists:
            set_parse_job(job_id, "success", 100, "已存在伴奏和人声，跳过解析")
            return

    video_path = Path(song["video_path"])
    parsed_video_path, accompaniment_path, vocals_path = parse_output_paths(song)
    try:
        set_parse_job(job_id, "running", 15, "正在解析音轨")
        acc, vocals, message = separate_with_fallback(video_path, accompaniment_path, vocals_path)
        set_parse_job(job_id, "running", 75, "正在复制MV到已解析目录")
        copy_video_to_parsed(video_path, parsed_video_path)
        set_parse_job(job_id, "running", 90, "正在更新媒体库")
        update_song_status(song["id"], str(parsed_video_path), acc, vocals)
        set_parse_job(job_id, "success", 100, message)
    except Exception as exc:
        set_parse_job(job_id, "failed", 0, str(exc))


def parse_worker():
    while True:
        job_id = PARSE_QUEUE.get()
        try:
            while setting_bool("parse_paused", PARSE_PAUSED):
                PARSE_WAKE.wait(2)
                PARSE_WAKE.clear()
            process_parse_job(job_id)
        finally:
            PARSE_QUEUE.task_done()


def enqueue_parse_jobs(song_ids=None, force=False):
    force_value = 1 if force else 0
    with DB_LOCK:
        if song_ids:
            placeholders = ",".join("?" for _ in song_ids)
            rows = DB.execute(f"SELECT * FROM songs WHERE id IN ({placeholders}) AND video_path IS NOT NULL", tuple(song_ids)).fetchall()
        else:
            rows = DB.execute("SELECT * FROM songs WHERE video_path IS NOT NULL ORDER BY id ASC").fetchall()
        created = []
        skipped = 0
        for row in rows:
            existing = DB.execute(
                "SELECT id FROM parse_jobs WHERE song_id=? AND status IN ('pending','running') LIMIT 1",
                (row["id"],),
            ).fetchone()
            if existing:
                skipped += 1
                continue
            if not force and row["accompaniment_path"] and row["vocals_path"] and Path(row["accompaniment_path"]).exists() and Path(row["vocals_path"]).exists():
                skipped += 1
                continue
            cur = DB.execute(
                "INSERT INTO parse_jobs(song_id,status,progress,force_parse,message,create_time,update_time) VALUES(?,?,?,?,?,?,?)",
                (row["id"], "pending", 0, force_value, "等待解析", now(), now()),
            )
            created.append(cur.lastrowid)
        DB.commit()
    for job_id in created:
        PARSE_QUEUE.put(job_id)
    return {"created": len(created), "skipped": skipped, "jobIds": created}


def restore_pending_jobs():
    with DB_LOCK:
        rows = DB.execute("SELECT id FROM parse_jobs WHERE status='pending' ORDER BY id ASC").fetchall()
    for row in rows:
        PARSE_QUEUE.put(row["id"])


def require_admin(user):
    if not user or user["role"] != "ADMIN":
        raise PermissionError("需要管理员权限")


def rows_to_plain(rows):
    return [dict(row) for row in rows]


def row_value(row, key, default=None):
    try:
        if row is not None and key in row.keys():
            return row[key]
    except Exception:
        pass
    return default


def normalize_region(value):
    text = str(value or "").strip()
    return {"1": "港台", "2": "内地", "3": "日韩", "4": "欧美", "hk": "港台", "cn": "内地"}.get(text.lower(), text)


def normalize_gender(value):
    text = str(value or "").strip()
    return {"1": "男", "2": "女", "3": "组合", "male": "男", "female": "女", "group": "组合"}.get(text.lower(), text)


class Handler(BaseHTTPRequestHandler):
    server_version = "KaraokeLitePython/1.0"

    def log_message(self, fmt, *args):
        sys.stdout.write("%s - %s\n" % (self.address_string(), fmt % args))

    def do_OPTIONS(self):
        self.send_json({}, HTTPStatus.NO_CONTENT)

    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def send_json(self, body, status=HTTPStatus.OK):
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        if status != HTTPStatus.NO_CONTENT:
            self.wfile.write(raw)

    def read_json(self):
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as exc:
            raise ValueError("请求 JSON 格式错误") from exc

    def merged_params(self, params):
        values = dict(params or {})
        if self.command == "POST":
            try:
                body = self.read_json()
                if isinstance(body, dict):
                    values.update(body)
            except Exception:
                pass
        return values

    def dispatch(self):
        parsed = urlparse(self.path)
        route = unquote(parsed.path)
        params = {k: v[-1] if v else "" for k, v in parse_qs(parsed.query, keep_blank_values=True).items()}
        try:
            if route in ("/", "/index.html"):
                return self.send_static(PUBLIC_DIR / "index.html")
            if route.startswith("/static/"):
                return self.send_static(PUBLIC_DIR / route[len("/static/") :])
            if route == "/captchaImage":
                return self.send_json({"code": 200, "captchaEnabled": False, "uuid": "", "img": ""})
            if route == "/login" and self.command == "POST":
                return self.login()
            if route == "/register" and self.command == "POST":
                return self.register()
            if route.startswith("/media/"):
                return self.media(route)

            user = current_user(self.headers)
            if not user:
                return self.send_json(fail("认证失败，无法访问系统资源", 401), HTTPStatus.UNAUTHORIZED)

            if route == "/karaoke/client/mv/list":
                return self.client_mv_list(params, user)
            if route == "/karaoke/client/song/list":
                return self.client_queue(params)
            if route == "/karaoke/client/song/add":
                return self.client_add(params, user)
            if route == "/karaoke/client/song/remove":
                return self.client_remove(params)
            if route == "/karaoke/client/song/top":
                return self.client_top(params)
            if route == "/karaoke/client/song/cut":
                return self.client_cut(params)
            if route == "/karaoke/client/heartbeat":
                return self.client_heartbeat(params)

            if route == "/api/me":
                return self.send_json(ok({"id": user["id"], "username": user["username"], "role": user["role"]}))
            if route == "/api/stats":
                return self.api_stats()
            if route == "/api/statistics/hot-songs":
                return self.api_hot_songs(params)
            if route == "/api/songs":
                return self.api_songs(params)
            if route == "/api/songs/update" and self.command == "POST":
                return self.api_song_update(user)
            if route == "/api/singers":
                return self.api_singers(user)
            if route == "/api/singers/save" and self.command == "POST":
                return self.api_singer_save(user)
            if route == "/api/logs":
                return self.api_logs()
            if route == "/api/settings":
                return self.api_settings(user)
            if route == "/api/dependencies/separator":
                return self.api_separator_dependencies(user)
            if route == "/api/dependencies/demucs/install" and self.command == "POST":
                return self.api_install_demucs(user)
            if route == "/api/scan" and self.command == "POST":
                return self.api_scan(user)
            if route == "/api/parsed/recognize" and self.command == "POST":
                return self.api_parsed_recognize(user)
            if route == "/api/pending/files":
                return self.api_pending_files(user)
            if route == "/api/parse/start" and self.command == "POST":
                return self.api_parse_start(user)
            if route == "/api/parse/control" and self.command == "POST":
                return self.api_parse_control(user)
            if route == "/api/parse/jobs":
                return self.api_parse_jobs(user)
            if route == "/api/users":
                return self.api_users(user)
            if route == "/api/users/create" and self.command == "POST":
                return self.api_user_create(user)

            return self.send_json(fail("接口不存在", 404), HTTPStatus.NOT_FOUND)
        except PermissionError as exc:
            return self.send_json(fail(str(exc), 403), HTTPStatus.FORBIDDEN)
        except Exception as exc:
            return self.send_json(fail(str(exc) or "服务异常", 500), HTTPStatus.INTERNAL_SERVER_ERROR)

    def send_static(self, file_path):
        try:
            resolved = file_path.resolve()
            resolved.relative_to(PUBLIC_DIR.resolve())
        except Exception:
            return self.send_json(fail("文件不存在", 404), HTTPStatus.NOT_FOUND)
        if not resolved.is_file():
            return self.send_json(fail("文件不存在", 404), HTTPStatus.NOT_FOUND)
        body = resolved.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", guess_type(resolved))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def login(self):
        body = self.read_json()
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "")
        with DB_LOCK:
            user = DB.execute("SELECT * FROM users WHERE username=? AND enabled=1", (username,)).fetchone()
        if not user or not verify_password(password, user["password_hash"]):
            return self.send_json(fail("用户名或密码错误", 500))
        return self.send_json({"code": 200, "msg": "登录成功", "token": create_token(user)})

    def register(self):
        if not ALLOW_REGISTER:
            return self.send_json(fail("系统未开放注册", 500))
        body = self.read_json()
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "")
        if len(username) < 3 or len(password) < 6:
            return self.send_json(fail("用户名至少3位，密码至少6位", 500))
        try:
            with DB_LOCK:
                DB.execute(
                    "INSERT INTO users(username,password_hash,role,enabled,create_time) VALUES(?,?,?,?,?)",
                    (username, hash_password(password), "USER", 1, now()),
                )
                DB.commit()
            return self.send_json(ok(msg="注册成功"))
        except sqlite3.IntegrityError:
            return self.send_json(fail("用户名已存在", 500))

    def client_mv_list(self, params, user):
        search = str(params.get("searchQuery") or "").strip()
        region = normalize_region(params.get("region"))
        gender = normalize_gender(params.get("gender"))
        scope = str(params.get("scope") or "").strip().lower()
        page = max(1, int(params.get("pageNum") or 1))
        size = min(100, max(1, int(params.get("pageSize") or 30)))
        offset = (page - 1) * size
        filters = ["songs.status=1"]
        values = []
        if search:
            filters.append("(songs.song_title LIKE ? OR songs.singer_name LIKE ? OR singers.alias LIKE ?)")
            values.extend([f"%{search}%", f"%{search}%", f"%{search}%"])
        if region:
            filters.append("singers.region=?")
            values.append(region)
        if gender:
            filters.append("singers.gender=?")
            values.append(gender)
        where = "WHERE " + " AND ".join(filters)
        with DB_LOCK:
            if scope == "hot":
                rows = DB.execute(
                    f"""
                    SELECT songs.*, singers.region, singers.language, singers.gender, COUNT(song_play_log.id) play_count FROM songs
                    LEFT JOIN singers ON singers.id=songs.singer_id
                    LEFT JOIN song_play_log ON song_play_log.song_id=songs.id
                    {where} GROUP BY songs.id ORDER BY play_count DESC, songs.id DESC LIMIT ? OFFSET ?
                    """,
                    (*values, size, offset),
                ).fetchall()
                total = DB.execute(f"SELECT COUNT(1) count FROM songs LEFT JOIN singers ON singers.id=songs.singer_id {where}", values).fetchone()["count"]
            elif scope == "frequent":
                frequent_where = where + " AND song_play_log.user_id=?"
                frequent_values = [*values, user["id"]]
                rows = DB.execute(
                    f"""
                    SELECT songs.*, singers.region, singers.language, singers.gender, COUNT(song_play_log.id) play_count FROM songs
                    LEFT JOIN singers ON singers.id=songs.singer_id
                    JOIN song_play_log ON song_play_log.song_id=songs.id
                    {frequent_where}
                    GROUP BY songs.id ORDER BY play_count DESC, MAX(song_play_log.create_time) DESC LIMIT ? OFFSET ?
                    """,
                    (*frequent_values, size, offset),
                ).fetchall()
                total = DB.execute(
                    f"""
                    SELECT COUNT(1) count FROM (
                      SELECT songs.id FROM songs
                      LEFT JOIN singers ON singers.id=songs.singer_id
                      JOIN song_play_log ON song_play_log.song_id=songs.id
                      {frequent_where} GROUP BY songs.id
                    )
                    """,
                    frequent_values,
                ).fetchone()["count"]
            else:
                rows = DB.execute(
                    f"""
                    SELECT songs.*, singers.region, singers.language, singers.gender, 0 play_count FROM songs
                    LEFT JOIN singers ON singers.id=songs.singer_id
                    {where} ORDER BY songs.id DESC LIMIT ? OFFSET ?
                    """,
                    (*values, size, offset),
                ).fetchall()
                total = DB.execute(f"SELECT COUNT(1) count FROM songs LEFT JOIN singers ON singers.id=songs.singer_id {where}", values).fetchone()["count"]
        api_rows = [song_to_api(row) for row in rows]
        return self.send_json({"code": 200, "msg": "查询成功", "rows": api_rows, "data": api_rows, "total": total})

    def client_queue(self, params):
        device_id = str(params.get("deviceId") or "").strip()
        with DB_LOCK:
            rows = DB.execute(
                """
                SELECT songs.*, singers.region, singers.language, singers.gender, song_queue.id queue_id, song_queue.sort_no
                FROM song_queue JOIN songs ON songs.id=song_queue.song_id
                LEFT JOIN singers ON singers.id=songs.singer_id
                WHERE song_queue.device_id=? ORDER BY song_queue.sort_no ASC, song_queue.id ASC
                """,
                (device_id,),
            ).fetchall()
        return self.send_json(ok([song_to_api(row) for row in rows]))

    def client_add(self, params, user):
        params = self.merged_params(params)
        song_id = int(params.get("songId") or 0)
        device_id = str(params.get("deviceId") or "").strip()
        with DB_LOCK:
            song = DB.execute("SELECT id FROM songs WHERE id=? AND status=1", (song_id,)).fetchone()
            if not song:
                return self.send_json(fail("歌曲不存在或文件不完整", 500))
            max_sort = DB.execute("SELECT COALESCE(MAX(sort_no),0) sort_no FROM song_queue WHERE device_id=?", (device_id,)).fetchone()["sort_no"]
            DB.execute(
                "INSERT INTO song_queue(device_id,song_id,user_id,sort_no,create_time) VALUES(?,?,?,?,?)",
                (device_id, song_id, user["id"], max_sort + 1, now()),
            )
            DB.execute(
                "INSERT INTO song_play_log(device_id,song_id,user_id,create_time) VALUES(?,?,?,?)",
                (device_id, song_id, user["id"], now()),
            )
            DB.commit()
        return self.send_json(ok(msg="添加成功"))

    def client_remove(self, params):
        params = self.merged_params(params)
        song_id = int(params.get("songId") or 0)
        device_id = str(params.get("deviceId") or "").strip()
        with DB_LOCK:
            row = DB.execute(
                "SELECT id FROM song_queue WHERE device_id=? AND song_id=? ORDER BY sort_no ASC, id ASC LIMIT 1",
                (device_id, song_id),
            ).fetchone()
            if not row:
                return self.send_json(fail("删除失败", 500))
            DB.execute("DELETE FROM song_queue WHERE id=?", (row["id"],))
            DB.commit()
        return self.send_json(ok(msg="删除成功"))

    def client_top(self, params):
        params = self.merged_params(params)
        song_id = int(params.get("songId") or 0)
        device_id = str(params.get("deviceId") or "").strip()
        with DB_LOCK:
            row = DB.execute(
                "SELECT id FROM song_queue WHERE device_id=? AND song_id=? ORDER BY sort_no ASC, id ASC LIMIT 1",
                (device_id, song_id),
            ).fetchone()
            if not row:
                return self.send_json(fail("置顶失败", 500))
            min_sort = DB.execute("SELECT COALESCE(MIN(sort_no),0) sort_no FROM song_queue WHERE device_id=?", (device_id,)).fetchone()["sort_no"]
            DB.execute("UPDATE song_queue SET sort_no=? WHERE id=?", (min_sort - 1, row["id"]))
            DB.commit()
        return self.send_json(ok(msg="置顶成功"))

    def client_cut(self, params):
        params = self.merged_params(params)
        device_id = str(params.get("deviceId") or "").strip()
        with DB_LOCK:
            row = DB.execute(
                """
                SELECT song_queue.id queue_id, song_queue.sort_no, songs.*, singers.region, singers.language, singers.gender
                FROM song_queue JOIN songs ON songs.id=song_queue.song_id
                LEFT JOIN singers ON singers.id=songs.singer_id
                WHERE song_queue.device_id=? ORDER BY song_queue.sort_no ASC, song_queue.id ASC LIMIT 1
                """,
                (device_id,),
            ).fetchone()
            if not row:
                return self.send_json(fail("没有下一曲了", 500))
            DB.execute("DELETE FROM song_queue WHERE id=?", (row["queue_id"],))
            DB.commit()
        return self.send_json(ok(json.dumps(song_to_api(row), ensure_ascii=False, separators=(",", ":")), "切歌成功"))

    def client_heartbeat(self, params):
        device_id = str(params.get("deviceId") or "").strip()
        if device_id:
            with DB_LOCK:
                DB.execute(
                    "INSERT INTO client_heartbeat(device_id,last_seen) VALUES(?,?) ON CONFLICT(device_id) DO UPDATE SET last_seen=excluded.last_seen",
                    (device_id, now()),
                )
                DB.commit()
        return self.send_json(ok())

    def media(self, route):
        parts = route.strip("/").split("/")
        if len(parts) != 3 or parts[0] != "media" or parts[2] not in ("mv", "accompaniment", "vocals"):
            return self.send_json(fail("媒体地址错误", 404), HTTPStatus.NOT_FOUND)
        column = {"mv": "video_path", "accompaniment": "accompaniment_path", "vocals": "vocals_path"}[parts[2]]
        with DB_LOCK:
            row = DB.execute(f"SELECT {column} file_path FROM songs WHERE id=?", (int(parts[1]),)).fetchone()
        if not row or not row["file_path"] or not Path(row["file_path"]).exists():
            return self.send_json(fail("媒体文件不存在", 404), HTTPStatus.NOT_FOUND)
        return self.stream_file(Path(row["file_path"]))

    def stream_file(self, file_path):
        size = file_path.stat().st_size
        start = 0
        end = size - 1
        status = HTTPStatus.OK
        range_header = self.headers.get("Range")
        if range_header and range_header.startswith("bytes="):
            status = HTTPStatus.PARTIAL_CONTENT
            left, _, right = range_header[6:].partition("-")
            if left:
                start = int(left)
            if right:
                end = min(size - 1, int(right))
        length = max(0, end - start + 1)
        self.send_response(status)
        self.send_header("Content-Type", guess_type(file_path))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with file_path.open("rb") as fp:
            fp.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fp.read(min(1024 * 512, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def api_stats(self):
        with DB_LOCK:
            data = {
                "songCount": DB.execute("SELECT COUNT(1) count FROM songs").fetchone()["count"],
                "readySongCount": DB.execute("SELECT COUNT(1) count FROM songs WHERE status=1").fetchone()["count"],
                "playCount": DB.execute("SELECT COUNT(1) count FROM song_play_log").fetchone()["count"],
                "userCount": DB.execute("SELECT COUNT(1) count FROM users").fetchone()["count"],
                "queueCount": DB.execute("SELECT COUNT(1) count FROM song_queue").fetchone()["count"],
                "parsePendingCount": DB.execute("SELECT COUNT(1) count FROM parse_jobs WHERE status IN ('pending','running')").fetchone()["count"],
                "parsePaused": setting_bool("parse_paused", PARSE_PAUSED),
                "mediaDir": setting("parsed_dir", setting("media_dir", DEFAULT_PARSED_DIR)),
                "pendingDir": setting("pending_dir", DEFAULT_PENDING_DIR),
                "parsedDir": setting("parsed_dir", DEFAULT_PARSED_DIR),
            }
        return self.send_json(ok(data))

    def api_hot_songs(self, params):
        range_days = str(params.get("range") or "all").strip().lower()
        limit = min(100, max(5, int(params.get("limit") or 30)))
        where = ""
        values = []
        if range_days not in ("all", ""):
            try:
                days = max(1, min(365, int(range_days)))
            except ValueError:
                days = 30
            cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
            where = "WHERE song_play_log.create_time>=?"
            values.append(cutoff)
        with DB_LOCK:
            total_plays = DB.execute(f"SELECT COUNT(1) count FROM song_play_log {where}", values).fetchone()["count"]
            rows = DB.execute(
                f"""
                SELECT songs.id, songs.song_title, songs.singer_name, singers.region, singers.language, singers.gender,
                       COUNT(song_play_log.id) play_count, MAX(song_play_log.create_time) last_play_time
                FROM song_play_log
                JOIN songs ON songs.id=song_play_log.song_id
                LEFT JOIN singers ON singers.id=songs.singer_id
                {where}
                GROUP BY songs.id
                ORDER BY play_count DESC, last_play_time DESC
                LIMIT ?
                """,
                (*values, limit),
            ).fetchall()
            singer_rows = DB.execute(
                f"""
                SELECT songs.singer_name, singers.region, singers.language, singers.gender,
                       COUNT(song_play_log.id) play_count
                FROM song_play_log
                JOIN songs ON songs.id=song_play_log.song_id
                LEFT JOIN singers ON singers.id=songs.singer_id
                {where}
                GROUP BY songs.singer_name
                ORDER BY play_count DESC, songs.singer_name ASC
                LIMIT 10
                """,
                values,
            ).fetchall()
        return self.send_json(ok({
            "range": range_days or "all",
            "totalPlays": total_plays,
            "rows": rows_to_plain(rows),
            "singers": rows_to_plain(singer_rows),
        }))

    def api_songs(self, params):
        search = str(params.get("search") or "").strip()
        if search:
            where = "WHERE song_title LIKE ? OR singer_name LIKE ?"
            values = (f"%{search}%", f"%{search}%")
        else:
            where = ""
            values = ()
        with DB_LOCK:
            rows = DB.execute(f"SELECT * FROM songs {where} ORDER BY status DESC, id DESC LIMIT 200", values).fetchall()
        return self.send_json(ok(rows_to_plain(rows)))

    def api_song_update(self, user):
        require_admin(user)
        body = self.read_json()
        song_id = int(body.get("id") or 0)
        title = str(body.get("songTitle") or body.get("title") or "").strip()
        singer_name = str(body.get("singerName") or "").strip()
        if song_id <= 0 or not title or not singer_name:
            return self.send_json(fail("歌曲、歌名和歌手不能为空", 500))
        with DB_LOCK:
            row = DB.execute("SELECT * FROM songs WHERE id=?", (song_id,)).fetchone()
            if not row:
                return self.send_json(fail("歌曲不存在", 404), HTTPStatus.NOT_FOUND)
            singer_id = upsert_singer(singer_name)
            file_key = f"{title}-{singer_name}"
            DB.execute(
                "UPDATE songs SET file_key=?, singer_id=?, song_title=?, singer_name=?, update_time=? WHERE id=?",
                (file_key, singer_id, title, singer_name, now(), song_id),
            )
            DB.commit()
        return self.send_json(ok(msg="歌曲已保存"))

    def api_singers(self, user):
        require_admin(user)
        with DB_LOCK:
            rows = DB.execute(
                """
                SELECT singers.*, COUNT(songs.id) song_count
                FROM singers LEFT JOIN songs ON songs.singer_id=singers.id
                GROUP BY singers.id ORDER BY singers.singer_name ASC
                """
            ).fetchall()
        return self.send_json(ok(rows_to_plain(rows)))

    def api_singer_save(self, user):
        require_admin(user)
        body = self.read_json()
        singer_id = int(body.get("id") or 0)
        singer_name = str(body.get("singerName") or body.get("singer_name") or "").strip()
        alias = str(body.get("alias") or "").strip()
        region = str(body.get("region") or "").strip()
        language = str(body.get("language") or "").strip()
        gender = str(body.get("gender") or "").strip()
        remark = str(body.get("remark") or "").strip()
        if not singer_name:
            return self.send_json(fail("歌手名称不能为空", 500))
        with DB_LOCK:
            if singer_id > 0:
                old = DB.execute("SELECT singer_name FROM singers WHERE id=?", (singer_id,)).fetchone()
                DB.execute(
                    "UPDATE singers SET singer_name=?, alias=?, region=?, language=?, gender=?, remark=?, update_time=? WHERE id=?",
                    (singer_name, alias, region, language, gender, remark, now(), singer_id),
                )
                if old:
                    DB.execute(
                        "UPDATE songs SET singer_name=?, update_time=? WHERE singer_id=?",
                        (singer_name, now(), singer_id),
                    )
            else:
                singer_id = upsert_singer(singer_name, alias, region, language, gender, remark)
                DB.execute(
                    "UPDATE singers SET alias=?, region=?, language=?, gender=?, remark=?, update_time=? WHERE id=?",
                    (alias, region, language, gender, remark, now(), singer_id),
                )
            DB.commit()
        return self.send_json(ok({"id": singer_id}, "歌手已保存"))

    def api_logs(self):
        with DB_LOCK:
            rows = DB.execute(
                """
                SELECT song_play_log.id, song_play_log.device_id, song_play_log.create_time, users.username, songs.song_title, songs.singer_name
                FROM song_play_log LEFT JOIN users ON users.id=song_play_log.user_id LEFT JOIN songs ON songs.id=song_play_log.song_id
                ORDER BY song_play_log.id DESC LIMIT 200
                """
            ).fetchall()
        return self.send_json(ok(rows_to_plain(rows)))

    def api_settings(self, user):
        if self.command == "POST":
            require_admin(user)
            body = self.read_json()
            media_dir = str(body.get("mediaDir") or "").strip()
            if media_dir:
                save_setting("parsed_dir", media_dir)
                save_setting("media_dir", media_dir)
            pending_dir = str(body.get("pendingDir") or "").strip()
            if pending_dir:
                save_setting("pending_dir", pending_dir)
            parsed_dir = str(body.get("parsedDir") or "").strip()
            if parsed_dir:
                save_setting("parsed_dir", parsed_dir)
                save_setting("media_dir", parsed_dir)
            ffmpeg_bin = str(body.get("ffmpegBin") or "").strip()
            if ffmpeg_bin:
                save_setting("ffmpeg_bin", ffmpeg_bin)
            parse_mode = str(body.get("parseMode") or "").strip().lower()
            if parse_mode in ("center", "extract"):
                save_setting("parse_mode", parse_mode)
            parse_engine = str(body.get("parseEngine") or "").strip().lower()
            if parse_engine in ("auto", "demucs", "command", "ffmpeg"):
                save_setting("parse_engine", parse_engine)
            if "separatorCmd" in body:
                save_setting("separator_cmd", str(body.get("separatorCmd") or "").strip())
            if "separatorGpuCmd" in body:
                save_setting("separator_gpu_cmd", str(body.get("separatorGpuCmd") or "").strip())
            if "separatorCpuCmd" in body:
                save_setting("separator_cpu_cmd", str(body.get("separatorCpuCmd") or "").strip())
            parse_accelerator = str(body.get("parseAccelerator") or "").strip().lower()
            if parse_accelerator in ("auto", "gpu", "cpu"):
                save_setting("parse_accelerator", parse_accelerator)
            if "autoParseOnScan" in body:
                save_bool_setting("auto_parse_on_scan", body.get("autoParseOnScan"))
            if "allowFfmpegFallback" in body:
                save_bool_setting("allow_ffmpeg_fallback", body.get("allowFfmpegFallback"))
            if "demucsPipPackage" in body:
                value = str(body.get("demucsPipPackage") or "").strip()
                if value:
                    save_setting("demucs_pip_package", value)
            if "pipIndexUrl" in body:
                save_setting("pip_index_url", str(body.get("pipIndexUrl") or "").strip())
            if "pipExtraArgs" in body:
                save_setting("pip_extra_args", str(body.get("pipExtraArgs") or "").strip())
        return self.send_json(ok({
            "mediaDir": setting("parsed_dir", setting("media_dir", DEFAULT_PARSED_DIR)),
            "pendingDir": setting("pending_dir", DEFAULT_PENDING_DIR),
            "parsedDir": setting("parsed_dir", DEFAULT_PARSED_DIR),
            "allowRegister": ALLOW_REGISTER,
            "parseMode": setting("parse_mode", PARSE_MODE),
            "parseEngine": setting("parse_engine", PARSE_ENGINE),
            "ffmpegBin": setting("ffmpeg_bin", FFMPEG_BIN),
            "ffmpegAvailable": ffmpeg_available(),
            "demucsAvailable": demucs_available(),
            "separatorConfigured": bool(setting("separator_cmd", SEPARATOR_CMD).strip()),
            "separatorCmd": setting("separator_cmd", SEPARATOR_CMD),
            "separatorGpuCmd": setting("separator_gpu_cmd", SEPARATOR_GPU_CMD),
            "separatorCpuCmd": setting("separator_cpu_cmd", SEPARATOR_CPU_CMD),
            "parseAccelerator": setting("parse_accelerator", PARSE_ACCELERATOR),
            "parsePaused": setting_bool("parse_paused", PARSE_PAUSED),
            "autoParseOnScan": setting_bool("auto_parse_on_scan", AUTO_PARSE_ON_SCAN),
            "allowFfmpegFallback": setting_bool("allow_ffmpeg_fallback", ALLOW_FFMPEG_FALLBACK),
            "demucsPipPackage": setting("demucs_pip_package", DEMUCS_PIP_PACKAGE),
            "pipIndexUrl": setting("pip_index_url", PIP_INDEX_URL),
            "pipExtraArgs": setting("pip_extra_args", PIP_EXTRA_ARGS),
            "accelerators": detect_accelerators(),
        }))

    def api_separator_dependencies(self, user):
        require_admin(user)
        return self.send_json(ok(dependency_status()))

    def api_install_demucs(self, user):
        require_admin(user)
        started = start_demucs_install()
        if not started:
            return self.send_json(ok(dependency_status(), "Demucs 正在安装中"))
        return self.send_json(ok(dependency_status(), "已开始安装 Demucs，请稍后刷新状态"))

    def api_scan(self, user):
        require_admin(user)
        result = scan_library_dirs(
            setting("parsed_dir", DEFAULT_PARSED_DIR),
            setting("pending_dir", DEFAULT_PENDING_DIR),
        )
        if setting_bool("auto_parse_on_scan", AUTO_PARSE_ON_SCAN):
            parse_result = enqueue_parse_jobs(None, False)
            result["parseCreated"] = parse_result["created"]
            result["parseSkipped"] = parse_result["skipped"]
            result["message"] = f"{result['message']}，自动加入解析任务 {parse_result['created']} 个"
        return self.send_json(ok(result, result["message"]))

    def api_parsed_recognize(self, user):
        require_admin(user)
        result = scan_media(setting("parsed_dir", DEFAULT_PARSED_DIR))
        return self.send_json(ok(result, f"已解析目录识别完成：{result['message']}"))

    def api_pending_files(self, user):
        require_admin(user)
        return self.send_json(ok(list_pending_files()))

    def api_parse_start(self, user):
        require_admin(user)
        body = self.read_json()
        force = bool(body.get("force"))
        raw_song_ids = body.get("songIds")
        if raw_song_ids is None and body.get("songId"):
            raw_song_ids = [body.get("songId")]
        raw_file_paths = body.get("filePaths")
        if raw_file_paths is None and body.get("filePath"):
            raw_file_paths = [body.get("filePath")]
        song_ids = None
        collected_ids = []
        if isinstance(raw_song_ids, list):
            collected_ids.extend([int(v) for v in raw_song_ids if int(v or 0) > 0])
        if isinstance(raw_file_paths, list):
            for file_path in raw_file_paths:
                collected_ids.append(ensure_pending_song(str(file_path)))
        if collected_ids:
            song_ids = sorted(set(collected_ids))
        result = enqueue_parse_jobs(song_ids, force)
        return self.send_json(ok(result, f"已加入 {result['created']} 个解析任务，跳过 {result['skipped']} 个"))

    def api_parse_control(self, user):
        require_admin(user)
        body = self.read_json()
        action = str(body.get("action") or "").strip().lower()
        if action in ("resume", "start", "run"):
            save_bool_setting("parse_paused", False)
            restore_pending_jobs()
            PARSE_WAKE.set()
            return self.send_json(ok({"paused": False}, "解析队列已开始"))
        if action in ("pause", "stop"):
            save_bool_setting("parse_paused", True)
            return self.send_json(ok({"paused": True}, "解析队列已暂停"))
        return self.send_json(fail("未知队列操作", 500))

    def api_parse_jobs(self, user):
        require_admin(user)
        with DB_LOCK:
            rows = DB.execute(
                """
                SELECT parse_jobs.*, songs.song_title, songs.singer_name, songs.video_path, songs.accompaniment_path, songs.vocals_path
                FROM parse_jobs LEFT JOIN songs ON songs.id=parse_jobs.song_id
                ORDER BY parse_jobs.id DESC LIMIT 100
                """
            ).fetchall()
        return self.send_json(ok(rows_to_plain(rows)))

    def api_users(self, user):
        require_admin(user)
        with DB_LOCK:
            rows = DB.execute("SELECT id,username,role,enabled,create_time FROM users ORDER BY id DESC").fetchall()
        return self.send_json(ok(rows_to_plain(rows)))

    def api_user_create(self, user):
        require_admin(user)
        body = self.read_json()
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "")
        role = "ADMIN" if body.get("role") == "ADMIN" else "USER"
        if len(username) < 3 or len(password) < 6:
            return self.send_json(fail("用户名至少3位，密码至少6位", 500))
        with DB_LOCK:
            DB.execute(
                "INSERT INTO users(username,password_hash,role,enabled,create_time) VALUES(?,?,?,?,?)",
                (username, hash_password(password), role, 1, now()),
            )
            DB.commit()
        return self.send_json(ok(msg="用户已创建"))


def guess_type(file_path):
    ext = Path(file_path).suffix.lower()
    return {
        ".html": "text/html; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".svg": "image/svg+xml",
        ".mp4": "video/mp4",
        ".mkv": "video/x-matroska",
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".flac": "audio/flac",
        ".m4a": "audio/mp4",
    }.get(ext) or mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"


def main():
    init_db()
    threading.Thread(target=parse_worker, daemon=True).start()
    restore_pending_jobs()
    if SCAN_ON_STARTUP:
        try:
            scan_library_dirs(
                setting("parsed_dir", DEFAULT_PARSED_DIR),
                setting("pending_dir", DEFAULT_PENDING_DIR),
            )
            if setting_bool("auto_parse_on_scan", AUTO_PARSE_ON_SCAN):
                enqueue_parse_jobs(None, False)
        except Exception as exc:
            print(f"scan on startup failed: {exc}", file=sys.stderr)
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"Karaoke Lite Python server listening on :{PORT}, db={DB_PATH}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
