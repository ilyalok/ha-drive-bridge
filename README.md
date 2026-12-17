# Ilya HA Bridge

A private Home Assistant app (add-on) that lets the owner's own Home Assistant
read and organize files in the owner's own Google Drive.

**This app is for personal use by a single person (the repository owner) only.**
It is not offered to the public, it has no other users, and it does not sell,
share or transfer any data.

## What it does

- Lists and searches files in the owner's Google Drive.
- Reads the text of documents (Docs, Sheets, PDF) on request.
- For images and videos it returns only file names, dates and sizes – never the content.
- When write mode is allowed in Home Assistant, it can move, rename and organize
  files. Deleting only moves a file to the Drive trash, and only after the owner
  approves it with a PIN; it never deletes permanently.

## Security – independent layers

Access is limited to **reading** files and **organizing / deleting** them
(deleting always means moving to the Drive trash, which can be undone).
Changes must pass these layers (deletions all three):

1. **Owner's approval.** The owner uses this app through his AI assistant (Claude).
   The assistant asks the owner and waits for his explicit approval before any
   change – and states clearly when an action cannot be undone.
2. **Read-only switch in Home Assistant.** The Home Assistant MCP server runs in
   read-only mode by default. In that mode every write request to this app is
   blocked by Home Assistant itself, regardless of any approval. Changes are
   possible only while the owner turns read-only mode off himself.
3. **PIN approval for every deletion.** A deletion is only a request. Nothing moves to
   the trash until the owner approves it on the app page in Home Assistant with an
   approval PIN that only he knows (stored only as a hash).

## Where data goes

Data is fetched directly from Google to the owner's Home Assistant server at home.
Nothing is stored by this app outside that server, and no data is sent to any
other service by the app.

## Installation in Home Assistant

Before installing, create your own Google Cloud project and a "Desktop app" OAuth client
(about 15 minutes, free). Every user needs their own: nothing in this repository gives
access to anyone else's Drive. Step-by-step guide:
[Before you start: your own Google Cloud project](drive_bridge/DOCS.md#before-you-start-your-own-google-cloud-project).

1. Settings → Apps → Install app → ⋮ → Repositories → add
   `https://github.com/ilyalok/ha-drive-bridge`.
2. Install **Drive Bridge**, start it, and follow the steps on its page.
3. Sign-in ends on a page that says "This site can't be reached" (address `127.0.0.1`).
   **That is expected**: copy the full address from the address bar and paste it into
   the app page. See [drive_bridge/DOCS.md](drive_bridge/DOCS.md#setup).

Full details and the list of endpoints: [drive_bridge/DOCS.md](drive_bridge/DOCS.md).

## Tests

`python3 -m pytest tests` runs the safety tests against an in-memory fake of the Drive API.

## Privacy policy

See [PRIVACY.md](PRIVACY.md).
