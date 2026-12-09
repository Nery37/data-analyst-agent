"""Execution-accuracy comparison: the policy written in analyst/compare.py, pinned down."""
import datetime as dt
from decimal import Decimal

from analyst.compare import results_match


def test_scalar_with_rounding_tolerance():
    assert results_match([(Decimal("0.063612"),)], [(Decimal("0.0636"),)])


def test_cents_vs_reais_is_wrong():
    assert not results_match([(327824900,)], [(Decimal("3278249.00"),)])


def test_row_order_ignored_and_extra_columns_allowed():
    gold = [("Vertice", 0.0636), ("Aurora", 0.0056)]
    pred = [(1, "aurora", 0.0056), (3, "VERTICE", 0.0636)]
    assert results_match(pred, gold)


def test_pairs_must_match_not_just_columns():
    gold = [("A", 1.0, 10.0), ("B", 2.0, 20.0)]
    pred = [("A", 1.0, 20.0), ("B", 2.0, 10.0)]
    assert not results_match(pred, gold)


def test_row_count_must_match():
    assert not results_match([("a", 1.0)], [("a", 1.0), ("b", 2.0)])


def test_dates_compare_by_iso_date():
    assert results_match([(dt.date(2026, 10, 3), 5.0)], [(dt.datetime(2026, 10, 3, 0, 0), 5.0)])


def test_boolean_label_columns_are_optional():
    assert results_match([("weekend", 80.0), ("weekday", 70.0)], [(True, 80.0), (False, 70.0)])


def test_null_answer_is_wrong():
    assert not results_match([(None,)], [(Decimal("10.5"),)])
