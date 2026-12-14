# SongSlipDB Link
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
SongSlipDB_Link.py
SongSlipDB Digital Platforms Inc.

SongSlipDB Link puts SongSlipDB guest requests straight into your DJ software
and uploads your music library to SongSlipDB with full file paths.

  Players (dropdown):  VirtualDJ     -> a "SongSlipDB Requests" list
                       Mixxx         -> a "SongSlipDB Requests" playlist
                       PCDJ DEX / LYRX -> requested song files in a folder added
                                        under Favorites (works with DEX 3, DEX 4 and LYRX)
                       RockIt Pro DJ -> RockIt's own Request List (Windows)
                       Other (M3U file) -> "SongSlipDB Requests.m3u" to import into any
                                        other DJ software; requests can also be dragged
                                        from the list onto the DJ software
                       (Serato is left out: Serato DJ 4 only reads crates when it starts)
  Library:             Add To Library (adds new songs, updates existing ones)
                       Replace All    (clears your SongSlipDB library first)
  Location:            the same Show Location window as KaraokeMax Pro -
                       published on Start Show, removed on Stop Show /
                       Sign Out / closing the Link.
  QR Code:             your guest QR code (same link as display2.php and the
                       DJ Companion) to show on screen or save as a picture.

Signs in through the KaraokeMax web API (kmapi.php). Nothing that touches
the network or the disk runs on the Qt main thread; the worker is a plain
Python thread that talks to the window only through Qt signals.

Requires: Python 3.10+, PyQt6, segno (QR codes), mutagen (MP3 tags; optional)
"""

import json
import os
import queue
import sys
import threading
import time
import webbrowser
from datetime import datetime

from PyQt6.QtCore import QByteArray, QMimeData, QObject, QRectF, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDrag, QFont, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
    QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QProgressDialog, QPushButton, QSpinBox,
    QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

try:
    import segno                                       # QR codes (pip install segno)
except ImportError:                                    # the QR button says what's missing
    segno = None

import ssdb_link_core as core
from ssdb_link_core import (APP_NAME, APP_VERSION, CLIENT_NAME, FOLDER_SETTING, LOCATE_URL, PLAYERS,
                            RADIUS_DEFAULT_M, RADIUS_MAX_M, RADIUS_MIN_M, SENT_KEEP, ROCKIT_PLAYED_SECONDS,
                            UPLOAD_BATCH, M3UPlayer, MixxxPlayer, PCDJPlayer, PlayerError, RockItPlayer, SeratoPlayer,
                            Settings, TrackIndex, VirtualDJPlayer, clean_radius, kmapi,
                            norm_text, parse_coords, protect_text, scan_library, settings_dir,
                            unprotect_text)

# SongSlipDB palette (index.html)
BG, PANEL, PANEL2, BORDER = '#080B12', '#111722', '#172030', '#243045'
TEXT, DIM, GREEN, RED, AMBER = '#E8EDF5', '#9AA6B8', '#02df87', '#c8102e', '#f0b429'

INDEX_PATH = os.path.join(settings_dir(), 'library_index.json')

# Guest QR code: the same links as display2.php and the DJ Companion
SITE_URL = 'https://www.songslipdb.com/'
APP_LINK = SITE_URL + 'getapp.php'                     # App Store on iPhone, Google Play on Android


def qr_link(dj_id) -> str:
    from urllib.parse import quote
    return SITE_URL + 'qr-redirect.php?djid=' + quote(str(dj_id))


# Line icons (24x24, stroke), drawn in the app's green like the icon chips on index.html.
# No emoji: they look different on every computer.
ICON_PATHS = {
    'pin':    '<path d="M12 21s-7-6.2-7-11a7 7 0 0 1 14 0c0 4.8-7 11-7 11z"/><circle cx="12" cy="10" r="2.5"/>',
    'locate': '<circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2.5"/>'
              '<path d="M12 2v3M12 19v3M2 12h3M19 12h3"/>',
    'map':    '<path d="M3 6l6-3 6 3 6-3v15l-6 3-6-3-6 3z"/><path d="M9 3v15M15 6v15"/>',
    'qr':     '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/>'
              '<rect x="3" y="14" width="7" height="7" rx="1"/><path d="M14 14h3v3h-3zM20 14v1M14 20h1M17 17h4v4h-4"/>',
    'trash':  '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    'save':   '<path d="M12 3v12M7 10l5 5 5-5"/><path d="M4 17v3h16v-3"/>',
    'expand': '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    'copy':   '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M4 16V5a1 1 0 0 1 1-1h11"/>',
    'eye':    '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    'eyeoff': '<path d="M2 12s3.6-7 10-7c2 0 3.7.7 5.1 1.6M22 12s-3.6 7-10 7c-2 0-3.7-.7-5.1-1.6"/>'
              '<path d="M9.9 9.9a3 3 0 0 0 4.2 4.2M3 3l18 18"/>',
}


def icon_pixmap(name: str, color: str = GREEN, size: int = 18) -> QPixmap:
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="%s" stroke-width="2" '
           'stroke-linecap="round" stroke-linejoin="round">%s</svg>' % (color, ICON_PATHS[name]))
    scale = 3                                              # sharp on high-DPI screens
    pm = QPixmap(size * scale, size * scale)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    QSvgRenderer(QByteArray(svg.encode())).render(p)
    p.end()
    pm.setDevicePixelRatio(scale)
    return pm


def make_icon(name: str, color: str = GREEN, disabled: str = '#6c7889') -> QIcon:
    ic = QIcon()
    ic.addPixmap(icon_pixmap(name, color), QIcon.Mode.Normal)
    ic.addPixmap(icon_pixmap(name, disabled), QIcon.Mode.Disabled)
    return ic


def not_in_library(req) -> bool:
    """A "Not Found?" request: the guest typed the song in (SongId 0, Version NOT IN LIBRARY)."""
    return (str(req.get('SongId', '') or '').strip() == '0'
            or str(req.get('DiscName', '') or '').strip().upper() == 'NOT IN LIBRARY')


NOT_IN_LIB_DETAIL = "The guest typed this song in - it isn't in your SongSlipDB library or on this PC."
NOT_IN_MIXXX_DETAIL = ("This song is on this PC but not in your Mixxx library, so it can't go in the playlist. "
                       "Add its folder in Mixxx (Preferences > Library) or drag it from here onto a deck.")


def player_has(p, path) -> bool:
    """Can this player take this file? (Mixxx: only songs in its own library.)"""
    f = getattr(p, 'has', None)
    return bool(path) and (f(path) if f else True)


def in_text(p) -> str:
    return getattr(p, 'in_text', '') or f'In {p.label}'


def venue_text(v) -> str:
    if not v:
        return 'No location (guests anywhere can pick you)'
    pos = f"{float(v['lat']):.5f}, {float(v['lon']):.5f}"
    name = (v.get('name') or '').strip()
    return f"{name + '  (' + pos + ')' if name else pos}  •  {clean_radius(v.get('radius'))} m radius"


# =============================================================================
#  Worker
# =============================================================================

class Signals(QObject):
    log            = pyqtSignal(str, str)
    signed_in      = pyqtSignal(dict)
    sign_in_failed = pyqtSignal(str)
    signed_out     = pyqtSignal()
    show_state     = pyqtSignal(bool, str)
    requests       = pyqtSignal(list)            # [{'req':..., 'path':..., 'status':..., 'detail':...}]
    request_status = pyqtSignal(str, str, str)
    removed        = pyqtSignal(str, bool, str)
    player_state   = pyqtSignal(bool, str)
    index_state    = pyqtSignal(str)
    upload_progress = pyqtSignal(int, int, str)  # done, total (0 = unknown), message
    upload_done    = pyqtSignal(bool, str)
    shutdown_done  = pyqtSignal()
    handed_count   = pyqtSignal(int)             # songs sent to the player and removed from SongSlipDB
    update_info    = pyqtSignal(dict, str, bool) # version info, error, manual check
    update_progress = pyqtSignal(int, int)
    update_ready   = pyqtSignal(str, str, str)   # new exe, error, version


class Worker:
    def __init__(self, sig: Signals, settings: Settings):
        self.sig, self.s = sig, settings
        self.q = queue.Queue()
        self.lock = threading.Lock()
        self.token = self.user_id = ''
        self.online = False
        self.next_poll = 0.0
        self.player = None
        self.link_index = TrackIndex.load_rows(INDEX_PATH)
        self.player_index = TrackIndex()
        self.index = self.link_index
        self.upload_cancel = threading.Event()
        self.uploading = False
        self.last_reqs = []
        self.seen_at = {}           # request id -> when the Link first saw it (epoch)
        self.used_plays = set()     # history entries already used to remove a request
        self.rk_since = {}          # request id -> (deck, monotonic time RockIt started playing it)
        self.rk_skip = {}           # request id -> deck key already playing when the request came in
        self.rk_used = set()        # deck keys whose play already removed a request
        threading.Thread(target=self._run, name='link-worker', daemon=True).start()

    def post(self, cmd, **kw):
        self.q.put((cmd, kw))

    def _run(self):
        while True:
            try:
                cmd, kw = self.q.get(timeout=0.5)
            except queue.Empty:
                cmd, kw = None, {}
            try:
                if cmd == 'shutdown':
                    self._shutdown()
                    return
                if cmd:
                    getattr(self, '_do_' + cmd)(**kw)
                if self.online and time.monotonic() >= self.next_poll:
                    self._poll()
            except Exception as e:
                self.sig.log.emit(f'Internal error ({cmd or "poll"}): {e}', 'error')

    # ---------- account ----------
    def _do_sign_in(self, email, password):
        r = kmapi('login', {'email': email, 'password': password, 'client': CLIENT_NAME})
        if r.get('success') and r.get('token'):
            self.token, self.user_id = str(r['token']), str(r.get('user_id', ''))
            self.sig.handed_count.emit(len(self._handed()))
            self.sig.signed_in.emit({'user_id': self.user_id, 'username': str(r.get('username', '')),
                                     'email': str(r.get('email', email))})
        else:
            msg = r.get('error') or {'email': 'That email is not registered.', 'password': 'Wrong password.',
                                     'throttled': 'Too many tries - wait 15 minutes and try again.'
                                     }.get(r.get('reason', ''), 'Sign-in failed.')
            self.sig.sign_in_failed.emit(msg)

    def _do_sign_out(self):
        self._clear_handed()
        if self.online:
            self._set_status(False)
        if self.token:
            kmapi('logout', token=self.token)
        self.token = self.user_id = ''
        self.sig.signed_out.emit()

    def _check_auth(self, r):
        if r.get('auth') is False and self.token:
            self.token, self.online = '', False
            self.sig.log.emit('SongSlipDB sign-in expired - please sign in again.', 'error')
            self.sig.show_state.emit(False, 'Sign-in expired.')
            self.sig.signed_out.emit()
            return True
        return False

    # ---------- show + location ----------
    def _publish_location(self) -> str:
        v = self.s.get('venue')
        if not v:
            r = kmapi('clear_location', token=self.token)
            return '' if r.get('success') else r.get('error', 'Could not clear the location.')
        r = kmapi('set_location', {'lat': float(v['lat']), 'lon': float(v['lon']),
                                   'radius': clean_radius(v.get('radius'))}, token=self.token)
        if not r.get('success'):
            self._check_auth(r)
            return r.get('error', 'Could not publish the location.')
        if r.get('radius_saved') is False:
            self.sig.log.emit('Location published, but this SongSlipDB database has no radius column - radius not saved.', 'warn')
        return ''

    def _set_status(self, online: bool):
        r = kmapi('update_status', {'status': 'online' if online else 'offline'}, token=self.token)
        if not r.get('success'):
            if not self._check_auth(r):
                self.sig.show_state.emit(self.online, r.get('error', 'Could not change the show status.'))
            return False
        self.online = online
        self.next_poll = 0.0
        err = self._publish_location() if online else ''      # going offline also clears it on the server
        self.sig.show_state.emit(online, '')
        if err:
            self.sig.log.emit(err, 'error')
        elif online:
            self.sig.log.emit('Location: ' + venue_text(self.s.get('venue')), 'info')
        return True

    def _do_start_show(self):
        if not self.token:
            self.sig.show_state.emit(False, 'Sign in first.')
            return
        if self.player is None:
            self.sig.log.emit('No DJ player is set up yet - requests will only show here until you pick one.', 'warn')
        self._set_status(True)

    def _do_stop_show(self):
        self._clear_handed()
        if self.token:
            self._set_status(False)
        else:
            self.online = False
            self.sig.show_state.emit(False, '')
        if self.player is not None:
            self.player.close()

    def _do_set_venue(self, venue):
        self.s.set('venue', venue)
        if self.online and self.token:
            err = self._publish_location()
            self.sig.log.emit(err or ('Location updated: ' + venue_text(venue)), 'error' if err else 'ok')

    # ---------- player ----------
    def _do_set_player(self):
        if self.player is not None:
            self.player.close()
        key = self.s.get('player')
        try:
            simple = {'virtualdj': VirtualDJPlayer, 'mixxx': MixxxPlayer, 'pcdj': PCDJPlayer,
                      'm3u': M3UPlayer, 'serato': SeratoPlayer}
            if key in simple:
                cls = simple[key]
                p = cls(self.s.get(FOLDER_SETTING[key]) or cls.detect())
            else:
                lib = self.s.get('rockit_library') or RockItPlayer.detect()
                p = RockItPlayer(lib, self.s.get('rockit_host') or '127.0.0.1', self.s.get('rockit_port') or 5150,
                                 bool(self.s.get('send_singer_message')))
            self.player = p
            msg = p.check() if key != 'rockit' else (
                'RockIt: click Test to check the connection.' if core.IS_WIN else 'RockIt Pro DJ only runs on Windows.')
            self.player_index = p.load_index()
            self._rebuild_index()
            self.sig.player_state.emit(True, msg)
            self.next_poll = 0.0
        except PlayerError as e:
            self.player = None
            self.player_index = TrackIndex()
            self._rebuild_index()
            self.sig.player_state.emit(False, str(e))

    def _do_test_player(self):
        if self.player is None:
            self._do_set_player()
            return
        try:
            self.sig.player_state.emit(True, self.player.check())
        except PlayerError as e:
            self.sig.player_state.emit(False, str(e))

    def _rebuild_index(self):
        idx = TrackIndex()
        # RockIt and Mixxx only take files in their own library, so their paths come first there
        first = isinstance(self.player, RockItPlayer) or getattr(self.player, 'paths_first', False)
        order = (self.player_index, self.link_index) if first else (self.link_index, self.player_index)
        for part in order:
            idx.merge(part)
        self.index = idx
        self.sig.index_state.emit(
            f'{self.link_index.count:,} songs from your Link uploads' +
            (f' + {self.player_index.count:,} from the player' if self.player_index.count else ''))

    def _do_reload_index(self):
        self.link_index = TrackIndex.load_rows(INDEX_PATH)
        self._rebuild_index()

    # ---------- requests handed to the player (removed from SongSlipDB) ----------
    def _handed(self):
        return [dict(h, handed=True) for h in (self.s.get('handed', {}) or {}).get(self.user_id, [])
                if isinstance(h, dict) and isinstance(h.get('req'), dict)]

    def _set_handed(self, rows):
        allh = dict(self.s.get('handed', {}) or {})
        allh[self.user_id] = [{'req': x['req'], 'path': x['path'], 'at': x.get('at', time.time())} for x in rows]
        n = len(allh[self.user_id])
        if not n:
            allh.pop(self.user_id, None)
        self.s.set('handed', allh)
        self.sig.handed_count.emit(n)

    def _do_clear_sent(self):
        n = len(self._handed())
        self._clear_handed()
        self.sig.log.emit(f'Cleared {n} sent song(s) from {self.player.label}.' if n and self.player is not None
                          else 'No sent songs to clear.', 'ok' if n else 'info')

    def _clear_handed(self):
        if self.user_id and (self.s.get('handed', {}) or {}).get(self.user_id):
            self._set_handed([])
            if self.player is not None and not isinstance(self.player, RockItPlayer):
                try:
                    self.player.update([(x['req'], x['path']) for x in self.last_reqs if x['path']])
                except (PlayerError, OSError):
                    pass

    @staticmethod
    def _song(q):
        return f"{q.get('ArtistName', '')} - {q.get('TrackName', '')}" + (f" (for {q['Singer']})" if q.get('Singer') else '')

    def _hand_off(self, p, rows):
        """The player has these songs: remove their requests from SongSlipDB right away and keep
        them in the player list (VirtualDJ / DEX) until played or Stop Show."""
        handed, left = self._handed(), []
        for x in rows:
            if x.get('handed') or not player_has(p, x['path']):
                left.append(x)
                continue
            rid = str(x['req']['id'])
            r = kmapi('delete', {'request_id': rid}, token=self.token)
            if not r.get('success'):
                if not self._check_auth(r):
                    self.sig.log.emit(r.get('error', 'Could not remove a sent request.'), 'warn')
                left.append(x)
                continue
            if not isinstance(p, RockItPlayer):
                handed.append({'req': x['req'], 'path': x['path'], 'at': self.seen_at.get(rid, time.time())})
            self.seen_at.pop(rid, None)
            self.sig.log.emit(f'Sent to {p.label} - removed from SongSlipDB: {self._song(x["req"])}', 'ok')
        if not isinstance(p, RockItPlayer):
            self._set_handed(handed)
        return [x for x in left if not x.get('handed')]

    # ---------- requests ----------
    def _poll(self):
        self.next_poll = time.monotonic() + max(3, int(self.s.get('poll_seconds') or 8))
        r = kmapi('fetch', token=self.token)
        if not r.get('success'):
            if not self._check_auth(r):
                self.sig.log.emit(r.get('error', 'Could not fetch requests.'), 'warn')
            return
        reqs = [x for x in (r.get('requests') or []) if isinstance(x, dict) and str(x.get('id', ''))]
        rows = [{'req': q, 'path': self.index.find(q)} for q in reqs]
        now = time.time()
        live = {str(x['req']['id']) for x in rows}
        for rid in live:
            self.seen_at.setdefault(rid, now)
        for rid in list(self.seen_at):
            if rid not in live:
                self.seen_at.pop(rid, None)
        p = self.player
        handoff = p is not None and bool(self.s.get('remove_on_send')) and getattr(p, 'handoff_ok', True)
        if p is not None and not isinstance(p, RockItPlayer):
            ids = {str(x['req']['id']) for x in rows}
            rows = [x for x in self._handed() if str(x['req']['id']) not in ids] + rows
        if isinstance(p, (VirtualDJPlayer, MixxxPlayer, PCDJPlayer)) and self.s.get('remove_when_played', True):
            rows = self._remove_played(p, rows)
        elif isinstance(p, RockItPlayer) and self.s.get('remove_when_played', True):
            rows = self._remove_played_rockit(p, rows, {r for r in live if self.seen_at.get(r) == now})
        if isinstance(p, RockItPlayer):
            self._deliver_rockit(rows)
            if handoff:
                rows = self._hand_off(p, [x for x in rows if x.get('status') == 'In RockIt']) + \
                    [x for x in rows if x.get('status') != 'In RockIt']
        elif p is not None:
            items = [(x['req'], x['path']) for x in rows if x['path']]
            try:
                if p.update(items):
                    self.sig.log.emit(f'{p.label} list updated: {len(items)} song(s).', 'ok')
                if handoff:
                    rows = self._hand_off(p, rows)
                else:
                    rows = [x for x in rows if not x.get('handed')]
                for x in rows:
                    x['status'] = in_text(p) if x['path'] else 'Not on this PC'
                    x['detail'] = x['path'] or "This song wasn't found on this computer - load it by hand."
                    if x['path'] and not player_has(p, x['path']):
                        x['status'], x['detail'] = 'Not in Mixxx', NOT_IN_MIXXX_DETAIL
                    if not x['path'] and not_in_library(x['req']):
                        x['status'], x['detail'] = 'Not in library', NOT_IN_LIB_DETAIL
            except PlayerError as e:
                self.sig.log.emit(str(e), 'error')
                rows = [x for x in rows if not x.get('handed')]
                for x in rows:
                    x['status'], x['detail'] = 'Player error', str(e)
        else:
            for x in rows:
                x['status'] = 'Found' if x['path'] else 'Not on this PC'
                x['detail'] = x['path']
                if not x['path'] and not_in_library(x['req']):
                    x['status'], x['detail'] = 'Not in library', NOT_IN_LIB_DETAIL
        self.last_reqs = rows
        self.sig.requests.emit(rows)

    def _remove_played(self, p, rows):
        """Remove requests whose song VirtualDJ (or Mixxx, DEX / LYRX) has played since the request came in.
        One play removes one request (the oldest), so two guests asking for the same
        song are handled one at a time."""
        plays = p.history()
        if not plays:
            return rows
        keep = []
        for x in sorted(rows, key=lambda r: r.get('at') or self.seen_at.get(str(r['req']['id']), 0)):
            rid, path = str(x['req']['id']), x['path']
            hit = None
            if path:
                want = path.replace('/', '\\').lower()
                seen = x.get('at') or self.seen_at.get(rid, time.time())
                for ts, hp, _a, _t in plays:
                    k = (ts, hp.lower())
                    if hp.replace('/', '\\').lower() == want and ts >= seen - 5 and k not in self.used_plays:
                        hit = k
                        break
            if hit is None:
                keep.append(x)
                continue
            if x.get('handed'):                            # already gone from SongSlipDB
                self.used_plays.add(hit)
                self._set_handed([h for h in self._handed() if str(h['req']['id']) != rid])
                self.sig.log.emit(f"Played in {p.label} - taken off the list: {self._song(x['req'])}", 'ok')
                continue
            r = kmapi('delete', {'request_id': rid}, token=self.token)
            if r.get('success'):
                self.used_plays.add(hit)
                self.seen_at.pop(rid, None)
                self.sig.log.emit(f"Played in {p.label} - removed: {x['req'].get('ArtistName', '')} - "
                                  f"{x['req'].get('TrackName', '')}" + (f" (for {x['req']['Singer']})" if x['req'].get('Singer') else ''), 'ok')
            else:
                if not self._check_auth(r):
                    self.sig.log.emit(r.get('error', 'Could not remove a played request.'), 'warn')
                keep.append(x)
        order = {str(x['req']['id']): i for i, x in enumerate(rows)}
        return sorted(keep, key=lambda x: order[str(x['req']['id'])])

    def _remove_played_rockit(self, p, rows, new_ids):
        """RockIt keeps no play history the Link can read, so ask it what decks A and B
        are playing.  A request is removed once its song has been playing for
        ROCKIT_PLAYED_SECONDS.  One deck removes one request (the oldest)."""
        for rid in list(self.rk_since):
            if rid not in self.seen_at:
                self.rk_since.pop(rid, None)
        for rid in list(self.rk_skip):
            if rid not in self.seen_at:
                self.rk_skip.pop(rid, None)
        if not rows:
            return rows
        decks = p.decks()
        if not decks:
            return rows
        playing = {}
        for d, st, ar, ti in decks:
            if st.lower().startswith('play') and ti.strip():
                playing[d] = (norm_text(ar, artist=True), norm_text(ti))
        now = time.monotonic()
        cur = {(d,) + k for d, k in playing.items()}
        # a song already playing when a request for it arrives doesn't count until it's played again
        for x in rows:
            rid = str(x['req']['id'])
            if rid in new_ids:
                for key in cur:
                    if self._rk_match(p, x, key[1:]):
                        self.rk_skip[rid] = key
        for rid, key in list(self.rk_skip.items()):
            if key not in cur:
                self.rk_skip.pop(rid, None)
        self.rk_used &= cur                                # a deck that stopped or changed song is free again
        taken = {k[0] for k in self.rk_used}
        keep, done = [], set()
        for x in sorted(rows, key=lambda r: self.seen_at.get(str(r['req']['id']), 0)):
            rid = str(x['req']['id'])
            deck = next((d for d, k in playing.items() if d not in taken and self.rk_skip.get(rid) != (d,) + k
                         and self._rk_match(p, x, k)), None)
            if deck is None:
                self.rk_since.pop(rid, None)
                keep.append(x)
                continue
            taken.add(deck)
            d0, t0 = self.rk_since.get(rid, (deck, now))
            if d0 != deck:
                t0 = now
            self.rk_since[rid] = (deck, t0)
            if now - t0 < ROCKIT_PLAYED_SECONDS:
                keep.append(x)
                continue
            r = kmapi('delete', {'request_id': rid}, token=self.token)
            if r.get('success'):
                done.add(rid)
                self.rk_used.add((deck,) + playing[deck])
                self.rk_since.pop(rid, None)
                self.seen_at.pop(rid, None)
                q = x['req']
                self.sig.log.emit(f"Played in RockIt (deck {deck}) - removed: {q.get('ArtistName', '')} - "
                                  f"{q.get('TrackName', '')}" + (f" (for {q['Singer']})" if q.get('Singer') else ''), 'ok')
            else:
                if not self._check_auth(r):
                    self.sig.log.emit(r.get('error', 'Could not remove a played request.'), 'warn')
                keep.append(x)
        order = {str(x['req']['id']): i for i, x in enumerate(rows)}
        return sorted(keep, key=lambda x: order[str(x['req']['id'])])

    @staticmethod
    def _rk_match(p, x, key):
        """Does RockIt's (artist, title) on a deck belong to this request?"""
        ar, ti = key
        if not ti:
            return False
        cands = []
        tags = p.tags_for(x['path']) if x['path'] else None
        if tags:
            cands.append(tags)
        q = x['req']
        cands.append((q.get('ArtistName', ''), q.get('TrackName', '')))
        for a, t in cands:
            na, nt = norm_text(a, artist=True), norm_text(t)
            if nt and nt == ti and (not na or not ar or na == ar or na in ar or ar in na):
                return True
        return False

    def _sent_ids(self):
        return set(self.s.get('sent', {}).get(self.user_id, []))

    def _mark_sent(self, rid):
        sent = dict(self.s.get('sent', {}))
        lst = list(sent.get(self.user_id, []))
        if rid not in lst:
            lst.append(rid)
        sent[self.user_id] = lst[-SENT_KEEP:]
        self.s.set('sent', sent)

    def _deliver_rockit(self, rows, force_ids=()):
        sent = self._sent_ids()
        for x in rows:
            rid = str(x['req']['id'])
            if rid in sent and rid not in force_ids:
                if x['path']:
                    x['status'], x['detail'] = 'In RockIt', x['path']
                elif not_in_library(x['req']):
                    x['status'], x['detail'] = 'Not in library', NOT_IN_LIB_DETAIL + ' RockIt searched its library.'
                else:
                    x['status'], x['detail'] = 'Searched', "Not found on this PC - RockIt searched its library"
                continue
            cmds, how = self.player.commands_for(x['req'], x['path'])
            ok, err = self.player.send(cmds)
            name = f"{x['req'].get('ArtistName', '')} - {x['req'].get('TrackName', '')}"
            if not ok:
                x['status'], x['detail'] = 'Waiting for RockIt', err
                self.sig.log.emit(f'{name}: {err}', 'error')
                break                                    # RockIt is down; try the rest next time
            self._mark_sent(rid)
            if how == 'file':
                x['status'], x['detail'] = 'In RockIt', x['path']
                self.sig.log.emit(f'Sent to RockIt: {name}', 'ok')
            else:
                if not_in_library(x['req']):
                    x['status'], x['detail'] = 'Not in library', NOT_IN_LIB_DETAIL + ' RockIt searched its library.'
                    self.sig.log.emit(f"{name} (typed in by the guest, not in your library) - sent a RockIt search.", 'warn')
                else:
                    x['status'], x['detail'] = 'Searched', "Not found on this PC - RockIt searched its library"
                    self.sig.log.emit(f"{name} isn't on this PC - sent a RockIt search instead.", 'warn')

    def _do_resend(self, request_id):
        rows = [x for x in self.last_reqs if str(x['req']['id']) == request_id]
        if not rows:
            return
        if isinstance(self.player, RockItPlayer):
            self._deliver_rockit(rows, force_ids={request_id})
            self.sig.request_status.emit(request_id, rows[0].get('status', ''), rows[0].get('detail', ''))
        else:
            self.next_poll = 0.0                           # lists mirror SongSlipDB; just refresh

    def _do_remove(self, request_id):
        r = kmapi('delete', {'request_id': request_id}, token=self.token)
        ok = bool(r.get('success'))
        if not ok:
            self._check_auth(r)
        self.sig.removed.emit(request_id, ok, '' if ok else r.get('error', 'Could not remove.'))
        self.next_poll = 0.0

    # ---------- library upload ----------
    def _do_upload(self, folders, exts, read_tags, mode):
        if self.uploading:
            return
        if not self.token:
            self.sig.upload_done.emit(False, 'Sign in first.')
            return
        self.uploading = True
        self.upload_cancel.clear()
        threading.Thread(target=self._upload_job, args=(folders, exts, read_tags, mode, self.token),
                         name='link-upload', daemon=True).start()

    def _do_cancel_upload(self):
        self.upload_cancel.set()

    def _upload_job(self, folders, exts, read_tags, mode, token):
        try:
            self.sig.upload_progress.emit(0, 0, 'Scanning your folders...')
            tracks, skipped = scan_library(
                folders, exts, read_tags, cancelled=self.upload_cancel.is_set,
                progress=lambda n, d: self.sig.upload_progress.emit(0, 0, f'Scanning... {n:,} files found'))
            if self.upload_cancel.is_set():
                self.sig.upload_done.emit(False, 'Cancelled - nothing was changed on SongSlipDB.')
                return
            if not tracks:
                self.sig.upload_done.emit(False, 'No songs were found in those folders.')
                return
            total = len(tracks)
            self.sig.log.emit(f'Scan found {total:,} songs' + (f' ({len(skipped)} skipped: no title).' if skipped else '.'), 'info')
            if mode == 'replace':
                r = kmapi('clear_karaoke_tracks', token=token, timeout=150)
                if not r.get('success'):
                    self.sig.upload_done.emit(False, 'Replace All stopped: could not clear your SongSlipDB library '
                                                     f"({r.get('error', 'unknown error')}). Nothing was changed.")
                    return
            done = new = updated = errors = 0
            for i in range(0, total, UPLOAD_BATCH):
                if self.upload_cancel.is_set():
                    msg = f'Cancelled after {done:,} of {total:,} songs.'
                    if mode == 'replace':
                        msg += ' Your SongSlipDB library now has only the songs sent so far - run Replace All again to finish.'
                    self.sig.upload_done.emit(False, msg)
                    return
                batch = tracks[i:i + UPLOAD_BATCH]
                r = kmapi('insert_library_batch', {'tracks': batch}, token=token, timeout=150)
                if not r.get('success'):
                    self.sig.upload_done.emit(False, f"Upload stopped at {done:,} of {total:,}: {r.get('error', 'unknown error')}. "
                                                     'Run it again - songs already sent are simply updated.')
                    return
                done += len(batch)
                new += int(r.get('new_rows', 0) or 0)
                updated += int(r.get('updated_rows', 0) or 0)
                errors += int(r.get('errors', 0) or 0)
                for d in (r.get('error_details') or [])[:3]:
                    self.sig.log.emit(str(d), 'error')
                self.sig.upload_progress.emit(done, total, f'Uploading... {done:,} / {total:,}')
            # remember what this computer has, so requests can be matched to files
            rows = [[t['filepath'], t['artist'], t['title']] for t in tracks]
            if mode == 'add':
                old = []
                try:
                    with open(INDEX_PATH, 'r', encoding='utf-8') as f:
                        old = json.load(f)
                except Exception:
                    pass
                have = {r[0] for r in rows}
                rows = [r for r in old if isinstance(r, list) and r and r[0] not in have] + rows
            TrackIndex().save(INDEX_PATH, rows)
            self.post('reload_index')
            summary = f'Done: {new:,} new, {updated:,} updated' + (f', {errors} errors' if errors else '') + '.'
            self.sig.upload_done.emit(errors == 0, summary)
        except Exception as e:
            self.sig.upload_done.emit(False, f'Upload failed: {e}')
        finally:
            self.uploading = False

    def _shutdown(self):
        try:
            self.upload_cancel.set()
            self._clear_handed()                           # closing the Link ends the show
            if self.token:
                if self.online:
                    kmapi('update_status', {'status': 'offline'}, token=self.token, timeout=6)
                kmapi('logout', token=self.token, timeout=6)
            if self.player is not None:
                self.player.close()
        finally:
            self.sig.shutdown_done.emit()


# =============================================================================
#  Show Location window (same as KaraokeMax Pro)
# =============================================================================

class VenueDialog(QDialog):
    def __init__(self, parent, settings: Settings):
        super().__init__(parent)
        self.setWindowTitle('Show Location')
        self.setMinimumWidth(560)
        self.s = settings
        self.venues = [dict(v) for v in settings.get('venues', []) if isinstance(v, dict)]
        self.result_venue = None
        self.cleared = False
        self._watching = False

        root = QVBoxLayout(self)
        root.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(10)
        pin = QLabel()
        pin.setPixmap(icon_pixmap('pin', GREEN, 24))
        t = QLabel('Show Location')
        t.setObjectName('title')
        head.addWidget(pin)
        head.addWidget(t)
        head.addStretch(1)
        root.addLayout(head)
        sub = QLabel('Guests must be within the access radius of this location to pick you in the SongSlipDB '
                     'request app. It is published only while your show is running, and removed automatically '
                     'when you stop the show, sign out, or close the Link.')
        sub.setObjectName('sub')
        sub.setWordWrap(True)
        root.addWidget(sub)

        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.addWidget(QLabel('Saved:'), 0, 0)
        self.saved = QComboBox()
        g.addWidget(self.saved, 0, 1)
        self.del_btn = QPushButton()
        self.del_btn.setIcon(make_icon('trash'))
        self.del_btn.setObjectName('ghost')
        self.del_btn.setFixedWidth(44)
        self.del_btn.setToolTip('Delete the selected saved venue')
        g.addWidget(self.del_btn, 0, 2)
        g.addWidget(QLabel('Venue name:'), 1, 0)
        self.name_ed = QLineEdit()
        self.name_ed.setPlaceholderText('e.g. The Rose & Crown (optional)')
        g.addWidget(self.name_ed, 1, 1, 1, 2)
        g.addWidget(QLabel('Coordinates:'), 2, 0)
        self.coord_ed = QLineEdit()
        self.coord_ed.setPlaceholderText('latitude, longitude  -  e.g. 42.99234, -79.24851')
        g.addWidget(self.coord_ed, 2, 1, 1, 2)
        g.addWidget(QLabel('Access radius:'), 3, 0)
        self.radius = QSpinBox()
        self.radius.setRange(RADIUS_MIN_M, RADIUS_MAX_M)
        self.radius.setSingleStep(10)
        self.radius.setSuffix(' m')
        self.radius.setValue(RADIUS_DEFAULT_M)
        self.radius.setFixedWidth(120)
        self.radius.setToolTip('How close a guest\'s phone must be to this location to pick you.\n'
                               f'Phone GPS is often off by 10-50 m; {RADIUS_DEFAULT_M} m suits most bars. Saved with each venue.')
        g.addWidget(self.radius, 3, 1, Qt.AlignmentFlag.AlignLeft)
        root.addLayout(g)

        tip = QLabel('Tip: in Google Maps, right-click the venue and click the numbers at the top of the menu to '
                     'copy them, then paste them here.')
        tip.setObjectName('sub')
        tip.setWordWrap(True)
        root.addWidget(tip)

        row = QHBoxLayout()
        self.detect_btn = QPushButton(' Detect in Browser')
        self.detect_btn.setIcon(make_icon('locate'))
        self.detect_btn.setObjectName('ghost')
        self.detect_btn.setToolTip('Opens a SongSlipDB page in your browser that finds where you are.\n'
                                   'Allow location, click Copy, and the coordinates appear here.')
        self.map_btn = QPushButton(' Check on Map')
        self.map_btn.setIcon(make_icon('map'))
        self.map_btn.setObjectName('ghost')
        row.addWidget(self.detect_btn)
        row.addWidget(self.map_btn)
        row.addStretch(1)
        root.addLayout(row)

        self.status = QLabel('')
        self.status.setObjectName('sub')
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        btns = QHBoxLayout()
        self.none_btn = QPushButton('No Location')
        self.none_btn.setObjectName('red')
        self.none_btn.setToolTip('Show without a location (guests anywhere can pick you)')
        self.cancel_btn = QPushButton('Cancel')
        self.cancel_btn.setObjectName('ghost')
        self.ok_btn = QPushButton('Use This Location')
        btns.addWidget(self.none_btn)
        btns.addStretch(1)
        btns.addWidget(self.cancel_btn)
        btns.addWidget(self.ok_btn)
        root.addLayout(btns)

        self._fill_saved()
        cur = settings.get('venue')
        if cur:
            self.name_ed.setText(cur.get('name', ''))
            self.coord_ed.setText(f"{float(cur['lat']):.6f}, {float(cur['lon']):.6f}")
            self.radius.setValue(clean_radius(cur.get('radius')))
        self.saved.currentIndexChanged.connect(self._on_saved)
        self.del_btn.clicked.connect(self._on_delete)
        self.detect_btn.clicked.connect(self._on_detect)
        self.map_btn.clicked.connect(self._on_map)
        self.none_btn.clicked.connect(self._on_none)
        self.cancel_btn.clicked.connect(self.reject)
        self.ok_btn.clicked.connect(self._on_ok)

    def _fill_saved(self):
        self.saved.blockSignals(True)
        self.saved.clear()
        self.saved.addItem('— pick a saved venue —', None)
        for i, v in enumerate(self.venues):
            self.saved.addItem(f"{v.get('name') or 'Unnamed'}  ({clean_radius(v.get('radius'))} m)", i)
        self.saved.blockSignals(False)
        self.del_btn.setEnabled(bool(self.venues))

    def _on_saved(self, _i):
        i = self.saved.currentData()
        if i is None:
            return
        v = self.venues[i]
        self.name_ed.setText(v.get('name', ''))
        self.coord_ed.setText(f"{float(v['lat']):.6f}, {float(v['lon']):.6f}")
        self.radius.setValue(clean_radius(v.get('radius')))

    def _on_delete(self):
        i = self.saved.currentData()
        if i is None:
            return
        del self.venues[i]
        self.s.set('venues', self.venues)
        self._fill_saved()

    def _set_status(self, text, color=DIM):
        self.status.setText(text)
        self.status.setStyleSheet(f'color:{color}')

    def _on_detect(self):
        if not self._watching:
            QApplication.clipboard().dataChanged.connect(self._on_clipboard)
            self._watching = True
        webbrowser.open(LOCATE_URL)
        self._set_status('In the browser: allow location, then click “Copy”. The coordinates will appear here '
                         'automatically.', AMBER)

    def _on_clipboard(self):
        c = parse_coords(QApplication.clipboard().text() or '')
        if not c:
            return
        lat, lon, acc = c
        self.coord_ed.setText(f'{lat:.6f}, {lon:.6f}')
        if acc is not None:
            msg = f'Location found (accurate to about {acc:.0f} m).'
            if acc > self.radius.value():
                msg += ' That is less accurate than your radius - check it on the map.'
            self._set_status(msg, GREEN if acc <= self.radius.value() else AMBER)
        else:
            self._set_status('Coordinates pasted.', GREEN)

    def _on_map(self):
        c = parse_coords(self.coord_ed.text())
        if not c:
            self._set_status('Enter coordinates first, like 42.99234, -79.24851', RED)
            return
        webbrowser.open(f'https://www.google.com/maps?q={c[0]:.6f},{c[1]:.6f}')

    def _on_none(self):
        self.cleared = True
        self.result_venue = None
        self.accept()

    def _on_ok(self):
        c = parse_coords(self.coord_ed.text())
        if not c:
            self._set_status('Those coordinates are not valid. Use latitude, longitude - e.g. 42.99234, -79.24851', RED)
            return
        v = {'name': self.name_ed.text().strip(), 'lat': round(c[0], 6), 'lon': round(c[1], 6),
             'radius': clean_radius(self.radius.value())}
        if v['name']:                                          # remember named venues
            for i, old in enumerate(self.venues):
                if old.get('name', '').lower() == v['name'].lower():
                    self.venues[i] = v
                    break
            else:
                self.venues.append(v)
            self.s.set('venues', self.venues)
        self.result_venue = v
        self.accept()

    def done(self, r):
        if self._watching:
            try:
                QApplication.clipboard().dataChanged.disconnect(self._on_clipboard)
            except Exception:
                pass
            self._watching = False
        super().done(r)


# =============================================================================
#  Main window
# =============================================================================

class QrWidget(QWidget):
    """Draws a QR code (black on white, with the quiet zone) at a fixed size."""

    def __init__(self, text: str, size: int, parent=None):
        super().__init__(parent)
        self.matrix = [list(row) for row in segno.make(text, error='m').matrix]
        self.set_side(size)

    def set_side(self, size: int):
        self.setFixedSize(size, size)
        self.update()

    def paintEvent(self, _e):
        n = len(self.matrix) + 8                           # 4-module quiet zone on each side
        side = min(self.width(), self.height())
        p = QPainter(self)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor('#ffffff'))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.drawRoundedRect(QRectF(0, 0, side, side), 8, 8)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        cell = side / n
        p.setBrush(QColor('#000000'))
        for r, row in enumerate(self.matrix):
            for c, on in enumerate(row):
                if on:                                     # +0.5 px overlap so no hairlines show
                    p.drawRect(QRectF((c + 4) * cell, (r + 4) * cell, cell + 0.5, cell + 0.5))
        p.end()


# The official store badges, from the same files display2.php uses. Downloaded once and kept
# next to the Link's settings; if there's no internet the first time, a text badge is shown.
BADGES = (('appstore', 'App Store', SITE_URL + 'dist/pics/badge-appstore.svg'),
          ('googleplay', 'Google Play', SITE_URL + 'dist/pics/badge-googleplay.svg'))
BADGE_DIR = os.path.join(settings_dir(), 'badges')


class _BadgeSignals(QObject):
    ready = pyqtSignal(str, bytes)


def _fetch_badges(sig: _BadgeSignals):
    import ssl
    import urllib.request
    for key, _label, url in BADGES:
        path = os.path.join(BADGE_DIR, key + '.svg')
        try:
            req = urllib.request.Request(url, headers={'User-Agent': f'{CLIENT_NAME}/{APP_VERSION}'})
            with urllib.request.urlopen(req, timeout=8, context=ssl.create_default_context()) as r:
                data = r.read(2_000_000)
            if b'<svg' not in data[:4096]:
                continue
            os.makedirs(BADGE_DIR, exist_ok=True)
            with open(path + '.tmp', 'wb') as f:
                f.write(data)
            os.replace(path + '.tmp', path)
            sig.ready.emit(key, data)
        except Exception:                                  # offline / not found: keep what we have
            pass


class StoreBadge(QLabel):
    HEIGHT = 40

    def __init__(self, key: str, label: str, parent=None):
        super().__init__(parent)
        self.key = key
        self.setText(label)                                # text badge until the artwork is in
        self.setObjectName('badgetext')
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        try:
            with open(os.path.join(BADGE_DIR, key + '.svg'), 'rb') as f:
                self.set_svg(f.read())
        except OSError:
            pass

    def set_svg(self, data: bytes):
        r = QSvgRenderer(QByteArray(data))
        if not r.isValid():
            return
        size = r.defaultSize()
        w = max(1, round(self.HEIGHT * size.width() / max(1, size.height())))
        scale = 3
        pm = QPixmap(w * scale, self.HEIGHT * scale)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        r.render(p)
        p.end()
        pm.setDevicePixelRatio(scale)
        self.setObjectName('badge')
        self.setStyleSheet('')
        self.setPixmap(pm)
        self.setFixedSize(w, self.HEIGHT)


class QrDialog(QDialog):
    """The DJ's guest QR code, laid out like the display card (display2.php):
    guests scan it with the SongSlipDB Requests app or their phone camera."""
    QR, QR_FULL, APP_QR = 220, 440, 92                     # display2.css sizes; bigger in full screen

    def __init__(self, dj_id: str, dj_name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f'{APP_NAME} - QR Code')
        self.link = qr_link(dj_id)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 14)
        root.setSpacing(12)

        self.card = QFrame()
        self.card.setObjectName('qrcard')
        self.card.setFixedWidth(500)                       # display2.css: card max 500 px
        c = QVBoxLayout(self.card)
        c.setContentsMargins(28, 24, 28, 22)
        c.setSpacing(6)
        brand = QLabel('SONGSLIPDB')
        brand.setObjectName('qrbrand')
        sub = QLabel(f'Online Song Book  ·  DJ #{dj_id}')
        sub.setObjectName('qrsub')
        big = QLabel('REQUEST SONGS')
        big.setObjectName('qrbig')
        for w in (brand, sub, big):
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            c.addWidget(w)
        c.addSpacing(8)
        self.qr = QrWidget(self.link, self.QR)
        c.addWidget(self.qr, 0, Qt.AlignmentFlag.AlignHCenter)
        c.addSpacing(8)
        name = QLabel(dj_name or f'DJ #{dj_id}')
        name.setObjectName('qrname')
        name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        c.addWidget(name)
        strip = QLabel(f'DJ ID  {dj_id}')
        strip.setObjectName('qrstrip')
        strip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        c.addWidget(strip)
        c.addSpacing(12)

        # Get the free app: text and badges on the left, small download QR on the right
        app = QFrame()
        app.setObjectName('appstrip')
        ar = QHBoxLayout(app)
        ar.setContentsMargins(16, 14, 16, 14)
        ar.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(6)
        lbl = QLabel('GET THE FREE APP')
        lbl.setObjectName('applabel')
        txt = QLabel('Have <b>SongSlipDB Requests</b>? Tap <b>Scan QR Code</b> in the app and scan the code above.')
        txt.setObjectName('apptext')
        txt.setWordWrap(True)
        badges = QHBoxLayout()
        badges.setSpacing(8)
        self.badges = {}
        for key, label, _url in BADGES:
            b = StoreBadge(key, label)
            self.badges[key] = b
            badges.addWidget(b)
        badges.addStretch(1)
        left.addWidget(lbl)
        left.addWidget(txt)
        left.addSpacing(2)
        left.addLayout(badges)
        ar.addLayout(left, 1)
        qcol = QVBoxLayout()
        qcol.setSpacing(6)
        app_qr = QrWidget(APP_LINK, self.APP_QR)
        cap = QLabel('SCAN TO\nDOWNLOAD')
        cap.setObjectName('appcap')
        cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        qcol.addWidget(app_qr, 0, Qt.AlignmentFlag.AlignHCenter)
        qcol.addWidget(cap)
        ar.addLayout(qcol)
        c.addWidget(app)
        root.addWidget(self.card, 0, Qt.AlignmentFlag.AlignHCenter)

        btns = QHBoxLayout()
        self.full_btn = QPushButton(' Full Screen')
        self.full_btn.setIcon(make_icon('expand', BG))
        self.save_btn = QPushButton(' Save Image')
        self.save_btn.setIcon(make_icon('save'))
        self.save_btn.setObjectName('ghost')
        self.copy_btn = QPushButton(' Copy Link')
        self.copy_btn.setIcon(make_icon('copy'))
        self.copy_btn.setObjectName('ghost')
        close = QPushButton('Close')
        close.setObjectName('ghost')
        btns.addWidget(self.full_btn)
        btns.addWidget(self.save_btn)
        btns.addWidget(self.copy_btn)
        btns.addStretch(1)
        btns.addWidget(close)
        self.btn_bar = QWidget()
        self.btn_bar.setLayout(btns)
        root.addWidget(self.btn_bar)
        self.hint = QLabel('Press Esc or click anywhere to leave full screen')
        self.hint.setObjectName('sub')
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint.hide()
        root.addWidget(self.hint)

        self.full_btn.clicked.connect(self._toggle_full)
        self.save_btn.clicked.connect(self._save)
        self.copy_btn.clicked.connect(self._copy)
        close.clicked.connect(self.reject)
        QShortcut(QKeySequence('F11'), self, activated=self._toggle_full)

        self._bsig = _BadgeSignals(self)                   # refresh the badge artwork in the background
        self._bsig.ready.connect(lambda k, d: self.badges[k].set_svg(d) if k in self.badges else None)
        threading.Thread(target=_fetch_badges, args=(self._bsig,), daemon=True).start()

    def _toggle_full(self):
        if self.isFullScreen():
            self.qr.set_side(self.QR)
            self.card.setFixedWidth(500)
            self.showNormal()
            self.btn_bar.show()
            self.hint.hide()
            self.adjustSize()
        else:
            self.btn_bar.hide()
            self.hint.show()
            self.showFullScreen()
            screen_h = self.screen().availableGeometry().height() if self.screen() else 1000
            side = max(self.QR, min(self.QR_FULL, screen_h - 520))
            self.qr.set_side(side)
            self.card.setFixedWidth(max(500, side + 120))

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape and self.isFullScreen():
            self._toggle_full()
            return
        super().keyPressEvent(e)

    def mousePressEvent(self, e):
        if self.isFullScreen():
            self._toggle_full()
            return
        super().mousePressEvent(e)

    def _save(self):
        start = os.path.join(os.path.expanduser('~'), 'SongSlipDB QR Code.png')
        path, _ = QFileDialog.getSaveFileName(self, 'Save QR code', start, 'PNG image (*.png)')
        if not path:
            return
        if not path.lower().endswith('.png'):
            path += '.png'
        if self.card.grab().save(path, 'PNG'):
            self.save_btn.setText(' Saved')
            QTimer.singleShot(2000, lambda: self.save_btn.setText(' Save Image'))
        else:
            QMessageBox.warning(self, APP_NAME, f"Couldn't save {path}.")

    def _copy(self):
        QApplication.clipboard().setText(self.link)
        self.copy_btn.setText(' Copied')
        QTimer.singleShot(2000, lambda: self.copy_btn.setText(' Copy Link'))


STYLE = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-size: 14px; }}
QLabel, QCheckBox {{ background: transparent; }}
QFrame#card {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 12px; }}
QLabel#title {{ font-size: 20px; font-weight: 700; }}
QLabel#sub {{ color: {DIM}; font-size: 13px; }}
QLabel#section {{ color: {GREEN}; font-weight: 700; font-size: 13px; letter-spacing: 1px; }}
QLineEdit, QSpinBox, QComboBox {{ background: {PANEL2}; color: {TEXT}; border: 1px solid {BORDER};
    border-radius: 8px; padding: 7px 10px; selection-background-color: {GREEN}; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border: 1px solid {GREEN}; }}
QComboBox QAbstractItemView {{ background: {PANEL2}; color: {TEXT}; selection-background-color: #1c4a38; }}
QPushButton {{ background: {GREEN}; color: {BG}; border: none; border-radius: 18px; padding: 8px 18px; font-weight: 700; }}
QPushButton:hover {{ background: #33e9a0; }}
QPushButton:disabled {{ background: #2b3647; color: #6c7889; }}
QPushButton#red {{ background: {RED}; color: white; }}
QPushButton#red:hover {{ background: #e0213f; }}
QPushButton#ghost {{ background: transparent; color: {GREEN}; border: 1px solid {GREEN}; }}
QPushButton#ghost:hover {{ background: #0d2a20; }}
QPushButton#ghost:disabled {{ color: #6c7889; border-color: #2b3647; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 4px; border: 1px solid {BORDER}; background: {PANEL2}; }}
QCheckBox::indicator:checked {{ background: {GREEN}; border: 1px solid {GREEN}; }}
QTableWidget, QListWidget {{ background: {PANEL}; alternate-background-color: {PANEL2}; gridline-color: {BORDER};
    border: 1px solid {BORDER}; border-radius: 8px; selection-background-color: #1c4a38; selection-color: {TEXT}; }}
QHeaderView::section {{ background: {PANEL2}; color: {DIM}; border: none; border-bottom: 1px solid {BORDER}; padding: 6px; font-weight: 700; }}
QPlainTextEdit {{ background: {PANEL}; color: {DIM}; border: 1px solid {BORDER}; border-radius: 8px; font-family: Consolas, Menlo, monospace; font-size: 12px; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: {PANEL}; color: {DIM}; border: 1px solid {BORDER}; padding: 8px 18px; border-top-left-radius: 8px; border-top-right-radius: 8px; margin-right: 2px; font-weight: 700; }}
QTabBar::tab:selected {{ color: {GREEN}; border-color: {GREEN}; }}
QProgressBar {{ background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 7px; height: 14px; text-align: center; color: {TEXT}; }}
QProgressBar::chunk {{ background: {GREEN}; border-radius: 7px; }}
QScrollBar:vertical {{ background: {PANEL}; width: 12px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 6px; min-height: 30px; }}
QScrollBar:horizontal {{ background: {PANEL}; height: 12px; }}
QScrollBar::handle:horizontal {{ background: {BORDER}; border-radius: 6px; min-width: 30px; }}
QFrame#qrcard {{ background: #101520; border: 1px solid rgba(2,223,135,0.45); border-radius: 18px; }}
QLabel#qrbrand {{ color: {GREEN}; font-size: 15px; font-weight: 800; letter-spacing: 4px; }}
QLabel#qrsub {{ color: {DIM}; font-size: 13px; }}
QLabel#qrbig {{ color: {GREEN}; font-size: 40px; font-weight: 900; letter-spacing: 2px; margin-top: 6px; }}
QLabel#qrname {{ color: {TEXT}; font-size: 22px; font-weight: 800; }}
QLabel#qrstrip {{ color: {GREEN}; background: rgba(2,223,135,0.10); border: 1px solid rgba(2,223,135,0.35);
    border-radius: 8px; padding: 4px 14px; font-family: Consolas, Menlo, monospace; font-size: 15px; letter-spacing: 2px; }}
QFrame#appstrip {{ background: #0B0F18; border: 1px solid rgba(255,255,255,0.08); border-radius: 12px; }}
QLabel#applabel {{ color: {GREEN}; font-size: 12px; font-weight: 800; letter-spacing: 2px; }}
QLabel#apptext {{ color: #A8B8D0; font-size: 13px; }}
QLabel#appcap {{ color: #6A7F9A; font-size: 10px; font-weight: 800; letter-spacing: 2px; }}
QLabel#badgetext {{ color: {GREEN}; border: 1px solid rgba(2,223,135,0.35); border-radius: 6px; padding: 6px 10px;
    font-size: 11px; font-weight: 800; letter-spacing: 1px; }}
"""

COLS = ['Time', 'Singer', 'Artist', 'Song', 'Instructions', 'Status']


class RequestTable(QTableWidget):
    """The request list. Selected requests can be dragged onto a deck or playlist in the
    DJ software, like dragging the files from Explorer / Finder."""

    def __init__(self, win, *a):
        super().__init__(*a)
        self.win = win
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setToolTip('Drag a request onto a deck or playlist in your DJ software to load it.')

    def startDrag(self, _actions):
        paths = []
        for rid in self.win._selected():
            p = (self.win.req_rows.get(rid) or {}).get('path') or ''
            if p and os.path.isfile(p) and p not in paths:
                paths.append(p)
        if not paths:
            return
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(p) for p in paths])
        d = QDrag(self)
        d.setMimeData(md)
        d.exec(Qt.DropAction.CopyAction)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f'{APP_NAME} V{APP_VERSION}')
        self.resize(1080, 760)
        self.s = Settings()
        if self.s.get('player') not in {P.key for P in PLAYERS}:   # e.g. Serato, no longer offered
            self.s.set('player', 'virtualdj')
        self.sig = Signals()
        self.worker = Worker(self.sig, self.s)
        self.signed_in = self.online = self.closing = False
        self.dj = {}
        self.rows, self.req_rows, self.first_seen = {}, {}, {}
        self._build()
        self._wire()
        self._player_changed(init=True)
        self._refresh()
        self.log(f'{APP_NAME} V{APP_VERSION} ready.', 'info')
        QTimer.singleShot(400, self._auto_sign_in)
        self._update_exe = ''
        self._upd_busy = False
        QTimer.singleShot(4000, self._auto_update_check)
        core.shutil.rmtree(core.update_work_dir(), ignore_errors=True)   # leftovers from the last update

    # ---------------- layout ----------------
    def _card(self, title):
        f = QFrame()
        f.setObjectName('card')
        g = QGridLayout(f)
        g.setContentsMargins(14, 12, 14, 14)
        g.setHorizontalSpacing(8)
        lbl = QLabel(title)
        lbl.setObjectName('section')
        g.addWidget(lbl, 0, 0, 1, 4)
        return f, g

    def _build(self):
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)

        head = QHBoxLayout()
        t = QLabel('SongSlipDB Link')
        t.setObjectName('title')
        self.state_lbl = QLabel('Signed out')
        self.state_lbl.setObjectName('sub')
        self.state_lbl.setMinimumWidth(420)          # room for "● LIVE - requests go to RockIt Pro DJ"
        self.state_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.update_btn = QPushButton('Check for Updates')
        self.update_btn.setObjectName('ghost')
        self.update_btn.setToolTip(f'You have V{APP_VERSION}.')
        head.addWidget(t)
        head.addSpacing(12)
        head.addWidget(self.update_btn)
        head.addStretch(1)
        head.addWidget(self.state_lbl)
        outer.addLayout(head)

        top = QHBoxLayout()
        top.setSpacing(12)
        c1, g1 = self._card('SONGSLIPDB')
        self.email = QLineEdit(self.s.get('email', ''))
        self.email.setPlaceholderText('Email')
        self.password = QLineEdit()
        self.password.setPlaceholderText('Password')
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.eye_act = self.password.addAction(make_icon('eye', DIM), QLineEdit.ActionPosition.TrailingPosition)
        self.eye_act.setToolTip('Show password')
        self.remember_chk = QCheckBox('Remember me')
        self.remember_chk.setChecked(bool(self.s.get('remember_me')))
        self.remember_chk.setToolTip('Keep your email and password on this computer and sign in when the Link starts.\n'
                                     'The password is stored encrypted for your Windows account.')
        saved_pw = unprotect_text(self.s.get('saved_password', '')) if self.s.get('remember_me') else ''
        if saved_pw:
            self.password.setText(saved_pw)
        self.sign_btn = QPushButton('Sign In')
        self.show_btn = QPushButton('Start Show')
        self.venue_btn = QPushButton(' Location…')
        self.venue_btn.setIcon(make_icon('pin'))
        self.venue_btn.setObjectName('ghost')
        self.qr_btn = QPushButton(' QR Code')
        self.qr_btn.setIcon(make_icon('qr'))
        self.qr_btn.setObjectName('ghost')
        self.qr_btn.setToolTip('Show your guest QR code (the same one as your display card)\n'
                               'to turn toward guests, put full screen, or save as a picture.')
        self.venue_lbl = QLabel(venue_text(self.s.get('venue')))
        self.venue_lbl.setObjectName('sub')
        self.venue_lbl.setWordWrap(True)
        g1.addWidget(self.email, 1, 0, 1, 2)
        g1.addWidget(self.sign_btn, 1, 2)
        g1.addWidget(self.password, 2, 0, 1, 2)
        g1.addWidget(self.show_btn, 2, 2)
        g1.addWidget(self.remember_chk, 3, 0, 1, 2)
        g1.addWidget(self.venue_btn, 4, 0)
        g1.addWidget(self.venue_lbl, 4, 1)
        g1.addWidget(self.qr_btn, 4, 2)
        g1.setRowStretch(5, 1)
        top.addWidget(c1, 1)

        c2, g2 = self._card('DJ PLAYER')
        self.player_box = QComboBox()
        for P in PLAYERS:
            self.player_box.addItem(P.label, P.key)
        i = max(0, self.player_box.findData(self.s.get('player', 'virtualdj')))
        self.player_box.setCurrentIndex(i)
        self.folder_ed = QLineEdit()
        self.folder_ed.setReadOnly(True)
        self.browse_btn = QPushButton('Browse')
        self.browse_btn.setObjectName('ghost')
        self.auto_btn = QPushButton('Default')
        self.auto_btn.setObjectName('ghost')
        self.auto_btn.setToolTip("Go back to the player's default folder")
        self.host_ed = QLineEdit(str(self.s.get('rockit_host', '127.0.0.1')))
        self.host_ed.setToolTip('127.0.0.1 when RockIt runs on this PC')
        self.port_sp = QSpinBox()
        self.port_sp.setRange(1, 65535)
        self.port_sp.setValue(int(self.s.get('rockit_port', 5150)))
        self.port_sp.setToolTip('Must match CommPort= in RockitVJ.INI')
        self.rk_row = QWidget()
        rk = QHBoxLayout(self.rk_row)
        rk.setContentsMargins(0, 0, 0, 0)
        rk.addWidget(QLabel('RockIt PC'))
        rk.addWidget(self.host_ed, 1)
        rk.addWidget(QLabel('Port'))
        rk.addWidget(self.port_sp)
        self.test_btn = QPushButton('Test')
        self.test_btn.setObjectName('ghost')
        self.player_lbl = QLabel('')
        self.player_lbl.setObjectName('sub')
        self.player_lbl.setWordWrap(True)
        self.chk_played = QCheckBox('Remove a request once VirtualDJ has played it')
        self.chk_played.setChecked(bool(self.s.get('remove_when_played', True)))
        self.chk_played.setToolTip("Watches VirtualDJ's History. VirtualDJ adds a song there after it has played\n"
                                   'for about 45 seconds; the request is then removed from SongSlipDB and the list.')
        g2.addWidget(self.player_box, 1, 0, 1, 3)
        g2.addWidget(self.test_btn, 1, 3)
        g2.addWidget(self.folder_ed, 2, 0, 1, 2)
        g2.addWidget(self.browse_btn, 2, 2)
        g2.addWidget(self.auto_btn, 2, 3)
        g2.addWidget(self.rk_row, 3, 0, 1, 4)
        self.chk_handoff = QCheckBox('Remove a request from SongSlipDB as soon as the player has it')
        self.chk_handoff.setChecked(bool(self.s.get('remove_on_send')))
        self.chk_handoff.setToolTip('Once a song is in your player (VirtualDJ list, Mixxx playlist, RockIt request list\n'
                                    "or the DEX/LYRX folder), its request is removed from SongSlipDB and from this list right away, so\n"
                                    "guests don't send it again. The song stays in the player until it's played or you\n"
                                    "Stop Show. Songs that aren't on this PC stay in the list so you can find them.")
        g2.addWidget(self.chk_played, 4, 0, 1, 4)
        g2.addWidget(self.chk_handoff, 5, 0, 1, 4)
        g2.addWidget(self.player_lbl, 6, 0, 1, 4)
        g2.setColumnStretch(0, 1)
        top.addWidget(c2, 1)
        outer.addLayout(top)

        self.tabs = QTabWidget()
        # --- requests tab
        req_tab = QWidget()
        rl = QVBoxLayout(req_tab)
        rl.setContentsMargins(0, 8, 0, 0)
        hl = QHBoxLayout()
        self.count_lbl = QLabel('0 requests')
        self.count_lbl.setObjectName('sub')
        self.resend_btn = QPushButton('Send Again')
        self.resend_btn.setObjectName('ghost')
        self.remove_btn = QPushButton('Remove')
        self.remove_btn.setObjectName('red')
        self.clear_sent_btn = QPushButton('Clear Sent Songs')
        self.clear_sent_btn.setObjectName('ghost')
        self.clear_sent_btn.setToolTip('Take every song the Link sent to your player (and already removed from\n'
                                       "SongSlipDB) out of the player list or DEX folder - e.g. singers who left.")
        self.clear_sent_btn.setVisible(False)
        self.sent_n = 0
        hl.addWidget(self.count_lbl)
        hl.addStretch(1)
        hl.addWidget(self.clear_sent_btn)
        hl.addWidget(self.resend_btn)
        hl.addWidget(self.remove_btn)
        rl.addLayout(hl)
        self.table = RequestTable(self, 0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        hdr = self.table.horizontalHeader()
        for c in range(len(COLS)):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setStretchLastSection(True)
        rl.addWidget(self.table)
        self.tabs.addTab(req_tab, 'Live Requests')

        # --- library tab
        lib_tab = QWidget()
        ll = QVBoxLayout(lib_tab)
        ll.setContentsMargins(0, 8, 0, 0)
        intro = QLabel('Upload your music to your SongSlipDB library with full file paths, so guests can request it '
                       'and requests can be matched to the right file on this computer.')
        intro.setObjectName('sub')
        intro.setWordWrap(True)
        ll.addWidget(intro)
        fl = QHBoxLayout()
        self.folder_list = QListWidget()
        self.folder_list.setMaximumHeight(120)
        for f in self.s.get('scan_folders', []):
            self.folder_list.addItem(f)
        fb = QVBoxLayout()
        self.add_folder_btn = QPushButton('Add Folder')
        self.add_folder_btn.setObjectName('ghost')
        self.del_folder_btn = QPushButton('Remove Folder')
        self.del_folder_btn.setObjectName('ghost')
        fb.addWidget(self.add_folder_btn)
        fb.addWidget(self.del_folder_btn)
        fb.addStretch(1)
        fl.addWidget(self.folder_list, 1)
        fl.addLayout(fb)
        ll.addLayout(fl)
        tl = QHBoxLayout()
        self.chk_zip = QCheckBox('ZIP (karaoke)')
        self.chk_mp3 = QCheckBox('MP3')
        self.chk_mp4 = QCheckBox('MP4')
        self.chk_tags = QCheckBox('Read MP3 tags (artist / title)')
        for cb, key in ((self.chk_zip, 'scan_zip'), (self.chk_mp3, 'scan_mp3'),
                        (self.chk_mp4, 'scan_mp4'), (self.chk_tags, 'read_tags')):
            cb.setChecked(bool(self.s.get(key, True)))
            tl.addWidget(cb)
        tl.addStretch(1)
        ll.addLayout(tl)
        ul = QHBoxLayout()
        self.add_btn = QPushButton('Add To Library')
        self.add_btn.setToolTip('Adds new songs and updates songs already in your SongSlipDB library.\nNothing is removed.')
        self.replace_btn = QPushButton('Replace All')
        self.replace_btn.setObjectName('red')
        self.replace_btn.setToolTip('Clears your whole SongSlipDB library first, then uploads these folders.')
        self.cancel_up_btn = QPushButton('Cancel')
        self.cancel_up_btn.setObjectName('ghost')
        self.cancel_up_btn.setEnabled(False)
        ul.addWidget(self.add_btn)
        ul.addWidget(self.replace_btn)
        ul.addWidget(self.cancel_up_btn)
        ul.addStretch(1)
        ll.addLayout(ul)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress_lbl = QLabel('')
        self.progress_lbl.setObjectName('sub')
        self.index_lbl = QLabel('')
        self.index_lbl.setObjectName('sub')
        ll.addWidget(self.progress)
        ll.addWidget(self.progress_lbl)
        ll.addWidget(self.index_lbl)
        ll.addStretch(1)
        self.tabs.addTab(lib_tab, 'Library Upload')

        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.tabs)
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(2000)
        split.addWidget(self.log_box)
        split.setSizes([500, 150])
        outer.addWidget(split, 1)
        self.setCentralWidget(root)

    def _wire(self):
        s = self.sig
        s.log.connect(self.log)
        s.signed_in.connect(self._on_signed_in)
        s.sign_in_failed.connect(self._on_sign_in_failed)
        s.signed_out.connect(self._on_signed_out)
        s.show_state.connect(self._on_show_state)
        s.requests.connect(self._on_requests)
        s.request_status.connect(self._set_status)
        s.removed.connect(self._on_removed)
        s.player_state.connect(self._on_player_state)
        s.index_state.connect(self.index_lbl.setText)
        s.upload_progress.connect(self._on_upload_progress)
        s.upload_done.connect(self._on_upload_done)
        s.shutdown_done.connect(self._quit)
        s.update_info.connect(self._on_update_info)
        s.update_ready.connect(self._on_update_ready)
        self.update_btn.clicked.connect(lambda: self._check_updates(manual=True))

        self.sign_btn.clicked.connect(self._sign_clicked)
        self.password.returnPressed.connect(self._sign_clicked)
        self.show_btn.clicked.connect(self._show_clicked)
        self.venue_btn.clicked.connect(self._venue_clicked)
        self.qr_btn.clicked.connect(self._qr_clicked)
        self.player_box.currentIndexChanged.connect(lambda _i: self._player_changed())
        self.browse_btn.clicked.connect(self._browse_player)
        self.auto_btn.clicked.connect(self._default_player)
        self.test_btn.clicked.connect(self._test_clicked)
        self.host_ed.editingFinished.connect(self._rockit_changed)
        self.port_sp.valueChanged.connect(lambda _v: self._rockit_changed())
        self.chk_played.toggled.connect(lambda v: self.s.set('remove_when_played', bool(v)))
        self.chk_handoff.toggled.connect(self._handoff_toggled)
        self.eye_act.triggered.connect(self._toggle_eye)
        self.remember_chk.toggled.connect(self._remember_toggled)
        self.resend_btn.clicked.connect(self._resend)
        self.remove_btn.clicked.connect(self._remove)
        self.clear_sent_btn.clicked.connect(self._clear_sent)
        self.sig.handed_count.connect(self._on_handed_count)
        self.table.itemSelectionChanged.connect(self._refresh)
        self.add_folder_btn.clicked.connect(self._add_folder)
        self.del_folder_btn.clicked.connect(self._del_folder)
        self.add_btn.clicked.connect(lambda: self._upload('add'))
        self.replace_btn.clicked.connect(lambda: self._upload('replace'))
        self.cancel_up_btn.clicked.connect(lambda: (self.worker.post('cancel_upload'), self.cancel_up_btn.setEnabled(False)))
        for cb, key in ((self.chk_zip, 'scan_zip'), (self.chk_mp3, 'scan_mp3'),
                        (self.chk_mp4, 'scan_mp4'), (self.chk_tags, 'read_tags')):
            cb.toggled.connect(lambda v, k=key: self.s.set(k, bool(v)))

    # ---------------- helpers ----------------
    def log(self, text, level='info'):
        color = {'ok': GREEN, 'warn': AMBER, 'error': '#ff5a6e'}.get(level, DIM)
        safe = text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        self.log_box.appendHtml(f'<span style="color:{DIM}">{datetime.now():%H:%M:%S}</span>  '
                                f'<span style="color:{color}">{safe}</span>')

    def _restyle(self, w, name):
        w.setObjectName(name)
        w.style().unpolish(w)
        w.style().polish(w)

    def _refresh(self):
        self.sign_btn.setText('Sign Out' if self.signed_in else 'Sign In')
        self._restyle(self.sign_btn, 'ghost' if self.signed_in else '')
        self.email.setEnabled(not self.signed_in)
        self.password.setEnabled(not self.signed_in)
        self.eye_act.setVisible(not self.signed_in)
        self.show_btn.setEnabled(self.signed_in)
        self.qr_btn.setEnabled(self.signed_in)
        self.show_btn.setText('Stop Show' if self.online else 'Start Show')
        self._restyle(self.show_btn, 'red' if self.online else '')
        sel = bool(self.table.selectionModel().selectedRows()) if self.table.selectionModel() else False
        self.resend_btn.setEnabled(self.signed_in and sel)
        self.remove_btn.setEnabled(self.signed_in and sel)
        up = self.cancel_up_btn.isEnabled()
        self.add_btn.setEnabled(self.signed_in and not up)
        self.replace_btn.setEnabled(self.signed_in and not up)
        if not self.signed_in:
            self.state_lbl.setText('Signed out')
            self.state_lbl.setStyleSheet(f'color:{DIM}')
        elif self.online:
            self.state_lbl.setText(f'● LIVE  -  requests go to {self.player_box.currentText()}')
            self.state_lbl.setStyleSheet(f'color:{GREEN}; font-weight:700')
        else:
            self.state_lbl.setText('Signed in  -  show not started')
            self.state_lbl.setStyleSheet(f'color:{AMBER}')

    # ---------------- account / show ----------------
    def _sign_clicked(self):
        if self.signed_in:
            self.sign_btn.setEnabled(False)
            self.worker.post('sign_out')
            return
        email, pw = self.email.text().strip(), self.password.text()
        if not email or not pw:
            QMessageBox.warning(self, APP_NAME, 'Enter your SongSlipDB email and password.')
            return
        self.s.set('email', email)
        self._pending_pw = pw if self.remember_chk.isChecked() else ''
        self.sign_btn.setEnabled(False)
        self.sign_btn.setText('Signing in...')
        self.worker.post('sign_in', email=email, password=pw)

    def _set_eye(self, show):
        self.password.setEchoMode(QLineEdit.EchoMode.Normal if show else QLineEdit.EchoMode.Password)
        self.eye_act.setIcon(make_icon('eyeoff' if show else 'eye', DIM))
        self.eye_act.setToolTip('Hide password' if show else 'Show password')

    def _toggle_eye(self):
        self._set_eye(self.password.echoMode() == QLineEdit.EchoMode.Password)

    def _remember_toggled(self, on):
        self.s.set('remember_me', bool(on))
        if not on:
            self.s.set('saved_password', '')               # forget it right away

    def _handoff_toggled(self, on):
        self.s.set('remove_on_send', bool(on))
        self.log('Requests will be removed from SongSlipDB as soon as the player has them.' if on else
                 'Requests stay in SongSlipDB until played or removed.', 'info')
        self.worker.next_poll = 0.0

    def _on_handed_count(self, n):
        self.sent_n = n
        self.clear_sent_btn.setText(f'Clear Sent Songs ({n})')
        self.clear_sent_btn.setVisible(n > 0)

    def _clear_sent(self):
        if QMessageBox.question(self, APP_NAME, f'Take the {self.sent_n} sent song(s) out of your player?\n\n'
                                'Their requests are already gone from SongSlipDB.') \
                == QMessageBox.StandardButton.Yes:
            self.worker.post('clear_sent')

    def _auto_sign_in(self):
        if self.remember_chk.isChecked() and self.email.text().strip() and self.password.text() and not self.signed_in:
            self.log('Remember me: signing in...', 'info')
            self._sign_clicked()

    def _show_clicked(self):
        self.show_btn.setEnabled(False)
        self.worker.post('stop_show' if self.online else 'start_show')

    def _venue_clicked(self):
        d = VenueDialog(self, self.s)
        if d.exec() == QDialog.DialogCode.Accepted:
            v = None if d.cleared else d.result_venue
            self.venue_lbl.setText(venue_text(v))
            self.worker.post('set_venue', venue=v)

    def _qr_clicked(self):
        dj_id = str(self.dj.get('user_id') or '')
        if not (self.signed_in and dj_id):
            return
        if segno is None:
            QMessageBox.warning(self, APP_NAME, 'The QR code needs the "segno" package.\n\n'
                                'Install it with:  pip install segno')
            return
        QrDialog(dj_id, self.dj.get('username') or '', self).exec()

    def _on_signed_in(self, info):
        self.signed_in = True
        self.dj = dict(info)
        if self.remember_chk.isChecked() and getattr(self, '_pending_pw', ''):
            blob = protect_text(self._pending_pw)
            self.s.set('saved_password', blob)
            if not blob:
                self.log('Remember me: the password can only be kept on Windows; the email is kept.', 'warn')
        self._pending_pw = ''
        self.password.clear()
        self._set_eye(False)
        self.sign_btn.setEnabled(True)
        self.log(f"Signed in as {info.get('username') or info.get('email')} (DJ #{info.get('user_id')}).", 'ok')
        self._refresh()

    def _on_sign_in_failed(self, msg):
        self.sign_btn.setEnabled(True)
        self._refresh()
        self.log(msg, 'error')
        QMessageBox.warning(self, APP_NAME, msg)

    def _on_signed_out(self):
        self.signed_in = self.online = False
        self.dj = {}
        self.sign_btn.setEnabled(True)
        self.table.setRowCount(0)
        self.rows.clear()
        self.req_rows.clear()
        self.count_lbl.setText('0 requests')
        if self.remember_chk.isChecked() and not self.password.text():
            self.password.setText(unprotect_text(self.s.get('saved_password', '')))
        if not self.closing:
            self.log('Signed out.', 'info')
        self._refresh()

    def _on_show_state(self, online, err):
        was, self.online = self.online, online
        self.show_btn.setEnabled(self.signed_in)
        if err:
            self.log(err, 'error')
        elif online and not was:
            self.log(f'Show started - guests can request, and requests go to {self.player_box.currentText()}.', 'ok')
        elif was and not online:
            self.log('Show stopped - you are offline and your location was removed.', 'info')
        self._refresh()

    # ---------------- player ----------------
    def _player_key(self):
        return self.player_box.currentData()

    def _folder_setting(self, key):
        return FOLDER_SETTING[key]

    def _player_changed(self, init=False):
        key = self._player_key()
        self.s.set('player', key)
        cls = {P.key: P for P in PLAYERS}[key]
        saved = self.s.get(self._folder_setting(key)) or ''
        detected = cls.detect()
        self.folder_ed.setText(saved or detected)
        self.folder_ed.setPlaceholderText(cls.folder_hint)
        self.folder_ed.setToolTip(cls.folder_hint)
        self.rk_row.setVisible(key == 'rockit')
        self.chk_played.setVisible(key in ('virtualdj', 'mixxx', 'rockit', 'pcdj'))
        self.chk_handoff.setVisible(getattr(cls, 'handoff_ok', True))
        if key == 'mixxx':
            self.chk_played.setText('Remove a request once Mixxx has played it')
            self.chk_played.setToolTip("Watches Mixxx's History. Once Mixxx adds a requested song there, the request is\n"
                                       'removed from SongSlipDB and the list.')
        elif key == 'pcdj':
            self.chk_played.setText('Remove a request once DEX or LYRX has played it')
            self.chk_played.setToolTip("Watches DEX's History. DEX adds a song after about 20 seconds of play and saves it\n"
                                       'every five minutes (and when it closes), so removal can take up to five minutes.')
        elif key == 'rockit':
            self.chk_played.setText('Remove a request once RockIt has played it')
            self.chk_played.setToolTip('Asks RockIt what decks A and B are playing. Once a requested song has played\n'
                                       f'for {ROCKIT_PLAYED_SECONDS} seconds, the request is removed from SongSlipDB.')
        else:
            self.chk_played.setText('Remove a request once VirtualDJ has played it')
            self.chk_played.setToolTip("Watches VirtualDJ's History. VirtualDJ adds a song there after it has played\n"
                                       'for about 45 seconds; the request is then removed from SongSlipDB and the list.')
        if not init:
            self.log(f'Player: {cls.label}' + ('' if (saved or detected) else ' - default folder not found, click Browse.'),
                     'info' if (saved or detected) else 'warn')
        self.worker.post('set_player')
        self._refresh()

    def _browse_player(self):
        key = self._player_key()
        start = self.folder_ed.text() or os.path.expanduser('~')
        if key == 'rockit':
            path, _ = QFileDialog.getOpenFileName(self, 'Pick RockIt library (RITracks.rdf)', os.path.dirname(start),
                                                  'RockIt library (*.rdf);;All files (*)')
        else:
            path = QFileDialog.getExistingDirectory(self, {P.key: P for P in PLAYERS}[key].folder_hint, start)
        if path:
            self.s.set(self._folder_setting(key), path)
            self.folder_ed.setText(path)
            self.worker.post('set_player')

    def _default_player(self):
        key = self._player_key()
        self.s.set(self._folder_setting(key), '')
        self.folder_ed.setText({P.key: P for P in PLAYERS}[key].detect())
        self.worker.post('set_player')

    def _rockit_changed(self):
        self.s.set('rockit_host', self.host_ed.text().strip() or '127.0.0.1')
        self.s.set('rockit_port', int(self.port_sp.value()))
        if self._player_key() == 'rockit':
            self.worker.post('set_player')

    def _test_clicked(self):
        self.test_btn.setEnabled(False)
        self.worker.post('test_player')

    def _on_player_state(self, ok, msg):
        self.test_btn.setEnabled(True)
        self.player_lbl.setText(msg)
        self.player_lbl.setStyleSheet(f'color:{GREEN if ok else AMBER}')
        self.log(msg, 'ok' if ok else 'warn')

    # ---------------- requests ----------------
    def _on_requests(self, rows):
        live = {str(x['req']['id']): x for x in rows}
        for rid in live:
            self.first_seen.setdefault(rid, datetime.now().strftime('%H:%M'))
        selected = set(self._selected())
        self.req_rows = live
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(0)
        self.rows.clear()
        for rid, x in live.items():
            r = x['req']
            row = self.table.rowCount()
            self.table.insertRow(row)
            for c, v in enumerate([self.first_seen.get(rid, ''), r.get('Singer', ''), r.get('ArtistName', ''),
                                   r.get('TrackName', ''), r.get('Instructions', '')]):
                it = QTableWidgetItem(str(v))
                it.setToolTip(str(v))
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, rid)
                self.table.setItem(row, c, it)
            self.rows[rid] = row
            self._paint(row, x.get('status', ''), x.get('detail', ''))
            if rid in selected:
                self.table.selectRow(row)
        self.table.setUpdatesEnabled(True)
        self.count_lbl.setText(f'{len(live)} request' + ('' if len(live) == 1 else 's'))
        for rid in list(self.first_seen):
            if rid not in live:
                self.first_seen.pop(rid, None)
        self._refresh()

    def _paint(self, row, status, detail):
        it = QTableWidgetItem(status)
        it.setToolTip(detail or status)
        good = status.startswith('In ') or status == 'Found'
        it.setForeground(QColor(GREEN if good else AMBER if status in ('Searched', 'Not on this PC', 'Not in library',
                                                                       'Not in Mixxx') else '#ff5a6e'))
        f = QFont()
        f.setBold(True)
        it.setFont(f)
        self.table.setItem(row, len(COLS) - 1, it)

    def _set_status(self, rid, status, detail):
        row = self.rows.get(rid)
        if row is not None:
            self._paint(row, status, detail)

    def _selected(self):
        out = []
        sm = self.table.selectionModel()
        if sm is None:
            return out
        for idx in sm.selectedRows():
            it = self.table.item(idx.row(), 0)
            if it is not None:
                out.append(it.data(Qt.ItemDataRole.UserRole))
        return [x for x in out if x]

    def _resend(self):
        for rid in self._selected():
            self._set_status(rid, 'Sending...', '')
            self.worker.post('resend', request_id=rid)

    def _remove(self):
        ids = self._selected()
        if not ids:
            return
        n = len(ids)
        if QMessageBox.question(self, APP_NAME, f'Remove {n} request{"s" if n > 1 else ""} from SongSlipDB?') \
                != QMessageBox.StandardButton.Yes:
            return
        for rid in ids:
            self._set_status(rid, 'Removing...', '')
            self.worker.post('remove', request_id=rid)

    def _on_removed(self, rid, ok, err):
        if not ok:
            self._set_status(rid, 'Remove failed', err)
            self.log(err, 'error')

    # ---------------- library ----------------
    def _save_folders(self):
        self.s.set('scan_folders', [self.folder_list.item(i).text() for i in range(self.folder_list.count())])

    def _add_folder(self):
        path = QFileDialog.getExistingDirectory(self, 'Add a music folder', os.path.expanduser('~'))
        path = os.path.normpath(path) if path else path
        if path and path not in [self.folder_list.item(i).text() for i in range(self.folder_list.count())]:
            self.folder_list.addItem(path)
            self._save_folders()

    def _del_folder(self):
        for it in self.folder_list.selectedItems():
            self.folder_list.takeItem(self.folder_list.row(it))
        self._save_folders()

    def _upload(self, mode):
        folders = [self.folder_list.item(i).text() for i in range(self.folder_list.count())]
        if not folders:
            QMessageBox.warning(self, APP_NAME, 'Add at least one music folder first.')
            return
        exts = {e for e, cb in (('.zip', self.chk_zip), ('.mp3', self.chk_mp3), ('.mp4', self.chk_mp4)) if cb.isChecked()}
        if not exts:
            QMessageBox.warning(self, APP_NAME, 'Tick at least one file type (ZIP, MP3, MP4).')
            return
        if mode == 'replace':
            q = ('Replace your WHOLE SongSlipDB library with the songs in these folders?\n\n'
                 'Everything now in your SongSlipDB library is removed first - including songs uploaded from '
                 'KaraokeMax Pro or the website - and guests will only see what is in these folders.')
        else:
            q = ('Add the songs in these folders to your SongSlipDB library?\n\n'
                 'New songs are added and songs already there are updated. Nothing is removed.')
        if QMessageBox.question(self, APP_NAME, q) != QMessageBox.StandardButton.Yes:
            return
        self.cancel_up_btn.setEnabled(True)
        self.progress.setRange(0, 0)
        self.progress_lbl.setText('Starting...')
        self.log(('Replace All' if mode == 'replace' else 'Add To Library') + ' started.', 'info')
        self._refresh()
        self.worker.post('upload', folders=folders, exts=exts, read_tags=self.chk_tags.isChecked(), mode=mode)

    def _on_upload_progress(self, done, total, msg):
        if total:
            self.progress.setRange(0, total)
            self.progress.setValue(done)
        else:
            self.progress.setRange(0, 0)
        self.progress_lbl.setText(msg)

    def _on_upload_done(self, ok, msg):
        self.cancel_up_btn.setEnabled(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(100 if ok else 0)
        self.progress_lbl.setText(msg)
        self.log(msg, 'ok' if ok else 'error')
        self._refresh()

    # ---------------- closing ----------------
    def closeEvent(self, ev):
        if self.closing:
            ev.accept()
            return
        if self.online and not getattr(self, '_close_for_update', False) and \
                QMessageBox.question(self, APP_NAME, 'Your show is live. Stop the show and close?') \
                != QMessageBox.StandardButton.Yes:
            ev.ignore()
            return
        self.closing = True
        ev.ignore()
        self.setEnabled(False)
        self.state_lbl.setText('Signing out...')
        self.worker.post('shutdown')
        QTimer.singleShot(10000, self._quit)

    def _quit(self):
        if self._update_exe:
            exe, self._update_exe = self._update_exe, ''
            try:
                core.launch_replacer(exe, sys.executable, os.getpid())
            except OSError as e:
                self.log(f'The update could not start: {e}', 'error')
        QApplication.instance().quit()

    # ---------------- updates ----------------
    def _auto_update_check(self):
        try:
            last = float(self.s.get('last_update_check', 0) or 0)
        except (TypeError, ValueError):
            last = 0.0
        if time.time() - last >= 24 * 3600:
            self._check_updates(manual=False)

    def _check_updates(self, manual=True):
        if self._upd_busy:
            return
        self._upd_busy = True
        self.update_btn.setEnabled(False)

        def job():
            try:
                self.sig.update_info.emit(core.check_update(), '', manual)
            except Exception as e:
                self.sig.update_info.emit({}, str(e), manual)
        threading.Thread(target=job, name='link-update-check', daemon=True).start()

    def _on_update_info(self, info, err, manual):
        self._upd_busy = False
        self.update_btn.setEnabled(True)
        if err:
            self.log(f'Update check failed: {err}', 'warn' if manual else 'info')
            if manual:
                QMessageBox.information(self, APP_NAME, "Couldn't check for updates right now.\n\n"
                                        'Make sure you are online and try again later.')
            return
        self.s.set('last_update_check', time.time())
        latest = str(info.get('version', ''))
        if core.version_tuple(latest) <= core.version_tuple(APP_VERSION):
            if manual:
                QMessageBox.information(self, APP_NAME, f'You have the latest version (V{APP_VERSION}).')
            return
        self.update_btn.setText(f'Update to V{latest}')
        self._restyle(self.update_btn, '')
        url, sha = str(info.get('url') or ''), str(info.get('sha256') or '')
        notes = str(info.get('notes') or '').strip()
        frozen = getattr(sys, 'frozen', False) and core.IS_WIN
        box = QMessageBox(self)
        box.setWindowTitle('Update Available')
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(f'SongSlipDB Link V{latest} is available (you have V{APP_VERSION}).')
        tail = ('Update Now downloads it, closes the Link, puts the new version in place and opens it again. '
                'Your settings are kept.') if frozen else 'Download it from songslipdb.com.'
        box.setInformativeText((notes[:1500] + '\n\n' if notes else '') + tail)
        now_b = box.addButton('Update Now', QMessageBox.ButtonRole.AcceptRole) if (url and frozen) else None
        box.addButton('Later', QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if now_b is not None and box.clickedButton() is now_b:
            self._start_update(url, sha, latest)

    def _start_update(self, url, sha, latest):
        if not core.can_replace(sys.executable):
            QMessageBox.warning(self, APP_NAME, "The Link can't update itself in this folder:\n"
                                f'{os.path.dirname(sys.executable)}\n\n'
                                'Download the new version from songslipdb.com, or move the Link to a folder '
                                'you can write to (for example Documents) and try again.')
            return
        if self._upd_busy:
            return
        self._upd_busy = True
        prog = QProgressDialog(f'Downloading SongSlipDB Link V{latest}...', 'Cancel', 0, 100, self)
        prog.setWindowTitle('Updating SongSlipDB Link')
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(0)
        prog.setAutoClose(False)
        prog.setAutoReset(False)
        prog.setValue(0)
        self._upd_prog = prog
        cancel = threading.Event()
        prog.canceled.connect(cancel.set)

        def on_prog(got, total):
            if total > 0:
                prog.setValue(int(got * 100 / total))
                prog.setLabelText(f'Downloading SongSlipDB Link V{latest}...  '
                                  f'{got / 1048576:.1f} of {total / 1048576:.1f} MB')
            else:
                prog.setLabelText(f'Downloading SongSlipDB Link V{latest}...  {got / 1048576:.1f} MB')
        try:
            self.sig.update_progress.disconnect()
        except TypeError:
            pass
        self.sig.update_progress.connect(on_prog)

        def job():
            try:
                exe = core.download_update(url, sha, lambda g, t: self.sig.update_progress.emit(g, t), cancel.is_set)
                self.sig.update_ready.emit(exe, '', latest)
            except Exception as e:
                self.sig.update_ready.emit('', str(e), latest)
        threading.Thread(target=job, name='link-update-download', daemon=True).start()

    def _on_update_ready(self, exe, err, latest):
        self._upd_busy = False
        try:
            self._upd_prog.close()
        except Exception:
            pass
        if err:
            core.shutil.rmtree(core.update_work_dir(), ignore_errors=True)
            if err != 'cancelled':
                self.log(f'Update download failed: {err}', 'error')
                QMessageBox.warning(self, APP_NAME, f"The update couldn't be downloaded:\n{err}\n\n"
                                    'Please try again later, or download it from songslipdb.com.')
            return
        live = '\n\nYour show is live: it will be stopped. Start it again after the update.' if self.online else ''
        if QMessageBox.question(self, 'Install Update',
                                f'SongSlipDB Link V{latest} is ready.\n\nThe Link will close, update and open '
                                f'again by itself. Your settings are kept.{live}\n\nInstall now?') \
                != QMessageBox.StandardButton.Yes:
            return
        self._update_exe = exe
        self._close_for_update = True
        self.close()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyleSheet(STYLE)
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    for name in ('link.ico', 'icon.ico', 'link.png', 'logo.png'):
        if os.path.exists(os.path.join(base, name)):
            app.setWindowIcon(QIcon(os.path.join(base, name)))
            break
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
