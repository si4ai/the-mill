"""Client session wrapper over a local tw link transport."""

from __future__ import annotations

import threading
from typing import Any
from agent_coord.client.tw import protocol

import agent_coord.client.tw.link as _link


class Session:
    """Wrapper side of one sitting link. One connection, many frames."""

    def __init__(self, link: Link) -> None:
        self._conn = link._transport.connect()
        self._read_lock = threading.Lock()
        self._write_lock = threading.Lock()

    def send(self, obj: dict[str, Any]) -> None:
        self.send_raw(protocol.dumps(obj))

    def send_raw(self, data: bytes) -> None:
        with self._write_lock:
            self._conn.write(data)

    def read(self) -> dict[str, Any]:
        with self._read_lock:
            line = _link._read_line(self._conn)
        if line is None:
            raise OSError("closed")
        return protocol.loads(line)

    def request(self, obj: dict[str, Any]) -> dict[str, Any]:
        self.send(obj)
        return self.read()

    def close(self) -> None:
        close = getattr(self._conn, "close", None)
        if close is not None:
            close()

    @classmethod
    def from_conn(cls, conn: Any) -> Session:
        self = cls.__new__(cls)
        self._conn = conn
        self._read_lock = threading.Lock()
        self._write_lock = threading.Lock()
        return self
