# SongSlipDB Link — core
# Copyright (C) 2026 SongSlipDB Digital Platforms Inc.
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License version 3 as published
# by the Free Software Foundation.
#
# This program is distributed in the hope that it will be useful, but
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY
# or FITNESS FOR A PARTICULAR PURPOSE. See the GNU General Public License
# (the LICENSE file) for more details.
#
# Additional term (GPL v3 section 7e): no rights are granted to use the
# names "SongSlipDB Link" and "SongSlipDB" or their logos.

"""
ssdb_link_core.py - SongSlipDB Link: everything except the window.
SongSlipDB Digital Platforms Inc.

  * kmapi()            - the SongSlipDB web API (same one KaraokeMax Pro uses)
  * TrackIndex         - finds the file for a request (exact path, the end of a
                         path, artist + title, or the file name)
  * VirtualDJPlayer    - keeps a "SongSlipDB Requests" list in VirtualDJ
  * MixxxPlayer        - keeps a "SongSlipDB Requests" playlist in Mixxx's library
  * PCDJPlayer         - puts requested song files in a folder that PCDJ DEX or LYRX
                         shows under Favorites (works with DEX 3, DEX 4 and LYRX)
  * M3UPlayer          - keeps a "SongSlipDB Requests.m3u" file to import into any
                         other DJ software
  * SeratoPlayer       - keeps a "SongSlipDB Requests" crate in Serato DJ
  * RockItPlayer       - sends requests to RockIt Pro DJ's request server
  * scan_library()     - scans music folders with full paths (+ MP3 tags)
  * Settings           - settings file (never holds the password)

Runs on Windows and macOS (RockIt is Windows only).
"""

import hashlib
import html
import json
import ntpath
import os
import re
import select
import shutil
import socket
import sqlite3
import ssl
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

APP_NAME    = 'SongSlipDB Link'
APP_VERSION = '1.6'
CLIENT_NAME = 'SongSlipDBLink'
IS_WIN      = sys.platform.startswith('win')
IS_MAC      = sys.platform == 'darwin'

API_URL      = os.environ.get('SSDB_API_URL', 'https://www.songslipdb.com/kmapi.php')
LOCATE_URL   = 'https://www.songslipdb.com/kmapi_locate.html'
HTTP_TIMEOUT = 20.0
LIST_NAME    = 'SongSlipDB Requests'

RADIUS_MIN_M, RADIUS_MAX_M, RADIUS_DEFAULT_M = 20, 4000, 60
UPLOAD_BATCH = 400
SENT_KEEP    = 1000
ROCKIT_PLAYED_SECONDS = 30   # a request counts as played once RockIt has played it this long


# =============================================================================
#  Settings
# =============================================================================

def settings_dir() -> str:
    if IS_WIN:
        base = os.environ.get('APPDATA') or os.path.expanduser('~')
    elif IS_MAC:
        base = os.path.expanduser('~/Library/Application Support')
    else:
        base = os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config')
    if os.environ.get('SSDB_LINK_HOME'):
        base = os.environ['SSDB_LINK_HOME']
    d = os.path.join(base, 'SongSlipDB', 'SongSlipDB Link')
    old = os.path.join(base, 'CG' + 'Appz', 'SongSlipDB Link')     # settings from earlier Link builds
    if not os.path.isdir(d) and os.path.isdir(old):
        try:
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.move(old, d)
            try:
                os.rmdir(os.path.dirname(old))          # only if now empty
            except OSError:
                pass
        except OSError:
            pass
    os.makedirs(d, exist_ok=True)
    return d


DEFAULTS = {
    'email': '',
    'player': 'virtualdj',          # virtualdj | mixxx | pcdj | rockit | m3u  (serato kept, not offered)
    'vdj_folder': '',               # VirtualDJ's home folder (auto when empty)
    'serato_folder': '',            # the _Serato_ folder (auto when empty)
    'rockit_host': '127.0.0.1',
    'rockit_port': 5150,
    'rockit_library': '',           # RITracks.rdf (auto when empty)
    'pcdj_folder': '',              # PCDJ DEX / LYRX: folder for requested song files (auto when empty)
    'mixxx_folder': '',             # Mixxx's settings folder with mixxxdb.sqlite (auto when empty)
    'm3u_folder': '',               # Other (M3U file): folder for SongSlipDB Requests.m3u (auto when empty)
    'poll_seconds': 8,
    'send_singer_message': True,    # RockIt only
    'remove_when_played': True,     # remove a request once the player has played it (not M3U)
    'scan_folders': [],
    'scan_zip': True, 'scan_mp3': True, 'scan_mp4': True,
    'read_tags': True,
    'venues': [],                   # [{name, lat, lon, radius}]
    'venue': None,                  # the location used for shows (or None)
    'sent': {},                     # RockIt: user_id -> request ids already sent
    'remember_me': False,           # keep the password (Windows: encrypted for this Windows user)
    'saved_password': '',           # DPAPI-encrypted, base64 (never plain text)
    'remove_on_send': False,        # remove a request from SongSlipDB once the player has it
    'handed': {},                   # user_id -> [{req, path, at}] sent to the player and removed
    'last_update_check': 0,
}


def protect_text(text: str) -> str:
    """Encrypt for this Windows user (DPAPI) -> base64. Empty if it can't be protected."""
    if not IS_WIN or not text:
        return ''
    try:
        import base64
        import ctypes
        from ctypes import wintypes

        class BLOB(ctypes.Structure):
            _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_char))]
        raw = text.encode('utf-8')
        buf = ctypes.create_string_buffer(raw, len(raw))
        src, out = BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), BLOB()
        if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(src), 'SongSlipDB Link', None, None, None,
                                                      0x1, ctypes.byref(out)):   # UI_FORBIDDEN
            return ''
        try:
            return base64.b64encode(ctypes.string_at(out.pbData, out.cbData)).decode('ascii')
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)
    except Exception:
        return ''


def unprotect_text(blob: str) -> str:
    if not IS_WIN or not blob:
        return ''
    try:
        import base64
        import ctypes
        from ctypes import wintypes

        class BLOB(ctypes.Structure):
            _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_char))]
        raw = base64.b64decode(blob)
        buf = ctypes.create_string_buffer(raw, len(raw))
        src, out = BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), BLOB()
        if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None,
                                                        0x1, ctypes.byref(out)):
            return ''
        try:
            return ctypes.string_at(out.pbData, out.cbData).decode('utf-8')
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)
    except Exception:
        return ''


# =============================================================================
#  Automatic update (single-file SongSlipDB Link.exe)
# =============================================================================
# Publish on the site, for example:
#   {"version": "1.6", "url": "https://www.songslipdb.com/downloads/SongSlipDB_Link.zip",
#    "sha256": "<sha256 of that zip>", "notes": "What's new..."}
# "url" may point at the zip (with SongSlipDB Link.exe inside) or straight at the .exe.
UPDATE_CHECK_URL = 'https://www.songslipdb.com/link_version.json'
UPDATE_EXE_NAME = 'SongSlipDB Link.exe'


def version_tuple(v) -> tuple:
    return tuple(int(x) for x in re.findall(r'\d+', str(v))[:4])


def update_work_dir() -> str:
    import tempfile
    return os.path.join(tempfile.gettempdir(), 'SongSlipDB_Link_Update')


def check_update(timeout: float = 8) -> dict:
    req = urllib.request.Request(UPDATE_CHECK_URL, headers={'User-Agent': f'{CLIENT_NAME}/{APP_VERSION}',
                                                           'Cache-Control': 'no-cache'})
    with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as r:
        info = json.loads(r.read().decode('utf-8', 'replace'))
    if not isinstance(info, dict) or not info.get('version'):
        raise ValueError('the version file has no "version"')
    return info


def download_update(url: str, sha256: str = '', progress=lambda got, total: None, cancelled=lambda: False) -> str:
    """Download the new release, check it, and return the path of the new exe in %TEMP%."""
    import zipfile
    base = update_work_dir()
    shutil.rmtree(base, ignore_errors=True)
    os.makedirs(base, exist_ok=True)
    is_zip = not url.lower().split('?')[0].endswith('.exe')
    dl = os.path.join(base, 'download.zip' if is_zip else 'new.exe')
    req = urllib.request.Request(url, headers={'User-Agent': f'{CLIENT_NAME}/{APP_VERSION}'})
    h, got = hashlib.sha256(), 0
    with urllib.request.urlopen(req, timeout=30, context=ssl.create_default_context()) as r, open(dl, 'wb') as f:
        total = int(r.headers.get('Content-Length') or 0)
        while True:
            if cancelled():
                raise RuntimeError('cancelled')
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            got += len(chunk)
            progress(got, total)
    if total and got != total:
        raise RuntimeError('the download was incomplete')
    if sha256 and h.hexdigest().lower() != sha256.strip().lower():
        raise RuntimeError('the download is damaged (checksum does not match)')
    if not is_zip:
        return dl
    with zipfile.ZipFile(dl) as z:
        if z.testzip() is not None:
            raise RuntimeError('the downloaded zip is damaged')
        exes = [n for n in z.namelist() if n.lower().endswith('.exe') and not n.endswith('/')]
        pick = [n for n in exes if os.path.basename(n).lower() == UPDATE_EXE_NAME.lower()] or \
               [n for n in exes if os.path.basename(n).lower().startswith('songslipdb link')]
        if not pick:
            raise RuntimeError("the download doesn't contain " + UPDATE_EXE_NAME)
        out = os.path.join(base, 'new.exe')
        with z.open(pick[0]) as src, open(out, 'wb') as dst:     # only this one file is written
            shutil.copyfileobj(src, dst)
    try:
        os.remove(dl)
    except OSError:
        pass
    return out


def can_replace(target: str) -> bool:
    """Can we write next to the running exe (e.g. not in Program Files without admin)?"""
    probe = os.path.join(os.path.dirname(target), '.ssdb-link-write-test')
    try:
        with open(probe, 'wb') as f:
            f.write(b'x')
        os.remove(probe)
        return True
    except OSError:
        return False


def launch_replacer(new_exe: str, target: str, pid: int):
    """Windows: a small hidden script waits for this Link to close, swaps in the new exe,
    starts it again and deletes itself."""
    import subprocess
    script = os.path.join(update_work_dir(), 'update.cmd')
    lines = [
        '@echo off',
        ':wait',
        f'tasklist /FI "PID eq {pid}" 2>NUL | find "{pid}" >NUL',
        'if not errorlevel 1 (ping -n 2 127.0.0.1 >NUL & goto wait)',
        'set n=0',
        ':copy',
        f'copy /Y "{new_exe}" "{target}" >NUL && goto run',
        'set /a n+=1',
        'if %n% GEQ 30 goto done',
        'ping -n 2 127.0.0.1 >NUL',
        'goto copy',
        ':run',
        f'start "" "{target}"',
        ':done',
        f'del "{new_exe}" >NUL 2>&1',
        '(goto) 2>NUL & del "%~f0"',
    ]
    with open(script, 'w', encoding='mbcs' if IS_WIN else 'utf-8', newline='\r\n') as f:
        f.write('\n'.join(lines) + '\n')
    flags = 0x08000000 | 0x00000200 if IS_WIN else 0          # CREATE_NO_WINDOW | NEW_PROCESS_GROUP
    subprocess.Popen(['cmd.exe', '/c', script], cwd=update_work_dir(), creationflags=flags, close_fds=True)


class Settings:
    def __init__(self):
        self.path = os.path.join(settings_dir(), 'settings.json')
        self.data = json.loads(json.dumps(DEFAULTS))
        self._lock = threading.RLock()     # the window and the worker both change and save
        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                for k in DEFAULTS:
                    if k in saved:
                        self.data[k] = saved[k]
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f'[settings] {e}', file=sys.stderr)

    def get(self, k, default=None):
        return self.data.get(k, default)

    def set(self, k, v, save=True):
        with self._lock:
            self.data[k] = v
            if save:
                self.save()

    def save(self):
        with self._lock:
            tmp = self.path + '.tmp'
            try:
                with open(tmp, 'w', encoding='utf-8') as f:
                    json.dump(self.data, f, indent=2)
                os.replace(tmp, self.path)
            except Exception as e:
                print(f'[settings] could not save: {e}', file=sys.stderr)


# =============================================================================
#  SongSlipDB web API
# =============================================================================

def kmapi(action: str, payload: dict = None, token: str = '', timeout: float = HTTP_TIMEOUT) -> dict:
    """POST {"action": ..., ...} to kmapi.php. Never raises."""
    body = dict(payload or {})
    body['action'] = action
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json',
               'User-Agent': f'{CLIENT_NAME}/{APP_VERSION}'}
    if token:
        headers['X-KM-Token'] = token
    req = urllib.request.Request(API_URL, data=json.dumps(body).encode('utf-8'),
                                 headers=headers, method='POST')
    ctx = ssl.create_default_context() if API_URL.lower().startswith('https') else None
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        try:
            parsed = json.loads(e.read().decode('utf-8', 'replace'))
            if isinstance(parsed, dict):
                parsed.setdefault('success', False)
                if e.code == 401:
                    parsed['auth'] = False
                return parsed
        except Exception:
            pass
        r = {'success': False, 'error': f'SongSlipDB server error (HTTP {e.code}).'}
        if e.code == 401:
            r['auth'] = False
        return r
    except Exception as e:
        return {'success': False, 'reason': 'connection',
                'error': f'Could not reach SongSlipDB - check your internet connection. ({getattr(e, "reason", e)})'}
    try:
        parsed = json.loads(raw)
    except Exception:
        return {'success': False, 'error': f'Unexpected reply from SongSlipDB: {raw[:120]}'}
    return parsed if isinstance(parsed, dict) else {'success': False, 'error': 'Unexpected reply from SongSlipDB.'}


def clean_radius(v) -> int:
    try:
        v = int(round(float(v)))
    except (TypeError, ValueError):
        return RADIUS_DEFAULT_M
    return max(RADIUS_MIN_M, min(RADIUS_MAX_M, v))


def parse_coords(text: str):
    """'42.99234, -79.24851' (optionally '± 15 m' after it) -> (lat, lon, accuracy) or None."""
    if not text:
        return None
    acc = None
    m = re.match(r'^\s*(.+?)\s*±\s*(\d+(?:\.\d+)?)\s*m?\s*$', text)
    if m:
        text, acc = m.group(1), float(m.group(2))
    m = re.match(r'^\s*\(?\s*(-?\d{1,3}(?:\.\d+)?)\s*[, ]\s*(-?\d{1,3}(?:\.\d+)?)\s*\)?\s*$', text)
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    return lat, lon, acc


# =============================================================================
#  Matching a request to a file
# =============================================================================

_BRACKETS = re.compile(r'\([^)]*\)|\[[^\]]*\]|\{[^}]*\}')
_FEAT     = re.compile(r'\b(feat|featuring|ft|with)\b\.?.*$')
_NONWORD  = re.compile(r'[^0-9a-z]+')


def norm_text(s: str, artist: bool = False) -> str:
    s = html.unescape(s or '').lower().replace('&', ' and ').replace('+', ' and ')
    s = _BRACKETS.sub(' ', s)
    s = _FEAT.sub(' ', s)
    s = _NONWORD.sub(' ', s).strip()
    if artist and s.startswith('the '):
        s = s[4:]
    return ' '.join(s.split())


def is_full_path(p: str) -> bool:
    if not p:
        return False
    return bool(re.match(r'^[A-Za-z]:[\\/]', p) or p.startswith('\\\\') or p.startswith('/'))


def win_path(p: str) -> str:
    """D:/Music/a/b.mp3 or mixed slashes -> D:\\Music\\a\\b.mp3 (drive and UNC paths only)."""
    if p and (re.match(r'^[A-Za-z]:[\\/]', p) or p.startswith('\\\\') or p.startswith('//')):
        return ntpath.normpath(p)
    return p


def _tail_key(p: str) -> str:
    return p.replace('\\', '/').strip('/').lower()


class TrackIndex:
    """Songs this computer has, from the Link's own library scan and/or the
    player's own database. find() returns a full path that exists here."""

    def __init__(self):
        self.count = 0
        self.by_path, self.by_key, self.by_title, self.by_stem, self.by_tail = {}, {}, {}, {}, {}

    def add(self, path: str, artist: str = '', title: str = ''):
        if not path:
            return
        self.count += 1
        key = _tail_key(path)
        self.by_path.setdefault(key, path)
        i = key.find('/')
        while i != -1:
            self.by_tail.setdefault(key[i + 1:], []).append(path)
            i = key.find('/', i + 1)
        ar, ti = norm_text(artist, artist=True), norm_text(title)
        if ti:
            self.by_key.setdefault((ar, ti), []).append(path)
            if ar:
                self.by_key.setdefault((ti, ar), []).append(path)    # swapped tags
            self.by_title.setdefault(ti, []).append((ar, path))
        stem = norm_text(os.path.splitext(key.rsplit('/', 1)[-1])[0])
        if stem:
            self.by_stem.setdefault(stem, []).append(path)

    def merge(self, other: 'TrackIndex'):
        for k, v in other.by_path.items():
            self.by_path.setdefault(k, v)
        for name in ('by_key', 'by_title', 'by_stem', 'by_tail'):
            mine, theirs = getattr(self, name), getattr(other, name)
            for k, v in theirs.items():
                mine.setdefault(k, []).extend(v)
        self.count += other.count

    @staticmethod
    def _pick(paths, exists=os.path.exists):
        seen = []
        for p in paths:
            if p not in seen:
                seen.append(p)
        for p in seen:
            if exists(p):
                return p
        return ''

    def find(self, req: dict, exists=os.path.exists) -> str:
        fp = (req.get('Filepath') or '').strip()
        if fp:                                           # the player's own spelling of the path first
            key = _tail_key(fp)
            hit = self.by_path.get(key)
            if hit and exists(hit):
                return hit
        if fp and is_full_path(fp) and exists(fp):
            return fp
        if fp:
            if '/' in key:                                   # "Artist/Album/song.mp3" from the web scanner
                found = self._pick(self.by_tail.get(key, []), exists)
                if found:
                    return found
        raw_ar = (req.get('ArtistName') or '').strip()
        raw_ti = (req.get('TrackName') or '').strip()
        tries = [(raw_ar, raw_ti)]
        if not raw_ar and '-' in raw_ti:
            a, t = raw_ti.split('-', 1)
            tries.append((a.strip(), t.strip()))
        for a, t in tries:
            ar, ti = norm_text(a, artist=True), norm_text(t)
            if ti:
                found = self._pick(self.by_key.get((ar, ti), []), exists)
                if found:
                    return found
        q = norm_text(' '.join(x for x in (raw_ar, raw_ti) if x))
        if q:
            found = self._pick(self.by_stem.get(q, []), exists)
            if found:
                return found
            if len(tries) > 1 and len(q.split()) >= 3:      # cut-short "& Dunn-Boot Scootin' Boogie"
                tail = ' ' + q
                found = self._pick([p for st, ps in self.by_stem.items() if st.endswith(tail) for p in ps], exists)
                if found:
                    return found
        for a, t in tries:
            ar, ti = norm_text(a, artist=True), norm_text(t)
            if ar and ti:
                near = [p for x, p in self.by_title.get(ti, []) if x and (x in ar or ar in x)]
                found = self._pick(near, exists)
                if found:
                    return found
        return ''

    # ---- loaders ----
    def save(self, path: str, rows):
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(rows, f)
        os.replace(tmp, path)

    @classmethod
    def from_rows(cls, rows):
        idx = cls()
        for r in rows:
            if isinstance(r, (list, tuple)) and r:
                idx.add(r[0], r[1] if len(r) > 1 else '', r[2] if len(r) > 2 else '')
        return idx

    @classmethod
    def load_rows(cls, path: str):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return cls.from_rows(json.load(f))
        except Exception:
            return cls()


# =============================================================================
#  Players
# =============================================================================

class PlayerError(Exception):
    pass


def _write_atomic(path: str, data: bytes):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.ssdb-tmp'
    with open(tmp, 'wb') as f:
        f.write(data)
    os.replace(tmp, path)


class VirtualDJPlayer:
    """A "SongSlipDB Requests" list in VirtualDJ's own lists.
    VirtualDJ 2024+: MyLists/<name>.vdjfolder (XML).  Older: Playlists/<name>.m3u."""
    key, label = 'virtualdj', 'VirtualDJ'
    folder_hint = "VirtualDJ's home folder (the one with database.xml and MyLists)"

    @staticmethod
    def default_folders():
        home = os.path.expanduser('~')
        if IS_WIN:
            c = [os.path.join(os.environ.get('LOCALAPPDATA', ''), 'VirtualDJ'),
                 os.path.join(home, 'Documents', 'VirtualDJ'),
                 os.path.join(home, 'OneDrive', 'Documents', 'VirtualDJ'),
                 os.path.join(os.environ.get('APPDATA', ''), 'VirtualDJ')]
        else:
            c = [os.path.join(home, 'Library', 'Application Support', 'VirtualDJ'),
                 os.path.join(home, 'Documents', 'VirtualDJ')]
        return [p for p in c if p and os.path.isabs(p) and os.path.basename(p) == 'VirtualDJ']

    @classmethod
    def detect(cls) -> str:
        for p in cls.default_folders():
            if os.path.isfile(os.path.join(p, 'database.xml')) or os.path.isdir(os.path.join(p, 'MyLists')) \
                    or os.path.isfile(os.path.join(p, 'settings.xml')):
                return p
        return ''

    def __init__(self, folder: str):
        self.folder = folder
        self._last = None
        self._hist_key = None
        self._hist = []

    def history_file(self) -> str:
        """Today's history: the newest .m3u in VirtualDJ's History folder (VirtualDJ
        adds a song once it has played for its history delay, about 45 s)."""
        hdir = os.path.join(self.folder, 'History')
        try:
            files = [os.path.join(hdir, f) for f in os.listdir(hdir) if f.lower().endswith('.m3u')]
        except OSError:
            return ''
        files = [f for f in files if os.path.isfile(f)]
        return max(files, key=os.path.getmtime) if files else ''

    def history(self):
        """[(played_at_epoch, path, artist, title)] from today's history file.
        Re-read only when the file changes."""
        f = self.history_file()
        if not f:
            return []
        try:
            st = os.stat(f)
        except OSError:
            return self._hist
        key = (f, st.st_mtime, st.st_size)
        if key == self._hist_key:
            return self._hist
        try:
            with open(f, 'rb') as fh:
                raw = fh.read()
            try:
                text = raw.decode('utf-8-sig')
            except UnicodeDecodeError:
                text = raw.decode('cp1252', errors='replace')
        except OSError:
            return self._hist
        out, meta = [], None
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.upper().startswith('#EXTVDJ:'):
                g = lambda t: (re.search(r'<%s>(.*?)</%s>' % (t, t), line, re.S) or [None, ''])[1]
                ts = g('lastplaytime')
                meta = (int(ts) if ts.isdigit() else int(st.st_mtime), html.unescape(g('artist')), html.unescape(g('title')))
            elif line.startswith('#'):
                continue
            else:
                ts, a, t = meta if meta else (int(st.st_mtime), '', '')
                out.append((ts, line, a, t))
                meta = None
        self._hist_key, self._hist = key, out
        return out

    def list_path(self) -> str:
        if os.path.isdir(os.path.join(self.folder, 'MyLists')) or not os.path.isdir(os.path.join(self.folder, 'Playlists')):
            return os.path.join(self.folder, 'MyLists', LIST_NAME + '.vdjfolder')
        return os.path.join(self.folder, 'Playlists', LIST_NAME + '.m3u')

    def check(self) -> str:
        if not self.folder or not os.path.isdir(self.folder):
            raise PlayerError("VirtualDJ's folder wasn't found. Click Browse and pick it "
                              '(it holds database.xml and the MyLists folder).')
        return f'Requests will appear in VirtualDJ under Lists as "{LIST_NAME}" ({self.list_path()}).'

    def load_index(self) -> TrackIndex:
        """VirtualDJ's own database.xml: <Song FilePath=...><Tags Author=... Title=.../></Song>"""
        idx = TrackIndex()
        db = os.path.join(self.folder, 'database.xml')
        if not os.path.isfile(db):
            return idx
        try:
            path = artist = title = None
            for ev, el in ET.iterparse(db, events=('start', 'end')):
                if ev == 'start' and el.tag == 'Song':
                    path, artist, title = el.get('FilePath'), '', ''
                elif ev == 'start' and el.tag == 'Tags' and path is not None:
                    artist, title = el.get('Author', ''), el.get('Title', '')
                elif ev == 'end' and el.tag == 'Song':
                    if path:
                        idx.add(path, artist, title)
                    path = None
                    el.clear()
        except ET.ParseError:
            pass
        return idx

    def update(self, items) -> bool:
        """items: [(request, path)] in queue order. Rewrites the list only if it changed."""
        target = self.list_path()
        if target.endswith('.vdjfolder'):
            root = ET.Element('VirtualFolder', {'noDuplicates': 'no', 'ordered': 'yes'})
            for i, (req, path) in enumerate(items):
                attrs = {'path': path, 'idx': str(i)}
                try:
                    attrs['size'] = str(os.path.getsize(path))
                except OSError:
                    pass
                if req.get('ArtistName'):
                    attrs['artist'] = req['ArtistName']
                if req.get('TrackName'):
                    attrs['title'] = req['TrackName']
                ET.SubElement(root, 'song', attrs)
            data = b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding='utf-8')
        else:
            lines = ['#EXTM3U'] + [f"#EXTINF:-1,{r.get('ArtistName', '')} - {r.get('TrackName', '')}\n{p}" for r, p in items]
            data = ('\n'.join(lines) + '\n').encode('utf-8')
        digest = hashlib.sha1(data).hexdigest()
        if digest == self._last and os.path.isfile(target):
            return False
        _write_atomic(target, data)
        self._last = digest
        return True

    def close(self):
        pass


def _crate_rec(tag: str, payload: bytes) -> bytes:
    return tag.encode('ascii') + struct.pack('>I', len(payload)) + payload


def _u16(s: str) -> bytes:
    return s.encode('utf-16-be')


def build_crate(rel_paths) -> bytes:
    """Serato crate: 'vrsn' header, sort + column records, then one otrk/ptrk per track."""
    data = _crate_rec('vrsn', _u16('1.0/Serato ScratchLive Crate'))
    data += _crate_rec('osrt', _crate_rec('tvcn', _u16('song')) + _crate_rec('brev', b'\x00'))
    for col, width in (('song', '0'), ('artist', '0'), ('bpm', '0'), ('key', '0'), ('length', '0')):
        data += _crate_rec('ovct', _crate_rec('tvcn', _u16(col)) + _crate_rec('tvcw', _u16(width)))
    for p in rel_paths:
        data += _crate_rec('otrk', _crate_rec('ptrk', _u16(p)))
    return data


def read_crate(data: bytes):
    """Paths in a crate (used by the tests and to check what was written)."""
    out, i = [], 0
    while i + 8 <= len(data):
        tag, n = data[i:i + 4].decode('ascii', 'replace'), struct.unpack('>I', data[i + 4:i + 8])[0]
        body = data[i + 8:i + 8 + n]
        if tag == 'otrk':
            j = 0
            while j + 8 <= len(body):
                t2, n2 = body[j:j + 4].decode('ascii', 'replace'), struct.unpack('>I', body[j + 4:j + 8])[0]
                if t2 == 'ptrk':
                    out.append(body[j + 8:j + 8 + n2].decode('utf-16-be'))
                j += 8 + n2
        i += 8 + n
    return out


class SeratoPlayer:
    """A "SongSlipDB Requests" crate. Serato keeps one _Serato_ folder per drive,
    with paths relative to that drive, so songs are grouped by drive."""
    key, label = 'serato', 'Serato DJ'
    folder_hint = 'Your _Serato_ folder (on the computer drive, usually in Music)'

    @staticmethod
    def default_folders():
        return [os.path.join(os.path.expanduser('~'), 'Music', '_Serato_')]

    @classmethod
    def detect(cls) -> str:
        for p in cls.default_folders():
            if os.path.isdir(p):
                return p
        return ''

    def __init__(self, folder: str):
        self.folder = folder
        self._last = {}

    def check(self) -> str:
        if not self.folder or not os.path.isdir(self.folder):
            raise PlayerError("Serato's _Serato_ folder wasn't found. Click Browse and pick it "
                              '(usually Music\\_Serato_ in your user folder).')
        return (f'Requests will appear in Serato as the "{LIST_NAME}" crate. If it doesn\'t update while you '
                'are looking at it, click another crate and back.')

    def load_index(self) -> TrackIndex:
        return TrackIndex()

    def _split(self, path: str):
        """-> (_Serato_ folder for that drive, path relative to the drive)"""
        if re.match(r'^[A-Za-z]:[\\/]', path):                 # Windows drive path
            drive, rest = ntpath.splitdrive(path)
            home_drive = ntpath.splitdrive(self.folder)[0]
            rel = rest.replace('\\', '/').lstrip('/')
            if drive.lower() == home_drive.lower():
                return self.folder, rel
            return ntpath.join(drive + '\\', '_Serato_'), rel
        p = os.path.abspath(path)
        m = re.match(r'^(/Volumes/[^/]+)/(.*)$', p)
        if m:
            return os.path.join(m.group(1), '_Serato_'), m.group(2)
        return self.folder, p.lstrip('/')

    def update(self, items) -> bool:
        groups = {}
        for _req, path in items:
            sfolder, rel = self._split(path)
            groups.setdefault(sfolder, []).append(rel)
        groups.setdefault(self.folder, [])            # always keep the main crate (empty when no requests)
        changed = False
        for sfolder in set(list(groups) + list(self._last)):
            rels = groups.get(sfolder, [])
            data = build_crate(rels)
            digest = hashlib.sha1(data).hexdigest()
            target = os.path.join(sfolder, 'Subcrates', LIST_NAME + '.crate')
            if self._last.get(sfolder) == digest and os.path.isfile(target):
                continue
            try:
                _write_atomic(target, data)
                self._last[sfolder] = digest
                changed = True
            except OSError as e:
                raise PlayerError(f"Couldn't write the Serato crate in {sfolder} ({e}).")
        return changed

    def close(self):
        pass


class RockItPlayer:
    """RockIt Pro DJ's built-in request server (View > Communications Manager).
    One command per packet; the connection is kept open during the show."""
    key, label = 'rockit', 'RockIt Pro DJ'
    folder_hint = "RockIt's library file (RITracks.rdf in the RockIt folder)"
    MAX_BYTES, GAP, CONNECT_WAIT, RETRY_WAIT = 276, 0.45, 0.25, 1.5

    @staticmethod
    def _library_from_ini(folder: str) -> str:
        ini = os.path.join(folder, 'RockitVJ.INI')
        try:
            with open(ini, 'r', encoding='cp1252', errors='replace') as f:
                for line in f:
                    if line.strip().lower().startswith('library='):
                        p = line.split('=', 1)[1].strip()
                        if p and os.path.isfile(p):
                            return p
        except OSError:
            pass
        p = os.path.join(folder, 'RITracks.rdf')
        return p if os.path.isfile(p) else ''

    @classmethod
    def detect(cls) -> str:
        folders = []
        for drive in ('C:\\', 'D:\\'):
            sj = os.path.join(drive, 'SoftJock')
            if os.path.isdir(sj):
                try:
                    folders += sorted((os.path.join(sj, d) for d in os.listdir(sj)
                                       if os.path.isdir(os.path.join(sj, d))), reverse=True)
                except OSError:
                    pass
                folders.append(sj)
        for root in (os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'),
                     os.environ.get('ProgramFiles', r'C:\Program Files')):
            for sub in ('SoftJock\\Rockit Pro DJ', 'SoftJock\\RockitProDJ', 'Rockit Pro DJ', 'RockitProDJ'):
                folders.append(os.path.join(root, sub))
        for folder in folders:
            if os.path.isdir(folder):
                p = cls._library_from_ini(folder)
                if p:
                    return p
        return ''

    def __init__(self, library_file: str, host: str, port: int, send_message: bool = True):
        self.library_file, self.host, self.port = library_file, host, int(port)
        self.send_message = send_message
        self.sock = None
        self.tags = {}                                   # lowercased path -> (artist, title) from RITracks.rdf

    def check(self) -> str:
        if not IS_WIN:
            raise PlayerError('RockIt Pro DJ only runs on Windows.')
        ok, err = self.send([self._pack('SongSlipDB Link connected')])
        if not ok:
            raise PlayerError(err)
        return f'Connected to RockIt at {self.host}:{self.port}.'

    def load_index(self) -> TrackIndex:
        idx = TrackIndex()
        self.tags = {}
        if not self.library_file or not os.path.isfile(self.library_file):
            return idx
        with open(self.library_file, 'rb') as f:
            raw = f.read()
        try:
            text = raw.decode('utf-8')
        except UnicodeDecodeError:
            text = raw.decode('cp1252', errors='replace')
        for block in re.findall(r'<TRK>(.*?)</TRK>', text, re.S):
            g = lambda n: html.unescape((re.search(r'<%s>(.*?)</%s>' % (n, n), block, re.S) or [None, ''])[1]).strip()
            fn = g('FN')
            if fn and '\ufffd' not in fn:
                ar, ti = g('AR'), g('TI')
                idx.add(fn, ar, ti)
                self.tags[win_path(fn).lower()] = (ar, ti)
        return idx

    def tags_for(self, path: str):
        """(artist, title) RockIt shows for this file, or None if it isn't in RockIt's library."""
        return self.tags.get(win_path(path).lower()) if path else None

    # -- connection --
    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    def _alive(self) -> bool:
        if self.sock is None:
            return False
        try:
            r, _, _ = select.select([self.sock], [], [], 0)
            if r and not self.sock.recv(4096):
                return False
        except OSError:
            return False
        return True

    def send(self, commands) -> tuple:
        last = None
        for attempt in range(2):
            try:
                if not self._alive():
                    self.close()
                    s = socket.create_connection((self.host, self.port), timeout=4)
                    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    self.sock = s
                    time.sleep(self.CONNECT_WAIT)
                for i, data in enumerate(commands):
                    if i:
                        time.sleep(self.GAP)
                    self.sock.sendall(data)
                time.sleep(self.GAP)
                return True, ''
            except OSError as e:
                last = e
                self.close()
                if attempt == 0:
                    time.sleep(self.RETRY_WAIT)
        if isinstance(last, ConnectionRefusedError):
            return False, ('RockIt refused the connection - start its request server '
                           f'(View > Communications Manager > Start Server) on port {self.port}.')
        return False, f'Could not reach RockIt at {self.host}:{self.port} ({last}).'

    def query(self, name: str, timeout: float = 2.0):
        """Ask RockIt a get-... question; it answers on the same connection with
        text + CRLF + NUL.  Returns the answer, or None if it didn't answer."""
        for attempt in range(2):
            try:
                if not self._alive():
                    self.close()
                    s = socket.create_connection((self.host, self.port), timeout=4)
                    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    self.sock = s
                    time.sleep(self.CONNECT_WAIT)
                self.sock.setblocking(False)             # throw away anything left over
                try:
                    while self.sock.recv(4096):
                        pass
                except (BlockingIOError, InterruptedError):
                    pass
                finally:
                    self.sock.setblocking(True)
                self.sock.settimeout(timeout)
                self.sock.sendall(self._pack(name, command=True))
                buf = b''
                end = time.monotonic() + timeout
                while b'\0' not in buf and time.monotonic() < end:
                    chunk = self.sock.recv(4096)
                    if not chunk:
                        raise ConnectionResetError('RockIt closed the connection')
                    buf += chunk
                self.sock.settimeout(4)
                if b'\0' not in buf:
                    return None
                return buf.split(b'\0', 1)[0].decode('cp1252', errors='replace').strip()
            except socket.timeout:
                return None
            except OSError:
                self.close()
                if attempt == 0:
                    time.sleep(0.5)
        return None

    def decks(self):
        """[(deck, status, artist, title)] for decks A and B; [] if RockIt didn't answer."""
        out = []
        for d in ('a', 'b'):
            st = self.query(f'get-{d}-status')
            if st is None:
                return []
            ar = self.query(f'get-{d}-artist') or ''
            ti = self.query(f'get-{d}-title') or ''
            out.append((d.upper(), st, ar, ti))
        return out

    # RockIt's comm server copies each packet into a string and then looks for a NUL
    # to find its end: a packet without one makes it throw E_INVALIDARG ("The parameter
    # is incorrect").  A packet starting with '>' is a command (">reqf:D:\\..."); any
    # other text is just shown as a message line in the COM window.
    def _pack(self, text: str, command: bool = False) -> bytes:
        body = (('>' if command else '') + text).encode('cp1252', errors='replace')
        return body[:self.MAX_BYTES - 1] + b'\0'

    def commands_for(self, req: dict, path: str):
        cmds = []
        if path:
            path = win_path(path)                        # RockIt needs D:\..., not D:/...
            try:
                raw = ('>reqf:' + path).encode('cp1252')
                if len(raw) < self.MAX_BYTES:
                    cmds.append(raw + b'\0')
            except UnicodeEncodeError:
                pass
        how = 'file' if cmds else 'search'
        if not cmds:
            text = ' '.join(x for x in (req.get('ArtistName', ''), req.get('TrackName', '')) if x)
            cmds.append(self._pack('reqs:' + text, command=True))
        if self.send_message:
            line = f"Request: {req.get('ArtistName', '')} - {req.get('TrackName', '')}"
            if req.get('Singer'):
                line += f"  (for {req['Singer']})"
            if req.get('Instructions'):
                line += f"  [{req['Instructions']}]"
            cmds.append(self._pack(line))
        return cmds, how


class PCDJPlayer:
    """Works with PCDJ DEX 3 / DEX 4 and LYRX.  They have no outside request feed and don't list
    .m3u files in Explorer, so the Link puts the requested song files themselves in its own
    folder, which the DJ adds once under Favorites.  Clicking it there shows new requests.
    Same drive as the music: a hard link (no extra space).  Other drive: a copy.
    Only files the Link made (listed in its manifest) are ever removed.
    Played songs come from DEX's own History in its database.xml (DEX adds a song after about
    20 s of play and saves the database every five minutes and when it closes)."""
    key, label = 'pcdj', 'PCDJ DEX / LYRX'
    folder_hint = 'A folder for requested songs (added once under Favorites in DEX or LYRX)'
    MANIFEST = '.songslipdb-link.json'
    MAX_COPY = 2 * 1024 ** 3                     # don't copy anything over 2 GB

    @staticmethod
    def documents_folder() -> str:
        """The Documents folder Windows really uses (asks the shell, so an unused
        OneDrive\\Documents folder is never picked). Elsewhere: ~/Documents."""
        if IS_WIN:
            try:
                import ctypes
                from ctypes import wintypes
                buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
                # CSIDL_PERSONAL = 5 (Documents), SHGFP_TYPE_CURRENT = 0
                if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
                    return buf.value
            except Exception:
                pass
        return os.path.join(os.path.expanduser('~'), 'Documents')

    @classmethod
    def default_folders(cls):
        return [os.path.join(cls.documents_folder(), 'SongSlipDB Link Requests')]

    @classmethod
    def detect(cls) -> str:
        return cls.default_folders()[0]

    def __init__(self, folder: str):
        self.folder = folder
        self.made = self._load_manifest()        # file name in folder -> source path
        self.db_file = self.find_database()
        self._db_key = None
        self._hist = []

    def _manifest_path(self) -> str:
        return os.path.join(self.folder, self.MANIFEST)

    def _load_manifest(self) -> dict:
        try:
            with open(self._manifest_path(), 'r', encoding='utf-8') as f:
                d = json.load(f)
        except (OSError, ValueError):
            return {}
        if not isinstance(d, dict):
            return {}
        # plain file names only - never anything that points outside the folder
        return {k: v for k, v in d.items() if isinstance(k, str) and isinstance(v, str)
                and k and k == os.path.basename(k) and k not in ('.', '..', self.MANIFEST)}

    def _save_manifest(self):
        _write_atomic(self._manifest_path(), json.dumps(self.made, indent=1).encode('utf-8'))

    def check(self) -> str:
        if not self.folder:
            raise PlayerError('Pick a folder for requested songs: click Browse.')
        try:
            os.makedirs(self.folder, exist_ok=True)
        except OSError as e:
            raise PlayerError(f"Couldn't use the folder {self.folder} ({e}). Click Browse and pick another.")
        msg = (f'Requested songs go in {self.folder}. In DEX or LYRX: Explorer, right-click this folder, '
               'Add to favorites (once). Click it under Favorites to see new requests.')
        if not self.db_file:
            msg += " DEX's database wasn't found, so played requests won't be removed automatically."
        return msg

    def load_index(self) -> TrackIndex:
        """Songs in DEX's own database (not the Link's request copies)."""
        idx = TrackIndex()
        self._db_key = None
        got = self._read_db()
        if got:
            tracks, _hist = got
            mine = os.path.normcase(os.path.normpath(self.folder)) if self.folder else None
            for fp, a, t in tracks.values():
                if mine and os.path.normcase(os.path.dirname(fp)) == mine:
                    continue
                idx.add(fp, a, t)
            self._db_key = None                    # let history() read it too
        return idx

    def _free_name(self, src: str) -> str:
        base = os.path.basename(src)
        stem, ext = os.path.splitext(base)
        name, n = base, 2
        while name in self.made or name == self.MANIFEST or os.path.lexists(os.path.join(self.folder, name)):
            name, n = f'{stem} ({n}){ext}', n + 1
        return name

    def update(self, items) -> bool:
        """items: [(request, path)] in queue order. Adds files for new requests and removes the
        Link's own files once their request is gone. Returns True if the folder changed."""
        if not self.folder:
            raise PlayerError('Pick a folder for requested songs: click Browse.')
        os.makedirs(self.folder, exist_ok=True)
        want = []
        for _r, p in items:
            src = win_path(p) if IS_WIN else p
            if src and src not in want:
                want.append(src)
        changed = False
        # 1. remove ours that are no longer requested (a file DEX has open is retried next poll)
        for name, src in list(self.made.items()):
            if src in want:
                continue
            try:
                os.remove(os.path.join(self.folder, name))
            except FileNotFoundError:
                pass
            except OSError:
                continue
            del self.made[name]
            changed = True
        # 2. add new ones (and put back any of ours that went missing)
        have = {v: k for k, v in self.made.items()}
        errors = []
        for src in want:
            name = have.get(src)
            if name and os.path.isfile(os.path.join(self.folder, name)):
                continue
            if not os.path.isfile(src):
                continue
            if name is None:
                name = self._free_name(src)
            dst = os.path.join(self.folder, name)
            try:
                try:
                    os.link(src, dst)
                except OSError:
                    if os.path.getsize(src) > self.MAX_COPY:
                        raise OSError('file too big to copy')
                    tmp = dst + '.ssdb-tmp'
                    shutil.copyfile(src, tmp)
                    os.replace(tmp, dst)
            except OSError as e:
                errors.append(f'{os.path.basename(src)} ({e})')
                try:
                    os.remove(dst + '.ssdb-tmp')
                except OSError:
                    pass
                continue
            self.made[name] = src
            changed = True
        if changed:
            self._save_manifest()
        if errors:
            raise PlayerError("Couldn't put in the requests folder: " + '; '.join(errors))
        return changed

    def src_for(self, path: str) -> str:
        return win_path(path) if IS_WIN else path

    @staticmethod
    def data_folders():
        """Where DEX 3 / DEX 4 and LYRX keep their data (DEX 4 still uses PCDJ-DEX3)."""
        home = os.path.expanduser('~')
        local = os.environ.get('LOCALAPPDATA') or os.path.join(home, 'AppData', 'Local')
        docs = PCDJPlayer.documents_folder()
        out = []
        for name in ('PCDJ-DEX3', 'PCDJ-DEX4', 'PCDJ-LYRX', 'LYRX'):
            out += [os.path.join(local, name), os.path.join(docs, name)]
        return out

    @classmethod
    def find_database(cls) -> str:
        best = ''
        for d in cls.data_folders():
            for f in (os.path.join(d, 'Database', 'database.xml'), os.path.join(d, 'database.xml')):
                if os.path.isfile(f) and (not best or os.path.getmtime(f) > os.path.getmtime(best)):
                    best = f
        return best

    def _read_db(self):
        """-> (tracks {id: (path, artist, title)}, history [(epoch, id)]) or None if unchanged."""
        f = self.db_file
        if not f:
            return None
        try:
            st = os.stat(f)
        except OSError:
            return None
        key = (st.st_mtime, st.st_size)
        if key == self._db_key:
            return None
        tracks, hist, in_hist = {}, [], False
        try:
            for ev, el in ET.iterparse(f, events=('start', 'end')):
                if ev == 'start':
                    if el.tag == 'list':
                        in_hist = el.get('name') == 'History' or el.get('type') == '202'
                    continue
                if el.tag == 'track':
                    tid, fp = el.get('id'), el.get('fnam')
                    if tid and fp:
                        tracks[tid] = (fp, el.get('arti', ''), el.get('titl', ''))
                    el.clear()
                elif el.tag == 'item' and in_hist:
                    ts = el.get('added', '')
                    if el.get('id') and ts.isdigit():
                        hist.append((int(ts), el.get('id')))
                    el.clear()
                elif el.tag == 'item':
                    el.clear()
                elif el.tag == 'list':
                    in_hist = False
        except (ET.ParseError, OSError):
            return None                                # mid-save; try again next poll
        self._db_key = key
        return tracks, hist

    def _ours(self, path: str) -> str:
        """A path in the requests folder -> the source song it came from (else the path)."""
        if path and os.path.normcase(os.path.dirname(path)) == os.path.normcase(os.path.normpath(self.folder)):
            return self.made.get(os.path.basename(path), path)
        return path

    def history(self):
        """[(played_at_epoch, source path, artist, title)] from DEX's History (re-read when saved)."""
        got = self._read_db()
        if got is not None:
            tracks, hist = got
            out = []
            for ts, tid in hist:
                t = tracks.get(tid)
                if t:
                    out.append((ts, self._ours(t[0]), t[1], t[2]))
            self._hist = out
        return self._hist

    def close(self):
        pass


class MixxxPlayer:
    """A "SongSlipDB Requests" playlist in Mixxx (free, open source - Windows, macOS, Linux).
    Mixxx keeps its library, playlists and History in mixxxdb.sqlite, and reads a playlist
    from it again each time you click it, so new requests show when you click away and back.
    Only songs already in Mixxx's library can go in a Mixxx playlist.
    Mixxx reads its list of playlists when it starts, so the first time the Link adds the
    playlist, Mixxx is restarted once.  Played songs come from Mixxx's History (set log)."""
    key, label = 'mixxx', 'Mixxx'
    in_text = 'In Mixxx'
    folder_hint = "Mixxx's settings folder (the one with mixxxdb.sqlite)"
    DB_NAME = 'mixxxdb.sqlite'
    HIDDEN_HISTORY = 2                   # Playlists.hidden: 0 = normal, 1 = Auto DJ, 2 = History
    paths_first = True                   # only songs in Mixxx's library can go in its playlist

    @staticmethod
    def default_folders():
        home = os.path.expanduser('~')
        if IS_WIN:
            local = os.environ.get('LOCALAPPDATA') or os.path.join(home, 'AppData', 'Local')
            return [os.path.join(local, 'Mixxx')]
        if IS_MAC:
            return [os.path.join(home, 'Library', 'Containers', 'org.mixxx.mixxx', 'Data', 'Library',
                                 'Application Support', 'Mixxx'),
                    os.path.join(home, 'Library', 'Application Support', 'Mixxx')]
        return [os.path.join(home, '.mixxx'), os.path.join(home, '.var', 'app', 'org.mixxx.Mixxx', '.mixxx')]

    @classmethod
    def detect(cls) -> str:
        for p in cls.default_folders():
            if os.path.isfile(os.path.join(p, cls.DB_NAME)):
                return p
        return ''

    def __init__(self, folder: str):
        self.folder = folder
        self.db = os.path.join(folder, self.DB_NAME) if folder else ''
        self._last = None                # track ids last written
        self._ids = {}                   # path key -> Mixxx track id
        self._ids_mtime = None
        self._hist_max = None            # highest History row seen
        self._hist = []
        self.created = False             # True when the Link had to add the playlist

    @staticmethod
    def _key(path: str) -> str:
        k = path.replace('\\', '/')
        return k.lower() if IS_WIN else k

    def _connect(self):
        con = sqlite3.connect(self.db, timeout=2, isolation_level=None)   # waits while Mixxx is writing
        con.execute('PRAGMA busy_timeout = 2000')
        return con

    def _playlist_id(self, con, create: bool):
        row = con.execute('SELECT id FROM Playlists WHERE name = ? AND hidden = 0 ORDER BY id LIMIT 1',
                          (LIST_NAME,)).fetchone()
        if row or not create:
            return row[0] if row else None
        con.execute('BEGIN IMMEDIATE')
        try:
            pos = con.execute('SELECT IFNULL(MAX(position), 0) + 1 FROM Playlists WHERE hidden = 0').fetchone()[0]
            cur = con.execute("INSERT INTO Playlists (name, position, hidden, date_created, date_modified) "
                              "VALUES (?, ?, 0, datetime('now'), datetime('now'))", (LIST_NAME, pos))
            con.execute('COMMIT')
        except Exception:
            con.execute('ROLLBACK')
            raise
        self.created = True
        return cur.lastrowid

    def check(self) -> str:
        if not self.db or not os.path.isfile(self.db):
            raise PlayerError("Mixxx's library (mixxxdb.sqlite) wasn't found. Start Mixxx once, or click Browse and "
                              'pick its settings folder (Mixxx: Preferences > Library > Open Mixxx Settings Directory).')
        self.created = False
        try:
            con = self._connect()
            try:
                self._playlist_id(con, create=True)
            finally:
                con.close()
        except sqlite3.Error as e:
            raise PlayerError(f"Couldn't open Mixxx's library ({e}). Close Mixxx and click Test.")
        msg = (f'Requests will appear in Mixxx under Playlists as "{LIST_NAME}". Click another list and back to '
               'see new requests. Songs must be in your Mixxx library.')
        if self.created:
            msg = f'Added the "{LIST_NAME}" playlist - restart Mixxx once so it shows. ' + msg
        return msg

    def _load_ids(self):
        out, idx = {}, TrackIndex()
        con = self._connect()
        try:
            for loc, ar, ti, tid in con.execute(
                    'SELECT t.location, l.artist, l.title, l.id FROM library l '
                    'JOIN track_locations t ON t.id = l.location '
                    'WHERE IFNULL(l.mixxx_deleted, 0) = 0 AND IFNULL(t.fs_deleted, 0) = 0'):
                if not loc:
                    continue
                path = win_path(loc) if IS_WIN else loc
                out.setdefault(self._key(path), tid)
                idx.add(path, ar or '', ti or '')
        finally:
            con.close()
        self._ids = out
        try:
            self._ids_mtime = os.path.getmtime(self.db)
        except OSError:
            self._ids_mtime = None
        return idx

    def load_index(self) -> TrackIndex:
        """Songs in Mixxx's library (also used to put requests in its playlist)."""
        if not self.db or not os.path.isfile(self.db):
            return TrackIndex()
        try:
            return self._load_ids()
        except sqlite3.Error:
            return TrackIndex()

    def has(self, path: str) -> bool:
        """Is this song in Mixxx's library (so it can go in the playlist)?"""
        if not path:
            return False
        if self._key(path) in self._ids:
            return True
        try:                                           # added to Mixxx since we last looked?
            if os.path.getmtime(self.db) != self._ids_mtime:
                self._load_ids()
        except (OSError, sqlite3.Error):
            pass
        return self._key(path) in self._ids

    def update(self, items) -> bool:
        """items: [(request, path)] in queue order. Rewrites the playlist only if it changed."""
        ids = [self._ids[self._key(p)] for _r, p in items if p and self.has(p)]
        if ids == self._last:
            return False
        try:
            con = self._connect()
            try:
                pid = self._playlist_id(con, create=True)
                con.execute('BEGIN IMMEDIATE')
                try:
                    con.execute('DELETE FROM PlaylistTracks WHERE playlist_id = ?', (pid,))
                    con.executemany("INSERT INTO PlaylistTracks (playlist_id, track_id, position, pl_datetime_added) "
                                    "VALUES (?, ?, ?, datetime('now'))",
                                    [(pid, tid, i + 1) for i, tid in enumerate(ids)])
                    con.execute("UPDATE Playlists SET date_modified = datetime('now') WHERE id = ?", (pid,))
                    con.execute('COMMIT')
                except Exception:
                    con.execute('ROLLBACK')
                    raise
            finally:
                con.close()
        except sqlite3.Error as e:
            raise PlayerError(f"Couldn't update the Mixxx playlist ({e}) - trying again shortly.")
        self._last = ids
        return True

    def history(self):
        """[(seen_at_epoch, path, artist, title)] for songs Mixxx added to its History.
        The time is when the Link first saw the entry (Mixxx's own time stamps aren't
        used, so time zones can't get in the way); entries there before the Link
        started count as old."""
        if not self.db:
            return self._hist
        first = self._hist_max is None
        try:
            con = self._connect()
            try:
                rows = con.execute(
                    'SELECT pt.id, t.location, l.artist, l.title FROM PlaylistTracks pt '
                    'JOIN Playlists p ON p.id = pt.playlist_id JOIN library l ON l.id = pt.track_id '
                    'JOIN track_locations t ON t.id = l.location '
                    'WHERE p.hidden = ? AND pt.id > ? ORDER BY pt.id',
                    (self.HIDDEN_HISTORY, -1 if first else self._hist_max)).fetchall()
            finally:
                con.close()
        except sqlite3.Error:
            return self._hist
        now = 0 if first else int(time.time())
        for rid, loc, ar, ti in rows:
            self._hist_max = max(self._hist_max or 0, rid)
            if loc and not first:
                self._hist.append((now, win_path(loc) if IS_WIN else loc, ar or '', ti or ''))
        if first and self._hist_max is None:
            self._hist_max = 0
        self._hist = self._hist[-500:]
        return self._hist

    def close(self):
        pass


class M3UPlayer:
    """Any other DJ software (rekordbox, Traktor, ...): requests show in the Link, and the Link
    keeps them in "SongSlipDB Requests.m3u" for the DJ to import by hand.  Most players only
    read the file when it is imported, so nothing reaches the player on its own and the Link
    can't tell when a song has been played."""
    key, label = 'm3u', 'Other (M3U file)'
    in_text = 'In M3U file'
    handoff_ok = False                  # the player doesn't have the song until the DJ imports it
    folder_hint = 'A folder for the requests playlist file (SongSlipDB Requests.m3u)'

    @classmethod
    def default_folders(cls):
        return [os.path.join(PCDJPlayer.documents_folder(), 'SongSlipDB Link Playlist')]

    @classmethod
    def detect(cls) -> str:
        return cls.default_folders()[0]

    def __init__(self, folder: str):
        self.folder = folder
        self._last = None

    def file(self) -> str:
        return os.path.join(self.folder, LIST_NAME + '.m3u')

    def check(self) -> str:
        if not self.folder:
            raise PlayerError('Pick a folder for the requests playlist file: click Browse.')
        try:
            os.makedirs(self.folder, exist_ok=True)
        except OSError as e:
            raise PlayerError(f"Couldn't use the folder {self.folder} ({e}). Click Browse and pick another.")
        if not os.path.isfile(self.file()):
            _write_atomic(self.file(), b'#EXTM3U\n')
        return (f'Requests show in the list below and are kept in {self.file()}. Import that file into your DJ '
                'software to load them (import it again for new requests), or drag a request from the list '
                'onto your DJ software.')

    def load_index(self) -> TrackIndex:
        return TrackIndex()

    def update(self, items) -> bool:
        lines = ['#EXTM3U'] + [f"#EXTINF:-1,{r.get('ArtistName', '')} - {r.get('TrackName', '')}\n"
                               f"{win_path(p) if IS_WIN else p}" for r, p in items if p]
        data = ('\n'.join(lines) + '\n').encode('utf-8')
        digest = hashlib.sha1(data).hexdigest()
        if digest == self._last and os.path.isfile(self.file()):
            return False
        try:
            _write_atomic(self.file(), data)
        except OSError as e:
            raise PlayerError(f"Couldn't write {self.file()} ({e}).")
        self._last = digest
        return True

    def close(self):
        pass


# Dropdown order.  Serato is left out: Serato DJ Pro/Lite 4 only read crate files when they
# start, so requests can't reach it during a show.  SeratoPlayer is kept for a later look.
PLAYERS = [VirtualDJPlayer, MixxxPlayer, PCDJPlayer, RockItPlayer, M3UPlayer]

# settings key holding each player's folder (or RockIt's library file)
FOLDER_SETTING = {'virtualdj': 'vdj_folder', 'mixxx': 'mixxx_folder', 'pcdj': 'pcdj_folder',
                  'rockit': 'rockit_library', 'm3u': 'm3u_folder', 'serato': 'serato_folder'}


# =============================================================================
#  Library scan (full paths, MP3 tags)
# =============================================================================

def stem_name(filename: str) -> str:
    i = filename.rfind('.')
    return (filename[:i] if i > 0 else filename).strip()


def parse_karaoke_filename(filename: str) -> dict:
    """ZIP / MP4 karaoke files - same rules as the website's Library Scanner."""
    s = stem_name(filename).replace('_', ' ').strip()
    parts, rest = [], s
    for _ in range(2):
        m = re.search(r'\s+-\s+', rest)
        if not m:
            break
        parts.append(rest[:m.start()].strip())
        rest = rest[m.end():]
    parts.append(rest.strip())
    disc_track = artist = title = ''
    if len(parts) == 3:
        disc_track, artist, title = parts
    elif len(parts) == 2:
        disc_track, title = parts
    else:
        m = re.match(r'^([A-Z]{1,6}[-]?\d*[-]?\d*)\s+(.+)$', s, re.I)
        if not m:
            return {'disc': '', 'track': '', 'artist': '', 'title': s}
        disc_track, title = m.group(1), m.group(2)
    dt = disc_track.strip()
    i = dt.rfind('-')
    if i > 0 and dt[i + 1:].isdigit():
        disc, track = dt[:i], dt[i + 1:]
    else:
        disc, track = re.sub(r'-$', '', dt), ''
    return {'disc': disc, 'track': track, 'artist': artist, 'title': title}


_VERSION_WORDS = re.compile(r'^(remaster(ed)?|live|remix|radio edit|edit|extended|version|mono|stereo|acoustic|demo|single|explicit|clean|original mix)\b', re.I)
_JUNK_TAG = re.compile(r'^(track\s*\d+|audio\s*track\s*\d*|unknown( artist)?|untitled|artist|title|various( artists)?|va)$', re.I)


def parse_mp3_filename(filename: str) -> dict:
    s = re.sub(r'\s+', ' ', stem_name(filename).replace('_', ' ')).strip()
    s = re.sub(r'[\s-]+$', '', s)
    s = re.sub(r'^\(?\d{1,3}\)?\s*(?:[.)]|\s-\s|-(?=\D))\s*', '', s)
    parts = [p.strip() for p in re.split(r'\s+-\s+', s) if p.strip()]
    parts = [p for i, p in enumerate(parts) if i == len(parts) - 1 or not re.fullmatch(r'\d{1,4}', p)]
    if len(parts) >= 2:
        title, artist = parts[-1], parts[-2]
        if len(parts) >= 3 and _VERSION_WORDS.match(title):
            title, artist = artist + ' - ' + title, parts[-3]
        return {'disc': '', 'track': '', 'artist': artist, 'title': title}
    m = re.match(r'^(.+?)\s*-\s*(.+)$', s)
    if m and m.group(1).strip() and m.group(2).strip():
        return {'disc': '', 'track': '', 'artist': m.group(1).strip(), 'title': m.group(2).strip()}
    return {'disc': '', 'track': '', 'artist': '', 'title': s}


def _clean_tag(v) -> str:
    if isinstance(v, (list, tuple)):
        v = ' / '.join(str(x) for x in v if str(x).strip())
    v = re.sub(r'\s+', ' ', str(v or '')).strip()
    return '' if _JUNK_TAG.match(v) else v


def read_mp3_tags(path: str):
    """Artist / title from the MP3's ID3 tags (v2.2-2.4, else v1). Reads the
    tags only - never decodes the audio, so odd or damaged audio doesn't matter."""
    try:
        from mutagen.easyid3 import EasyID3
        t = EasyID3(path)
        return _clean_tag(t.get('artist')), _clean_tag(t.get('title'))
    except Exception:
        pass
    try:
        with open(path, 'rb') as f:                  # ID3v1 only
            f.seek(-128, os.SEEK_END)
            b = f.read(128)
        if b[:3] == b'TAG':
            dec = lambda x: x.split(b'\0', 1)[0].decode('cp1252', 'replace').strip()
            return _clean_tag(dec(b[33:63])), _clean_tag(dec(b[3:33]))
    except OSError:
        pass
    return '', ''


SCAN_EXTS = {'.zip': 'scan_zip', '.mp3': 'scan_mp3', '.mp4': 'scan_mp4'}


def scan_library(folders, want_exts, read_tags=True, cancelled=lambda: False, progress=lambda n, f: None):
    """-> (tracks, skipped). tracks = [{artist,title,disc,track,filepath}] with full paths."""
    tracks, seen, skipped, n = [], set(), [], 0
    for top in folders:
        top = os.path.normpath(top)                      # the Windows folder picker returns D:/...
        for dirpath, dirnames, filenames in os.walk(top):
            if cancelled():
                return tracks, skipped
            dirnames[:] = [d for d in dirnames if not d.startswith('.') and d not in ('_Serato_', '$RECYCLE.BIN', 'System Volume Information')]
            for name in filenames:
                ext = os.path.splitext(name)[1].lower()
                if ext not in want_exts:
                    continue
                full = os.path.join(dirpath, name)
                key = full.lower() if IS_WIN else full
                if key in seen:
                    continue
                seen.add(key)
                n += 1
                if ext == '.mp3':
                    info = parse_mp3_filename(name)
                    if read_tags:
                        a, t = read_mp3_tags(full)
                        info['artist'] = a or info['artist']
                        info['title'] = t or info['title']
                else:
                    info = parse_karaoke_filename(name)
                if not info['title']:
                    skipped.append(full)
                    continue
                info['filepath'] = win_path(full) if IS_WIN else full
                tracks.append(info)
                if n % 250 == 0:
                    progress(n, dirpath)
    progress(n, '')
    return tracks, skipped
