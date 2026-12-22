"""Offline tests for Milestone 04 platform and data type classification."""

from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from mcp_treasure_hunter.cli import main as cli_main
from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.functions import FunctionStore
from mcp_treasure_hunter.models import parse_server_envelope
from mcp_treasure_hunter.platforms_datatypes import (
    DEFAULT_DATA_TYPES,
    DEFAULT_PLATFORMS,
    PlatformDataTypeStore,
)
from mcp_treasure_hunter.profiles import PlatformStore
from mcp_treasure_hunter.taxonomy import TaxonomyStore
from mcp_treasure_hunter.web import INDEX_HTML, create_server


def _env(name: str, desc: str, packages=None, remotes=None) -> dict:
    server: dict = {"name": name, "description": desc, "version": "1.0.0"}
    if packages is not None:
        server["packages"] = packages
    if remotes is not None:
        server["remotes"] = remotes
    return {"server": server}


SERVERS = [
    # npm + stdio, github integration, json
    _env(
        "io.example/gh-tools",
        "GitHub issue tools returning JSON for Linux and macOS.",
        packages=[{"registryType": "npm", "identifier": "gh-tools", "version": "1", "transport": {"type": "stdio"}}],
    ),
    # pypi + oci + remote streamable-http + sse, pdf + markdown + images
    _env(
        "io.example/doc-conv",
        "Convert PDF documents to Markdown and extract images. See the documentation.",
        packages=[
            {"registryType": "pypi", "identifier": "doc-conv", "version": "1", "transport": {"type": "stdio"}},
            {"registryType": "oci", "identifier": "ghcr.io/x/doc-conv:1", "version": "1", "transport": {"type": "stdio"}},
        ],
        remotes=[{"type": "streamable-http", "url": "https://x.test/mcp"}, {"type": "sse", "url": "https://x.test/sse"}],
    ),
    # false-positive guards: JSON-RPC, docker image
    _env("io.example/guard", "A JSON-RPC bridge shipped as a docker image for the server."),
    # unresolved
    _env("io.example/mystery", "Zzqvux widget."),
]


def _seed(db: InventoryDatabase, n_extra: int = 0) -> None:
    db.create_run("r1", api_version="v0.1", base_url="https://example.test", page_limit=10)
    envs = list(SERVERS)
    for i in range(n_extra):
        envs.append(_env(f"io.example/bulk-{i:03d}", "Bulk SQL tool for CSV data.", packages=[
            {"registryType": "npm", "identifier": f"bulk-{i}", "version": "1", "transport": {"type": "stdio"}}
        ]))
    recs = [parse_server_envelope(e, api_version="v0.1") for e in envs]
    db.commit_page("r1", 1, None, None, recs, [])


def _ids(rows, key):
    return {r[key] for r in rows}


# --------------------------------------------------------------------------
# Schema + classification
# --------------------------------------------------------------------------
def test_schema_init_and_seed_idempotent(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "a.db") as db:
        store = PlatformDataTypeStore(db)
        PlatformDataTypeStore(db)  # re-init is safe
        assert store.seed_platforms() == len(DEFAULT_PLATFORMS)
        assert store.seed_platforms() == len(DEFAULT_PLATFORMS)
        assert store.seed_data_types() == len(DEFAULT_DATA_TYPES)
        kinds = {p["kind"] for p in store.list_platforms()}
        assert kinds == {"runtime", "transport", "integration"}
        assert {p["platform_id"] for p in store.list_platforms("transport")} == {"stdio", "sse", "streamable-http"}


def test_platform_classification_accuracy_and_multiple_assignments(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "b.db") as db:
        _seed(db)
        store = PlatformDataTypeStore(db)
        store.run_platforms()
        gh = store.platforms_for_server("io.example/gh-tools")
        assert _ids(gh, "platform_id") >= {"npm", "stdio", "github", "linux", "macos"}
        by = {r["platform_id"]: r for r in gh}
        assert by["npm"]["confidence"] == 1.0 and by["npm"]["evidence"].startswith("packages_json")
        assert by["github"]["confidence"] < 1.0 and by["github"]["evidence"].startswith("match:")
        assert by["github"]["source_id"] == "official" and by["github"]["rule_version"]

        doc = store.platforms_for_server("io.example/doc-conv")
        assert _ids(doc, "platform_id") == {"pypi", "oci-docker", "stdio", "streamable-http", "sse"}
        assert {r["platform_id"]: r["evidence"] for r in doc}["sse"] == "remotes_json.type=sse"
        assert store.platforms_for_server("io.example/mystery") == []


def test_data_type_classification_and_guards(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "c.db") as db:
        _seed(db)
        store = PlatformDataTypeStore(db)
        summary = store.run_data_types()
        assert summary.unresolved_servers >= 1
        assert _ids(store.data_types_for_server("io.example/gh-tools"), "data_type_id") == {"json"}
        assert _ids(store.data_types_for_server("io.example/doc-conv"), "data_type_id") == {"pdf", "markdown", "images"}
        # JSON-RPC is not JSON; "docker image" is not images.
        assert store.data_types_for_server("io.example/guard") == []
        assert store.data_types_for_server("io.example/mystery") == []


def test_idempotency_and_stale_cleanup_scoped_to_scanned(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "d.db") as db:
        _seed(db)
        store = PlatformDataTypeStore(db)
        r1 = store.run_platforms()
        snap = db.conn.execute("SELECT source_id, registry_id, platform_id, rule_version, confidence, evidence FROM server_platform_assignments ORDER BY 1,2,3,4").fetchall()
        r2 = store.run_platforms()
        snap2 = db.conn.execute("SELECT source_id, registry_id, platform_id, rule_version, confidence, evidence FROM server_platform_assignments ORDER BY 1,2,3,4").fetchall()
        assert r1.assignments_written == r2.assignments_written
        assert [tuple(r) for r in snap] == [tuple(r) for r in snap2]

        # Older rule version row for a scanned server is removed.
        with db.conn:
            db.conn.execute(
                "INSERT INTO server_platform_assignments VALUES ('official','io.example/gh-tools','windows','old-v0',0.5,'old','t')"
            )
            # Other source and unscanned server rows are preserved.
            db.conn.execute(
                "INSERT INTO server_platform_assignments VALUES ('community','io.example/gh-tools','android','c-v1',0.5,'c','t')"
            )
        store.run_platforms()
        gh = store.platforms_for_server("io.example/gh-tools")
        assert "windows" not in _ids(gh, "platform_id")
        assert ("community", "android") in {(r["source_id"], r["platform_id"]) for r in gh}

        # --limit scans only the first server: rows for unscanned servers survive untouched.
        before = db.conn.execute(
            "SELECT COUNT(*) FROM server_platform_assignments WHERE registry_id != 'io.example/doc-conv'"
        ).fetchone()[0]
        store.run_platforms(limit=1)  # first by registry_id = io.example/doc-conv
        after = db.conn.execute(
            "SELECT COUNT(*) FROM server_platform_assignments WHERE registry_id != 'io.example/doc-conv'"
        ).fetchone()[0]
        assert before == after

        # Metadata change drops stale assignments.
        with db.conn:
            db.conn.execute("UPDATE servers SET description = 'Plain notes.', packages_json = NULL WHERE registry_id = 'io.example/gh-tools'")
        store.run_platforms()
        assert "npm" not in _ids(store.platforms_for_server("io.example/gh-tools"), "platform_id")


def test_other_dimensions_and_personal_data_untouched(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "e.db") as db:
        _seed(db)
        FunctionStore(db).run_classification()
        TaxonomyStore(db).run_classification()
        pstore = PlatformStore(db)
        pstore.create_profile("u1", "User 1")
        pstore.set_exclusive_selection("io.example/mystery", "u1", "label", "gem")
        pstore.add_note("u1", "io.example/mystery", "my private note")

        skip = re.compile(r"^(servers|collection|function|taxonomy|server_platform|platform_types|server_data|data_types|sqlite|.*_fts)", re.I)

        def snapshot():
            out = {}
            tables = [r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            for t in tables:
                if skip.match(t) or t.endswith(("_fts", "_data", "_idx", "_content", "_docsize", "_config")):
                    continue
                out[t] = [tuple(r) for r in db.conn.execute(f"SELECT * FROM {t} ORDER BY 1,2")]
            return out

        fn_before = db.conn.execute("SELECT COUNT(*) FROM server_function_assignments").fetchone()[0]
        tx_before = db.conn.execute("SELECT COUNT(*) FROM server_taxonomy_assignments").fetchone()[0]
        personal_before = snapshot()
        assert any(rows for rows in personal_before.values())

        store = PlatformDataTypeStore(db)
        store.run_platforms()
        store.run_data_types()

        assert snapshot() == personal_before
        assert db.conn.execute("SELECT COUNT(*) FROM server_function_assignments").fetchone()[0] == fn_before
        assert db.conn.execute("SELECT COUNT(*) FROM server_taxonomy_assignments").fetchone()[0] == tx_before
        assert store.platforms_for_server("io.example/mystery") == []


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def test_cli_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db_path = tmp_path / "cli.db"
    with InventoryDatabase(db_path) as db:
        _seed(db)

    def run(*argv: str):
        assert cli_main(list(argv)) == 0
        return json.loads(capsys.readouterr().out)

    assert run("platforms", "init", "--db", str(db_path))["platforms_seeded"] == len(DEFAULT_PLATFORMS)
    assert run("datatypes", "init", "--db", str(db_path))["data_types_seeded"] == len(DEFAULT_DATA_TYPES)
    assert run("platforms", "run", "--db", str(db_path))["classified_servers"] >= 2
    assert run("datatypes", "run", "--db", str(db_path))["rule_version"] == "datatypes-v1.0"
    kinds = {p["kind"] for p in run("platforms", "list", "--db", str(db_path), "--kind", "transport")}
    assert kinds == {"transport"}
    assert any(d["data_type_id"] == "pdf" and d["server_count"] == 1 for d in run("datatypes", "list", "--db", str(db_path)))
    assert {r["platform_id"] for r in run("platforms", "for-server", "io.example/doc-conv", "--db", str(db_path))} >= {"sse", "pypi"}
    assert run("datatypes", "for-server", "io.example/mystery", "--db", str(db_path)) == []


# --------------------------------------------------------------------------
# Web / API / UI
# --------------------------------------------------------------------------
class _Web:
    def __init__(self, db_path: Path) -> None:
        self.server = create_server(db_path=db_path, host="127.0.0.1", port=0)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "_Web":
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))

    def status(self, path: str) -> int:
        try:
            urllib.request.urlopen(self.base + path, timeout=5)
        except urllib.error.HTTPError as e:
            return e.code
        return 200


def _classified_db(tmp_path: Path, name: str, n_extra: int = 0) -> Path:
    p = tmp_path / name
    with InventoryDatabase(p) as db:
        _seed(db, n_extra)
        FunctionStore(db).run_classification()
        TaxonomyStore(db).run_classification()
        s = PlatformDataTypeStore(db)
        s.run_platforms()
        s.run_data_types()
    return p


def test_api_endpoints_and_validation(tmp_path: Path) -> None:
    db_path = _classified_db(tmp_path, "api.db", n_extra=5)
    with _Web(db_path) as w:
        plats = w.get("/api/platforms")
        assert {p["kind"] for p in plats} == {"runtime", "transport", "integration"}
        assert [p["platform_id"] for p in w.get("/api/platforms?kind=transport")] and len(w.get("/api/datatypes")) == len(DEFAULT_DATA_TYPES)
        d = w.get("/api/platforms/npm?limit=2&offset=0")
        assert d["total"] == 6 and d["count"] == 2 and d["has_more"] is True
        assert w.get("/api/datatypes/pdf")["results"][0]["registry_id"] == "io.example/doc-conv"
        cls = w.get("/api/servers/io.example%2Fdoc-conv/classification")
        assert {x["platform_id"] for x in cls["platforms"]} >= {"pypi", "sse"}
        assert {x["data_type_id"] for x in cls["data_types"]} == {"pdf", "markdown", "images"}

        assert w.status("/api/platforms/Bad_Slug") == 400
        assert w.status("/api/platforms/nonexistent") == 404
        assert w.status("/api/datatypes/nonexistent") == 404
        assert w.status("/api/platforms/npm?limit=0") == 400
        assert w.status("/api/platforms/npm?limit=101") == 400
        assert w.status("/api/platforms/npm?offset=-1") == 400
        assert w.status("/api/platforms?kind=bogus") == 400
        assert w.status("/api/library?platform=BAD!") == 400
        assert w.status("/api/library?platform=nonexistent") == 404
        assert w.status("/api/library?limit=1000") == 400
        assert w.status("/api/servers/io.example%2Fnope/classification") == 404
        assert w.status("/api/servers/bad%20id/classification") == 400


def test_api_unclassified_database_is_honest(tmp_path: Path) -> None:
    p = tmp_path / "plain.db"
    with InventoryDatabase(p) as db:
        _seed(db)
    with _Web(p) as w:
        assert w.get("/api/platforms") == [] and w.get("/api/datatypes") == []
        assert w.status("/api/platforms/npm") == 404
        assert w.status("/api/library?data_type=pdf") == 404


def test_get_endpoints_never_create_or_modify_tables(tmp_path: Path) -> None:
    """Regression: GET handlers must not create M04 tables or write rows."""
    p = tmp_path / "ro.db"
    with InventoryDatabase(p) as db:
        _seed(db)

    def schema_and_counts() -> tuple:
        with InventoryDatabase(p) as db:
            tables = sorted(r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','index')"))
            return tuple(tables), db.conn.execute("SELECT COUNT(*) FROM servers").fetchone()[0]

    with _Web(p) as w:
        # Server startup applies pre-M04 base/profile schema; snapshot after startup, before any GET.
        before = schema_and_counts()
        assert "platform_types" not in before[0]
        for path in (
            "/api/platforms", "/api/datatypes", "/api/platforms/npm", "/api/datatypes/pdf",
            "/api/library?platform=npm", "/api/library", "/api/servers/io.example%2Fdoc-conv/classification",
        ):
            w.status(path)
    assert schema_and_counts() == before

    # Classified DB: GETs leave every M04 row untouched.
    q = _classified_db(tmp_path, "ro2.db")
    def rows():
        with InventoryDatabase(q) as db:
            return [tuple(r) for t in ("server_platform_assignments", "server_data_type_assignments", "platform_types", "data_types")
                    for r in db.conn.execute(f"SELECT * FROM {t} ORDER BY 1,2,3")]
    snap = rows()
    with _Web(q) as w:
        w.get("/api/library?platform=npm&data_type=json")
        w.get("/api/servers/io.example%2Fdoc-conv/classification")
        w.get("/api/platforms")
    assert rows() == snap

    # Partially initialised DB (only platform tables present): GETs must not create the rest.
    r = _classified_db(tmp_path, "ro3.db")
    with InventoryDatabase(r) as db:
        with db.conn:
            db.conn.execute("DROP TABLE server_data_type_assignments")
            db.conn.execute("DROP TABLE data_types")
    with _Web(r) as w:
        assert w.get("/api/platforms")
        assert w.get("/api/servers/io.example%2Fdoc-conv/classification")["data_types"] == []
        assert w.status("/api/datatypes/pdf") == 404
    with InventoryDatabase(r) as db:
        names = {x[0] for x in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "data_types" not in names and "server_data_type_assignments" not in names


def test_generic_http_not_classified_as_streamable_http(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "http.db") as db:
        db.create_run("r1", api_version="v0.1", base_url="https://example.test", page_limit=10)
        envs = [
            _env("io.example/generic", "Plain thing.",
                 packages=[{"registryType": "npm", "identifier": "g", "version": "1", "transport": {"type": "http"}}],
                 remotes=[{"type": "http", "url": "https://x.test/mcp"}]),
            _env("io.example/explicit", "Plain thing two.",
                 remotes=[{"type": "streamable-http", "url": "https://x.test/mcp"}]),
        ]
        db.commit_page("r1", 1, None, None, [parse_server_envelope(e, api_version="v0.1") for e in envs], [])
        s = PlatformDataTypeStore(db)
        s.run_platforms()
        gen = _ids(s.platforms_for_server("io.example/generic"), "platform_id")
        assert "streamable-http" not in gen and "sse" not in gen and "stdio" not in gen
        assert gen == {"npm"}
        exp = s.platforms_for_server("io.example/explicit")
        assert _ids(exp, "platform_id") == {"streamable-http"}
        assert exp[0]["evidence"] == "remotes_json.type=streamable-http"


def test_combined_filtering_and_or_semantics(tmp_path: Path) -> None:
    db_path = _classified_db(tmp_path, "combo.db")
    with _Web(db_path) as w:
        def rids(q: str) -> set[str]:
            return {r["registry_id"] for r in w.get("/api/library?" + q)["results"]}

        assert rids("platform=npm") == {"io.example/gh-tools"}
        assert rids("platform=npm&data_type=json") == {"io.example/gh-tools"}
        # AND between dimensions: npm servers that are not pdf -> none
        assert rids("platform=npm&data_type=pdf") == set()
        # OR within a dimension
        assert rids("platform=npm,pypi") == {"io.example/gh-tools", "io.example/doc-conv"}
        assert rids("platform=npm&platform=pypi&data_type=pdf,json") == {"io.example/gh-tools", "io.example/doc-conv"}
        # Multiple assignments: doc-conv appears under each of its platforms / data types
        for slug in ("pypi", "oci-docker", "sse", "streamable-http"):
            assert "io.example/doc-conv" in rids(f"platform={slug}")
        # Topic AND Function AND Platform AND Data Type
        fn = {a["function_id"] for a in FunctionStore_for(db_path, "io.example/doc-conv")}
        tx = [a["taxonomy_id"] for a in Taxonomy_for(db_path, "io.example/doc-conv")]
        assert fn and tx
        f1 = sorted(fn)[0]
        assert "io.example/doc-conv" in rids(f"taxonomy={tx[0]}&function={f1}&platform=pypi&data_type=pdf")
        assert rids(f"function={f1}&platform=npm&data_type=pdf") == set()
        # Unresolved server never appears under any filter
        assert "io.example/mystery" not in rids("platform=npm,pypi,oci-docker,stdio&data_type=json,pdf")


def FunctionStore_for(db_path: Path, rid: str):
    with InventoryDatabase(db_path) as db:
        return FunctionStore(db).for_server(rid)


def Taxonomy_for(db_path: Path, rid: str):
    with InventoryDatabase(db_path) as db:
        return TaxonomyStore(db).for_server(rid)


def test_pagination_preserves_filters(tmp_path: Path) -> None:
    db_path = _classified_db(tmp_path, "page.db", n_extra=65)
    with _Web(db_path) as w:
        q = "platform=npm&data_type=sql&limit=30"
        p1 = w.get(f"/api/library?{q}&offset=0")
        p2 = w.get(f"/api/library?{q}&offset=30")
        p3 = w.get(f"/api/library?{q}&offset=60")
        assert p1["total"] == p2["total"] == p3["total"] == 65
        assert (p1["count"], p2["count"], p3["count"]) == (30, 30, 5)
        assert p1["has_more"] and p2["has_more"] and not p3["has_more"]
        seen = [r["registry_id"] for p in (p1, p2, p3) for r in p["results"]]
        assert len(seen) == len(set(seen)) == 65
        # default page size is 30
        assert w.get("/api/library?platform=npm")["limit"] == 30


def test_ui_html_filters_details_and_pagination_wiring() -> None:
    assert 'id="platform-select"' in INDEX_HTML and 'aria-label="Platform"' in INDEX_HTML
    assert 'id="datatype-select"' in INDEX_HTML and 'aria-label="Data Type"' in INDEX_HTML
    assert 'id="fn-select"' in INDEX_HTML and 'id="btn-tax-prev"' in INDEX_HTML and 'id="btn-tax-next"' in INDEX_HTML
    assert "const TAX_LIMIT = 30;" in INDEX_HTML
    # Filters reset pagination
    assert "plSel.onchange = () => { taxOffset = 0;" in INDEX_HTML
    assert "dtSel.onchange = () => { taxOffset = 0;" in INDEX_HTML
    # One combined request carries every filter plus the offset
    for token in ("'/api/library?'", "qp.set('platform', plId)", "qp.set('data_type', dtId)", "qp.set('offset', taxOffset)"):
        assert token in INDEX_HTML
    # Details links reused
    assert "openDetails(item.registry_id)" in INDEX_HTML


def test_web_served_page_contains_dropdowns(tmp_path: Path) -> None:
    db_path = _classified_db(tmp_path, "html.db")
    with _Web(db_path) as w:
        with urllib.request.urlopen(w.base + "/", timeout=5) as r:
            html = r.read().decode("utf-8")
    assert 'id="platform-select"' in html and 'id="datatype-select"' in html
