"""A network between a driver and PostgreSQL that can stop answering, as a partition does: nothing
is forwarded and nothing is closed."""

import contextlib
import socket
import threading
from collections.abc import Generator
from contextlib import contextmanager

from psycopg.conninfo import conninfo_to_dict, make_conninfo


class Network:
    """Forwards one local port to the server of ``dsn``."""

    def __init__(self, dsn: str) -> None:
        info = conninfo_to_dict(dsn)
        self._server = (str(info["host"]), int(str(info["port"])))
        self._listener = socket.create_server(("127.0.0.1", 0))
        self._answers = threading.Event()
        self._answers.set()
        self._sockets: list[socket.socket] = []
        self.dsn = make_conninfo(dsn, host="127.0.0.1", port=self._listener.getsockname()[1])
        threading.Thread(target=self._accept, daemon=True).start()

    def stop_answering(self) -> None:
        self._answers.clear()

    def _accept(self) -> None:
        with contextlib.suppress(OSError):  # the listener was closed
            while True:
                near, _ = self._listener.accept()
                far = socket.create_connection(self._server)
                self._sockets += (near, far)
                for source, target in ((near, far), (far, near)):
                    threading.Thread(
                        target=self._forward, args=(source, target), daemon=True
                    ).start()

    def _forward(self, source: socket.socket, target: socket.socket) -> None:
        with contextlib.suppress(OSError):
            while data := source.recv(65536):
                self._answers.wait()
                target.sendall(data)
        with contextlib.suppress(OSError):
            target.shutdown(socket.SHUT_WR)

    def close(self) -> None:
        self._listener.close()
        for one in self._sockets:
            with contextlib.suppress(OSError):
                one.shutdown(socket.SHUT_RDWR)
            one.close()
        self._answers.set()


@contextmanager
def network_to(dsn: str) -> Generator[Network]:
    network = Network(dsn)
    try:
        yield network
    finally:
        network.close()
