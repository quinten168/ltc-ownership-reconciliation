"""The daily job reads and proposes; it can never write to the CRM."""
import ast
import pathlib

import pytest

from reconciler import pipeline, store
from reconciler.scraper import Location
from test_matcher import acct

SRC = pathlib.Path(__file__).parent.parent / "src" / "reconciler"


class ReadOnlyCRM:
    def dump(self):
        return {"accounts": [acct("a", name="Old Name")], "contacts": []}

    def __getattr__(self, name):  # any write method (create_*, update_*) is a failure
        raise AssertionError(f"daily job called CRMClient.{name}")


def test_pipeline_runs_without_touching_write_methods(monkeypatch):
    site = Location(slug="x", url="u", name="Bellhaven of X", address="1 Main St", city="X", state="OH", zip="11111",
                    care_offerings=["Assisted Living"], administrator="Pat Admin", phone="", sources=[])
    monkeypatch.setattr(pipeline, "CRMClient", ReadOnlyCRM)
    monkeypatch.setattr(pipeline, "scrape", lambda: [site])
    conn = store.connect(":memory:")
    _, counts = pipeline.refresh(conn)
    assert counts["new"] >= 1
    assert conn.execute("SELECT COUNT(*) FROM write_log").fetchone()[0] == 0


@pytest.mark.parametrize("module", ["pipeline", "scraper", "matcher", "store", "preview", "crm_client"])
def test_only_the_review_app_imports_the_applier(module):
    tree = ast.parse((SRC / f"{module}.py").read_text())
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    names |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert not any("applier" in name for name in names)
