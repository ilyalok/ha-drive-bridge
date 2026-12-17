"""HTTP server for the Drive Bridge app, reached only through Home Assistant ingress.

Design rule that the owner relies on:
- GET requests only read. They never change anything in Google Drive.
- Every change is a POST request. Home Assistant's MCP server blocks all POST
  requests to apps while its read-only mode is on.
- Moving something to the trash is only a request. It happens after the owner
  approves it on the app page with a PIN that only the owner knows.
- Other methods (PUT, DELETE, PATCH, HEAD, OPTIONS) are refused.
Every response and every log line passes through redact.text().
"""
import json
import os
import sys
import threading
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

import approvals
import drive
import oauth
import redact

PORT = int(os.environ.get("DB_PORT", "8099"))
# Home Assistant's ingress proxy always connects from this address.
ALLOWED_CLIENTS = set(os.environ.get("DB_ALLOWED_CLIENTS", "172.30.32.2").split(","))
UI_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui.html")
MAX_BODY = 256 * 1024


def log(msg):
    sys.stdout.write(redact.text(msg) + "\n")
    sys.stdout.flush()


def notify(title, message, notification_id="drive_bridge_auth"):
    """Create a Home Assistant notification (used when Google access is lost)."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return
    try:
        requests.post("http://supervisor/core/api/services/persistent_notification/create",
                      headers={"Authorization": "Bearer " + token},
                      json={"title": title, "message": message,
                            "notification_id": notification_id}, timeout=10)
    except requests.RequestException:
        pass


_notified = {"auth": False}


def _auth_problem(e):
    if not _notified["auth"]:
        _notified["auth"] = True
        notify("Drive Bridge needs to reconnect", str(e))


READ_ROUTES = {
    "/api/status", "/api/list", "/api/search", "/api/info", "/api/path",
    "/api/read", "/api/trashed", "/api/pending",
}
WRITE_ROUTES = {
    "/api/create_folder", "/api/rename", "/api/move", "/api/trash", "/api/restore",
}
SETUP_ROUTES = {
    "/setup/client", "/setup/start", "/setup/finish", "/setup/disconnect",
    "/setup/pin", "/setup/approve", "/setup/reject",
}


def _human_size(n):
    if n is None:
        return "not counted by Google (Google Docs/Sheets/Slides files)"
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "bytes" else ("%.1f %s" % (n, unit))
        n /= 1024.0


def _deletion_text(item):
    """Full description of a deletion request for the Home Assistant notification."""
    lines = ["**⚠️ This is a DELETION request.**", "",
             "**What:** %s – %s" % (item["kind"], item["name"]),
             "**Path:** %s" % item["path"]]
    c = item.get("contents")
    if c is None:
        lines.append("**Size:** %s" % _human_size(item.get("size")))
        if item.get("modified"):
            lines.append("**Last modified:** %s" % item["modified"][:16].replace("T", " "))
    elif not c["files"] and not c["folders"]:
        lines.append("**Contents:** empty folder")
    else:
        more = "+" if c["truncated"] else ""
        lines.append("**Contents:** %d%s files, %d%s folders, total %s%s" % (
            c["files"], more, c["folders"], more, _human_size(c["total_size"]),
            (" (+%d Google files without size)" % c["google_files_without_size"]) if c["google_files_without_size"] else ""))
        for i in c["items"]:
            lines.append("- %s (%s%s)" % (i["path"], i["kind"], (", " + _human_size(i["size"])) if i["size"] is not None else ""))
        shown = len(c["items"])
        if c["files"] + c["folders"] > shown:
            lines.append("- … and more (see the app page)")
    lines += ["", "If approved, everything listed moves to the Google Drive trash: recoverable for 30 days, "
              "after that Google deletes it **permanently**.",
              "Open **Drive Bridge** from the sidebar to approve with your PIN or to reject. "
              "The request expires in 24 hours."]
    return "\n".join(lines)


class Handler(BaseHTTPRequestHandler):
    server_version = "DriveBridge"
    sys_version = ""

    def log_message(self, fmt, *args):
        log("%s %s" % (self.command, urllib.parse.urlparse(self.path).path))

    # ------------------------------------------------------------ helpers

    def _allowed(self):
        if self.client_address[0] in ALLOWED_CLIENTS:
            return True
        self._send(403, {"error": "Only Home Assistant ingress may connect."})
        return False

    def _send(self, code, payload, content_type="application/json"):
        if content_type == "application/json":
            body = redact.text(json.dumps(payload, ensure_ascii=False)).encode("utf-8")
            content_type += "; charset=utf-8"
        else:
            body = payload.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise drive.DriveError(413, "Request too large.")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            raise drive.DriveError(400, "The request body is not valid JSON.")
        if not isinstance(data, dict):
            raise drive.DriveError(400, "The request body must be a JSON object.")
        return data

    def _run(self, fn):
        try:
            self._send(200, fn())
        except oauth.AuthError as e:
            _auth_problem(e)
            self._send(401, {"error": str(e)})
        except drive.DriveError as e:
            self._send(e.status, {"error": e.message})
        except approvals.ApprovalError as e:
            self._send(e.status, {"error": e.message})
        except requests.RequestException:
            self._send(502, {"error": "Could not reach Google. Try again later."})
        except Exception:
            log("Unexpected error:\n" + traceback.format_exc())
            self._send(500, {"error": "Unexpected error. See the app log."})

    # ------------------------------------------------------------ methods

    def do_GET(self):
        if not self._allowed():
            return
        url = urllib.parse.urlparse(self.path)
        route = "/" + url.path.lstrip("/")
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        if route in ("/", "/index.html"):
            with open(UI_FILE, encoding="utf-8") as f:
                self._send(200, f.read(), "text/html")
            return
        if route == "/setup/state":
            self._run(lambda: {"client_saved": oauth.has_client(), "connected": oauth.connected(),
                               "pin_set": approvals.has_pin(),
                               "approvals_locked": approvals.hard_locked(),
                               "pending": approvals.pending()})
            return
        if route not in READ_ROUTES:
            self._send(404, {"error": "Unknown address."})
            return
        handlers = {
            "/api/status": lambda: dict(drive.status(), connected=True),
            "/api/list": lambda: drive.list_folder(q.get("folder", "root"), q.get("page")),
            "/api/search": lambda: drive.search(q.get("q", ""), q.get("mode", "name"), q.get("page")),
            "/api/info": lambda: drive.info(self._need(q, "id")),
            "/api/path": lambda: drive.path(self._need(q, "id")),
            "/api/read": lambda: drive.read(self._need(q, "id"), q.get("offset", 0)),
            "/api/trashed": lambda: drive.trashed(q.get("page")),
            "/api/pending": lambda: {"pending": approvals.pending()},
        }
        self._run(handlers[route])

    @staticmethod
    def _need(data, key):
        value = data.get(key)
        if not value or not isinstance(value, str):
            raise drive.DriveError(400, "Missing '%s'." % key)
        return value

    def do_POST(self):
        if not self._allowed():
            return
        route = "/" + urllib.parse.urlparse(self.path).path.lstrip("/")
        if route not in WRITE_ROUTES and route not in SETUP_ROUTES:
            self._send(404, {"error": "Unknown address."})
            return

        def run():
            b = self._body()
            if route == "/setup/client":
                oauth.save_client(self._need(b, "json"))
                log("Setup: Google client saved.")
                return {"ok": True}
            if route == "/setup/start":
                return {"url": oauth.start()}
            if route == "/setup/finish":
                oauth.finish(self._need(b, "url"))
                _notified["auth"] = False
                log("Setup: connected to Google.")
                return {"ok": True}
            if route == "/setup/disconnect":
                oauth.disconnect()
                log("Setup: disconnected from Google.")
                return {"ok": True}
            if route == "/setup/pin":
                approvals.set_pin(b.get("new_pin"), b.get("current_pin"))
                log("Setup: approval PIN set.")
                return {"ok": True}
            if route == "/setup/approve":
                req = approvals.take(self._need(b, "request_id"), b.get("pin"))
                r = drive.trash(req["file_id"])
                log("CHANGE trash (approved by owner): %s" % json.dumps(
                    {"id": r.get("id"), "name": r.get("name"), "path": req.get("path")}, ensure_ascii=False))
                return {"ok": True, "trashed": r}
            if route == "/setup/reject":
                approvals.reject(self._need(b, "request_id"))
                log("Deletion request rejected by owner.")
                return {"ok": True}
            if route == "/api/trash":
                item = drive.describe_for_trash(self._need(b, "id"))
                if not approvals.has_pin():
                    raise drive.DriveError(403, "Deletions are disabled until the owner sets an approval PIN on the app page.")
                req = approvals.request(item)
                notify("⚠️ DELETE requested: %s" % item["name"], _deletion_text(item),
                       "drive_bridge_approval_" + req["request_id"])
                log("Deletion requested, waiting for owner approval: %s" % json.dumps(
                    {"id": item["file_id"], "name": item["name"], "path": item["path"]}, ensure_ascii=False))
                return {"pending_approval": True, "request_id": req["request_id"],
                        "message": "Nothing was deleted. The owner must approve this on the Drive Bridge page with the PIN.",
                        "item": item}
            if route == "/api/create_folder":
                r = drive.create_folder(self._need(b, "name"), b.get("parent", "root"))
            elif route == "/api/rename":
                r = drive.rename(self._need(b, "id"), self._need(b, "name"))
            elif route == "/api/move":
                r = drive.move(self._need(b, "id"), self._need(b, "to"))
            else:
                r = drive.restore(self._need(b, "id"))
            log("CHANGE %s: %s" % (route.rsplit("/", 1)[1], json.dumps(
                {k: r.get(k) for k in ("id", "name", "trashed", "parents")}, ensure_ascii=False)))
            return r

        self._run(run)

    def _refuse(self):
        if not self._allowed():
            return
        self._send(405, {"error": "Method not allowed."})

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _refuse


def _backup_folder_found(name):
    log("Backup folder '%s' appeared in Drive; it is now protected and no-read." % name)
    notify("Drive Bridge: backup folder protected",
           "The backup folder '%s' now exists in Google Drive. Drive Bridge protects it "
           "automatically: nothing in it can be changed, and its files are never read." % name)


drive.on_backup_folder_found = _backup_folder_found


def _approvals_hard_locked():
    log("SECURITY approvals locked after 10 wrong PINs")
    notify("Drive Bridge: deletion approvals locked",
           "The wrong approval PIN was entered 10 times, so deletion approvals are locked. "
           "Nothing was deleted. If this was not you, someone has access to your Home Assistant: "
           "check your users and sessions. To unlock, restart the app "
           "(Settings > Apps > Drive Bridge > Restart).",
           "drive_bridge_approvals_locked")


approvals.on_hard_lock = _approvals_hard_locked


def main():
    oauth.load_client()   # registers known secrets for masking
    oauth.load_token()
    log("Drive Bridge listening on port %d (ingress only)." % PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
