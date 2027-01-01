import asyncio
import logging
import urllib.request

log = logging.getLogger(__name__)


def handle_request(request: bytes) -> bytes:
    """Minimal HTTP/1.1 response for Render health checks (GET / and GET /health)."""
    line = request.split(b"\r\n", 1)[0].decode("latin-1") if request else ""
    parts = line.split(" ")
    path = parts[1].split("?")[0] if len(parts) > 1 else ""
    ok = path in ("/", "/health")
    status = b"200 OK" if ok else b"404 Not Found"
    body = b"ok\n" if ok else b"not found\n"
    head = (
        b"HTTP/1.1 " + status + b"\r\nContent-Type: text/plain; charset=utf-8\r\n"
        b"Content-Length: " + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n"
    )
    return head + body


async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        # read() would block until EOF; a request is over at the blank line.
        request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        writer.write(handle_request(request))
        await writer.drain()
    except (TimeoutError, ConnectionError, OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (TimeoutError, ConnectionError, OSError):
            pass


async def start_server(port: int, host: str = "0.0.0.0"):
    server = await asyncio.start_server(_handle, host, port)
    log.info("Health check listening on %s:%s", host, port)
    return server


async def close_server(server) -> None:
    if server is None:
        return
    server.close()
    try:
        await asyncio.wait_for(server.wait_closed(), 5)
    except (TimeoutError, OSError):
        pass


def ping(url: str) -> int:
    request = urllib.request.Request(url, headers={"User-Agent": "tg-claude-userbot/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.status


async def keepalive(url: str, interval: float, stop: asyncio.Event, fetch=ping) -> None:
    """Ping our own public URL so a free Render web service is never idle for 15 minutes."""
    if not url or interval <= 0:
        return
    target = url.rstrip("/") + "/health"
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), interval)
            break
        except TimeoutError:
            pass
        try:
            status = await asyncio.to_thread(fetch, target)
            log.info("Keepalive %s -> %s", target, status)
        except Exception as e:
            log.warning("Keepalive failed: %s", e)
