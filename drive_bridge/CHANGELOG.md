# Changelog

## 0.1.4
- The default backup folder names ("Home Assistant", "Home Assistant Backups") are no longer a warning when they do not exist yet. They are protected automatically as soon as they appear, and Home Assistant shows a notification when that happens.
- The red warning is kept only for folder names you added yourself that are not found.

## 0.1.3
- Default protected and no-read folders now also include "Home Assistant Backups" (the folder used by the Google Drive Backup app).
- Folder names are matched without case, and names that are not found are shown as a warning (they would protect nothing).
- Clearer explanation of the "This site can't be reached" step during sign-in.

## 0.1.2
- New option: max_download_mb (1-100 MB, default 25).
- Libraries pinned in requirements.txt and updated to versions with no known vulnerabilities (requests 2.34.2, pypdf 7.4.1, openpyxl 3.1.5).
- Dependabot watches the libraries and the base image.

## 0.1.1
- New option: no-read folders (names only, content never read). The Home Assistant backup folder is protected and no-read by default.

## 0.1.0
- First version.
