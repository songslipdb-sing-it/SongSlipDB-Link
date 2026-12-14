# =============================================================================
#  SongSlipDB Link - PyInstaller spec (single-file .exe, Windows 11 64-bit)
#  Build command:  py -3.12 -m PyInstaller SongSlipDB_Link.spec --clean --noconfirm
#  Output:         dist\SongSlipDB Link.exe
#
#  Next to this spec: SongSlipDB_Link.py, ssdb_link_core.py, icon.ico, logo.png, LICENSE
#  Output also:   dist\SongSlipDB Link licenses\  (ship it in the zip with the exe)
#  Needs:  py -3.12 -m pip install pyinstaller PyQt6 segno mutagen
#  Keep the exe name "SongSlipDB Link": the auto-update looks for it inside the zip.
# =============================================================================

block_cipher = None

a = Analysis(
    ['SongSlipDB_Link.py'],
    pathex=[],
    binaries=[],
    datas=[('icon.ico', '.'), ('logo.png', '.')],      # window icon
    hiddenimports=['ssdb_link_core', 'ssl', '_ssl', 'sqlite3', '_sqlite3', 'segno', 'mutagen',
                   'mutagen.easyid3', 'mutagen.id3'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'mysql', 'mysql.connector', 'PyQt6.QtWebEngineCore', 'PyQt6.QtWebEngineWidgets',
              'PyQt6.QtMultimedia', 'PyQt6.Qt3DCore', 'PyQt6.QtQuick', 'PyQt6.QtQml'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# ---------------------------------------------------------------------------
# Licences -> dist\SongSlipDB Link licenses  (collected on every build)
# ---------------------------------------------------------------------------
# The Link is a single exe, so the licence files go in a folder NEXT TO it in
# dist. Ship that folder in the download zip with "SongSlipDB Link.exe".
# It holds the Link's own GPL v3 LICENSE, the licence files of every Python
# package in the build, Python's licence, and THIRD-PARTY-NOTICES.txt.
import os, sys, shutil as _sh, importlib.metadata as _md
SOURCE_URL = 'https://github.com/songslipdb-sing-it/SongSlipDB-Link'
_SPEC_DIR = os.path.dirname(os.path.abspath(SPEC))
_LIC_DIR = os.path.join(DISTPATH, 'SongSlipDB Link licenses')
_sh.rmtree(_LIC_DIR, ignore_errors=True)
os.makedirs(_LIC_DIR, exist_ok=True)
_LIC_WORDS = ('license', 'licence', 'copying', 'notice', 'authors', 'copyright')
_lic_index = []


def _lic_copy(src, name):
    d = os.path.join(_LIC_DIR, name)
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, os.path.basename(src))
    if os.path.exists(dst):
        dst = os.path.join(d, os.path.basename(os.path.dirname(src)) + '_' + os.path.basename(src))
    _sh.copyfile(src, dst)
    return os.path.basename(dst)


# 1) SongSlipDB Link itself (GPL v3) - the LICENSE file next to this spec
if os.path.isfile(os.path.join(_SPEC_DIR, 'LICENSE')):
    _sh.copyfile(os.path.join(_SPEC_DIR, 'LICENSE'), os.path.join(_LIC_DIR, 'LICENSE (SongSlipDB Link - GPL v3).txt'))
else:
    print("[spec] WARNING: LICENSE (GPL v3 text) not found next to the spec")

# 2) Every Python package in the build
_top = {e[0].replace('\\', '/').split('/')[0].split('.')[0] for e in list(a.pure) + list(a.binaries)}
try:
    _pkg_map = _md.packages_distributions()
except Exception:
    _pkg_map = {}
_dists = {d for t in _top for d in _pkg_map.get(t, [])}
for _extra in ('PyQt6-Qt6', 'PyQt6_sip'):
    try:
        _md.distribution(_extra); _dists.add(_extra)
    except Exception:
        pass
_dists.discard('pyinstaller')
_done = set()
for _dn in sorted(_dists, key=str.lower):
    try:
        _dist = _md.distribution(_dn)
    except Exception:
        continue
    _name = _dist.metadata.get('Name') or _dn
    _key = _name.lower().replace('-', '_')
    if _key in _done:
        continue
    _done.add(_key)
    _cls = [c.split('::')[-1].strip() for c in (_dist.metadata.get_all('Classifier') or []) if c.startswith('License ::')]
    _short = (_dist.metadata.get('License') or '').strip()
    if len(_short) > 60 or '\n' in _short or _short.lower().startswith('copyright'):
        _short = ''
    _lic = (_dist.metadata.get('License-Expression') or '').strip() or ', '.join(_cls) or _short
    _files = []
    for _f in (_dist.files or []):
        _p = str(_f).replace('\\', '/')
        _base = _p.split('/')[-1].lower()
        if (any(w in _base for w in _LIC_WORDS) or '/licenses/' in _p.lower()) \
                and not _base.endswith(('.py', '.pyc', '.pyd', '.dll', '.so')):
            _src = str(_f.locate())
            if os.path.isfile(_src):
                _files.append(_lic_copy(_src, _name))
    _lic_index.append((_name, _dist.version, _lic or 'see files', sorted(set(_files))))

# 3) Python (python3xx.dll is inside the exe); its LICENSE.txt also covers OpenSSL, libffi and others
for _fn in ('LICENSE.txt', 'LICENSE'):
    _p = os.path.join(sys.base_prefix, _fn)
    if os.path.isfile(_p):
        _lic_index.append(('Python', sys.version.split()[0], 'PSF License (+ OpenSSL, libffi and others inside)',
                           [_lic_copy(_p, 'Python')]))
        break

_lines = ['SongSlipDB Link - licences', '=' * 26, '',
          'SongSlipDB Link is free software under the GNU General Public License v3',
          '(see "LICENSE (SongSlipDB Link - GPL v3).txt"). Source code: ' + SOURCE_URL, '',
          'It is built with the software below. Each one keeps its own licence; the',
          'full licence texts are in the folders next to this file.', '']
for _n, _v, _l, _fs in sorted(_lic_index, key=lambda x: x[0].lower()):
    _lines.append(f"- {_n}{' ' + _v if _v else ''}  [{_l}]")
    if _fs:
        _lines.append(f"    files: {', '.join(_fs)}")
with open(os.path.join(_LIC_DIR, 'THIRD-PARTY-NOTICES.txt'), 'w', encoding='utf-8') as _f:
    _f.write('\n'.join(_lines) + '\n')
print(f"[spec] licences: {len(_lic_index)} components -> {_LIC_DIR}")

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='SongSlipDB Link',
    icon='icon.ico',        # <-- icon.ico next to this spec
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,              # UPX makes antivirus false alarms more likely
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # GUI app - no black terminal window
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
