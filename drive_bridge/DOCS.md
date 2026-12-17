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

## Before you start: your own Google Cloud project

Every person who installs this app creates **their own** Google Cloud project and OAuth
client, and signs in with **their own** Google account. Nothing in this repository gives
access to anyone's Drive: the author's client, secret and tokens exist only inside the
author's own Home Assistant. Setup takes about 15 minutes and costs nothing.

Go to the [Google Cloud console](https://console.cloud.google.com/) and sign in with the
Google account whose Drive you want to use.

### 1. Create a project
1. Click the project picker at the top of the page → **New project**.
2. Name it, for example `HA Drive Bridge`, and click **Create**.
3. Make sure the new project is selected in the project picker before you continue.

### 2. Turn on the Google Drive API
1. Menu → **APIs & Services** → **Library**.
2. Search for **Google Drive API**, open it and click **Enable**.

### 3. Set up the Google Auth platform (consent screen)
1. Menu → **Google Auth platform**. If it says "Google Auth platform not configured yet",
   click **Get started**.
2. **App information:** App name, for example `HA Drive Bridge` (do not use the word
   "Google" in the name). User support email: your own address. Click **Next**.
3. **Audience:** choose **External** (a personal Gmail account cannot choose Internal).
   Click **Next**.
4. **Contact information:** your own address. Click **Next**.
5. Agree to the Google API Services User Data Policy and click **Create**.

### 4. Add the Drive permission (scope)
1. Google Auth platform → **Data Access** → **Add or remove scopes**.
2. Find `https://www.googleapis.com/auth/drive` (Google Drive API – see, edit, create and
   delete all of your Google Drive files) and tick it. If it is not in the list, paste it
   into **Manually add scopes**. Click **Update**, then **Save**.

This is the only permission the app asks for. Read and write are limited by the app's own
rules (protected / no-read / hidden folders, Home Assistant read-only mode and the
approval PIN), not by Google.

### 5. Create the OAuth client and download its JSON
1. Google Auth platform → **Clients** → **Create client**.
2. Application type: **Desktop app**. Name: for example `Drive Bridge`.
   Do **not** choose "Web application" – the app refuses web clients.
3. If the page shows the option **Use this client for an AI-powered agent**, tick it when
   an AI assistant will use the app on your behalf.
4. Click **Create**, then **Download JSON** right away. Google may not show the client
   secret again later (if it is lost, add a new secret on the client's page).
5. **Keep this file private.** Do not send it to anyone, upload it anywhere or show it to
   an AI assistant. After you paste it into the app (Setup, step 2) you can delete the
   downloaded copy: the app keeps its own copy in its private folder.

### 6. Publish the app (so you do not have to sign in again every week)
While the publishing status is **Testing**, Google lets the sign-in expire after **7 days**
and you would have to sign in again every week. To avoid that, move it to production:

1. Google Auth platform → **Branding**. Fill in:
   - **Application home page** and **Application privacy policy link**: pages that you
     control. The simplest way is to fork this repository on GitHub and use your fork's
     `README.md` and `PRIVACY.md` pages (edit the contact details in `PRIVACY.md` first).
   - **Authorized domains:** the domain of those pages, for example `github.com`.
   - Click **Save**.
2. Google Auth platform → **Audience** → **Publish app** → **Confirm**. The status changes
   to **In production**.

You do **not** need Google's verification for personal use (fewer than 100 users).
Because the app is not verified, the sign-in shows **"Google hasn't verified this app"**:
check that the app name is the one you created, then choose **Advanced** →
**Go to <your app name> (unsafe)**. This warning is expected for your own private app.

If **Publish app** stays disabled, Google is still missing one of the Branding fields
above (home page, privacy policy or authorized domain).

## Setup

1. Install the app and start it. Open its page from the sidebar (Drive Bridge).
2. Paste the JSON file of your own Google Cloud "Desktop app" OAuth client and save
   (see [Before you start](#before-you-start-your-own-google-cloud-project)).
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
