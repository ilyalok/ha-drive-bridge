"""An in-memory stand-in for the Google Drive API, used only by the tests."""
import io
import json
import re
import urllib.parse

FOLDER = "application/vnd.google-apps.folder"


class Resp:
    def __init__(self, status, data=None, content=None):
        self.status_code = status
        self._data = data
        self.content = content if content is not None else json.dumps(data or {}).encode()

    def json(self):
        return self._data if self._data is not None else json.loads(self.content or b"{}")

    def iter_content(self, n):
        stream = io.BytesIO(self.content)
        while True:
            chunk = stream.read(n)
            if not chunk:
                return
            yield chunk


class FakeDrive:
    def __init__(self):
        self.files = {}
        self.blobs = {}
        self.calls = []          # (method, path) of every request
        self.add("root", "My Drive", FOLDER, parents=[])

    def add(self, fid, name, mime, parents=("root",), blob=None, size=None, trashed=False):
        self.files[fid] = {"id": fid, "name": name, "mimeType": mime, "parents": list(parents),
                           "modifiedTime": "2026-12-01T10:00:00Z", "createdTime": "2026-11-01T10:00:00Z",
                           "trashed": trashed, "webViewLink": "https://drive.google.com/file/d/%s/view" % fid,
                           "thumbnailLink": "https://lh3.googleusercontent.com/SECRET-THUMB-%s" % fid,
                           "imageMediaMetadata": {"location": {"latitude": 32.1}}}
        if blob is not None:
            self.blobs[fid] = blob
            self.files[fid]["size"] = str(size if size is not None else len(blob))
        return fid

    @staticmethod
    def _pick(f, fields):
        m = re.search(r"files\(([^)]*)\)", fields or "")
        wanted = (m.group(1) if m else fields or "").split(",")
        return {k: f[k] for k in wanted if k in f}

    def _query(self, q):
        out = list(self.files.values())
        if "trashed=false" in q:
            out = [f for f in out if not f["trashed"]]
        if "trashed=true" in q:
            out = [f for f in out if f["trashed"]]
        m = re.search(r"'([^']+)' in parents", q)
        if m:
            out = [f for f in out if m.group(1) in f["parents"]]
        if "mimeType='%s'" % FOLDER in q:
            out = [f for f in out if f["mimeType"] == FOLDER]
        m = re.search(r"(name|fullText) contains '((?:[^'\\]|\\.)*)'", q)
        if m:
            text = m.group(2).replace("\\'", "'").replace("\\\\", "\\").lower()
            out = [f for f in out if text in f["name"].lower() or text in self.blobs.get(f["id"], b"").decode("utf-8", "ignore").lower()]
        return [f for f in out if f["id"] != "root"]

    def request(self, method, url, params=None, json=None, headers=None, timeout=None, stream=False):
        params = params or {}
        path = urllib.parse.urlparse(url).path.replace("/drive/v3", "")
        self.calls.append((method, path))
        assert headers and headers.get("Authorization", "").startswith("Bearer ")
        if method == "GET" and path == "/about":
            return Resp(200, {"user": {"emailAddress": "owner@example.com"}, "storageQuota": {"limit": "1"}})
        if method == "GET" and path == "/files":
            items = [self._pick(f, params.get("fields")) for f in self._query(params.get("q", ""))]
            return Resp(200, {"files": items})
        if method == "POST" and path == "/files":
            body = json or {}
            fid = "new%d" % len(self.files)
            self.add(fid, body["name"], body["mimeType"], parents=body["parents"])
            return Resp(200, self._pick(self.files[fid], params.get("fields")))
        m = re.fullmatch(r"/files/([^/]+)(/export)?", path)
        if not m:
            return Resp(404, {"error": {"message": "no route"}})
        fid = m.group(1)
        if fid not in self.files:
            return Resp(404, {"error": {"message": "File not found"}})
        f = self.files[fid]
        if method == "GET" and m.group(2):
            return Resp(200, content=self.blobs.get(fid, b"exported text"))
        if method == "GET" and params.get("alt") == "media":
            return Resp(200, content=self.blobs.get(fid, b""))
        if method == "GET":
            return Resp(200, self._pick(f, params.get("fields")))
        if method == "PATCH":
            body = json or {}
            if "name" in body:
                f["name"] = body["name"]
            if "trashed" in body:
                f["trashed"] = body["trashed"]
            if "addParents" in params:
                rem = params.get("removeParents", "").split(",")
                f["parents"] = [p for p in f["parents"] if p not in rem] + [params["addParents"]]
            return Resp(200, self._pick(f, params.get("fields")))
        return Resp(405, {"error": {"message": "method"}})
