"""isolate mill_home so pytest never writes ~/.mill/session/*.token on this office."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest

# keep CLI tests and their subprocesses from writing to real user state.
os.environ["AED_TELEMETRY_PATH"] = "off"


@pytest.fixture(autouse=True)
def _isolate_cli_telemetry(monkeypatch):
    monkeypatch.setenv("AED_TELEMETRY_PATH", "off")


def _git_bash_dir() -> str | None:
    """Git for Windows' bin dir (bash.exe, sh.exe), found from git on PATH."""
    git = shutil.which("git")
    if not git:
        return None
    for parent in Path(git).resolve().parents[:3]:
        if (parent / "bin" / "bash.exe").is_file():
            return str(parent / "bin")
    return None


# Card 1511: tests run under tw or `mill connect -- CMD` inherit the live desk's
# session variables, so about 100 client and server tests reached the live desk.
_LIVE_DESK_ENV = ("MILL_SOCK", "MILL_SESSION", "MILL_TW_WATCH")


@pytest.fixture(autouse=True)
def _no_live_desk_env(monkeypatch):
    for name in _LIVE_DESK_ENV:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _reset_wake_debounce(monkeypatch):
    # Card 1445: production defaults WAKE_DEBOUNCE_S to 5.0s; isolate unit tests
    # by clearing debounce state and defaulting AGENT_COORD_WAKE_DEBOUNCE_S=0
    # unless a test explicitly configures debounce.
    import sys

    monkeypatch.setenv("AGENT_COORD_WAKE_DEBOUNCE_S", "0")
    monkeypatch.setenv("MILL_WAKE_COALESCE_SEC", "0")
    monkeypatch.delenv("AGENT_COORD_WAKE_COALESCE_S", raising=False)
    yield
    mod = sys.modules.get("agent_coord.server.wake")
    if mod is not None and hasattr(mod, "_GATE_LOCK"):
        with mod._GATE_LOCK:
            mod._DEBOUNCE.clear()
            mod._DEBOUNCE_ITEM.clear()


@pytest.fixture(autouse=True)
def _isolate_mill_home(tmp_path_factory, monkeypatch):
    d = tmp_path_factory.mktemp("mill-home")
    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(d))
    yield d

# sql tests that hang (FOR UPDATE / MDL / wedged connector) used to eat the whole
# pytest_sql job (~15 min). fail the test instead (F192 hang class).
_SQL_TEST_TIMEOUT_S = 120


@pytest.fixture(autouse=True)
def _sql_test_timeout(request):
    if request.node.get_closest_marker("sql") is None:
        yield
        return
    import signal

    node = request.node.nodeid

    def _on_alarm(signum, frame):
        raise TimeoutError(f"sql test exceeded {_SQL_TEST_TIMEOUT_S}s: {node}")

    if not hasattr(signal, "SIGALRM"):
        # Windows has no SIGALRM: a watchdog thread raises TimeoutError in the test thread.
        import ctypes
        import threading

        tid = threading.get_ident()
        done = threading.Event()

        def _watchdog() -> None:
            if not done.wait(_SQL_TEST_TIMEOUT_S):
                ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(tid), ctypes.py_object(TimeoutError))

        watcher = threading.Thread(target=_watchdog, daemon=True)
        watcher.start()
        try:
            yield
        finally:
            done.set()
            watcher.join()
        return

    prev = signal.signal(signal.SIGALRM, _on_alarm)
    signal.alarm(_SQL_TEST_TIMEOUT_S)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev)


SHORT_TEMP_OVER = 32


def _short_basetemp(config) -> None:
    """Unix socket paths top out near 104 bytes on macOS and 108 on Linux. macOS keeps TMPDIR under
    /private/var/folders/<hash>/T, so tmp_path plus <home>/session/<desk>.tw.sock overran it (82 tests died with
    "AF_UNIX path too long", card 1558). With a long temp root and no --basetemp, give pytest a short one."""
    if os.name == "nt" or config.option.basetemp or os.environ.get("PYTEST_XDIST_WORKER"):
        return
    if len(str(Path(tempfile.gettempdir()).resolve())) <= SHORT_TEMP_OVER or not os.path.isdir("/tmp"):
        return
    config.option.basetemp = "/tmp/mill-pytest-%d-%d" % (os.getuid(), os.getpid())
    config._mill_short_basetemp = config.option.basetemp


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    _short_basetemp(config)
    if os.name == "nt":
        # windows-latest finds the WSL stub bash.exe in System32 before Git's bash;
        # tests that run a shell resolve it with shutil.which, so put Git's first.
        bash_dir = _git_bash_dir()
        if bash_dir:
            os.environ["PATH"] = bash_dir + os.pathsep + os.environ.get("PATH", "")
    config.addinivalue_line(
        "markers",
        "fresh_schema: owns a unique DB and full tip/beta apply (migration/parity/wipe only)",
    )
    config.addinivalue_line(
        "markers",
        "sql_readonly: shared tip book; skip data reset (test does not write)",
    )
    config.addinivalue_line(
        "markers",
        "sql_mutate: shared tip book; truncate data before the test (default for sql)",
    )


def pytest_collection_modifyitems(config, items):
    """group sql tests from markers: shared vs fresh_schema (xdist loadgroup).

    shared modules hash across N worker groups so each worker keeps one session
    schema. each fresh_schema module is its own group and can run in parallel.
    """
    n = getattr(config.option, "numprocesses", None)
    try:
        n_workers = int(n) if n and str(n).isdigit() else 2
    except Exception:
        n_workers = 2
    if n_workers < 1:
        n_workers = 1

    for item in items:
        if item.get_closest_marker("sql") is None:
            continue
        mod = item.module.__name__
        if item.get_closest_marker("fresh_schema") is not None:
            group = f"fresh:{mod}"
        else:
            # sticky per module so module-scoped fixtures stay on one worker.
            h = sum(ord(c) for c in mod) % n_workers
            group = f"sql_shared:{h}"
        item.add_marker(pytest.mark.xdist_group(group))
        # default mutating unless marked readonly.
        if (
            item.get_closest_marker("fresh_schema") is None
            and item.get_closest_marker("sql_readonly") is None
            and item.get_closest_marker("sql_mutate") is None
        ):
            item.add_marker(pytest.mark.sql_mutate)


# data isolation: module-scoped ``cn`` truncates once when the module opens
# (tests/sql_book.connect_shared). per-test truncate was removed: it ran after
# module arrange fixtures and wiped their seeds (card 986 CI).


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """report shared vs fresh_schema counts and sql_book timings."""
    from tests import sql_book

    counts = getattr(config, "_mill_sql_group_counts", None)
    tw = terminalreporter.write_line
    tw("")
    tw("sql_book (card 986):")
    if counts:
        tw(
            f"  groups: shared={counts.get('shared', 0)} "
            f"fresh_schema={counts.get('fresh', 0)} "
            f"readonly={counts.get('readonly', 0)}"
        )
    for k, v in sorted(sql_book.timings().items()):
        tw(f"  timing {k}={v:.3f}s")



def pytest_sessionfinish(session, exitstatus):
    # stash collection counts for the terminal summary.
    shared = fresh = readonly = 0
    for item in getattr(session, "items", []) or []:
        if item.get_closest_marker("sql") is None:
            continue
        if item.get_closest_marker("fresh_schema") is not None:
            fresh += 1
        else:
            shared += 1
        if item.get_closest_marker("sql_readonly") is not None:
            readonly += 1
    session.config._mill_sql_group_counts = {
        "shared": shared,
        "fresh": fresh,
        "readonly": readonly,
    }


@pytest.fixture(scope="module")
def cn(request):
    """worker-shared tip book for @pytest.mark.sql modules (card 986).

    fresh_schema modules get a unique DB applied once and dropped on teardown.
    """
    import os
    from tests import sql_book

    if request.node.get_closest_marker("fresh_schema") is not None:
        mod = request.module.__name__.rsplit(".", 1)[-1]
        c = sql_book.open_fresh_book(
            mod,
            nodeid=request.node.nodeid,
            finalizer_register=request.addfinalizer,
        )
        yield c
        return

    saved = os.environ.pop("AGENT_COORD_DATABASE", None)
    try:
        try:
            c = sql_book.connect_shared(reset=True)
        except Exception as e:
            pytest.skip(f"mysql mill records: {e}")
    except BaseException:
        if saved is not None:
            os.environ["AGENT_COORD_DATABASE"] = saved
        raise
    try:
        yield c
    finally:
        try:
            c.close()
        except Exception:
            pass
        if saved is None:
            os.environ.pop("AGENT_COORD_DATABASE", None)
        else:
            os.environ["AGENT_COORD_DATABASE"] = saved


def pytest_unconfigure(config):
    made = getattr(config, "_mill_short_basetemp", "")
    if made and not os.environ.get("PYTEST_XDIST_WORKER"):
        shutil.rmtree(made, ignore_errors=True)
