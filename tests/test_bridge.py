"""End-to-end tests: a real HTTP server in front of an in-memory fake Google Drive."""
import io
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request

import pytest

TMP = tempfile.mkdtemp()
os.environ["DB_SECRET_DIR"] = os.path.join(TMP, "secret")
os.environ["DB_OPTIONS"] = os.path.join(TMP, "options.json")
os.environ["DB_ALLOWED_CLIENTS"] = "127.0.0.1"
os.environ["DB_PORT"] = "0"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "drive_bridge", "app"))
sys.path.insert(0, os.path.dirname(__file__))

import drive          # noqa: E402
import oauth          # noqa: E402
import redact         # noqa: E402
import server         # noqa: E402
import approvals      # noqa: E402
from fake_drive import FakeDrive, FOLDER, Resp   # noqa: E402

ACCESS = "ya29.FAKE-ACCESS-TOKEN-abcdef123456"
REFRESH = "1//FAKE-REFRESH-TOKEN-abcdef123456"
SECRET = "GOCSPX-FAKE-CLIENT-SECRET-123456"


def _docx_bytes():
    import zipfile
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           '<w:body><w:p><w:r><w:t>Hello from </w:t></w:r><w:r><w:t>a Word file</w:t></w:r></w:p>'
           '<w:p><w:r><w:t>Second line</w:t></w:r></w:p></w:body></w:document>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def _xlsx_bytes():
    import openpyxl
    wb = openpyxl.Workbook()
    wb.active.title = "Budget"
    wb.active.append(["item", "price"])
    wb.active.append(["filament", 89])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _pdf_bytes():
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(100, 750, "Invoice number 4471")
    c.save()
    return buf.getvalue()


@pytest.fixture()
def env(monkeypatch):
    fake = FakeDrive()
    fake.add("ha", "Home Assistant", FOLDER)
    fake.add("bk1", "backup_2026.tar", "application/x-tar", parents=["ha"], blob=b"x")
    fake.add("priv", "Private", FOLDER)
    fake.add("privdoc", "secret plans.txt", "text/plain", parents=["priv"], blob=b"hidden content")
    fake.add("vault", "Vault", FOLDER)
    fake.add("pw", "passwords.txt", "text/plain", parents=["vault"], blob=b"router password hunter2")
    fake.add("hacopy", "secrets.yaml", "text/plain", parents=["ha"], blob=b"api_key: hunter2")
    fake.add("docs", "Documents", FOLDER)
    fake.add("sub", "Archive", FOLDER, parents=["docs"])
    fake.add("txt", "notes.txt", "text/plain", parents=["docs"], blob=b"shopping list: milk")
    fake.add("gdoc", "Plan", "application/vnd.google-apps.document", parents=["docs"], blob=b"Google doc text")
    fake.add("photo", "IMG_0001.jpg", "image/jpeg", parents=["docs"], blob=b"\xff\xd8JPEGDATA")
    fake.add("vid", "clip.bin", "application/octet-stream", parents=["docs"], blob=b"x")
    fake.files["vid"]["name"] = "family.mp4"
    fake.add("word", "letter.docx", drive.DOCX, parents=["docs"], blob=_docx_bytes())
    fake.add("xl", "budget.xlsx", drive.XLSX, parents=["docs"], blob=_xlsx_bytes())
    fake.add("pdf", "invoice.pdf", "application/pdf", parents=["docs"], blob=_pdf_bytes())
    fake.add("big", "huge.txt", "text/plain", parents=["docs"], blob=b"a", size=30 * 1024 * 1024)
    fake.add("old", "old.txt", "text/plain", parents=["docs"], blob=b"old", trashed=True)

    with open(os.environ["DB_OPTIONS"], "w") as f:
        json.dump({"protected_folders": ["Home Assistant"], "hidden_folders": ["Private"],
                   "no_read_folders": ["Home Assistant", "Vault"], "max_read_chars": 1000}, f)
    monkeypatch.setattr(drive.requests, "request", fake.request)
    monkeypatch.setattr(oauth, "access_token", lambda: ACCESS)
    for f in (approvals.PIN_FILE, approvals.PENDING_FILE):
        if os.path.exists(f):
            os.remove(f)
    approvals._failures.update(count=0, total=0, locked_until=0.0, hard_locked=False)
    notes = []
    monkeypatch.setattr(server, "notify", lambda title, msg, nid="x": notes.append((title, msg)))
    fake.notes = notes
    drive._rules["time"] = 0.0
    drive._parents.clear()
    redact.register(ACCESS)
    redact.register(REFRESH)
    redact.register(SECRET)

    srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    yield fake, base
    srv.shutdown()


def http(base, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw.startswith("{") else raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        return e.code, (json.loads(raw) if raw.startswith("{") else raw)


def get(base, path, **q):
    return http(base, "GET", path + ("?" + urllib.parse.urlencode(q) if q else ""))


# ------------------------------------------------------------------ reading

def test_list_root_hides_hidden_folder(env):
    fake, base = env
    code, data = get(base, "/api/list", folder="root")
    assert code == 200
    names = [i["name"] for i in data["items"]]
    assert "Documents" in names and "Home Assistant" in names
    assert "Private" not in names


def test_hidden_folder_is_unreachable_everywhere(env):
    fake, base = env
    assert get(base, "/api/list", folder="priv")[0] == 404
    assert get(base, "/api/read", id="privdoc")[0] == 404
    assert get(base, "/api/info", id="privdoc")[0] == 404
    code, data = get(base, "/api/search", q="secret")
    assert code == 200 and "privdoc" not in [i["id"] for i in data["items"]]
    code, data = get(base, "/api/search", q="hidden content", mode="content")
    assert code == 200 and data["items"] == []


def test_media_metadata_only(env):
    fake, base = env
    code, data = get(base, "/api/list", folder="docs")
    photo = next(i for i in data["items"] if i["id"] == "photo")
    video = next(i for i in data["items"] if i["id"] == "vid")
    assert photo["type"] == "media" and video["type"] == "media"
    assert "link" not in photo
    text = json.dumps(data)
    assert "thumbnail" not in text and "latitude" not in text and "SECRET-THUMB" not in text
    for fid in ("photo", "vid"):
        code, err = get(base, "/api/read", id=fid)
        assert code == 403


def test_media_content_never_downloaded(env):
    fake, base = env
    orig = fake.request

    def spy(method, url, params=None, **kw):
        if "photo" in url or "vid" in url:
            assert (params or {}).get("alt") != "media", "media content was requested"
            assert "/export" not in url
        return orig(method, url, params=params, **kw)
    drive.requests.request = spy
    try:
        for fid in ("photo", "vid"):
            assert get(base, "/api/read", id=fid)[0] == 403
            assert get(base, "/api/info", id=fid)[0] == 200
    finally:
        drive.requests.request = orig


def test_read_types(env):
    fake, base = env
    assert get(base, "/api/read", id="txt")[1]["text"] == "shopping list: milk"
    assert get(base, "/api/read", id="gdoc")[1]["text"] == "Google doc text"
    assert get(base, "/api/read", id="word")[1]["text"] == "Hello from a Word file\nSecond line"
    fake.add("badword", "broken.docx", drive.DOCX, parents=["docs"], blob=b"not a zip")
    assert get(base, "/api/read", id="badword")[0] == 415
    xl = get(base, "/api/read", id="xl")[1]["text"]
    assert "Budget" in xl and "filament\t89" in xl
    assert "Invoice number 4471" in get(base, "/api/read", id="pdf")[1]["text"]
    assert get(base, "/api/read", id="big")[0] == 413
    assert get(base, "/api/read", id="docs")[0] == 400


def test_read_paging(env):
    fake, base = env
    fake.add("long", "long.txt", "text/plain", parents=["docs"], blob=b"x" * 2500)
    d = get(base, "/api/read", id="long")[1]
    assert len(d["text"]) == 1000 and d["next_offset"] == 1000 and d["total_chars"] == 2500
    d = get(base, "/api/read", id="long", offset=2000)[1]
    assert len(d["text"]) == 500 and d["next_offset"] is None
    assert get(base, "/api/read", id="long", offset="abc")[0] == 400


def test_search_escapes_quotes(env):
    fake, base = env
    fake.add("q", "Ilya's file.txt", "text/plain", parents=["docs"], blob=b"x")
    code, data = get(base, "/api/search", q="Ilya's")
    assert code == 200 and [i["id"] for i in data["items"]] == ["q"]


def test_path_and_trashed(env):
    fake, base = env
    assert get(base, "/api/path", id="txt")[1]["path"] == "/Documents/notes.txt"
    ids = [i["id"] for i in get(base, "/api/trashed")[1]["items"]]
    assert ids == ["old"]


def test_get_never_changes_anything(env):
    fake, base = env
    for path, q in [("/api/list", {"folder": "docs"}), ("/api/search", {"q": "a"}),
                    ("/api/read", {"id": "txt"}), ("/api/info", {"id": "txt"}),
                    ("/api/path", {"id": "txt"}), ("/api/trashed", {}), ("/api/status", {}),
                    ("/api/trash", {"id": "txt"}), ("/api/move", {"id": "txt", "to": "sub"})]:
        get(base, path, **q)
    assert all(m == "GET" for m, _ in fake.calls)
    assert fake.files["txt"]["trashed"] is False and fake.files["txt"]["parents"] == ["docs"]


# ------------------------------------------------------------------ writing

def test_writes_work_outside_protected(env):
    fake, base = env
    code, d = http(base, "POST", "/api/create_folder", {"name": "Sorted", "parent": "docs"})
    assert code == 200 and d["type"] == "folder"
    new_id = d["id"]
    assert http(base, "POST", "/api/rename", {"id": "txt", "name": "groceries.txt"})[0] == 200
    assert fake.files["txt"]["name"] == "groceries.txt"
    assert http(base, "POST", "/api/move", {"id": "txt", "to": new_id})[0] == 200
    assert fake.files["txt"]["parents"] == [new_id]
    approvals.set_pin("123456")
    code, d = http(base, "POST", "/api/trash", {"id": "txt"})
    assert code == 200 and d["pending_approval"] is True
    assert fake.files["txt"]["trashed"] is False
    assert http(base, "POST", "/setup/approve", {"request_id": d["request_id"], "pin": "123456"})[0] == 200
    assert fake.files["txt"]["trashed"] is True
    assert http(base, "POST", "/api/restore", {"id": "txt"})[0] == 200
    assert fake.files["txt"]["trashed"] is False


def test_media_can_be_organized(env):
    fake, base = env
    assert http(base, "POST", "/api/move", {"id": "photo", "to": "sub"})[0] == 200


def test_protected_folder_blocks_all_changes(env):
    fake, base = env
    assert http(base, "POST", "/api/trash", {"id": "bk1"})[0] == 403
    assert http(base, "POST", "/api/rename", {"id": "bk1", "name": "x"})[0] == 403
    assert http(base, "POST", "/api/move", {"id": "bk1", "to": "docs"})[0] == 403
    assert http(base, "POST", "/api/trash", {"id": "ha"})[0] == 403
    assert http(base, "POST", "/api/move", {"id": "txt", "to": "ha"})[0] == 403
    assert http(base, "POST", "/api/create_folder", {"name": "x", "parent": "ha"})[0] == 403
    assert fake.files["bk1"]["trashed"] is False and fake.files["bk1"]["parents"] == ["ha"]


def test_hidden_folder_blocks_changes(env):
    fake, base = env
    assert http(base, "POST", "/api/trash", {"id": "privdoc"})[0] == 404
    assert http(base, "POST", "/api/move", {"id": "txt", "to": "priv"})[0] == 404


def test_root_and_self_moves_refused(env):
    fake, base = env
    assert http(base, "POST", "/api/trash", {"id": "root"})[0] == 403
    assert http(base, "POST", "/api/move", {"id": "docs", "to": "sub"})[0] == 400


def test_no_permanent_delete_or_other_methods(env):
    fake, base = env
    for method in ("DELETE", "PUT", "PATCH"):
        assert http(base, method, "/api/trash", {"id": "txt"})[0] == 405
    assert http(base, "POST", "/api/delete", {"id": "txt"})[0] == 404
    assert http(base, "POST", "/api/empty_trash", {})[0] == 404
    assert http(base, "POST", "/api/share", {"id": "txt"})[0] == 404
    assert "txt" in fake.files


def test_bad_input(env):
    fake, base = env
    assert http(base, "POST", "/api/rename", {"id": "txt", "name": ""})[0] == 400
    assert http(base, "POST", "/api/rename", {"id": "txt", "name": "a\nb"})[0] == 400
    assert http(base, "POST", "/api/trash", {})[0] == 400
    assert http(base, "POST", "/api/move", {"id": "txt", "to": "notes-not-folder"})[0] == 404
    assert http(base, "POST", "/api/move", {"id": "txt", "to": "gdoc"})[0] == 400


# ------------------------------------------------------------------ secrets and access

def test_only_ingress_address_may_connect(env, monkeypatch):
    fake, base = env
    monkeypatch.setattr(server, "ALLOWED_CLIENTS", {"172.30.32.2"})
    assert get(base, "/api/list")[0] == 403
    assert http(base, "POST", "/api/trash", {"id": "txt"})[0] == 403
    assert fake.files["txt"]["trashed"] is False


def test_redaction_patterns_and_known_values():
    s = 'x ya29.abc.DEF-ghi 1//0gABCDEF-xyz GOCSPX-abcDEF 4/0AeanS0abcdefghijkl "refresh_token": "zzz"'
    out = redact.text(s)
    for bad in ("ya29.abc", "1//0gAB", "GOCSPX-abc", "4/0Aean", "zzz"):
        assert bad not in out
    redact.register("my-very-secret-value")
    assert "my-very-secret-value" not in redact.text("value=my-very-secret-value")


def test_document_text_with_secret_is_masked(env):
    fake, base = env
    fake.add("leak", "leak.txt", "text/plain", parents=["docs"],
             blob=("token " + REFRESH + " and " + SECRET).encode())
    code, d = get(base, "/api/read", id="leak")
    assert REFRESH not in d["text"] and SECRET not in d["text"]


def test_setup_never_returns_secrets(env, monkeypatch):
    fake, base = env
    client = {"installed": {"client_id": "123.apps.googleusercontent.com", "client_secret": SECRET}}
    code, d = http(base, "POST", "/setup/client", {"json": json.dumps(client)})
    assert code == 200 and d == {"ok": True}
    stored = json.load(open(oauth.CLIENT_FILE))
    assert stored["client_secret"] == SECRET
    assert oct(os.stat(oauth.CLIENT_FILE).st_mode)[-3:] == "600"
    code, d = get(base, "/setup/state")
    assert SECRET not in json.dumps(d)
    code, d = http(base, "POST", "/setup/start", {})
    url = d["url"]
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert q["code_challenge_method"] == ["S256"] and q["redirect_uri"] == [oauth.REDIRECT_URI]
    assert q["scope"] == [oauth.SCOPE] and q["access_type"] == ["offline"]
    assert SECRET not in url

    def token_post(u, data=None, timeout=None):
        assert data["client_secret"] == SECRET and data["code_verifier"]
        return Resp(200, {"access_token": ACCESS, "refresh_token": REFRESH,
                          "expires_in": 3600, "scope": oauth.SCOPE})
    monkeypatch.setattr(oauth.requests, "post", token_post)
    back = oauth.REDIRECT_URI + "?state=%s&code=4/0AFAKECODE1234567890&scope=x" % q["state"][0]
    code, d = http(base, "POST", "/setup/finish", {"url": back})
    assert code == 200 and d == {"ok": True}
    assert json.load(open(oauth.TOKEN_FILE))["refresh_token"] == REFRESH
    # the same link cannot be used twice
    assert http(base, "POST", "/setup/finish", {"url": back})[0] == 401


def test_finish_rejects_wrong_state(env):
    fake, base = env
    client = {"installed": {"client_id": "123.apps.googleusercontent.com", "client_secret": SECRET}}
    http(base, "POST", "/setup/client", {"json": json.dumps(client)})
    http(base, "POST", "/setup/start", {})
    code, d = http(base, "POST", "/setup/finish",
                   {"url": oauth.REDIRECT_URI + "?state=forged&code=4/0AFAKECODE1234567890"})
    assert code == 401


def test_web_client_rejected(env):
    fake, base = env
    code, d = http(base, "POST", "/setup/client",
                   {"json": json.dumps({"web": {"client_id": "a", "client_secret": "b"}})})
    assert code == 401 and "Desktop" in d["error"]


def test_ui_served(env):
    fake, base = env
    code, html = get(base, "/")
    assert code == 200 and "Drive Bridge" in html


def test_photo_metadata_fields_never_requested(env):
    fake, base = env
    seen = []
    orig = fake.request

    def spy(method, url, params=None, **kw):
        seen.append((params or {}).get("fields", ""))
        return orig(method, url, params=params, **kw)
    drive.requests.request = spy
    try:
        get(base, "/api/list", folder="docs")
        get(base, "/api/search", q="IMG")
        get(base, "/api/info", id="photo")
    finally:
        drive.requests.request = orig
    joined = " ".join(seen)
    for bad in ("thumbnail", "imageMediaMetadata", "videoMediaMetadata", "webContentLink", "permissions"):
        assert bad not in joined


def test_no_read_folders(env):
    fake, base = env
    # names, dates and sizes are visible
    names = [i["name"] for i in get(base, "/api/list", folder="vault")[1]["items"]]
    assert names == ["passwords.txt"]
    info = get(base, "/api/info", id="pw")[1]
    assert info["no_read"] is True and info["protected"] is False
    # content is never read, also not in the (protected) backup folder
    for fid in ("pw", "hacopy", "bk1"):
        code, d = get(base, "/api/read", id=fid)
        assert code == 403 and "no-read" in d["error"]
    # search by name finds it, search by content does not reveal it
    assert [i["id"] for i in get(base, "/api/search", q="passwords")[1]["items"]] == ["pw"]
    assert get(base, "/api/search", q="hunter2", mode="content")[1]["items"] == []
    # a no-read folder that is not protected can still be organised
    assert http(base, "POST", "/api/rename", {"id": "pw", "name": "pw.txt"})[0] == 200
    # the backup folder is both protected and no-read
    assert http(base, "POST", "/api/trash", {"id": "hacopy"})[0] == 403


def test_no_read_content_never_downloaded(env):
    fake, base = env
    orig = fake.request

    def spy(method, url, params=None, **kw):
        if "/files/pw" in url or "/files/hacopy" in url:
            assert (params or {}).get("alt") != "media" and "/export" not in url
        return orig(method, url, params=params, **kw)
    drive.requests.request = spy
    try:
        assert get(base, "/api/read", id="pw")[0] == 403
        assert get(base, "/api/read", id="hacopy")[0] == 403
    finally:
        drive.requests.request = orig


def test_no_read_option_can_be_empty(env):
    fake, base = env
    with open(os.environ["DB_OPTIONS"], "w") as f:
        json.dump({"protected_folders": [], "hidden_folders": [], "no_read_folders": []}, f)
    drive._rules["time"] = 0.0
    assert get(base, "/api/read", id="pw")[1]["text"] == "router password hunter2"


def test_download_limit_option(env):
    fake, base = env
    fake.add("mid", "mid.txt", "text/plain", parents=["docs"], blob=b"a" * 10, size=40 * 1024 * 1024)
    assert get(base, "/api/read", id="mid")[0] == 413          # default 25 MB
    opts = json.load(open(os.environ["DB_OPTIONS"]))
    opts["max_download_mb"] = 50
    json.dump(opts, open(os.environ["DB_OPTIONS"], "w"))
    assert get(base, "/api/read", id="mid")[0] == 200
    opts["max_download_mb"] = 1
    json.dump(opts, open(os.environ["DB_OPTIONS"], "w"))
    fake.add("two", "two.txt", "text/plain", parents=["docs"], blob=b"b" * (2 * 1024 * 1024))
    code, d = get(base, "/api/read", id="two")
    assert code == 413 and "1 MB" in d["error"]
    opts["max_download_mb"] = 999                               # clamped to 100
    json.dump(opts, open(os.environ["DB_OPTIONS"], "w"))
    assert drive.options()["max_download_mb"] == 100


def test_folder_names_not_found_are_reported(env):
    fake, base = env
    fake.add("hab", "Home Assistant Backups", FOLDER)
    fake.add("bk9", "backup.tar", "application/x-tar", parents=["hab"], blob=b"x")
    opts = json.load(open(os.environ["DB_OPTIONS"]))
    opts["protected_folders"] = ["home assistant backups", "Typo Folder"]
    json.dump(opts, open(os.environ["DB_OPTIONS"], "w"))
    drive._rules["time"] = 0.0
    st = get(base, "/api/status")[1]
    assert st["folders_not_found"] == {"protected_folders": ["Typo Folder"]}
    assert "hab" in st["protected_folder_ids"]                    # case-insensitive match
    assert http(base, "POST", "/api/trash", {"id": "bk9"})[0] == 403


def test_default_options_cover_both_backup_folders(env):
    fake, base = env
    fake.add("hab", "Home Assistant Backups", FOLDER)
    fake.add("bk9", "backup.txt", "text/plain", parents=["hab"], blob=b"secret")
    os.remove(os.environ["DB_OPTIONS"])                            # no options file: defaults
    drive._rules["time"] = 0.0
    assert get(base, "/api/read", id="bk9")[0] == 403
    assert http(base, "POST", "/api/trash", {"id": "bk9"})[0] == 403
    st = get(base, "/api/status")[1]
    assert st["folders_not_found"] == {}
    assert st["backup_folders_waiting"] == []


def test_missing_backup_folder_waits_quietly_and_notifies_when_it_appears(env, monkeypatch):
    fake, base = env
    calls = []
    monkeypatch.setattr(drive, "on_backup_folder_found", calls.append)
    opts = {"protected_folders": ["Home Assistant", "Home Assistant Backups", "Typo"],
            "no_read_folders": ["Home Assistant", "Home Assistant Backups"], "hidden_folders": []}
    json.dump(opts, open(os.environ["DB_OPTIONS"], "w"))
    drive._rules["time"] = 0.0
    drive._rules["known_found"] = None
    fake.files.pop("ha")                       # no "Home Assistant" folder yet
    fake.files.pop("bk1")
    fake.add("hab", "Home Assistant Backups", FOLDER)
    st = get(base, "/api/status")[1]
    assert st["backup_folders_waiting"] == ["Home Assistant"]
    assert st["folders_not_found"] == {"protected_folders": ["Typo"]}
    assert calls == []                         # nothing new at the first check
    # Home Assistant's own backup is turned on later: the folder appears
    fake.add("ha2", "Home Assistant", FOLDER)
    fake.add("inst", "My Home", FOLDER, parents=["ha2"])
    fake.add("b2", "backup.txt", "text/plain", parents=["inst"], blob=b"secret")
    drive._rules["time"] = 0.0                 # cache expired
    st = get(base, "/api/status")[1]
    assert st["backup_folders_waiting"] == []
    assert calls == ["Home Assistant"]
    assert get(base, "/api/read", id="b2")[0] == 403
    assert http(base, "POST", "/api/trash", {"id": "b2"})[0] == 403
    drive._rules["time"] = 0.0                 # no second notification
    get(base, "/api/status")
    assert calls == ["Home Assistant"]



# ------------------------------------------------------------------ deletion approval

def test_trash_disabled_until_pin_set(env):
    fake, base = env
    code, d = http(base, "POST", "/api/trash", {"id": "txt"})
    assert code == 403 and "PIN" in d["error"]
    assert fake.files["txt"]["trashed"] is False and approvals.pending() == []


def test_trash_is_only_a_request_until_owner_approves(env):
    fake, base = env
    approvals.set_pin("246810")
    code, d = http(base, "POST", "/api/trash", {"id": "txt"})
    assert code == 200 and d["pending_approval"] is True and "Nothing was deleted" in d["message"]
    assert fake.files["txt"]["trashed"] is False
    assert d["item"]["path"] == "/Documents/notes.txt"
    title, msg = fake.notes[-1]
    assert "DELETE" in title and "notes.txt" in msg and "30 days" in msg
    assert [p["file_id"] for p in get(base, "/api/pending")[1]["pending"]] == ["txt"]
    rid = d["request_id"]
    code, e = http(base, "POST", "/setup/approve", {"request_id": rid, "pin": "000000"})
    assert code == 403 and fake.files["txt"]["trashed"] is False
    code, e = http(base, "POST", "/setup/approve", {"request_id": rid})
    assert code == 403 and fake.files["txt"]["trashed"] is False
    assert http(base, "POST", "/setup/approve", {"request_id": rid, "pin": "246810"})[0] == 200
    assert fake.files["txt"]["trashed"] is True
    assert approvals.pending() == []
    # the same approval cannot be replayed
    assert http(base, "POST", "/setup/approve", {"request_id": rid, "pin": "246810"})[0] == 404


def test_reject_needs_no_pin_and_deletes_nothing(env):
    fake, base = env
    approvals.set_pin("246810")
    rid = http(base, "POST", "/api/trash", {"id": "txt"})[1]["request_id"]
    assert http(base, "POST", "/setup/reject", {"request_id": rid})[0] == 200
    assert approvals.pending() == [] and fake.files["txt"]["trashed"] is False


def test_protected_items_never_become_requests(env):
    fake, base = env
    approvals.set_pin("246810")
    assert http(base, "POST", "/api/trash", {"id": "bk1"})[0] == 403
    assert http(base, "POST", "/api/trash", {"id": "privdoc"})[0] == 404
    assert approvals.pending() == []


def test_pin_rules(env):
    fake, base = env
    assert http(base, "POST", "/setup/pin", {"new_pin": "12"})[0] == 400
    assert http(base, "POST", "/setup/pin", {"new_pin": "abcdef"})[0] == 400
    assert http(base, "POST", "/setup/pin", {"new_pin": "135790"})[0] == 200
    # changing it needs the current PIN
    assert http(base, "POST", "/setup/pin", {"new_pin": "999999"})[0] == 403
    assert http(base, "POST", "/setup/pin", {"new_pin": "999999", "current_pin": "111111"})[0] == 403
    assert http(base, "POST", "/setup/pin", {"new_pin": "999999", "current_pin": "135790"})[0] == 200
    raw = open(approvals.PIN_FILE).read()
    assert "999999" not in raw and "135790" not in raw              # stored only as a hash
    assert oct(os.stat(approvals.PIN_FILE).st_mode)[-3:] == "600"
    state = get(base, "/setup/state")[1]
    assert state["pin_set"] is True and "999999" not in json.dumps(state)


def test_wrong_pins_lock_approvals(env):
    fake, base = env
    approvals.set_pin("246810")
    rid = http(base, "POST", "/api/trash", {"id": "txt"})[1]["request_id"]
    codes = [http(base, "POST", "/setup/approve", {"request_id": rid, "pin": "11111%d" % i})[0] for i in range(5)]
    assert codes == [403, 403, 403, 403, 429]
    # even the right PIN is refused while locked
    assert http(base, "POST", "/setup/approve", {"request_id": rid, "pin": "246810"})[0] == 429
    assert fake.files["txt"]["trashed"] is False


def test_requests_expire(env, monkeypatch):
    fake, base = env
    approvals.set_pin("246810")
    rid = http(base, "POST", "/api/trash", {"id": "txt"})[1]["request_id"]
    real = approvals.time.time
    monkeypatch.setattr(approvals.time, "time", lambda: real() + 25 * 3600)
    assert approvals.pending() == []
    assert http(base, "POST", "/setup/approve", {"request_id": rid, "pin": "246810"})[0] == 404
    assert fake.files["txt"]["trashed"] is False


def test_pin_length_4_to_12(tmp_path, monkeypatch):
    monkeypatch.setattr(approvals, "PIN_FILE", str(tmp_path / "pin.json"))
    for bad in ("123", "1234567890123", "12a4"):
        try:
            approvals.set_pin(bad)
            assert False, bad
        except approvals.ApprovalError as e:
            assert e.status == 400
    approvals.set_pin("1234")


def test_ten_wrong_pins_lock_until_restart(env):
    fake, base = env
    approvals.set_pin("246810")
    rid = http(base, "POST", "/api/trash", {"id": "txt"})[1]["request_id"]
    bad = lambda i: http(base, "POST", "/setup/approve", {"request_id": rid, "pin": "11111%d" % i})[0]
    assert [bad(i) for i in range(5)][-1] == 429
    approvals._failures["locked_until"] = 0.0            # the hour passes
    codes = [bad(i) for i in range(5)]
    assert codes == [403, 403, 403, 403, 423]
    approvals._failures["locked_until"] = 0.0
    # right PIN refused, changing the PIN refused, state shows the lock, notification sent
    assert http(base, "POST", "/setup/approve", {"request_id": rid, "pin": "246810"})[0] == 423
    assert http(base, "POST", "/setup/pin", {"new_pin": "1234", "current_pin": "246810"})[0] == 423
    assert get(base, "/setup/state")[1]["approvals_locked"] is True
    assert any("locked" in t for t, _ in fake.notes)
    assert fake.files["txt"]["trashed"] is False


def test_correct_pin_resets_total_failures(env):
    fake, base = env
    approvals.set_pin("246810")
    for _ in range(3):
        rid = http(base, "POST", "/api/trash", {"id": "txt"})[1]["request_id"]
        for i in range(4):
            assert http(base, "POST", "/setup/approve", {"request_id": rid, "pin": "11111%d" % i})[0] == 403
        assert http(base, "POST", "/setup/approve", {"request_id": rid, "pin": "246810"})[0] == 200
        fake.files["txt"]["trashed"] = False
    assert approvals.hard_locked() is False


def test_trash_request_describes_file_fully(env):
    fake, base = env
    approvals.set_pin("246810")
    d = http(base, "POST", "/api/trash", {"id": "pdf"})[1]
    it = d["item"]
    assert it["kind"] == "PDF" and it["path"] == "/Documents/invoice.pdf"
    assert it["size"] == len(fake.blobs["pdf"]) and it["modified"].startswith("2026-12-01")
    title, msg = fake.notes[-1]
    assert title.startswith("⚠️ DELETE") and "invoice.pdf" in title
    assert "DELETION" in msg and "PDF" in msg and "/Documents/invoice.pdf" in msg and "permanently" in msg


def test_trash_request_lists_folder_contents(env):
    fake, base = env
    approvals.set_pin("246810")
    fake.files["gdoc"].pop("size", None)        # Drive reports no size for Google Docs
    it = http(base, "POST", "/api/trash", {"id": "docs"})[1]["item"]
    c = it["contents"]
    assert it["kind"] == "Folder"
    assert c["folders"] == 1 and c["files"] == 8 and c["google_files_without_size"] == 1
    assert c["total_size"] == sum(int(f["size"]) for f in fake.files.values()
                                  if "docs" in f["parents"] and not f["trashed"] and "size" in f)
    paths = [i["path"] for i in c["items"]]
    assert "Archive/" in paths and "invoice.pdf" in paths and "old.txt" not in paths
    msg = fake.notes[-1][1]
    assert "8 files, 1 folders" in msg and "invoice.pdf" in msg


def test_trash_request_empty_folder(env):
    fake, base = env
    approvals.set_pin("246810")
    it = http(base, "POST", "/api/trash", {"id": "sub"})[1]["item"]
    assert it["contents"]["files"] == 0 and it["contents"]["folders"] == 0
    assert "empty folder" in fake.notes[-1][1]


def test_cannot_trash_parent_of_protected_folder(env):
    # defense in depth: even if a protected folder ever sat inside another folder,
    # trashing the outer folder must be refused
    fake, base = env
    approvals.set_pin("246810")
    fake.add("outer", "Outer", FOLDER)
    fake.add("inner", "Inner", FOLDER, parents=["outer"])
    drive._refresh_rules()
    drive._rules["protected"] = drive._rules["protected"] | {"inner"}
    code, d = http(base, "POST", "/api/trash", {"id": "outer"})
    assert code == 403 and "protected" in d["error"]
    assert approvals.pending() == []


def test_folder_listing_is_capped(env, monkeypatch):
    fake, base = env
    approvals.set_pin("246810")
    monkeypatch.setattr(drive, "TRASH_COUNT_LIMIT", 5)
    c = http(base, "POST", "/api/trash", {"id": "docs"})[1]["item"]["contents"]
    assert c["truncated"] is True and c["files"] + c["folders"] == 5
