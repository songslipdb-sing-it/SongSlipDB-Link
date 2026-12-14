# SongSlipDB Link

Free Windows app that brings SongSlipDB guest song requests into your own DJ
software (VirtualDJ, Mixxx, PCDJ DEX / LYRX, RockIt Pro DJ, or any player that
reads an M3U playlist), and uploads your music library to
[SongSlipDB](https://www.songslipdb.com) with full file paths.

Download the ready-to-run app at https://www.songslipdb.com.

## Licence

SongSlipDB Link is free software under the **GNU General Public License v3**
(see `LICENSE`).

Copyright (C) 2026 SongSlipDB Digital Platforms Inc.

Additional term (GPL v3 section 7e): no rights are granted to use the names
"SongSlipDB Link" and "SongSlipDB" or their logos. If you publish a modified
version, please give it a different name and logo.

Product names of DJ software belong to their owners and are used only to
describe compatibility; SongSlipDB is not affiliated with them.

## Files

| File | What it is |
|---|---|
| `SongSlipDB_Link.py` | The window |
| `ssdb_link_core.py` | Web API, DJ player support, library scan, settings, updates |
| `SongSlipDB_Link.spec` | PyInstaller build (single exe) |
| `icon.ico`, `logo.png` | App icon and logo |

## Building (Windows 11, 64-bit)

1. Install Python 3.12 (64-bit).
2. `py -3.12 -m pip install pyinstaller PyQt6 segno mutagen`
3. `py -3.12 -m PyInstaller SongSlipDB_Link.spec --clean --noconfirm`
4. The app is `dist\SongSlipDB Link.exe`; its licence files are in `dist\SongSlipDB Link licenses`.
