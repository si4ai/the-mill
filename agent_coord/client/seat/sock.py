# -*- coding: utf-8 -*-
"""Card 1448: the sitting connect's private local socket, its session secret, and pairing.

A connect listens on a per-desk Unix socket in a 0700 folder only this OS user can
open. Every caller sends a secret on its first line. The connect's own children get
the session secret through MILL_SOCK and MILL_SESSION in the environment. A separate
shell is paired: the shell holding the session secret asks for a single-use code that
lives 5 minutes, and the new shell redeems it once for its own child secret. The
bearer never leaves the connect process.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import socket
import stat
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

ENV_SOCK = "MILL_SOCK"
ENV_SESSION = "MILL_SESSION"
ROOT = "root"
PAIR_TTL_S = 300.0
PAIR_MAX = 64
CALL_TIMEOUT_S = 40.0

CONNECT_ENDED = (
    "connect ended: the mill connect that shared its session with this shell has exited. "
    "Start mill connect again, or pass --desk DESK for one command."
)
ERR_AUTH = "ws rpc: bridge auth failed"
ERR_USER = "ws rpc: bridge refused another OS user"
ERR_ROOT_ONLY = "pair: only the connect's own shell (the session secret) may pair, list or end a session"
ERR_CODE = "pair: code unknown, used or expired; ask for a new one with mill pair NAME"
ERR_NAME = "pair: NAME must be 1-40 letters, digits, dot, dash or underscore"
ERR_NAME_TAKEN = "pair: that name is already paired; end it first (mill pair --end NAME) or pick another"
ERR_ENDED_BY_PARENT = "session ended by parent: the shell that paired this one ended its session"
ERR_FULL = "pair: too many paired shells (%d); end one first" % PAIR_MAX


def supported() -> bool:
    """Unix sockets with a kernel-reported peer user (Linux, macOS)."""
    return sys.platform != "win32" and hasattr(socket, "AF_UNIX")


def runtime_dir() -> Path:
    """A 0700 folder owned by this user: $XDG_RUNTIME_DIR/mill, else <tmp>/mill-<uid>.

    Refuses a folder that another user owns or that group or others can open.
    """
    base = (os.environ.get("XDG_RUNTIME_DIR") or "").strip()
    if base and Path(base).is_dir():
        path = Path(base) / "mill"
    elif os.name == "nt":
        # Windows has no uid; the user's own temp folder is already private to that user.
        path = Path(tempfile.gettempdir()) / "mill"
    else:
        path = Path(tempfile.gettempdir()) / ("mill-%d" % os.getuid())
    old = os.umask(0o077)
    try:
        path.mkdir(mode=0o700, parents=False, exist_ok=True)
    finally:
        os.umask(old)
    st = os.lstat(path)
    if os.name == "nt":
        # Windows has no uid or POSIX mode bits; access is set by the folder's ACL.
        if not stat.S_ISDIR(st.st_mode):
            raise OSError("mill runtime folder %s is not a folder" % path)
        return path
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise OSError("mill runtime folder %s is not this user's folder" % path)
    if stat.S_IMODE(st.st_mode) & 0o077:
        os.chmod(path, 0o700)
        if stat.S_IMODE(os.lstat(path).st_mode) & 0o077:
            raise OSError("mill runtime folder %s is open to other users" % path)
    return path


def socket_name(desk: str, office: str = "") -> str:
    """<hash 8>-<desk>.sock, short enough for the Unix path limit.

    The hash covers the office and this mill home, so two mill homes (or two
    offices) on one computer never bind the same path for one desk name.
    """
    from agent_coord.config import mill_home

    try:
        home = str(Path(mill_home()).resolve())
    except Exception:
        home = ""
    tag = hashlib.sha256(((office or "local") + "\0" + home).encode("utf-8")).hexdigest()[:8]
    return "%s-%s.sock" % (tag, desk)


def peer_uid(conn: socket.socket) -> int | None:
    """The connecting process's OS user id, as the kernel reports it. None if unknown."""
    so_peercred = getattr(socket, "SO_PEERCRED", None)
    if so_peercred is not None:
        raw = conn.getsockopt(socket.SOL_SOCKET, so_peercred, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", raw)
        return int(uid)
    if sys.platform == "darwin":
        # getpeereid: LOCAL_PEERCRED (1) at SOL_LOCAL (0) returns struct xucred;
        # cr_version (u_int) then cr_uid (uid_t).
        raw = conn.getsockopt(0, 1, 76)
        _ver, uid = struct.unpack_from("II", raw, 0)
        return int(uid)
    return None


def same_user(conn: socket.socket) -> bool:
    try:
        uid = peer_uid(conn)
    except OSError:
        return False
    return uid is not None and uid == os.getuid()


class Keys:
    """The session secret, the paired shells' secrets, and live pairing codes."""

    def __init__(self, root: str | None = None) -> None:
        self.root = root or secrets.token_urlsafe(32)
        self._lock = threading.Lock()
        self._paired: dict[str, dict[str, Any]] = {}
        self._codes: dict[str, dict[str, Any]] = {}
        self._ended: set[str] = set()  # sha256 of ended child secrets, for a clear refusal
        self._live: dict[int, tuple[str, socket.socket]] = {}  # in-flight calls by conn id

    def who(self, secret: Any) -> str | None:
        """Name the secret belongs to (ROOT or a paired name), else None. Constant-time."""
        got = str(secret or "").encode("utf-8")
        if not got:
            return None
        hit = None
        if hmac.compare_digest(got, self.root.encode("utf-8")):
            hit = ROOT
        with self._lock:
            for name, row in self._paired.items():
                if hmac.compare_digest(got, row["secret"].encode("utf-8")):
                    hit = name
                    row["used"] = time.time()
        return hit

    def issue(
        self, name: str, desk: str, now: float | None = None, *, label: str = "", tw: str = ""
    ) -> dict[str, Any]:
        """One single-use pass. name is the session name (a tw run id, or a short id)."""
        name = str(name or "").strip() or ("s-" + secrets.token_hex(3))
        if len(name) > 40 or not all(c.isalnum() or c in "._-" for c in name) or name == ROOT:
            raise ValueError(ERR_NAME)
        label = " ".join(str(label or "").split())[:80]
        t = time.time() if now is None else now
        with self._lock:
            self._sweep(t)
            if name in self._paired or any(c["name"] == name for c in self._codes.values()):
                raise ValueError(ERR_NAME_TAKEN)
            if len(self._paired) + len(self._codes) >= PAIR_MAX:
                raise ValueError(ERR_FULL)
            code = "%s-%s" % (desk, secrets.token_hex(8))
            self._codes[code] = {"name": name, "expires": t + PAIR_TTL_S, "label": label, "tw": str(tw or "")}
        return {"code": code, "name": name, "label": label, "tw": str(tw or ""), "expires_in": int(PAIR_TTL_S)}

    def redeem(self, code: str, now: float | None = None) -> dict[str, Any]:
        """Consume a code once. A second redeem, or one after it expired, is refused."""
        t = time.time() if now is None else now
        with self._lock:
            row = self._codes.pop(str(code or ""), None)  # atomic consume: gone after one try
            if row is None or t > row["expires"]:
                raise ValueError(ERR_CODE)
            child = secrets.token_urlsafe(32)
            self._paired[row["name"]] = {
                "secret": child, "since": t, "used": 0.0, "label": row.get("label", ""),
                "tw": row.get("tw", ""), "calls": 0, "last_verb": "",
            }
        return {"name": row["name"], "secret": child, "label": row.get("label", ""), "tw": row.get("tw", "")}

    def session(self, name: str) -> dict[str, Any]:
        """label and tw id of a paired session ({} for ROOT or unknown)."""
        with self._lock:
            row = self._paired.get(name) or {}
            return {"label": row.get("label", ""), "tw": row.get("tw", "")}

    def note_call(self, name: str, verb: str) -> None:
        with self._lock:
            row = self._paired.get(name)
            if row is not None:
                row["calls"] += 1
                row["last_verb"] = str(verb or "")[:40]
                row["used"] = time.time()

    def resolve(self, key: str) -> str:
        """A session by its name or by its tw run id; "" when none."""
        key = str(key or "")
        with self._lock:
            if key in self._paired:
                return key
            for name, row in self._paired.items():
                if row.get("tw") and row["tw"] == key:
                    return name
            for row in self._codes.values():
                if row["name"] == key or (row.get("tw") and row["tw"] == key):
                    return row["name"]
        return ""

    def ended(self, secret: Any) -> str:
        """ERR_ENDED_BY_PARENT when this secret was a paired shell the parent ended, else ""."""
        digest = hashlib.sha256(str(secret or "").encode("utf-8")).hexdigest()
        with self._lock:
            return ERR_ENDED_BY_PARENT if digest in self._ended else ""

    def track(self, name: str, conn: socket.socket) -> bool:
        """Register an in-flight call. False when that session was ended meanwhile."""
        with self._lock:
            if name != ROOT and name not in self._paired:
                return False
            self._live[id(conn)] = (name, conn)
            return True

    def untrack(self, conn: socket.socket) -> None:
        with self._lock:
            self._live.pop(id(conn), None)

    def finish(self, conn: socket.socket, data: bytes) -> None:
        """Send the reply unless the parent ended this session mid-call (it was answered then)."""
        with self._lock:
            if id(conn) not in self._live:
                return
            self._live.pop(id(conn), None)
            conn.sendall(data)

    def revoke(self, name: str) -> bool:
        """End one paired session now: later calls are refused and in-flight calls are cut."""
        name = str(name or "")
        cut = b'{"id": null, "ok": false, "error": "%s"}\n' % ERR_ENDED_BY_PARENT.encode("utf-8")
        with self._lock:
            row = self._paired.pop(name, None)
            gone = row is not None
            if row is not None:
                self._ended.add(hashlib.sha256(row["secret"].encode("utf-8")).hexdigest())
            for code in [c for c, r in self._codes.items() if r["name"] == name]:
                self._codes.pop(code, None)
                gone = True
            for key, (who, conn) in list(self._live.items()):
                if who != name:
                    continue
                self._live.pop(key, None)
                try:
                    conn.sendall(cut)
                    conn.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        return gone

    def listing(self, now: float | None = None) -> list[dict[str, Any]]:
        t = time.time() if now is None else now
        with self._lock:
            self._sweep(t)
            busy: dict[str, int] = {}
            for who, _conn in self._live.values():
                busy[who] = busy.get(who, 0) + 1
            rows = [
                {
                    "name": n, "tw": r.get("tw", ""), "label": r.get("label", ""), "state": "live",
                    "age_s": int(t - r["since"]), "calls": r.get("calls", 0),
                    "last_call": r.get("last_verb", ""),
                    "last_call_age_s": int(t - r["used"]) if r["used"] else None,
                    "in_flight": busy.get(n, 0),
                }
                for n, r in sorted(self._paired.items())
            ]
            rows += [
                {
                    "name": r["name"], "tw": r.get("tw", ""), "label": r.get("label", ""),
                    "state": "pass not redeemed", "expires_in_s": max(0, int(r["expires"] - t)),
                }
                for r in self._codes.values()
            ]
        return rows

    def _sweep(self, t: float) -> None:
        for code in [c for c, r in self._codes.items() if t > r["expires"]]:
            self._codes.pop(code, None)


def tw_log(desk: str, tw: str, text: str) -> None:
    """Card 1448: one line in the tw run's log (issue, redeem, calls, end). Best effort."""
    if not tw:
        return
    try:
        from agent_coord.client.offices import desk_local_file

        log = desk_local_file(desk, "route.tw.%s.log" % tw)
        if log is None or not log.exists():
            return
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
        with open(log, "a", encoding="utf-8") as fh:
            fh.write("%s mill session: %s\n" % (stamp, text))
    except Exception:
        return


def handle_op(keys: Keys, desk: str, req: dict[str, Any]) -> dict[str, Any]:
    """Local ops on the connect socket: status, pair, pair_list, pair_revoke, pair_redeem."""
    op = str(req.get("op") or "")
    if op == "pair_redeem":
        try:
            got = keys.redeem(str(req.get("code") or ""))
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        tw_log(desk, got.get("tw", ""), "pass redeemed: %s" % got["name"])
        return {"ok": True, "desk": desk, **got}
    who = keys.who(req.get("secret"))
    if who is None:
        return {"ok": False, "error": keys.ended(req.get("secret")) or ERR_AUTH}
    if op == "status":
        # Card 1525: where this connect's tw link answers, so tw finds it from the session and not from its
        # own mill home. The pid is the connect's, which tw checks the link's server against.
        from agent_coord.client.tw.link import pointer_path

        try:
            link = str(pointer_path(desk))
        except (OSError, ValueError):
            link = ""
        return {"ok": True, "desk": desk, "as": who, "link": link, "pid": os.getpid()}
    if who != ROOT:
        return {"ok": False, "error": ERR_ROOT_ONLY}
    try:
        if op == "pair":
            tw = str(req.get("tw") or "")
            got = keys.issue(str(req.get("name") or tw), desk, label=str(req.get("label") or ""), tw=tw)
            tw_log(desk, tw, "pass issued for %s (%s)" % (got["name"], got["label"]))
            return {"ok": True, "desk": desk, **got}
        if op == "pair_list":
            return {"ok": True, "desk": desk, "sessions": keys.listing()}
        if op in ("pair_end", "pair_revoke"):
            key = str(req.get("name") or "")
            name = keys.resolve(key)
            if name:
                tw_log(desk, keys.session(name).get("tw", ""), "ended by parent: %s" % name)
            return {"ok": True, "desk": desk, "ended": name or key, "found": bool(name) and keys.revoke(name)}
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": False, "error": "ws rpc: unknown op"}


def bind(path: Path) -> socket.socket:
    """Listen on path with mode 0600 from the start (umask before bind, no open window)."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        st = None
    if st is not None:
        if not stat.S_ISSOCK(st.st_mode):
            raise OSError("%s exists and is not a socket" % path)
        os.unlink(path)  # this connect holds the seat; a socket left here is stale
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        srv.bind(str(path))
    finally:
        os.umask(old)
    os.chmod(path, 0o600)
    return srv


def unlink_own(path: Path, ino: int) -> None:
    """Remove the socket only if it is still the one this connect bound (a takeover's stays)."""
    try:
        if os.lstat(path).st_ino == ino:
            os.unlink(path)
    except OSError:
        pass


def call(ep: dict[str, Any], req: dict[str, Any], timeout: float = CALL_TIMEOUT_S) -> dict[str, Any]:
    """One request line to the bridge, one reply line back. OSError when it is not there."""
    raw = (json.dumps(req, default=str) + "\n").encode("utf-8")
    if ep.get("sock"):
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.settimeout(10.0)
        conn.connect(str(ep["sock"]))
    else:
        conn = socket.create_connection((str(ep["host"]), int(ep["port"])), timeout=10.0)
    with conn:
        conn.settimeout(timeout)
        conn.sendall(raw)
        buf = b""
        while b"\n" not in buf:
            chunk = conn.recv(65536)
            if not chunk:
                break
            buf += chunk
    line = buf.split(b"\n", 1)[0].decode("utf-8", "replace")
    if not line:
        raise ConnectionResetError("bridge closed without a reply")
    msg = json.loads(line)
    if not isinstance(msg, dict):
        raise ValueError("bad bridge reply")
    return msg


_ENV_CACHE: dict[str, Any] = {}
_ENV_AS: dict[str, str] = {}


# Auto-pair: a fresh shell of the same OS user (a background subagent shell, say) has no
# MILL_SOCK. It may ride a sitting connect of this user on this box when exactly one is
# live, or when --desk NAMES one of several. It rides the connect's own session, as a
# direct child of the connect's shell does, so no paired session is opened or left behind.
_AUTO_OFF = False
_AUTO_DONE = False


def _asked_desk() -> str:
    """The desk named by --desk DESK or --desk=DESK on this command line, else ""."""
    argv = sys.argv[1:]
    for i, arg in enumerate(argv):
        if arg == "--desk" and i + 1 < len(argv):
            return argv[i + 1].strip()
        if arg.startswith("--desk="):
            return arg.split("=", 1)[1].strip()
    return ""


def _private_to_user(path: str, want_socket: bool) -> bool:
    """True when path is this user's own file (a socket when asked) and group/others cannot open it."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if st.st_uid != os.getuid() or (stat.S_IMODE(st.st_mode) & 0o077):
        return False
    return stat.S_ISSOCK(st.st_mode) if want_socket else stat.S_ISREG(st.st_mode)


def sitting_same_user() -> dict[str, Any] | None:
    """The one live sitting connect of this OS user this shell may ride, else None.

    Reads only bridge files and sockets owned by this user and closed to other users
    (cards 1519 and 1607 read the same owner-only bridge file). None when there is none,
    or more than one and --desk does not name exactly one of them.
    """
    if not supported():
        return None
    from agent_coord.client import ws as ws_cli

    holders: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in ws_cli._rpc_bridge_files():
        if not _private_to_user(str(path), want_socket=False):
            continue
        ep = ws_cli._load_rpc_bridge(path)
        if not ep or not ep.get("sock") or not ep.get("secret"):
            continue
        if not _private_to_user(str(ep["sock"]), want_socket=True):
            continue
        if str(ep["sock"]) in seen:
            continue
        seen.add(str(ep["sock"]))
        holders.append(ep)
    want = _asked_desk()
    if want:
        # --desk with no sit borrows that desk's seat; ride a connect only when it is that desk.
        from agent_coord.helpers.ident import desk as slug_desk

        holders = [h for h in holders if h.get("desk") == slug_desk(want)]
    if len(holders) != 1:
        return None
    return holders[0]


TCP_ENV_PREFIX = "tcp:"


def tcp_env_value(ep: dict[str, Any]) -> str:
    """MILL_SOCK value for a bridge served on 127.0.0.1 TCP (Windows): tcp:HOST:PORT."""
    host = str(ep.get("host") or "127.0.0.1").strip() or "127.0.0.1"
    return "%s%s:%d" % (TCP_ENV_PREFIX, host, int(ep.get("port") or 0))


def _tcp_env_target(value: str) -> dict[str, Any] | None:
    """{"host", "port"} when a MILL_SOCK value names a TCP bridge, else None."""
    if not value.startswith(TCP_ENV_PREFIX):
        return None
    host, _, port = value[len(TCP_ENV_PREFIX):].rpartition(":")
    if not host or not port.isdigit() or not 0 < int(port) < 65536:
        return None
    return {"host": host, "port": int(port)}


def env_endpoint() -> dict[str, Any] | None:
    """The bridge this process inherited (MILL_SOCK + MILL_SESSION), checked once per process.

    None when neither is set. {"ended": True} when they are set but the connect is gone.
    """
    path = (os.environ.get(ENV_SOCK) or "").strip()
    secret = (os.environ.get(ENV_SESSION) or "").strip()
    if (not path and not secret and supported() and not _AUTO_OFF and not _AUTO_DONE):
        # Auto-pair: look once per process for a sitting same-user connect.
        globals()["_AUTO_DONE"] = True
        found = sitting_same_user()
        if found is not None:
            path, secret = str(found["sock"]), str(found["secret"])
            os.environ[ENV_SOCK] = path
            os.environ[ENV_SESSION] = secret
    tcp = _tcp_env_target(path)
    # A Unix socket session needs the Unix bridge; a TCP session (Windows, card 1636) does not.
    if not path or not secret or (tcp is None and not supported()):
        return None
    key = path + "\0" + secret
    hit = _ENV_CACHE.get(key)
    if hit is not None and not hit.get("ended"):
        return hit
    ep: dict[str, Any] = {"secret": secret, "env": True}
    if tcp is None:
        ep["sock"] = path
    else:
        ep.update(tcp)
    try:
        # The status call gets the address alone: its reply is then not derived from the secret's dict
        # (card 1502: the session name from this reply is printed in tw's record line).
        msg = call(dict(tcp) if tcp is not None else {"sock": path}, {"op": "status", "secret": secret}, timeout=10.0)
    except (OSError, ValueError):
        out = {"ended": True}
        _ENV_CACHE[key] = out
        return out
    if not msg.get("ok"):
        out = {"ended": True, "error": str(msg.get("error") or ERR_AUTH)}
        _ENV_CACHE[key] = out
        return out
    ep["desk"] = str(msg.get("desk") or "")
    ep["as"] = str(msg.get("as") or "")
    ep["link"] = str(msg.get("link") or "")
    pid = msg.get("pid")
    ep["pid"] = pid if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 else 0
    _ENV_CACHE[key] = ep
    # Card 1502: the bridge's answer names the session (root or s-xxxx). It is passed through the mill
    # redactor, a CodeQL sanitizer, so the name tw prints in its record line is not read as the secret
    # that was sent to ask for it.
    from agent_coord.server.redact import redact_secrets

    _ENV_AS[path] = redact_secrets(str(msg.get("as") or ""))
    return ep


def env_session_name() -> str | None:
    """The paired session name (s-xxxx, or the root name) of the inherited bridge, else None.

    Card 1502: a name for display. It is kept apart from the endpoint dict, which holds the secret, so a
    printed name never carries the endpoint with it.
    """
    ep = env_endpoint()
    if not ep or ep.get("ended"):
        return None
    name = _ENV_AS.get((os.environ.get(ENV_SOCK) or "").strip(), "")
    return name or None


def forget_env() -> None:
    """A connect or a seat borrow in this process does not ride an inherited session."""
    global _AUTO_OFF
    _AUTO_OFF = True  # auto-pair: this process sits or borrows its own seat
    os.environ.pop(ENV_SOCK, None)
    os.environ.pop(ENV_SESSION, None)
    _ENV_CACHE.clear()
    _ENV_AS.clear()


def find_sockets(desk: str) -> list[Path]:
    """This user's connect sockets for desk (any office), for pair --redeem."""
    try:
        root = runtime_dir()
    except OSError:
        return []
    return sorted(p for p in root.glob("*-%s.sock" % desk) if p.is_socket())


async def open_endpoint(ep: dict[str, Any]) -> Any:
    """asyncio (reader, writer) to a bridge endpoint: its Unix socket, else its loopback port."""
    import asyncio

    path = ep.get("sock") or ep.get("sock_path")
    if path:
        return await asyncio.open_unix_connection(str(path))
    return await asyncio.open_connection("127.0.0.1", int(ep["port"]))
