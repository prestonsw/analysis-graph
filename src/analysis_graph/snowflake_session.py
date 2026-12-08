"""One Snowflake connection shared by every step of a graph.

A step asks for it by naming a parameter ``sf`` in its ``run`` function:

    def run(sf, start_date="2024-01-01"):
        return {"table": sf.create_table("analytics.drivers.active_customers", f'''
            SELECT customer_id, MIN(order_date) AS first_order
            FROM raw.sales.orders
            WHERE order_date >= '{start_date}'
            GROUP BY customer_id
        ''')}

``sf`` is not an input port: the graph passes its :class:`Snowflake` session in. The
connection opens the first time a step uses it and stays open for the rest of the kernel's
life, so later runs don't log in again. Steps that run at the same time each get their own
cursor on the same connection.

Where the connection settings come from, in order:

1. ``connections.toml`` (the file the Snowflake CLI and connector already use). Pick a
   named connection per canvas with ``ag.canvas(..., snowflake="analytics")``; without one
   the default connection is used (``[default]``, ``default_connection_name`` in
   ``config.toml``, or the ``SNOWFLAKE_DEFAULT_CONNECTION_NAME`` environment variable).
2. Non-secret overrides per canvas, such as ``warehouse``, ``role``, ``database``,
   ``schema`` or ``authenticator="externalbrowser"``. These are saved in the
   ``.graph.json`` file. Passwords, keys and tokens are refused there: keep them in
   ``connections.toml`` (or use SSO) so the graph file can be committed safely.
"""

from __future__ import annotations

import os
import re
import threading
from typing import Any, Callable

#: the ``run`` parameter that receives the session instead of being an input port
PARAM = "sf"

#: settings that must never be written to a ``.graph.json`` file
SECRET_KEYS = frozenset({
    "password", "passcode", "token", "private_key", "private_key_file_pwd",
    "private_key_passphrase", "oauth_client_secret", "client_secret", "master_token",
    "session_token", "id_token", "mfa_token",
})

#: Snowflake error codes that mean the session is gone and a fresh login will fix it
EXPIRED_ERRNOS = frozenset({390111, 390112, 390114})
_EXPIRED_TEXT = re.compile(
    r"session (has|is) (expired|no longer exists)|authentication token has expired|"
    r"connection is closed|session does not exist", re.I)

#: statements that change the session for every step that shares it
_SESSION_CHANGE = re.compile(r"^\s*(use\b|alter\s+session\b)", re.I)

_IDENTIFIER = re.compile(r'^(?:[A-Za-z_][\w$]*|"[^"]+")(?:\.(?:[A-Za-z_][\w$]*|"[^"]+")){0,2}$')


class SnowflakeError(RuntimeError):
    pass


def check_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Validate the per-canvas settings that are saved in the graph file."""
    if not isinstance(settings, dict):
        raise SnowflakeError("Snowflake settings must be a dict, e.g. {'connection_name': 'analytics'}")
    secret = sorted(k for k in settings if k.lower() in SECRET_KEYS)
    if secret:
        raise SnowflakeError(
            f"Don't put {', '.join(secret)} in the graph file. Keep secrets in "
            "connections.toml (or use authenticator='externalbrowser') and refer to it with "
            "connection_name=...")
    return dict(settings)


class Snowflake:
    """A lazily opened Snowflake connection that many steps (and threads) can share.

    Every helper takes a fresh cursor, so steps running at the same time don't trample
    each other's results. If the session expires (for example, after the kernel sat idle
    overnight), the next statement logs in again and is retried once.
    """

    def __init__(self, settings: dict[str, Any] | None = None,
                 connect: Callable[..., Any] | None = None):
        self.settings = check_settings(settings or {})
        self._connect_fn = connect
        self._conn: Any = None
        self._lock = threading.RLock()
        self._running: dict = {}  # cursor with a statement in flight -> the thread running it
        #: how many times a connection has been opened (handy in tests and for debugging)
        self.logins = 0

    # ----------------------------------------------------------- connection
    @property
    def connection(self):
        """The live ``snowflake.connector`` connection, opened (or reopened) on demand."""
        with self._lock:
            if self._conn is None or _is_dead(self._conn):
                self._conn = self._open()
            return self._conn

    @property
    def is_open(self) -> bool:
        return self._conn is not None and not _is_dead(self._conn)

    def _open(self):
        if self._conn is not None:
            _quietly_close(self._conn)
            self._conn = None
        connect = self._connect_fn or _default_connect
        kwargs = dict(self.settings)
        kwargs.setdefault("client_session_keep_alive", True)
        if "connection_name" not in kwargs and _has_overrides(kwargs):
            # the connector only reads connections.toml for its default connection when it
            # gets no other options, so name the default explicitly
            kwargs["connection_name"] = _default_connection_name()
        conn = connect(**kwargs)
        self.logins += 1
        return conn

    def reconnect(self):
        """Close the current connection (if any) and log in again."""
        with self._lock:
            self._conn = self._open()
            return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                _quietly_close(self._conn)
                self._conn = None

    # ----------------------------------------------------------- statements
    def cursor(self):
        """A new cursor on the shared connection. Use it like any DB-API cursor."""
        return self.connection.cursor()

    def execute(self, sql: str, params: Any = None) -> list[tuple]:
        """Run one statement and return its rows (``[]`` for statements without any)."""
        def go(cur):
            return cur.fetchall() if cur.description else []
        return self._run(sql, params, go)

    def query(self, sql: str, params: Any = None):
        """Run a query and return the result as a pandas DataFrame.

        Use this for the final, small result you want to look at or plot. Keep big
        intermediate tables in Snowflake with :meth:`create_table`.
        """
        def go(cur):
            fetch = getattr(cur, "fetch_pandas_all", None)
            if fetch is not None:
                try:
                    df = fetch()
                    if df is not None:
                        return df
                except Exception as exc:  # pandas extra missing, or not a SELECT
                    if not _missing_pandas_support(exc):
                        raise
            import pandas as pd
            rows = cur.fetchall() if cur.description else []
            cols = [d[0] for d in (cur.description or [])]
            return pd.DataFrame.from_records(rows, columns=cols)
        return self._run(sql, params, go)

    def create_table(self, name: str, sql: str, params: Any = None, *, kind: str = "table",
                     replace: bool = True) -> str:
        """``CREATE [OR REPLACE] [TRANSIENT|TEMPORARY] TABLE name AS <sql>``; returns ``name``.

        Return that name from your step and wire it to the next one, which can then
        ``SELECT ... FROM {table}``. The data stays in Snowflake; only the name travels
        through the graph. Prefer fully qualified names (``db.schema.table``).

        ``kind`` is ``"table"``, ``"transient"`` or ``"temporary"``. Temporary tables live
        only as long as this session, so they disappear if it expires and reconnects.
        """
        _check_identifier(name)
        kind = kind.lower()
        if kind not in ("table", "transient", "temporary", "temp"):
            raise SnowflakeError(f"kind must be 'table', 'transient' or 'temporary', not {kind!r}")
        prefix = "" if kind == "table" else ("TEMPORARY " if kind.startswith("temp") else "TRANSIENT ")
        verb = "CREATE OR REPLACE" if replace else "CREATE"
        self._run(f"{verb} {prefix}TABLE {name} AS\n{sql.strip().rstrip(';')}", params,
                  lambda cur: None, guard=False)
        return name

    def create_view(self, name: str, sql: str, params: Any = None, *, replace: bool = True) -> str:
        """``CREATE [OR REPLACE] VIEW name AS <sql>``; returns ``name``."""
        _check_identifier(name)
        verb = "CREATE OR REPLACE" if replace else "CREATE"
        self._run(f"{verb} VIEW {name} AS\n{sql.strip().rstrip(';')}", params,
                  lambda cur: None, guard=False)
        return name

    def table(self, name: str, limit: int | None = None):
        """Download a table (or its first ``limit`` rows) as a pandas DataFrame."""
        _check_identifier(name)
        sql = f"SELECT * FROM {name}" + (f" LIMIT {int(limit)}" if limit else "")
        return self.query(sql)

    def cancel_running(self, thread: int | None = None) -> int:
        """Ask Snowflake to stop every query still running from this session's cursors, or
        only those started from ``thread`` (a ``threading.get_ident()``)."""
        cancelled = 0
        with self._lock:
            running = [c for c, t in self._running.items() if thread is None or t == thread]
        for cur in running:
            qid = getattr(cur, "sfqid", None)
            if not qid:
                continue
            try:
                c = self.connection.cursor()
                c.execute("SELECT SYSTEM$CANCEL_QUERY(%s)", (qid,))
                c.close()
                cancelled += 1
            except Exception:
                pass
        return cancelled

    def _run(self, sql: str, params: Any, handle: Callable[[Any], Any], guard: bool = True):
        if guard and _SESSION_CHANGE.match(sql):
            raise SnowflakeError(
                "USE / ALTER SESSION would change the session every step shares (and steps "
                "running at the same time). Use fully qualified names (db.schema.table), set "
                "warehouse/role/database/schema in the canvas's Snowflake settings, or run it "
                "on your own cursor: sf.cursor().execute(...)")
        for attempt in (1, 2):
            cur = self.cursor()
            with self._lock:
                self._running[cur] = threading.get_ident()
            try:
                cur.execute(sql, params) if params is not None else cur.execute(sql)
                return handle(cur)
            except Exception as exc:
                if attempt == 1 and is_expired_error(exc):
                    self.reconnect()
                    continue
                raise
            finally:
                with self._lock:
                    self._running.pop(cur, None)
                try:
                    cur.close()
                except Exception:
                    pass
        raise AssertionError("unreachable")

    def __repr__(self) -> str:
        where = self.settings.get("connection_name") or "default connection"
        return f"<Snowflake {where}, {'open' if self.is_open else 'not connected'}>"


# ---------------------------------------------------------------- helpers
def is_expired_error(exc: BaseException) -> bool:
    errno = getattr(exc, "errno", None)
    if errno in EXPIRED_ERRNOS:
        return True
    return bool(_EXPIRED_TEXT.search(str(exc)))


def _is_dead(conn) -> bool:
    try:
        if callable(getattr(conn, "is_closed", None)) and conn.is_closed():
            return True
        return bool(getattr(conn, "expired", False))
    except Exception:
        return True


def _quietly_close(conn) -> None:
    try:
        conn.close()
    except Exception:
        pass


def _has_overrides(kwargs: dict) -> bool:
    return any(k != "client_session_keep_alive" for k in kwargs)


def _default_connection_name() -> str:
    name = os.environ.get("SNOWFLAKE_DEFAULT_CONNECTION_NAME")
    if name:
        return name
    try:
        from snowflake.connector.config_manager import CONFIG_MANAGER
        return str(CONFIG_MANAGER["default_connection_name"])
    except Exception:
        return "default"


def _missing_pandas_support(exc: Exception) -> bool:
    text = f"{type(exc).__name__}: {exc}".lower()
    return "pandas" in text or "pyarrow" in text or "arrow" in text or "only works" in text


def _check_identifier(name: str) -> None:
    if not isinstance(name, str) or not _IDENTIFIER.match(name.strip()):
        raise SnowflakeError(f"{name!r} doesn't look like a table name (db.schema.table)")


def _default_connect(**kwargs):
    try:
        import snowflake.connector
    except ImportError as exc:
        raise SnowflakeError(
            "This step uses Snowflake, but snowflake-connector-python isn't installed. "
            "Run: pip install 'analysis-graph[snowflake]'") from exc
    return snowflake.connector.connect(**kwargs)


# ------------------------------------------------- the session for the current step
_current = threading.local()


def current() -> Snowflake:
    """The Snowflake session of the graph whose step is running on this thread."""
    sf = getattr(_current, "session", None)
    if sf is None:
        raise SnowflakeError(
            "ag.snowflake() only works inside a running step. Add an `sf` parameter to "
            "run(...) instead, or use canvas.graph.snowflake from the notebook.")
    return sf
