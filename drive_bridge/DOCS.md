# Drive Bridge

A private bridge between Home Assistant and the owner's Google Drive.

## Safety rules (built into the code)

- **Read with GET, change with POST.** GET requests never change anything.
  All changes are POST requests, so Home Assistant's MCP server blocks every
  change while its read-only mode is on.
- **No permanent delete.** "Delete" moves an item to the Drive trash.
  There is no endpoint for permanent delete, emptying the trash, sharing or permissions.
- **Images, videos and audio:** only name, type, dates and size are returned.
  Their content, thumbnails, links and photo metadata (such as GPS) are never requested.
- **Protected folders** (option): nothing inside them, or moved into them, can be changed.
  Default: `Home Assistant` (the backup folder).
- **No-read folders** (option): files inside are listed with name, date and size only;
  their content is never opened or read, and they are left out of searches by content.
  Purpose: folders with backups, passwords or other sensitive files.
  Default: `Home Assistant` (the backup folder).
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
4. The browser then opens an address on 127.0.0.1 that cannot be reached. Copy that full
   address and paste it into step 3 of the app page.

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

Change (POST, JSON body):

| Path | Body |
|---|---|
| `api/create_folder` | `name`, `parent` |
| `api/rename` | `id`, `name` |
| `api/move` | `id`, `to` |
| `api/trash` | `id` |
| `api/restore` | `id` |

Every change is written to the app log.
