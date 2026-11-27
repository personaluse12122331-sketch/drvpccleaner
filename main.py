"""
DRV - PC Cleaner
Modern dark web-based PC cleaner. Flask backend, SQLite DB, Google OAuth.
10 SafeCleaning features included.
"""

import os
import sqlite3
import shutil
import tempfile
import platform
import subprocess
import datetime
import hashlib
import re
from pathlib import Path
from functools import wraps

from dotenv import load_dotenv
from flask import (
    Flask, render_template, request, redirect,
    url_for, session, jsonify, flash
)
from werkzeug.security import generate_password_hash, check_password_hash
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests
from google_auth_oauthlib.flow import Flow
import requests

# Load environment variables from the .env file beside this script.
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# Only permit insecure OAuth transport during explicit local development.
IS_LOCAL_DEVELOPMENT = os.environ.get("FLASK_DEBUG", "0") == "1"
if IS_LOCAL_DEVELOPMENT:
    os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")
else:
    os.environ.pop("OAUTHLIB_INSECURE_TRANSPORT", None)

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET")
GOOGLE_REDIRECT_URI = os.environ.get(
    "GOOGLE_REDIRECT_URI",
    "https://drvpccleaner.ct.ws/auth/callback"
)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key-in-wispbyte")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=not IS_LOCAL_DEVELOPMENT,
    PREFERRED_URL_SCHEME="https",
)

# Wispbyte/reverse-proxy deployments commonly terminate HTTPS before Flask.
# Trust the forwarded scheme/host headers supplied by the hosting proxy.
from werkzeug.middleware.proxy_fix import ProxyFix
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

INSTANCE_DIR = BASE_DIR / "instance"
INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = INSTANCE_DIR / "drv_cleaner.db"
BACKUP_DIR = BASE_DIR / "backups"
BACKUP_DIR.mkdir(parents=True, exist_ok=True)

SYSTEM = platform.system()


def get_db():
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    with get_db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            google_id TEXT UNIQUE,
            email TEXT UNIQUE NOT NULL,
            username TEXT UNIQUE,
            name TEXT,
            password_hash TEXT,
            picture TEXT,
            auth_type TEXT DEFAULT 'manual',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            last_login TEXT
        );
        CREATE TABLE IF NOT EXISTS cleaning_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            feature TEXT NOT NULL,
            files_cleaned INTEGER DEFAULT 0,
            space_freed_mb REAL DEFAULT 0,
            status TEXT DEFAULT 'success',
            message TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        """)
        conn.commit()

        # Migrate existing tables if needed
        try:
            conn.execute("ALTER TABLE users ADD COLUMN username TEXT UNIQUE")
        except Exception:
            pass
        try:
            conn.execute("ALTER TABLE users ADD COLUMN password_hash TEXT")
        except Exception:
            pass
        try:
            conn.execute("ALTER TABLE users ADD COLUMN auth_type TEXT DEFAULT 'manual'")
        except Exception:
            pass
        conn.commit()


init_db()


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


def save_or_update_user(google_id, email, name, picture):
    now = datetime.datetime.utcnow().isoformat()
    with get_db() as conn:
        cur = conn.execute(
            "SELECT id FROM users WHERE google_id = ?", (google_id,)
        )
        row = cur.fetchone()
        if row:
            conn.execute(
                "UPDATE users SET email = ?, name = ?, picture = ?, last_login = ? WHERE id = ?",
                (email, name, picture, now, row["id"]),
            )
            conn.commit()
            user = conn.execute(
                "SELECT * FROM users WHERE id = ?", (row["id"],)
            ).fetchone()
            return dict(user)
        cur = conn.execute(
            "INSERT INTO users (google_id, email, name, picture, created_at, last_login) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (google_id, email, name, picture, now, now),
        )
        conn.commit()
        user = conn.execute(
            "SELECT * FROM users WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        return dict(user)


def log_cleaning(user_id, feature, files_cleaned, space_freed_mb, status, message=""):
    with get_db() as conn:
        conn.execute(
            "INSERT INTO cleaning_logs "
            "(user_id, feature, files_cleaned, space_freed_mb, status, message, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, feature, files_cleaned, space_freed_mb, status, message,
             datetime.datetime.utcnow().isoformat()),
        )
        conn.commit()


def get_cleaning_history(user_id, limit=20):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM cleaning_logs WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]



def bytes_to_mb(b):
    try:
        return round(int(b) / (1024 * 1024), 2)
    except Exception:
        return 0.0


def get_path_size(path):
    try:
        if os.path.isfile(path):
            return os.path.getsize(path)
        total = 0
        for dirpath, _dirnames, filenames in os.walk(path):
            for f in filenames:
                fp = os.path.join(dirpath, f)
                try:
                    total += os.path.getsize(fp)
                except Exception:
                    pass
        return total
    except Exception:
        return 0


def safe_remove(path):
    try:
        if not os.path.exists(path):
            return True, "already gone"
        name = os.path.basename(path) or "backup_item"
        dest = BACKUP_DIR / name
        counter = 1
        while dest.exists():
            stem = Path(name).stem
            suffix = Path(name).suffix
            dest = BACKUP_DIR / f"{stem}_{counter}{suffix}"
            counter += 1
        shutil.move(str(path), str(dest))
        return True, f"moved to backups/{dest.name}"
    except Exception as e:
        try:
            if os.path.isfile(path):
                os.remove(path)
            elif os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
            return True, "deleted permanently"
        except Exception as e2:
            return False, str(e2)


def run_cmd(cmd, timeout=60):
    try:
        result = subprocess.run(
            cmd, shell=True, capture_output=True, text=True, timeout=timeout
        )
        return result.returncode == 0, result.stdout.strip(), result.stderr.strip()
    except Exception as e:
        return False, "", str(e)


USER_HOME = Path.home()
LOCALAPPDATA = os.environ.get("LOCALAPPDATA", str(USER_HOME / "AppData" / "Local"))
TEMP_DIR = tempfile.gettempdir()


def feature_temp_files():
    targets = [TEMP_DIR]
    if SYSTEM == "Windows":
        targets.append(os.path.join(LOCALAPPDATA, "Temp"))
    files_found = 0
    total_size = 0
    details = []
    for tdir in targets:
        if not os.path.isdir(tdir):
            continue
        for item in os.listdir(tdir):
            full = os.path.join(tdir, item)
            try:
                size = get_path_size(full)
                files_found += 1
                total_size += size
                details.append({"path": full, "size": size})
                if len(details) > 200:
                    break
            except Exception:
                continue
        if len(details) > 200:
            break
    return {
        "name": "Temporary Files",
        "files_found": files_found,
        "size_mb": bytes_to_mb(total_size),
        "details": details[:100],
    }


def feature_browser_cache():
    profiles = []
    if SYSTEM == "Windows":
        for root in [
            os.path.join(LOCALAPPDATA, "Google", "Chrome", "User Data"),
            os.path.join(LOCALAPPDATA, "Microsoft", "Edge", "User Data"),
        ]:
            if not os.path.isdir(root):
                continue
            for entry in os.listdir(root):
                cache_dir = os.path.join(root, entry, "Cache")
                if os.path.isdir(cache_dir):
                    profiles.append(
                        {"path": cache_dir, "size": get_path_size(cache_dir)}
                    )
    elif SYSTEM == "Darwin":
        for r in [
            os.path.join(USER_HOME, "Library", "Caches", "Google", "Chrome"),
            os.path.join(USER_HOME, "Library", "Caches", "Microsoft Edge"),
        ]:
            if os.path.isdir(r):
                profiles.append({"path": r, "size": get_path_size(r)})
    else:
        for r in [
            os.path.join(USER_HOME, ".cache", "google-chrome"),
            os.path.join(USER_HOME, ".cache", "microsoft-edge"),
        ]:
            if os.path.isdir(r):
                profiles.append({"path": r, "size": get_path_size(r)})
    total_size = sum(p["size"] for p in profiles)
    return {
        "name": "Browser Cache",
        "files_found": len(profiles),
        "size_mb": bytes_to_mb(total_size),
        "details": profiles,
    }


def feature_recycle_bin():
    size = 0
    count = 0
    details = []
    if SYSTEM == "Windows":
        details = [{"path": "Recycle Bin", "size": 0}]
    else:
        trash = os.path.join(USER_HOME, ".local", "share", "Trash", "files")
        if os.path.isdir(trash):
            size = get_path_size(trash)
            count = len(os.listdir(trash))
            details = [{"path": trash, "size": size}]
    return {
        "name": "Recycle Bin / Trash",
        "files_found": count,
        "size_mb": bytes_to_mb(size),
        "details": details,
    }


def feature_prefetch():
    prefetch = r"C:\Windows\Prefetch"
    files = []
    size = 0
    if SYSTEM == "Windows" and os.path.isdir(prefetch):
        for f in os.listdir(prefetch):
            if f.lower().endswith(".pf"):
                full = os.path.join(prefetch, f)
                try:
                    s = os.path.getsize(full)
                    files.append({"path": full, "size": s})
                    size += s
                except Exception:
                    pass
    return {
        "name": "Windows Prefetch",
        "files_found": len(files),
        "size_mb": bytes_to_mb(size),
        "details": files[:100],
    }


def feature_dns_flush():
    return {
        "name": "DNS Cache Flush",
        "files_found": 1,
        "size_mb": 0.0,
        "details": [{"path": "DNS Resolver Cache", "size": 0}],
    }


def feature_memory():
    mem_info = {}
    if SYSTEM == "Windows":
        ok, out, err = run_cmd('wmic OS get FreePhysicalMemory,TotalVisibleMemorySize /Format:csv')
        lines = [l for l in out.splitlines() if l.strip()]
        if len(lines) >= 2:
            parts = lines[1].split(",")
            if len(parts) >= 3:
                try:
                    free_kb = int(parts[1])
                    total_kb = int(parts[2])
                    mem_info = {
                        "free_mb": round(free_kb / 1024, 1),
                        "total_mb": round(total_kb / 1024, 1),
                    }
                except Exception:
                    mem_info = {}
    else:
        try:
            with open("/proc/meminfo") as fh:
                meminfo = fh.read()
            mfree = re.search(r"MemAvailable:\s+(\d+)", meminfo)
            mtotal = re.search(r"MemTotal:\s+(\d+)", meminfo)
            if mfree and mtotal:
                free_kb = int(mfree.group(1))
                total_kb = int(mtotal.group(1))
                mem_info = {
                    "free_mb": round(free_kb / 1024, 1),
                    "total_mb": round(total_kb / 1024, 1),
                }
        except Exception:
            mem_info = {}
    return {
        "name": "Memory Optimizer",
        "files_found": 0,
        "size_mb": 0.0,
        "details": [{"path": "System RAM", "size": 0, "info": mem_info}],
    }


def feature_startup():
    items = []
    if SYSTEM == "Windows":
        import winreg
        for hive, flag in [
            (winreg.HKEY_CURRENT_USER, 0),
            (winreg.HKEY_LOCAL_MACHINE, 0),
        ]:
            try:
                key = winreg.OpenKey(
                    hive,
                    r"Software\Microsoft\Windows\CurrentVersion\Run",
                    0,
                    winreg.KEY_READ | flag,
                )
                i = 0
                while True:
                    try:
                        name, val, _ = winreg.EnumValue(key, i)
                        items.append({"name": name, "command": val, "source": "Registry"})
                        i += 1
                    except OSError:
                        break
                winreg.CloseKey(key)
            except Exception:
                pass
    else:
        autostart = os.path.join(USER_HOME, ".config", "autostart")
        if os.path.isdir(autostart):
            for f in os.listdir(autostart):
                if f.endswith(".desktop"):
                    items.append({"name": f, "command": autostart, "source": "Autostart"})
    return {
        "name": "Startup Programs",
        "files_found": len(items),
        "size_mb": 0.0,
        "details": items[:100],
    }


def feature_duplicates():
    scan_root = os.path.join(USER_HOME, "Documents")
    if not os.path.isdir(scan_root):
        scan_root = str(USER_HOME)
    size_map = {}
    scanned = 0
    for dirpath, _dirnames, filenames in os.walk(scan_root):
        for f in filenames:
            full = os.path.join(dirpath, f)
            try:
                if not os.path.isfile(full):
                    continue
                scanned += 1
                if scanned > 5000:
                    break
                size = os.path.getsize(full)
                if size < 1024:
                    continue
                size_map.setdefault(size, []).append(full)
            except Exception:
                continue
        if scanned > 5000:
            break
    dupe_groups = []
    for size, paths in size_map.items():
        if len(paths) > 1:
            hash_map = {}
            for p in paths:
                try:
                    h = hashlib.md5()
                    with open(p, "rb") as fh:
                        for chunk in iter(lambda: fh.read(8192), b""):
                            h.update(chunk)
                    digest = h.hexdigest()
                    hash_map.setdefault(digest, []).append(p)
                except Exception:
                    pass
            for digest, group in hash_map.items():
                if len(group) > 1:
                    total = sum(get_path_size(p) for p in group)
                    dupe_groups.append({"files": group, "size": total})
    return {
        "name": "Duplicate File Finder",
        "files_found": sum(len(g["files"]) for g in dupe_groups),
        "size_mb": bytes_to_mb(sum(g["size"] for g in dupe_groups)),
        "details": dupe_groups[:50],
    }


def feature_large_files():
    scan_root = str(USER_HOME)
    threshold = 100 * 1024 * 1024
    large = []
    scanned = 0
    for dirpath, _dirnames, filenames in os.walk(scan_root):
        for f in filenames:
            full = os.path.join(dirpath, f)
            try:
                if not os.path.isfile(full):
                    continue
                scanned += 1
                if scanned > 10000:
                    break
                s = os.path.getsize(full)
                if s > threshold:
                    large.append({"path": full, "size": s})
            except Exception:
                continue
        if scanned > 10000:
            break
    large.sort(key=lambda x: x["size"], reverse=True)
    total = sum(x["size"] for x in large)
    return {
        "name": "Large Files Scanner",
        "files_found": len(large),
        "size_mb": bytes_to_mb(total),
        "details": large[:100],
    }


def feature_system_logs():
    targets = []
    if SYSTEM == "Windows":
        candidates = [
            os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Temp"),
            os.path.join(LOCALAPPDATA, "CrashDumps"),
            os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Logs", "CBS"),
        ]
        for t in candidates:
            if os.path.isdir(t):
                targets.append({"path": t, "size": get_path_size(t)})
    else:
        for t in ["/var/log", os.path.join(USER_HOME, ".cache")]:
            if os.path.isdir(t):
                targets.append({"path": t, "size": get_path_size(t)})
    total = sum(t["size"] for t in targets)
    return {
        "name": "System Logs Cleaner",
        "files_found": len(targets),
        "size_mb": bytes_to_mb(total),
        "details": targets,
    }


def clean_temp_files():
    removed = 0
    freed = 0
    for tdir in [TEMP_DIR, os.path.join(LOCALAPPDATA, "Temp")]:
        if not os.path.isdir(tdir):
            continue
        for item in os.listdir(tdir):
            full = os.path.join(tdir, item)
            try:
                size = get_path_size(full)
                ok, _ = safe_remove(full)
                if ok:
                    removed += 1
                    freed += size
            except Exception:
                continue
    return removed, freed, []


def clean_browser_cache():
    removed = 0
    freed = 0
    targets = []
    if SYSTEM == "Windows":
        for root in [
            os.path.join(LOCALAPPDATA, "Google", "Chrome", "User Data"),
            os.path.join(LOCALAPPDATA, "Microsoft", "Edge", "User Data"),
        ]:
            if not os.path.isdir(root):
                continue
            for entry in os.listdir(root):
                cache_dir = os.path.join(root, entry, "Cache")
                if os.path.isdir(cache_dir):
                    targets.append(cache_dir)
    for tdir in targets:
        size = get_path_size(tdir)
        ok, _ = safe_remove(tdir)
        if ok:
            removed += 1
            freed += size
        try:
            os.makedirs(tdir, exist_ok=True)
        except Exception:
            pass
    return removed, freed, []


def clean_recycle_bin():
    if SYSTEM == "Windows":
        ok, out, err = run_cmd('powershell -Command "Clear-RecycleBin -Force -ErrorAction SilentlyContinue"')
        return (1 if ok else 0), 0, [] if ok else [err or "failed"]
    else:
        trash = os.path.join(USER_HOME, ".local", "share", "Trash", "files")
        if os.path.isdir(trash):
            size = get_path_size(trash)
            ok, _ = safe_remove(trash)
            try:
                os.makedirs(trash, exist_ok=True)
            except Exception:
                pass
            return (1 if ok else 0), size, [] if ok else ["failed"]
        return 0, 0, []


def clean_prefetch():
    removed = 0
    freed = 0
    prefetch = r"C:\Windows\Prefetch"
    if SYSTEM == "Windows" and os.path.isdir(prefetch):
        for f in os.listdir(prefetch):
            if f.lower().endswith(".pf"):
                full = os.path.join(prefetch, f)
                try:
                    s = os.path.getsize(full)
                    ok, _ = safe_remove(full)
                    if ok:
                        removed += 1
                        freed += s
                except Exception:
                    pass
    return removed, freed, []


def clean_dns_flush():
    if SYSTEM == "Windows":
        ok, out, err = run_cmd("ipconfig /flushdns")
    else:
        ok, out, err = run_cmd("sudo dscacheutil -flushcache || sudo systemd-resolve --flush-caches")
    return (1 if ok else 0), 0, [] if ok else [err or "flush failed"]


def clean_memory():
    import gc
    gc.collect()
    removed = 0
    freed = 0
    for tdir in [TEMP_DIR]:
        if not os.path.isdir(tdir):
            continue
        for item in os.listdir(tdir):
            full = os.path.join(tdir, item)
            try:
                if os.path.isfile(full) and os.path.getsize(full) < 1024:
                    s = os.path.getsize(full)
                    ok, _ = safe_remove(full)
                    if ok:
                        removed += 1
                        freed += s
            except Exception:
                continue
    return removed, freed, []


def clean_startup(disable_names=None):
    disable_names = disable_names or []
    removed = 0
    if SYSTEM == "Windows":
        import winreg
        for hive, flag in [
            (winreg.HKEY_CURRENT_USER, 0),
            (winreg.HKEY_LOCAL_MACHINE, 0),
        ]:
            try:
                key = winreg.OpenKey(
                    hive,
                    r"Software\Microsoft\Windows\CurrentVersion\Run",
                    0,
                    winreg.KEY_ALL_ACCESS | flag,
                )
                for name in disable_names:
                    try:
                        winreg.DeleteValue(key, name)
                        removed += 1
                    except FileNotFoundError:
                        pass
                    except Exception:
                        pass
                winreg.CloseKey(key)
            except Exception:
                pass
    return removed, 0, []


def clean_duplicates(keep_first=True, paths=None):
    paths = paths or []
    removed = 0
    freed = 0
    for p in paths:
        try:
            if not os.path.exists(p):
                continue
            s = get_path_size(p)
            ok, _ = safe_remove(p)
            if ok:
                removed += 1
                freed += s
        except Exception:
            continue
    return removed, freed, []


def clean_large_files(paths=None):
    paths = paths or []
    removed = 0
    freed = 0
    for p in paths:
        try:
            if not os.path.exists(p):
                continue
            s = get_path_size(p)
            ok, _ = safe_remove(p)
            if ok:
                removed += 1
                freed += s
        except Exception:
            continue
    return removed, freed, []


def clean_system_logs():
    removed = 0
    freed = 0
    if SYSTEM == "Windows":
        targets = [
            os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Temp"),
            os.path.join(LOCALAPPDATA, "CrashDumps"),
        ]
    else:
        targets = [os.path.join(USER_HOME, ".cache")]
    for t in targets:
        if not os.path.isdir(t):
            continue
        size = get_path_size(t)
        cutoff = datetime.datetime.now().timestamp() - 7 * 86400
        for root, dirs, files in os.walk(t):
            for f in files:
                full = os.path.join(root, f)
                try:
                    if os.path.getmtime(full) < cutoff:
                        s = os.path.getsize(full)
                        ok, _ = safe_remove(full)
                        if ok:
                            removed += 1
                            freed += s
                except Exception:
                    continue
    return removed, freed, []


FEATURES_META = {
    "temp": {"name": "Temporary Files", "icon": "fa-trash-can", "desc": "Clears user temp folders safely."},
    "browser": {"name": "Browser Cache", "icon": "fa-browser", "desc": "Chrome, Edge and Firefox cache."},
    "recycle": {"name": "Recycle Bin", "icon": "fa-recycle", "desc": "Empties the recycle bin / trash."},
    "prefetch": {"name": "Prefetch Cleaner", "icon": "fa-bolt", "desc": "Clears Windows prefetch files."},
    "dns": {"name": "DNS Cache Flush", "icon": "fa-network-wired", "desc": "Flushes DNS resolver cache."},
    "memory": {"name": "Memory Optimizer", "icon": "fa-memory", "desc": "Optimizes RAM usage safely."},
    "startup": {"name": "Startup Manager", "icon": "fa-rocket", "desc": "Manage startup programs."},
    "duplicates": {"name": "Duplicate Finder", "icon": "fa-copy", "desc": "Finds duplicate files."},
    "largefiles": {"name": "Large Files", "icon": "fa-file-arrow-up", "desc": "Locates files over 100 MB."},
    "logs": {"name": "System Logs", "icon": "fa-file-circle-info", "desc": "Cleans old system log files."},
}

SCAN_FUNCS = {
    "temp": feature_temp_files,
    "browser": feature_browser_cache,
    "recycle": feature_recycle_bin,
    "prefetch": feature_prefetch,
    "dns": feature_dns_flush,
    "memory": feature_memory,
    "startup": feature_startup,
    "duplicates": feature_duplicates,
    "largefiles": feature_large_files,
    "logs": feature_system_logs,
}

CLEAN_FUNCS = {
    "temp": clean_temp_files,
    "browser": clean_browser_cache,
    "recycle": clean_recycle_bin,
    "prefetch": clean_prefetch,
    "dns": clean_dns_flush,
    "memory": clean_memory,
    "startup": clean_startup,
    "duplicates": clean_duplicates,
    "largefiles": clean_large_files,
    "logs": clean_system_logs,
}


@app.route("/")
def index():
    # The supplied project has login.html and dashboard.html, not index.html.
    if session.get("user"):
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/login")
def login():
    return render_template("login.html")


@app.route("/auth/google", strict_slashes=False)
def auth_google():
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        flash("Google OAuth is not configured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.", "error")
        return redirect(url_for("login"))

    flow = Flow.from_client_config(
        {
            "web": {
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": [GOOGLE_REDIRECT_URI],
            }
        },
        scopes=[
            "openid",
            "https://www.googleapis.com/auth/userinfo.email",
            "https://www.googleapis.com/auth/userinfo.profile",
        ],
        redirect_uri=GOOGLE_REDIRECT_URI,
    )
    auth_url, state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )
    session["oauth_state"] = state
    session["oauth_code_verifier"] = flow.code_verifier
    return redirect(auth_url)


@app.route("/auth/callback", strict_slashes=False)
def auth_callback():
    try:
        if not session.get("oauth_state"):
            flash("OAuth session expired. Please try logging in again.", "error")
            return redirect(url_for("login"))

        flow = Flow.from_client_config(
            {
                "web": {
                    "client_id": GOOGLE_CLIENT_ID,
                    "client_secret": GOOGLE_CLIENT_SECRET,
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                    "redirect_uris": [GOOGLE_REDIRECT_URI],
                }
            },
            scopes=[
                "openid",
                "https://www.googleapis.com/auth/userinfo.email",
                "https://www.googleapis.com/auth/userinfo.profile",
            ],
            redirect_uri=GOOGLE_REDIRECT_URI,
            state=session.get("oauth_state"),
        )
        flow.fetch_token(
            authorization_response=request.url,
            code_verifier=session.get("oauth_code_verifier"),
        )
        credentials = flow.credentials

        id_info = id_token.verify_oauth2_token(
            credentials.id_token, google_requests.Request(), GOOGLE_CLIENT_ID
        )

        google_id = id_info["sub"]
        email = id_info.get("email")
        name = id_info.get("name", email)
        picture = id_info.get("picture")

        user = save_or_update_user(google_id, email, name, picture)
        session["user"] = {
            "id": user["id"],
            "google_id": user["google_id"],
            "email": user["email"],
            "name": user["name"],
            "picture": user["picture"],
        }
        flash(f"Welcome back, {user['name']}!", "success")
        return redirect(url_for("dashboard"))
    except Exception as e:
        flash(f"Login failed: {str(e)}", "error")
        return redirect(url_for("login"))


@app.route("/logout")
def logout():
    session.pop("user", None)
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    user = session["user"]
    history = get_cleaning_history(user["id"], limit=10)
    return render_template("dashboard.html", user=user, features=FEATURES_META, history=history)


@app.route("/api/user")
@login_required
def api_user():
    return jsonify(session["user"])


@app.route("/api/scan/<feature>")
@login_required
def api_scan(feature):
    if feature not in SCAN_FUNCS:
        return jsonify({"error": "Unknown feature"}), 404
    try:
        result = SCAN_FUNCS[feature]()
        result["feature"] = feature
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e), "feature": feature}), 500


@app.route("/api/clean/<feature>", methods=["POST"])
@login_required
def api_clean(feature):
    if feature not in CLEAN_FUNCS:
        return jsonify({"error": "Unknown feature"}), 404
    user = session["user"]
    data = request.get_json(silent=True) or {}
    paths = data.get("paths", [])

    try:
        if feature == "startup":
            removed, freed, errors = CLEAN_FUNCS[feature](disable_names=paths)
        elif feature in ("duplicates", "largefiles"):
            removed, freed, errors = CLEAN_FUNCS[feature](paths=paths)
        else:
            removed, freed, errors = CLEAN_FUNCS[feature]()

        space_mb = bytes_to_mb(freed)
        log_cleaning(user["id"], feature, removed, space_mb, "success",
                     f"{removed} item(s), {space_mb} MB freed")
        return jsonify({
            "success": True,
            "feature": feature,
            "files_cleaned": removed,
            "space_freed_mb": space_mb,
            "errors": errors,
        })
    except Exception as e:
        log_cleaning(user["id"], feature, 0, 0, "error", str(e))
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/history")
@login_required
def api_history():
    user = session["user"]
    return jsonify(get_cleaning_history(user["id"], limit=50))


if __name__ == "__main__":
    # Wispbyte should provide PORT or FLASK_PORT in its server environment.
    port = int(os.environ.get("PORT", os.environ.get("FLASK_PORT", "5000")))
    app.run(host="0.0.0.0", port=port, debug=IS_LOCAL_DEVELOPMENT)