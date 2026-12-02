# PHOTO_MANAGER V2.3
Independent implementation. No imports from legacy versions.
Python 3.12 / PySide6 / Pillow / SQLite.
Single filesystem-based window: folder tree, thumbnail grid, preview, menu and context actions.
No master library, Inbox or mandatory folder layout.
Modules: browser, metadata, naming, file operations, import/export, sync.
Safety: preview before changes, reject overlapping roots, no silent overwrite, verify copied bytes with SHA256 before any optional source deletion, journal operations, preserve unknown dates.
Windows Beta target: 2026-12-04, subject to tests.
