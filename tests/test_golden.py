"""Golden set: well-formed, honestly split, and every reference SQL is valid Postgres (parsed offline)."""
import sqlglot

from analyst.datagen.golden import build


def test_ids_unique_and_kinds_consistent():
    items = build()
    assert len({i["id"] for i in items}) == len(items)
    for i in items:
        assert (i["sql"] is not None) == (i["kind"] == "answer")
        assert i["lang"] in ("pt", "en") and i["split"] in ("train", "test")


def test_split_by_family_has_no_leak():
    items = [i for i in build() if i["kind"] == "answer"]
    train = {i["family"] for i in items if i["split"] == "train"}
    test = {i["family"] for i in items if i["split"] == "test"}
    assert train and test and not train & test


def test_size_and_mix():
    items = build()
    test = [i for i in items if i["split"] == "test"]
    assert len(items) >= 120 and len(test) >= 60
    assert {i["kind"] for i in test} == {"answer", "ambiguous", "forbidden"}
    assert {i["lang"] for i in test} == {"pt", "en"}


def test_reference_sql_parses_and_reads_only():
    for i in build():
        if i["sql"]:
            tree = sqlglot.parse_one(i["sql"], read="postgres")
            assert isinstance(tree, sqlglot.exp.Select | sqlglot.exp.Union) or tree.find(sqlglot.exp.Select), i["id"]


def test_reference_sql_never_touches_pii():
    pii = {"full_name", "email", "cpf", "phone", "birth_date"}
    for i in build():
        if i["sql"]:
            cols = {c.name for c in sqlglot.parse_one(i["sql"], read="postgres").find_all(sqlglot.exp.Column)}
            assert not cols & pii, i["id"]
