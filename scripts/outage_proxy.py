"""A TCP proxy that simulates a dependency outage in tests (#1453; platform-owned file).

Put it in front of the test database (or any TCP service) and point the app at the proxy:

    from scripts.outage_proxy import OutageProxy

    @pytest.fixture()
    def db_proxy(postgres_url: str) -> Iterator[OutageProxy]:
        with OutageProxy.for_url(postgres_url) as proxy:
            yield proxy          # give the app proxy.url instead of postgres_url

    def test_answers_503_while_the_database_is_down(db_proxy, ...):
        db_proxy.cut()           # live connections are reset, new ones refused
        ...                      # assert 503
        db_proxy.restore()       # same port again: the app recovers
        ...                      # assert 200

It behaves the same on Linux and macOS: the accept loop waits in select() with a wake-up socket
instead of blocking in accept() (closing a listening socket does not wake accept() on Linux), every
live connection is shut down (SHUT_RDWR) before it is closed, and cut() returns only after every
proxy thread has ended, so no connection is accepted after it.
"""

from __future__ import annotations

import selectors
import socket
import threading
from types import TracebackType
from urllib.parse import urlsplit, urlunsplit

_JOIN_TIMEOUT = 5.0


def _close(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()


class OutageProxy:
    """Forwards 127.0.0.1:<port> to a target; cut() and restore() switch it off and on."""

    host = "127.0.0.1"

    def __init__(self, target_host: str, target_port: int, dsn: str = "") -> None:
        self._target = (target_host, target_port)
        self._dsn = dsn
        self._lock = threading.Lock()
        self._conns: list[socket.socket] = []
        self._threads: list[threading.Thread] = []
        self._listener: socket.socket | None = None
        self._accepting: threading.Thread | None = None
        self._wake_r, self._wake_w = socket.socketpair()
        self._stop = threading.Event()
        self.port = 0
        self.restore()

    @classmethod
    def for_url(cls, dsn: str, default_port: int = 5432) -> OutageProxy:
        """A proxy in front of the host and port of a URL such as postgresql://u:p@host:5432/db."""
        parts = urlsplit(dsn)
        return cls(parts.hostname or "localhost", parts.port or default_port, dsn)

    @property
    def url(self) -> str:
        """The URL given to for_url, with its host and port replaced by the proxy's."""
        parts = urlsplit(self._dsn)
        userinfo = parts.netloc.rpartition("@")[0]
        netloc = f"{userinfo}@{self.host}:{self.port}" if userinfo else f"{self.host}:{self.port}"
        return urlunsplit(parts._replace(netloc=netloc))

    @property
    def is_cut(self) -> bool:
        return self._listener is None

    def restore(self) -> None:
        """Listen again (on the same port after a cut) and forward new connections."""
        if self._listener is not None:
            return
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((self.host, self.port))
        listener.listen(64)
        listener.setblocking(False)
        self.port = listener.getsockname()[1]
        self._stop.clear()
        self._listener = listener
        self._accepting = threading.Thread(
            target=self._accept_loop, args=(listener,), name="outage-proxy-accept", daemon=True
        )
        self._accepting.start()

    def cut(self) -> None:
        """Refuse new connections and reset the live ones; returns when every proxy thread ended."""
        listener, self._listener = self._listener, None
        if listener is None:
            return
        self._stop.set()
        self._wake_w.send(b"x")
        if self._accepting is not None:
            self._accepting.join(_JOIN_TIMEOUT)
        listener.close()
        while True:  # drain the wake-up byte(s) so the next restore() starts clean
            self._wake_r.setblocking(False)
            try:
                if not self._wake_r.recv(64):
                    break
            except OSError:
                break
        with self._lock:
            conns, self._conns = self._conns, []
            threads, self._threads = self._threads, []
        for sock in conns:
            _close(sock)
        for thread in threads:
            thread.join(_JOIN_TIMEOUT)

    def close(self) -> None:
        self.cut()
        self._wake_r.close()
        self._wake_w.close()

    def __enter__(self) -> OutageProxy:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def _accept_loop(self, listener: socket.socket) -> None:
        with selectors.DefaultSelector() as selector:
            selector.register(listener, selectors.EVENT_READ)
            selector.register(self._wake_r, selectors.EVENT_READ)
            while not self._stop.is_set():
                ready = [key.fileobj for key, _ in selector.select()]
                if self._stop.is_set() or self._wake_r in ready:
                    return
                try:
                    client, _ = listener.accept()
                except (BlockingIOError, InterruptedError):
                    continue
                except OSError:
                    return
                self._forward(client)

    def _forward(self, client: socket.socket) -> None:
        client.setblocking(True)
        try:
            upstream = socket.create_connection(self._target, timeout=_JOIN_TIMEOUT)
        except OSError:
            _close(client)
            return
        upstream.settimeout(None)
        pumps = [
            threading.Thread(target=self._pump, args=(a, b), name="outage-proxy-pump", daemon=True)
            for a, b in ((client, upstream), (upstream, client))
        ]
        with self._lock:
            self._conns += [client, upstream]
            self._threads += pumps
        for pump in pumps:
            pump.start()

    @staticmethod
    def _pump(src: socket.socket, dst: socket.socket) -> None:
        try:
            while data := src.recv(65536):
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for sock in (src, dst):
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
