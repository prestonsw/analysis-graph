"""Database steps run elsewhere: ``analysis-graph sql`` / ``record`` and ``--no-db`` runs."""

import contextlib
import io
import json
import textwrap

import pytest

pd = pytest.importorskip("pandas")

from analysis_graph import Graph, canvas  # noqa: E402
from analysis_graph.cli import main  # noqa: E402
from analysis_graph.offline import render  # noqa: E402
from analysis_graph.spec import parse_source  # noqa: E402


def write(path, code):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(code).lstrip(), encoding="utf-8")
    return path


def ag(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            main(list(args))
            code = 0
        except SystemExit as exc:
            code = exc.code or 0
    return code, out.getvalue(), err.getvalue()


class Boom:
    """A Snowflake session that fails the test if anything reaches it."""

    def __getattr__(self, name):
        raise AssertionError(f"the database was used: sf.{name}")


@pytest.fixture
def ws(tmp_path, monkeypatch):
    write(tmp_path / "sql" / "orders.sql", """
        SELECT region, SUM(amount) AS revenue
        FROM raw.sales.orders
        WHERE order_date >= '{start}'
        GROUP BY 1
    """)
    # a driver table built from an inline f-string
    write(tmp_path / "steps" / "build.py", '''
        """Driver table of recent orders."""
        def run(sf, days: int = 30, target: str = "analytics.d.recent"):
            return {"table": sf.create_table(target, f"SELECT * FROM raw.o WHERE age < {int(days)}")}
    ''')
    # a generic runner: a linked .sql file, filled in with .format()
    write(tmp_path / "steps" / "runner.py", '''
        """Run a .sql file."""
        def run(sf, table, sql_path: str = "sql/orders.sql", start: str = "2026-01-01"):
            with open(sql_path) as f:
                text = f.read().format(start=start)
            df = sf.query(text + f" -- from {table}")
            df["share"] = df["REVENUE"] / df["REVENUE"].sum()
            return {"df": df}
    ''')
    write(tmp_path / "steps" / "top.py", '''
        def run(df):
            return {"top": df.sort_values("REVENUE").iloc[-1]["REGION"]}
    ''')
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ANALYSIS_GRAPH_NO_DB", raising=False)
    g = Graph(tmp_path, path=tmp_path / "a.graph.json")
    g.add("steps/build.py", id="build")
    g.add("steps/runner.py", id="orders")
    g.add("steps/top.py", id="top")
    g.connect("build.table", "orders.table")
    g.connect("orders.df", "top.df")
    g.set_param("orders", "start", "2026-06-01")
    g.save()
    write(tmp_path / "result.csv", "REGION,REVENUE\nnorth,10\nsouth,30\n")
    return tmp_path


def test_spec_knows_database_steps():
    assert parse_source("def run(sf):\n    pass\n").uses_database
    assert parse_source("import snowflake.connector\ndef run():\n    pass\n").uses_database
    assert parse_source("from sqlalchemy import create_engine\ndef run():\n    pass\n").uses_database
    assert parse_source("USES_DATABASE = True\ndef run():\n    pass\n").uses_database
    assert not parse_source("import psycopg2\nUSES_DATABASE = False\ndef run():\n    pass\n").uses_database
    assert not parse_source("import pandas\ndef run():\n    pass\n").uses_database


def test_render_params():
    assert render("WHERE a = %s AND b = %s", ("x'y", 3)) == "WHERE a = 'x''y' AND b = 3"
    assert render("WHERE d >= %(d)s AND r IN %(r)s", {"d": "2026-01-01", "r": ["a", "b"]}) \
        == "WHERE d >= '2026-01-01' AND r IN ('a', 'b')"
    assert render("WHERE a = ? AND b IS ?", [1, None]) == "WHERE a = 1 AND b IS NULL"
    assert render("SELECT 1", None) == "SELECT 1"


def test_no_db_run_holds_database_steps_and_runs_the_rest(ws):
    code, out, _ = ag("run", "a.graph.json", "--no-db")
    assert code == 1
    assert "! build" in out and "Needs a database" in out and "analysis-graph sql" in out
    assert "! top" in out


def test_sql_then_record_whole_chain(ws):
    code, out, _ = ag("sql", "a.graph.json", "build")
    assert code == 0
    assert "CREATE OR REPLACE TABLE analytics.d.recent AS\nSELECT * FROM raw.o WHERE age < 30;" in out
    assert "record a.graph.json build" in out
    assert ag("record", "a.graph.json", "build", "--note", "worksheet")[0] == 0

    code, out, _ = ag("sql", "a.graph.json", "orders")
    assert code == 0
    assert "-- linked file: sql/orders.sql (input sql_path)" in out
    assert "WHERE order_date >= '2026-06-01'" in out  # filled in by the step's own code
    assert "-- from analytics.d.recent" in out  # the upstream table name came through
    assert "--rows 1=FILE" in out

    # the step reads those rows: recording without them is refused, clearly
    code, _, err = ag("record", "a.graph.json", "orders")
    assert code == 2 and "--rows 1=" in err

    code, out, _ = ag("record", "a.graph.json", "orders", "--rows", "1=result.csv")
    assert code == 0 and "Recorded orders" in out

    # its own code ran on the rows (the share column), and the step below runs normally
    code, out, _ = ag("run", "a.graph.json", "--no-db")
    assert code == 0 and "✓ top" in out and "= build" in out and "= orders" in out
    g = Graph.load(ws / "a.graph.json")
    assert list(g.output("orders.df")["share"]) == [0.25, 0.75]
    assert g.output("top.top") == "south"
    assert {n.state for n in g.nodes.values()} == {"done"}
    meta = json.loads((ws / "a.results" / "orders" / "meta.json").read_text())
    assert meta["recorded"]["from"] == {"statement 1": "result.csv"}
    assert "2026-06-01" in meta["recorded"]["statements"][0]["sql"]
    assert "recorded" in g["orders"].stdout

    # a normal run (with a database) trusts the recorded results: nothing runs again
    g.snowflake = Boom()
    g.run()
    assert {n.state for n in g.nodes.values()} == {"done"}

    # changing the linked SQL makes the step (and what's below) out of date again
    write(ws / "sql" / "orders.sql", "SELECT region, SUM(amount) AS revenue FROM raw.sales.orders GROUP BY 1\n")
    g = Graph.load(ws / "a.graph.json")
    assert g["build"].state == "done" and g["orders"].state == "stale" and g["top"].state == "stale"
    out = ag("show", "a.graph.json")[1]
    assert "recorded from outside the graph" in out and "uses the database" in out


def test_no_db_run_keeps_results_of_held_steps(ws):
    ag("record", "a.graph.json", "build")
    ag("record", "a.graph.json", "orders", "--rows", "1=result.csv")
    ag("run", "a.graph.json", "--no-db")
    ag("set", "a.graph.json", "orders", "start='2026-07-01'")  # orders must be redone
    code, out, _ = ag("run", "a.graph.json", "--no-db")
    assert code == 1 and "! orders" in out
    # nothing was thrown away: the old results are still on disk
    assert (ws / "a.results" / "orders" / "df.parquet").exists()
    assert (ws / "a.results" / "top" / "meta.json").exists()


def test_record_outputs_directly_for_own_connection_steps(ws):
    write(ws / "steps" / "own.py", '''
        import snowflake.connector
        def run(days: int = 7):
            conn = snowflake.connector.connect()
            return {"df": conn.cursor().execute("SELECT 1").fetch_pandas_all(), "n": 1}
    ''')
    ag("add", "a.graph.json", "steps/own.py", "--id", "own")
    code, out, err = ag("sql", "a.graph.json", "own")
    assert code == 1 and "opens its own database connection" in err
    code, _, err = ag("record", "a.graph.json", "own", "--output", "df=result.csv")
    assert code == 2 and "missing: n" in err
    code, out, _ = ag("record", "a.graph.json", "own", "--output", "df=result.csv", "--value", "n=2")
    assert code == 0
    g = Graph.load(ws / "a.graph.json")
    assert g["own"].state == "done" and g.output("own.n") == 2
    assert list(g.output("own.df")["REGION"]) == ["north", "south"]
    code, _, err = ag("record", "a.graph.json", "own", "--value", "nope=1", "--value", "n=1")
    assert code == 2 and "no output 'nope'" in err


def test_sql_shows_later_statements_once_given_earlier_rows(ws):
    write(ws / "steps" / "two.py", '''
        def run(sf):
            latest = sf.query("SELECT MAX(day) AS D FROM t")["D"].iloc[0]
            return {"rows": sf.query("SELECT * FROM t WHERE day = %s", (latest,))}
    ''')
    ag("add", "a.graph.json", "steps/two.py", "--id", "two")
    code, out, _ = ag("sql", "a.graph.json", "two")
    assert code == 0 and "SELECT MAX(day) AS D FROM t;" in out
    assert "stopped after statement 1" in out and "--rows 1=FILE" in out
    write(ws / "d.csv", "D\n2026-12-01\n")
    write(ws / "rows.csv", "X\n1\n2\n")
    code, out, _ = ag("sql", "a.graph.json", "two", "--rows", "1=d.csv")
    assert "SELECT * FROM t WHERE day = '2026-12-01';" in out
    code, out, _ = ag("record", "a.graph.json", "two", "--rows", "1=d.csv", "--rows", "2=rows.csv")
    assert code == 0
    assert list(Graph.load(ws / "a.graph.json").output("two.rows")["X"]) == [1, 2]


def test_open_canvas_shows_recorded_results(ws):
    w = canvas(ws / "a.graph.json", watch=False)
    ag("record", "a.graph.json", "build")
    assert w.sync_from_disk()
    assert w.status["build"]["state"] == "done" and w.status["build"]["recorded"]
    assert "new result" in w.notice["text"]


def test_python_api(ws):
    g = Graph.load(ws / "a.graph.json")
    cap = g.sql("build")
    assert [s.kind for s in cap.statements] == ["statement"] and not cap.statements[0].returns_rows
    g.record("build")
    cap = g.sql("orders")
    assert cap.statements[0].returns_rows
    stale = g.record("orders", rows={1: pd.DataFrame({"REGION": ["a"], "REVENUE": [5]})})
    assert stale == []  # top had no result yet
    g.run("top")
    assert g.output("top.top") == "a"
