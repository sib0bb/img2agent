"""The data backup is never pushed to a repository that strangers can read."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from img2agent import backup


@pytest.fixture
def host():
    """A Git host that answers a request without sign-in with the status in `reply`."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        reply = 200

        def do_GET(self):
            seen.append((self.path, self.headers.get("Authorization")))
            self.send_response(Handler.reply)
            self.end_headers()

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield Handler, f"127.0.0.1:{server.server_port}", seen
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("url, address", [
    ("https://github.com/user/repo.git", "https://github.com/user/repo.git"),
    ("https://user:token@github.com/user/repo.git", "https://github.com/user/repo.git"),
    ("git@github.com:user/repo.git", "https://github.com/user/repo.git"),
    ("ssh://git@github.com/user/repo.git", "https://github.com/user/repo.git"),
    ("ssh://git@example.org:2222/user/repo.git", "https://example.org/user/repo.git"),
    ("git://github.com/user/repo.git", "https://github.com/user/repo.git"),
    ("C:\\Backups\\repo.git", ""), ("C:/Backups/repo.git", ""), ("\\\\nas\\share\\repo.git", ""), ("file:///C:/repo.git", ""),
])
def test_address_a_stranger_would_open(url, address):
    assert backup._web_address(url) == address


def test_public_repository_is_refused_and_nothing_is_pushed(host, quiet, monkeypatch):
    handler, address, seen = host
    quiet.settings.update({"backup_git_url": f"http://me:secret@{address}/user/repo.git"})
    calls = []
    real = quiet.backups._git
    monkeypatch.setattr(quiet.backups, "_git", lambda *a, **k: calls.append(a) or real(*a, **k))
    with pytest.raises(backup.NotPrivate, match="public") as error:
        quiet.backups.push()
    assert error.value.code == "repository_public" and not any("push" in a for a in calls)
    assert seen == [("/user/repo.git/info/refs?service=git-upload-pack", None)]          # asked without the sign-in data
    assert "public" in quiet.backups.describe().git_message


def test_closing_push_is_checked_too(host, quiet, monkeypatch):
    handler, address, _seen = host
    handler.reply = 401
    quiet.settings.update({"backup_git_url": f"http://{address}/user/repo.git"})
    quiet.backups._prepare(quiet.settings.current.backup_git_url)
    handler.reply = 200                                  # made public between the commit and the push
    calls = []
    real = quiet.backups._git
    monkeypatch.setattr(quiet.backups, "_git", lambda *a, **k: calls.append(a) or real(*a, **k))
    with pytest.raises(backup.NotPrivate):
        quiet.backups._send(5)
    assert not any(a[0] == "push" for a in calls)


@pytest.mark.parametrize("status", [401, 403, 404])
def test_private_repository_is_accepted(host, status):
    handler, address, _seen = host
    handler.reply = status
    backup.ensure_private(f"http://{address}/user/repo.git")


def test_no_clear_answer_means_nothing_is_sent(host):
    handler, address, _seen = host
    handler.reply = 500
    for url in (f"http://{address}/user/repo.git", "http://127.0.0.1:1/user/repo.git"):
        with pytest.raises(backup.NotPrivate, match="Could not check"):
            backup.ensure_private(url, 3)
