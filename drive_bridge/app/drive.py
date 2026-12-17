"""Google Drive access with the owner's safety rules built in.

Rules enforced here (not by the caller):
- Images, videos and audio: only name, type, dates and size are ever returned.
  Their content, thumbnails, links and photo metadata (e.g. GPS) are never fetched.
- Hidden folders: treated as if they did not exist (no list, search, read or change).
- Protected folders: nothing inside them, or moved into them, may be changed.
- No-read folders: names, dates and sizes are visible, but the content of files
  inside them is never read, and they are left out of searches by content.
- There is no permanent delete, no sharing and no permission change anywhere in
  this module. "Delete" only moves an item to the Drive trash, and only after the
  owner approved the request with the approval PIN (see approvals.py).
"""
import io
import json
import os
import re
import threading
import time

import requests

import oauth

API = "https://www.googleapis.com/drive/v3"
OPTIONS_FILE = os.environ.get("DB_OPTIONS", "/data/options.json")

FOLDER = "application/vnd.google-apps.folder"
FILE_FIELDS = "id,name,mimeType,modifiedTime,createdTime,size,parents,trashed,webViewLink"
CACHE_SECONDS = 600
# Backup folders: Home Assistant's own Google Drive backup uses "Home Assistant",
# the "Home Assistant Google Drive Backup" app uses "Home Assistant Backups".
DEFAULT_SENSITIVE = ["Home Assistant", "Home Assistant Backups"]

MEDIA_MIME_PREFIXES = ("image/", "video/", "audio/")
MEDIA_MIME_EXACT = {
    "application/vnd.google-apps.drawing",
    "application/vnd.google-apps.photo",
    "application/vnd.google-apps.video",
    "application/vnd.google-apps.audio",
}
MEDIA_EXT = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif",
    ".raw", ".cr2", ".cr3", ".nef", ".arw", ".dng", ".orf", ".rw2", ".svg",
    ".mp4", ".mov", ".avi", ".mkv", ".3gp", ".m4v", ".wmv", ".webm", ".mts",
    ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".amr",
}
TEXT_MIME = {"application/json", "application/xml", "application/x-yaml",
             "application/yaml", "application/javascript", "application/x-sh"}
TEXT_EXT = {".txt", ".md", ".csv", ".tsv", ".json", ".yaml", ".yml", ".xml", ".py",
            ".ini", ".cfg", ".conf", ".log", ".html", ".htm", ".js", ".sh", ".toml"}
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class DriveError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------- options

def options():
    try:
        with open(OPTIONS_FILE) as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    return {
        "protected_folders": [s.strip() for s in data.get("protected_folders", DEFAULT_SENSITIVE) if s and s.strip()],
        "hidden_folders": [s.strip() for s in data.get("hidden_folders", []) if s and s.strip()],
        "no_read_folders": [s.strip() for s in data.get("no_read_folders", DEFAULT_SENSITIVE) if s and s.strip()],
        "max_read_chars": int(data.get("max_read_chars", 200000)),
        "max_download_mb": min(100, max(1, int(data.get("max_download_mb", 25)))),
    }


# ---------------------------------------------------------------- HTTP

def _request(method, path, params=None, body=None, stream=False):
    headers = {"Authorization": "Bearer " + oauth.access_token()}
    resp = requests.request(method, API + path, params=params, json=body,
                            headers=headers, timeout=60, stream=stream)
    if resp.status_code >= 400:
        try:
            msg = resp.json().get("error", {}).get("message", "")
        except ValueError:
            msg = ""
        if resp.status_code == 404:
            raise DriveError(404, "Not found.")
        raise DriveError(resp.status_code, "Google Drive error: " + (msg or str(resp.status_code)))
    return resp


def _get(path, params=None):
    return _request("GET", path, params).json()


# ---------------------------------------------------------------- folder rules

_lock = threading.Lock()
_parents = {}       # id -> (parents list, time)
_rules = {"time": 0.0, "root": None, "protected": set(), "hidden": set(), "noread": set(),
          "missing": {}, "waiting": [], "known_found": None}

# Called with a folder name when a known backup folder (DEFAULT_SENSITIVE)
# appears in Drive after the app started. Set by server.py to notify the owner.
on_backup_folder_found = None


def _root_id():
    _refresh_rules()
    return _rules["root"]


def _resolve(names_or_ids, root_children, missing=None):
    """Turn configured names or IDs of top-level folders into folder IDs.

    Names that match no top-level folder are added to `missing`, so the status
    page can warn about them instead of silently protecting nothing.
    """
    ids = set()
    by_name = {}
    for f in root_children:
        by_name.setdefault(f["name"].casefold(), []).append(f["id"])
    root_ids = {f["id"] for f in root_children}
    for item in names_or_ids:
        key = item.casefold()
        if key in by_name:
            ids.update(by_name[key])
        elif item in root_ids:
            ids.add(item)
        elif missing is not None:
            missing.append(item)
    return ids


def _refresh_rules(force=False):
    with _lock:
        fresh = time.time() - _rules["time"] < CACHE_SECONDS
    if fresh and not force:
        return
    opts = options()
    root = _get("/files/root", {"fields": "id"})["id"]
    children, token = [], None
    while True:
        params = {"q": "'root' in parents and mimeType='%s' and trashed=false" % FOLDER,
                  "fields": "nextPageToken,files(id,name)", "pageSize": 1000}
        if token:
            params["pageToken"] = token
        data = _get("/files", params)
        children += data.get("files", [])
        token = data.get("nextPageToken")
        if not token:
            break
    missing = {"protected_folders": [], "hidden_folders": [], "no_read_folders": []}
    protected = _resolve(opts["protected_folders"], children, missing["protected_folders"])
    hidden = _resolve(opts["hidden_folders"], children, missing["hidden_folders"])
    noread = _resolve(opts["no_read_folders"], children, missing["no_read_folders"])
    # Known backup folder names that do not exist yet are not an error: they are
    # protected automatically as soon as they appear. Only other names are warnings.
    known = {n.casefold() for n in DEFAULT_SENSITIVE}
    waiting = sorted({n for names in missing.values() for n in names if n.casefold() in known})
    warnings = {k: [n for n in v if n.casefold() not in known] for k, v in missing.items()}
    configured = {n.casefold() for n in opts["protected_folders"] + opts["no_read_folders"]}
    found_now = {n for n in DEFAULT_SENSITIVE
                 if n.casefold() in configured and n not in waiting}
    with _lock:
        before = _rules["known_found"]
        _rules["root"] = root
        _rules["protected"] = protected
        _rules["hidden"] = hidden
        _rules["noread"] = noread
        _rules["missing"] = {k: v for k, v in warnings.items() if v}
        _rules["waiting"] = waiting
        _rules["known_found"] = found_now
        _rules["time"] = time.time()
    if before is not None and on_backup_folder_found:
        for name in sorted(found_now - before):
            on_backup_folder_found(name)


def _parents_of(fid):
    with _lock:
        item = _parents.get(fid)
        if item and time.time() - item[1] < CACHE_SECONDS:
            return item[0]
    try:
        parents = _get("/files/" + fid, {"fields": "parents"}).get("parents", [])
    except DriveError as e:
        if e.status == 404:
            parents = []
        else:
            raise
    with _lock:
        _parents[fid] = (parents, time.time())
    return parents


def _ancestry(fid):
    """The item itself and all folders above it."""
    seen, todo = set(), [fid]
    while todo and len(seen) < 200:
        cur = todo.pop()
        if cur in seen:
            continue
        seen.add(cur)
        todo.extend(_parents_of(cur))
    return seen


def _forget(fid):
    with _lock:
        _parents.pop(fid, None)


def is_hidden(fid):
    _refresh_rules()
    return bool(_ancestry(fid) & _rules["hidden"])


def is_protected(fid):
    _refresh_rules()
    return bool(_ancestry(fid) & _rules["protected"])


def is_no_read(fid):
    _refresh_rules()
    return bool(_ancestry(fid) & _rules["noread"])


def _check_visible(fid):
    if is_hidden(fid):
        raise DriveError(404, "Not found.")


def _check_changeable(fid, what="This item"):
    _check_visible(fid)
    if fid in ("root", _root_id()):
        raise DriveError(403, "The main My Drive folder itself cannot be changed.")
    if is_protected(fid):
        raise DriveError(403, what + " is inside a protected folder and cannot be changed.")


def _check_destination(fid):
    _check_visible(fid)
    if is_protected(fid):
        raise DriveError(403, "The destination is a protected folder.")
    meta = _get("/files/" + fid, {"fields": "mimeType,trashed"})
    if meta.get("mimeType") != FOLDER or meta.get("trashed"):
        raise DriveError(400, "The destination is not an existing folder.")


# ---------------------------------------------------------------- output

def is_media(f):
    mime = f.get("mimeType", "")
    ext = os.path.splitext(f.get("name", ""))[1].lower()
    return mime.startswith(MEDIA_MIME_PREFIXES) or mime in MEDIA_MIME_EXACT or ext in MEDIA_EXT


def _clean(f):
    out = {
        "id": f.get("id"),
        "name": f.get("name"),
        "type": "folder" if f.get("mimeType") == FOLDER else ("media" if is_media(f) else "file"),
        "mimeType": f.get("mimeType"),
        "modified": f.get("modifiedTime"),
        "created": f.get("createdTime"),
        "trashed": bool(f.get("trashed")),
    }
    if f.get("size") is not None:
        out["size"] = int(f["size"])
    if f.get("parents"):
        out["parents"] = f["parents"]
    if out["type"] != "media" and f.get("webViewLink"):
        out["link"] = f["webViewLink"]
    return out


def _escape(s):
    return s.replace("\\", "\\\\").replace("'", "\\'")


def _visible_only(files):
    _refresh_rules()
    hidden = _rules["hidden"]
    out = []
    for f in files:
        if f["id"] in hidden:
            continue
        if hidden and is_hidden(f["id"]):
            continue
        out.append(_clean(f))
    return out


# ---------------------------------------------------------------- read operations

def status():
    about = _get("/about", {"fields": "user(emailAddress,displayName),storageQuota(limit,usage)"})
    _refresh_rules(force=True)
    return {
        "account": about.get("user", {}).get("emailAddress"),
        "storage": about.get("storageQuota", {}),
        "protected_folder_ids": sorted(_rules["protected"]),
        "hidden_folder_count": len(_rules["hidden"]),
        "no_read_folder_ids": sorted(_rules["noread"]),
        "folders_not_found": _rules["missing"],
        "backup_folders_waiting": _rules["waiting"],
    }


def list_folder(folder="root", page=None):
    folder = folder or "root"
    _check_visible(folder)
    params = {"q": "'%s' in parents and trashed=false" % _escape(folder),
              "fields": "nextPageToken,files(%s)" % FILE_FIELDS,
              "orderBy": "folder,name", "pageSize": 200}
    if page:
        params["pageToken"] = page
    data = _get("/files", params)
    return {"folder": folder, "items": _visible_only(data.get("files", [])),
            "next_page": data.get("nextPageToken")}


def search(text, mode="name", page=None):
    text = (text or "").strip()
    if not text:
        raise DriveError(400, "Search text is empty.")
    field = "fullText" if mode == "content" else "name"
    params = {"q": "%s contains '%s' and trashed=false" % (field, _escape(text)),
              "fields": "nextPageToken,files(%s)" % FILE_FIELDS, "pageSize": 100}
    if page:
        params["pageToken"] = page
    data = _get("/files", params)
    items = _visible_only(data.get("files", []))
    if field == "fullText" and _rules["noread"]:
        items = [i for i in items if not is_no_read(i["id"])]
    return {"query": text, "mode": field, "items": items,
            "next_page": data.get("nextPageToken")}


def trashed(page=None):
    params = {"q": "trashed=true", "fields": "nextPageToken,files(%s)" % FILE_FIELDS,
              "pageSize": 200, "orderBy": "modifiedTime desc"}
    if page:
        params["pageToken"] = page
    data = _get("/files", params)
    return {"items": _visible_only(data.get("files", [])), "next_page": data.get("nextPageToken")}


def info(fid):
    _check_visible(fid)
    f = _get("/files/" + fid, {"fields": FILE_FIELDS})
    out = _clean(f)
    out["protected"] = is_protected(fid)
    out["no_read"] = is_no_read(fid)
    return out


def path(fid):
    _check_visible(fid)
    names, cur, guard = [], fid, 0
    root = _root_id()
    while cur and cur != root and guard < 100:
        f = _get("/files/" + cur, {"fields": "id,name,parents"})
        names.append(f["name"])
        parents = f.get("parents") or []
        cur = parents[0] if parents else None
        guard += 1
    return {"id": fid, "path": "/" + "/".join(reversed(names))}


def _download(fid, size):
    """Download a file for reading. Files above the size limit are refused.

    The whole file is held in memory while its text is extracted, so the limit
    protects the Home Assistant server. Set it with the max_download_mb option.
    """
    limit_mb = options()["max_download_mb"]
    limit = limit_mb * 1024 * 1024
    too_big = DriveError(413, "The file is larger than %d MB (the max_download_mb option) and is not read." % limit_mb)
    if size is not None and int(size) > limit:
        raise too_big
    resp = _request("GET", "/files/" + fid, {"alt": "media"}, stream=True)
    buf = io.BytesIO()
    for chunk in resp.iter_content(65536):
        buf.write(chunk)
        if buf.tell() > limit:
            raise too_big
    return buf.getvalue()


def _export(fid, mime):
    return _request("GET", "/files/%s/export" % fid, {"mimeType": mime}).content


def _xlsx_text(data):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    parts = []
    for ws in wb.worksheets:
        parts.append("## Sheet: " + ws.title)
        for row in ws.iter_rows(values_only=True):
            if any(v is not None for v in row):
                parts.append("\t".join("" if v is None else str(v) for v in row))
    return "\n".join(parts)


def _docx_text(data):
    """Text of a Word file, read with the standard library only."""
    import zipfile
    from xml.etree import ElementTree
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = ElementTree.fromstring(z.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError):
        raise DriveError(415, "This Word file could not be read.")
    lines = []
    for p in root.iter(w + "p"):
        lines.append("".join(t.text or "" for t in p.iter(w + "t")))
    return "\n".join(lines)


def _pdf_text(data):
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    return "\n".join("## Page %d\n%s" % (i + 1, (p.extract_text() or ""))
                     for i, p in enumerate(reader.pages))


def read(fid, offset=0):
    _check_visible(fid)
    f = _get("/files/" + fid, {"fields": FILE_FIELDS})
    if is_no_read(fid):
        raise DriveError(403, "This item is in a no-read folder. Only its name, date and size are available.")
    if is_media(f):
        raise DriveError(403, "Images, videos and audio are never read. Only their name, date and size are available.")
    mime = f.get("mimeType", "")
    ext = os.path.splitext(f.get("name", ""))[1].lower()
    if mime == FOLDER:
        raise DriveError(400, "This is a folder. Use list instead.")
    if mime == "application/vnd.google-apps.document":
        text = _export(fid, "text/plain").decode("utf-8", "replace")
    elif mime == "application/vnd.google-apps.presentation":
        text = _export(fid, "text/plain").decode("utf-8", "replace")
    elif mime == "application/vnd.google-apps.spreadsheet":
        text = _xlsx_text(_export(fid, XLSX))
    elif mime == "application/pdf":
        text = _pdf_text(_download(fid, f.get("size")))
    elif mime == DOCX:
        text = _docx_text(_download(fid, f.get("size")))
    elif mime == XLSX:
        text = _xlsx_text(_download(fid, f.get("size")))
    elif mime.startswith("text/") or mime in TEXT_MIME or ext in TEXT_EXT:
        text = _download(fid, f.get("size")).decode("utf-8", "replace")
    else:
        raise DriveError(415, "This file type cannot be read as text (%s)." % mime)
    limit = options()["max_read_chars"]
    try:
        offset = max(0, int(offset or 0))
    except (TypeError, ValueError):
        raise DriveError(400, "offset must be a number.")
    part = text[offset:offset + limit]
    nxt = offset + limit if offset + limit < len(text) else None
    return {"id": fid, "name": f.get("name"), "mimeType": mime, "total_chars": len(text),
            "offset": offset, "next_offset": nxt, "text": part}


# ---------------------------------------------------------------- write operations
# Each one changes a single item. None of them deletes permanently or shares.

def _valid_name(name):
    name = (name or "").strip()
    if not name or len(name) > 255 or "\n" in name or "\r" in name:
        raise DriveError(400, "The name is empty, too long or has line breaks.")
    return name


def create_folder(name, parent="root"):
    name = _valid_name(name)
    parent = parent or "root"
    _check_destination(parent)
    f = _request("POST", "/files", {"fields": FILE_FIELDS},
                 {"name": name, "mimeType": FOLDER, "parents": [parent]}).json()
    return _clean(f)


def rename(fid, name):
    name = _valid_name(name)
    _check_changeable(fid)
    f = _request("PATCH", "/files/" + fid, {"fields": FILE_FIELDS}, {"name": name}).json()
    return _clean(f)


def move(fid, to):
    _check_changeable(fid)
    _check_destination(to)
    if fid in _ancestry(to):
        raise DriveError(400, "A folder cannot be moved into itself.")
    cur = _get("/files/" + fid, {"fields": "parents"}).get("parents", [])
    params = {"fields": FILE_FIELDS, "addParents": to}
    if cur:
        params["removeParents"] = ",".join(cur)
    f = _request("PATCH", "/files/" + fid, params, {}).json()
    _forget(fid)
    return _clean(f)


KIND_BY_MIME = {
    FOLDER: "Folder",
    "application/vnd.google-apps.document": "Google Doc",
    "application/vnd.google-apps.spreadsheet": "Google Sheet",
    "application/vnd.google-apps.presentation": "Google Slides",
    "application/vnd.google-apps.form": "Google Form",
    "application/vnd.google-apps.drawing": "Google Drawing",
    "application/vnd.google-apps.shortcut": "Shortcut",
    "application/pdf": "PDF",
}
TRASH_LIST_LIMIT = 20
TRASH_COUNT_LIMIT = 1000


def kind(f):
    """A human description of the file type, e.g. 'PDF', 'Google Doc', 'Image (JPG)'."""
    mime = f.get("mimeType", "")
    if mime in KIND_BY_MIME:
        return KIND_BY_MIME[mime]
    ext = os.path.splitext(f.get("name", ""))[1].lstrip(".").upper()
    for prefix, label in (("image/", "Image"), ("video/", "Video"), ("audio/", "Audio")):
        if mime.startswith(prefix):
            return "%s (%s)" % (label, ext) if ext else label
    if mime.startswith("application/vnd.google-apps."):
        return "Google file"
    return ("%s file" % ext) if ext else "File"


def _folder_contents(fid):
    """Walk everything inside a folder (up to TRASH_COUNT_LIMIT items) for the approval page.

    Refuses if anything inside is a protected or hidden folder, so trashing a
    parent can never take a protected folder with it."""
    _refresh_rules()
    blocked = _rules["protected"] | _rules["hidden"]
    files = folders = google_files = total = 0
    listed, truncated = [], False
    queue = [(fid, "")]
    while queue and not truncated:
        parent, prefix = queue.pop(0)
        page = None
        while True:
            params = {"q": "'%s' in parents and trashed=false" % _escape(parent),
                      "fields": "nextPageToken,files(id,name,mimeType,size)",
                      "orderBy": "folder,name", "pageSize": 1000}
            if page:
                params["pageToken"] = page
            data = _get("/files", params)
            for f in data.get("files", []):
                if f["id"] in blocked:
                    raise DriveError(403, "This folder contains a protected or hidden folder and cannot be deleted.")
                rel = prefix + f.get("name", "")
                is_folder = f.get("mimeType") == FOLDER
                if is_folder:
                    folders += 1
                    queue.append((f["id"], rel + "/"))
                else:
                    files += 1
                    if f.get("size") is not None:
                        total += int(f["size"])
                    else:
                        google_files += 1
                if len(listed) < TRASH_LIST_LIMIT:
                    listed.append({"path": rel + ("/" if is_folder else ""), "kind": kind(f),
                                   "size": int(f["size"]) if f.get("size") is not None else None})
                if files + folders >= TRASH_COUNT_LIMIT:
                    truncated = True
                    break
            page = data.get("nextPageToken")
            if truncated or not page:
                break
    return {"files": files, "folders": folders, "total_size": total,
            "google_files_without_size": google_files, "truncated": truncated,
            "items": listed}


def describe_for_trash(fid):
    """Check that the item may be trashed and describe it fully for the owner's approval."""
    _check_changeable(fid)
    f = _get("/files/" + fid, {"fields": FILE_FIELDS})
    if f.get("trashed"):
        raise DriveError(400, "This item is already in the trash.")
    out = _clean(f)
    item = {"file_id": fid, "name": out["name"], "type": out["type"], "kind": kind(f),
            "size": out.get("size"), "modified": out.get("modified"), "path": path(fid)["path"]}
    if out["type"] == "folder":
        item["contents"] = _folder_contents(fid)
    return item


def trash(fid):
    """Move to the Drive trash. Only called after the owner approved with the PIN."""
    _check_changeable(fid)
    f = _request("PATCH", "/files/" + fid, {"fields": FILE_FIELDS}, {"trashed": True}).json()
    return _clean(f)


def restore(fid):
    _check_changeable(fid)
    f = _request("PATCH", "/files/" + fid, {"fields": FILE_FIELDS}, {"trashed": False}).json()
    return _clean(f)
