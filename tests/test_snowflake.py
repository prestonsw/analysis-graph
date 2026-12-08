"""The shared Snowflake session, tested against a fake connector (no Snowflake account needed)."""

import json
import threading
import time

import pytest

import analysis_graph as ag
from analysis_graph import Graph, Snowflake, SnowflakeError, parse_source


class FakeError(Exception):
    def __init__(self, msg, errno=None):
        super().__init__(msg)
        self.errno = errno


class FakeConnection:
    """Records statements; SELECTs return rows with the table name they read from."""

    def __init__(self, server, **kwargs):
        self.server, self.kwargs, self.closed = server, kwargs, False

    def cursor(self):
        return FakeCursor(self)

    def is_closed(self):
        return self.closed

    def close(self):
        self.closed = True


class FakeCursor:
    def __init__(self, conn):
        self.conn, self.description, self._rows, self.sfqid = conn, None, [], None

    def execute(self, sql, params=None):
        server = self.conn.server
        if self.conn.closed:
            raise FakeError("Connection is closed")
        if server.expire_next:
            server.expire_next = False
            raise FakeError("Your session has expired. Please login again.", errno=390112)
        with server.lock:
            server.statements.append((sql.strip(), params, threading.current_thread().name))
            server.in_flight += 1
            server.peak = max(server.peak, server.in_flight)
            self.sfqid = f"q{len(server.statements)}"
        try:
            time.sleep(server.delay)
        finally:
            with server.lock:
                server.in_flight -= 1
        if sql.lstrip().upper().startswith("SELECT"):
            self.description = [("SOURCE",), ("N",)]
            self._rows = [(sql.split("FROM")[-1].split()[0], 1)]
        return self

    def fetchall(self):
        return list(self._rows)

    def close(self):
        pass


class FakeServer:
    def __init__(self, delay=0.0):
        self.statements, self.connections = [], []
        self.lock = threading.Lock()
        self.delay, self.in_flight, self.peak = delay, 0, 0
        self.expire_next = False

    def connect(self, **kwargs):
        conn = FakeConnection(self, **kwargs)
        self.connections.append(conn)
        return conn

    def session(self, settings=None):
        return Snowflake(settings, connect=self.connect)


# ------------------------------------------------------------------ the session
def test_connects_lazily_and_once():
    server = FakeServer()
    sf = server.session({"connection_name": "analytics"})
    assert sf.logins == 0 and not sf.is_open
    sf.execute("SELECT 1 FROM a")
    sf.execute("SELECT 1 FROM b")
    assert sf.logins == 1 and len(server.connections) == 1
    assert server.connections[0].kwargs == {"connection_name": "analytics",
                                            "client_session_keep_alive": True}


def test_overrides_without_a_name_use_the_default_connection(monkeypatch):
    monkeypatch.setenv("SNOWFLAKE_DEFAULT_CONNECTION_NAME", "work")
    server = FakeServer()
    server.session({"warehouse": "WH"}).execute("SELECT 1 FROM t")
    assert server.connections[0].kwargs["connection_name"] == "work"
    server.session().execute("SELECT 1 FROM t")  # nothing set: let the connector decide
    assert "connection_name" not in server.connections[1].kwargs


def test_secrets_are_refused():
    with pytest.raises(SnowflakeError, match="password"):
        Snowflake({"connection_name": "x", "password": "hunter2"})
    with pytest.raises(SnowflakeError):
        Graph(".", snowflake={"private_key_file_pwd": "x"})


def test_reconnects_when_the_session_expires():
    server = FakeServer()
    sf = server.session()
    sf.execute("SELECT 1 FROM a")
    server.expire_next = True
    assert sf.execute("SELECT 1 FROM b") == [("b", 1)]  # retried on a fresh login
    assert sf.logins == 2 and server.connections[0].closed


def test_reconnects_when_the_connection_was_closed():
    server = FakeServer()
    sf = server.session()
    sf.execute("SELECT 1 FROM a")
    server.connections[0].close()
    sf.execute("SELECT 1 FROM b")
    assert sf.logins == 2


def test_other_errors_are_not_retried():
    server = FakeServer()
    sf = server.session()

    def boom(*a, **k):
        raise FakeError("SQL compilation error: table FOO does not exist", errno=2003)

    sf.execute("SELECT 1 FROM a")
    server.connections[0].cursor = lambda: type("C", (), {"execute": boom, "close": lambda s: None,
                                                        "description": None})()
    with pytest.raises(FakeError, match="does not exist"):
        sf.execute("SELECT 1 FROM foo")
    assert sf.logins == 1


def test_create_table_returns_its_name():
    server = FakeServer()
    sf = server.session()
    name = sf.create_table("db.drivers.customers", "SELECT * FROM raw.orders;", kind="transient")
    assert name == "db.drivers.customers"
    assert server.statements[-1][0] == ("CREATE OR REPLACE TRANSIENT TABLE db.drivers.customers AS\n"
                                        "SELECT * FROM raw.orders")
    with pytest.raises(SnowflakeError):
        sf.create_table("x; DROP TABLE y", "SELECT 1")


def test_query_returns_a_dataframe():
    pd = pytest.importorskip("pandas")
    sf = FakeServer().session()
    df = sf.query("SELECT source, n FROM db.s.t")
    assert isinstance(df, pd.DataFrame) and list(df.columns) == ["SOURCE", "N"]
    assert df.iloc[0, 0] == "db.s.t"


def test_session_changing_statements_are_refused():
    sf = FakeServer().session()
    for sql in ("USE SCHEMA other", "  alter session set timezone = 'UTC'"):
        with pytest.raises(SnowflakeError, match="fully qualified"):
            sf.execute(sql)
    sf.cursor().execute("USE SCHEMA other")  # your own cursor: your call


# ------------------------------------------------------------- in the graph
def test_sf_parameter_is_not_an_input_port():
    spec = parse_source("def run(sf, table, days: int = 7):\n    return {'out': 1}\n")
    assert spec.input_names == ["table", "days"]
    assert spec.uses_snowflake
    assert not parse_source("def run(x):\n    return x\n").uses_snowflake


def write(tmp_path, name, body):
    (tmp_path / name).write_text(body)


@pytest.fixture
def pipeline(tmp_path):
    """raw -> two driver tables (side by side) -> final query."""
    write(tmp_path, "orders.py", (
        "def run(sf):\n"
        "    return {'table': sf.create_table('db.drv.orders', 'SELECT * FROM db.raw.orders')}\n"))
    write(tmp_path, "customers.py", (
        "def run(sf, orders):\n"
        "    return {'table': sf.create_table('db.drv.customers', f'SELECT * FROM {orders}')}\n"))
    write(tmp_path, "products.py", (
        "def run(sf, orders):\n"
        "    return {'table': sf.create_table('db.drv.products', f'SELECT * FROM {orders}')}\n"))
    write(tmp_path, "final.py", (
        "import analysis_graph as ag\n"
        "def run(customers, products):\n"
        "    return {'rows': ag.snowflake().execute(f'SELECT * FROM {customers} JOIN {products}')}\n"))
    g = Graph(tmp_path, path=tmp_path / "p.graph.json", snowflake="analytics")
    for f in ("orders", "customers", "products", "final"):
        g.add(f + ".py")
    g.connect("orders.table", "customers.orders")
    g.connect("orders.table", "products.orders")
    g.connect("customers.table", "final.customers")
    g.connect("products.table", "final.products")
    return g


def test_steps_share_one_connection_and_pass_table_names(pipeline):
    server = FakeServer(delay=0.2)
    pipeline.snowflake = server.session(pipeline.snowflake_settings)
    pipeline.run(max_workers=4)
    assert {n.state for n in pipeline.nodes.values()} == {"done"}, \
        {n.id: n.error for n in pipeline.nodes.values()}
    assert len(server.connections) == 1
    assert pipeline.output("customers.table") == "db.drv.customers"
    assert pipeline.output("final.rows") == [("db.drv.customers", 1)]
    assert server.peak == 2  # the two driver tables were built at the same time
    threads = {t for _, _, t in server.statements}
    assert len(threads) >= 2


def test_unchanged_steps_dont_query_again(pipeline):
    server = FakeServer()
    pipeline.snowflake = server.session()
    pipeline.run()
    count = len(server.statements)
    pipeline.run()
    assert len(server.statements) == count
    pipeline.run(force=True)
    assert len(server.statements) == 2 * count


def test_settings_are_saved_and_reloaded(pipeline, tmp_path):
    pipeline.configure_snowflake("analytics", warehouse="WH", authenticator="externalbrowser")
    path = pipeline.save()
    data = json.loads(path.read_text())
    assert data["snowflake"] == {"connection_name": "analytics", "warehouse": "WH",
                                 "authenticator": "externalbrowser"}
    g2 = Graph.load(path, save_results=False)
    assert g2.snowflake_settings == data["snowflake"]
    assert g2.snowflake.settings == data["snowflake"]


def test_changing_connection_reruns_snowflake_steps(pipeline):
    server = FakeServer()
    pipeline.snowflake = server.session()
    pipeline.run()
    key = pipeline["orders"].cache_key
    pipeline.configure_snowflake("other")
    pipeline.snowflake = server.session()
    _, new_key, _ = pipeline._prepare("orders")
    assert new_key != key


def test_ag_snowflake_outside_a_step_explains_itself():
    with pytest.raises(SnowflakeError, match="inside a running step"):
        ag.snowflake()


def test_missing_connector_gives_install_hint(tmp_path, monkeypatch):
    import builtins
    real_import = builtins.__import__

    def no_snowflake(name, *a, **k):
        if name.startswith("snowflake"):
            raise ImportError(name)
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_snowflake)
    write(tmp_path, "q.py", "def run(sf):\n    return sf.execute('SELECT 1 FROM t')\n")
    g = Graph(tmp_path, save_results=False)
    g.add("q.py")
    g.run()
    assert g["q"].state == "error" and "pip install" in g["q"].error


def test_example_pipeline_runs_against_a_fake(tmp_path):
    """examples/snowflake: driver tables stay in Snowflake, only the final query comes down."""
    pd = pytest.importorskip("pandas")
    import shutil
    from pathlib import Path

    src = Path(__file__).parent.parent / "examples" / "snowflake"
    shutil.copytree(src, tmp_path / "sf")
    g = Graph.load(tmp_path / "sf" / "snowflake.graph.json", save_results=False)
    server = FakeServer()
    g.snowflake = server.session()
    mix = pd.DataFrame({"SEGMENT": ["a", "b"], "CATEGORY": ["x", "y"], "REVENUE": [3.0, 4.0]})
    g.snowflake.query = lambda sql, params=None: (server.statements.append((sql, params, "")), mix)[1]
    g.run("segment_mix")
    assert g["segment_mix"].state == "done", g["segment_mix"].error
    created = [s for s, _, _ in server.statements if s.startswith("CREATE")]
    assert len(created) == 3 and len(server.connections) == 1
    assert "FROM analytics.drivers.recent_orders o" in server.statements[-1][0]


def test_cancel_running_only_for_one_thread():
    server = FakeServer(delay=0.5)
    sf = server.session()
    threads = [threading.Thread(target=sf.query, args=(f"SELECT * FROM t{i}",)) for i in range(2)]
    for t in threads:
        t.start()
    for _ in range(100):
        if len(sf._running) == 2:
            break
        time.sleep(0.01)
    assert sf.cancel_running(threads[0].ident) == 1
    for t in threads:
        t.join()
    cancels = [s for s in server.statements if "CANCEL_QUERY" in s[0]]
    assert len(cancels) == 1
