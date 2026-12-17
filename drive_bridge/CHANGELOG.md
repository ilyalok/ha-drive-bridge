# Changelog

## 0.2.3
- Deletion requests are now clearly marked as deletions ("⚠️ DELETE – name", "Approve DELETION") on the app page and in the Home Assistant notification.
- Each request shows exactly what would be deleted: type in words (PDF, Google Doc, Image…), full path, size and last change for a file; for a folder, how many files and folders are inside, the total size and a list of the first 20 items. A link opens the item in Google Drive to check it first.
- Extra safety: a folder that contains a protected or hidden folder can never be deleted.

## 0.2.2
- After 10 wrong approval PINs in total (since the last correct PIN), approvals are locked until the app is restarted, and Home Assistant shows a notification. The 1-hour lock after 5 wrong PINs in a row stays.

## 0.2.1
- The approval PIN can now be 4 to 12 digits (was 6 to 12).

## 0.2.0
- Deletions need the owner's approval: a trash request only waits on the app page until the owner approves it with an approval PIN (6-12 digits, stored only as a hash). Rejecting needs no PIN. Requests expire after 24 hours. 5 wrong PINs lock approvals for an hour.
- Home Assistant shows a notification for each deletion request.
- New read endpoint `api/pending`.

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
