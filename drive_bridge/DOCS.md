# Drive Bridge

A private bridge between Home Assistant and the owner's Google Drive.

## Safety rules (built into the code)

- **Read with GET, change with POST.** GET requests never change anything.
  All changes are POST requests, so Home Assistant's MCP server blocks every
  change while its read-only mode is on.
- **No permanent delete.** "Delete" moves an item to the Drive trash.
  There is no endpoint for permanent delete, emptying the trash, sharing or permissions.
- **Every deletion needs the owner's approval.** `api/trash` only creates a request and
  Home Assistant shows a notification that lists exactly what would be deleted (for a folder: everything inside it). Nothing moves to the trash until the owner approves
  the request on the app page with the approval PIN. The PIN is stored only as a salted
  hash, is never returned, 5 wrong PINs in a row lock approvals for an hour, and 10 wrong PINs in total (since the last correct one) lock them until the app is restarted, with a Home Assistant notification. Requests expire
  after 24 hours. Rejecting needs no PIN. A forgotten PIN can only be reset by
  reinstalling the app (which also removes the Google connection).
- **Images, videos and audio:** only name, type, dates and size are returned.
  Their content, thumbnails, links and photo metadata (such as GPS) are never requested.
- **Protected folders** (option): nothing inside them, or moved into them, can be changed.
  Default: `Home Assistant` and `Home Assistant Backups` (the backup folders).
- **No-read folders** (option): files inside are listed with name, date and size only;
  their content is never opened or read, and they are left out of searches by content.
  Purpose: folders with backups, passwords or other sensitive files.
  Default: `Home Assistant` and `Home Assistant Backups` (the backup folders).
- **Hidden folders** (option): treated as if they did not exist.

| Folder rule | List names | Read content | Change |
|---|---|---|---|
| Normal | yes | yes | yes (only with read-only mode off) |
| Protected | yes | yes | no |
| No-read | yes | no | yes (only with read-only mode off) |
| Protected + no-read | yes | no | no |
| Hidden | no | no | no |
- **Size limit for reading** (option `max_download_mb`, 1-100 MB, default 25): larger
  files are not read, to protect the server's memory.
- **Ingress only:** the server answers only Home Assistant's ingress proxy.
- **Secrets stay inside the app.** The Google client secret and token are stored in the
  app's private data folder, are never returned by any request, and are masked in every
  response and log line. The app's data is excluded from Home Assistant backups.

## Setup

1. Install the app and start it. Open its page from the sidebar (Drive Bridge).
2. Paste the JSON file of your Google Cloud "Desktop app" OAuth client and save.
3. Create the sign-in link, sign in, and allow access to Google Drive.
   Google shows an "unverified app" warning for private apps: choose Advanced and continue.
4. **The "This site can't be reached" page is expected.** After you allow access, Google
   sends the browser to `http://127.0.0.1:8765/?state=...&code=...`. This is how Google
   finishes sign-in for desktop-type apps: it returns the one-time code to a local
   (loopback) address. Nothing runs there, so the browser shows "This site can't be reached"
   / `ERR_CONNECTION_REFUSED`. Do not reload the page. Copy the whole address from the
   address bar, paste it into step 3 of the app page and press Connect (within 15 minutes).
   The code works only once and only together with this app's secret check, but do not
   share the address.
5. Set the approval PIN (step 4 on the app page). Until it is set, deletions are disabled.
6. Check the status line at the top of the app page. If it shows a warning that folder
   names were not found, fix them in the Configuration tab and restart the app.

Folder names are matched against folders at the top level of My Drive (not case
sensitive). The rules are re-checked at least every 10 minutes, before any request.

- Default backup folder names that do not exist yet (for example `Home Assistant`, created
  only when Home Assistant's own Google Drive backup is turned on) are shown as a calm
  note (`backup_folders_waiting`). They are protected automatically as soon as they
  appear, and Home Assistant shows a notification when that happens.
- Names that you added and that are not found are shown as a red warning
  (`folders_not_found`), because a misspelled name protects nothing.

## Re-connecting later

If Google access is lost (revoked, password change, or the app was disconnected), Home
Assistant shows a notification "Drive Bridge needs to reconnect". Open the app page and
repeat steps 3-4 of Setup (the client file is already saved).

## API (relative to the app's ingress URL)

Read (GET):

| Path | Parameters | Returns |
|---|---|---|
| `api/status` | – | account and storage |
| `api/list` | `folder` (ID or `root`), `page` | items in a folder |
| `api/search` | `q`, `mode` (`name` or `content`), `page` | matching items |
| `api/info` | `id` | one item, and whether it is protected |
| `api/path` | `id` | full folder path |
| `api/read` | `id`, `offset` | text of Docs, Sheets, Slides, PDF, Word, Excel and text files |
| `api/trashed` | `page` | items in the trash |
| `api/pending` | – | deletion requests waiting for the owner's approval |

Change (POST, JSON body):

| Path | Body |
|---|---|
| `api/create_folder` | `name`, `parent` |
| `api/rename` | `id`, `name` |
| `api/move` | `id`, `to` |
| `api/trash` | `id` – creates a deletion request; nothing is deleted until the owner approves it with the PIN on the app page |
| `api/restore` | `id` |

Every change is written to the app log.
