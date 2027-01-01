import asyncio
import sqlite3
import urllib.request

from app import health
from app.state_sync import actions_running, copy_db


def test_health_ok_for_root_and_health():
    for path in ("/", "/health", "/health?x=1"):
        resp = health.handle_request(f"GET {path} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        assert resp.startswith(b"HTTP/1.1 200 OK")
        assert resp.endswith(b"ok\n")


def test_health_404_and_empty_request():
    assert b"404 Not Found" in health.handle_request(b"GET /secret HTTP/1.1\r\n\r\n")
    assert b"404 Not Found" in health.handle_request(b"")


def test_health_server_answers_over_a_socket():
    async def go():
        server = await health.start_server(0, host="127.0.0.1")
        port = server.sockets[0].getsockname()[1]

        def fetch(path):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
                return r.status, r.read()

        status, body = await asyncio.to_thread(fetch, "/health")
        await health.close_server(server)
        assert (status, body) == (200, b"ok\n")

    asyncio.run(go())


def test_keepalive_pings_health_once_then_stops():
    async def go():
        stop = asyncio.Event()
        seen = []

        def fetch(url):
            seen.append(url)
            stop.set()
            return 200

        await health.keepalive("https://bot.onrender.com/", 0.01, stop, fetch=fetch)
        assert seen == ["https://bot.onrender.com/health"]

    asyncio.run(go())


def test_keepalive_disabled_without_url():
    async def go():
        stop = asyncio.Event()
        stop.set()
        await health.keepalive("", 1, stop)
        await health.keepalive("https://x", 0, stop)

    asyncio.run(go())


def test_copy_db_makes_consistent_snapshot(tmp_path):
    src = tmp_path / "src.sqlite3"
    con = sqlite3.connect(src)
    con.execute("CREATE TABLE t(x)")
    con.execute("INSERT INTO t VALUES(42)")
    con.commit()
    con.close()
    dst = tmp_path / "nested" / "dst.sqlite3"
    copy_db(str(src), str(dst))
    con = sqlite3.connect(dst)
    try:
        assert con.execute("SELECT x FROM t").fetchone()[0] == 42
    finally:
        con.close()


def test_actions_running_detects_in_progress_job():
    assert actions_running("cfmz/x", "t", fetch=lambda url: {"workflow_runs": [{"status": "in_progress"}]})
    assert not actions_running("cfmz/x", "t", fetch=lambda url: {"workflow_runs": [{"status": "completed"}]})
    assert not actions_running("cfmz/x", "t", fetch=lambda url: {"workflow_runs": []})


def test_actions_running_fails_open_on_network_error():
    def boom(url):
        raise OSError("no network")

    assert not actions_running("cfmz/x", "t", fetch=boom)
