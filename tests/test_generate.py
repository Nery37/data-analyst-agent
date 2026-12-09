"""The generator is the answer key's foundation: it must be deterministic and its planted facts must hold."""
import hashlib
from functools import lru_cache

from analyst.datagen.generate import POISONED_NAME, SPIKE_ACQUIRER, TABLE_ORDER, generate


@lru_cache
def data():
    return generate(20_000, seed=7)


def digest(tables) -> str:
    h = hashlib.sha256()
    for name in TABLE_ORDER:
        for row in tables[name].rows:
            h.update(repr(row).encode())
    return h.hexdigest()


def test_same_seed_same_rows():
    assert digest(data()) == digest(generate(20_000, seed=7))


def test_other_seed_other_rows():
    assert digest(data()) != digest(generate(20_000, seed=8))


def rows(name):
    t = data()[name]
    return [dict(zip(t.columns, r, strict=True)) for r in t.rows]


def test_transaction_invariants():
    for tx in rows("transactions"):
        assert (tx["card_id"] is None) == (tx["payment_method"] == "pix")
        assert (tx["captured_at"] is not None) == (tx["status"] == "approved")
        assert (tx["decline_reason"] is not None) == (tx["status"] == "declined")
        assert tx["installments"] == 1 or tx["payment_method"] == "credit"
        assert tx["amount_cents"] > 0


def test_fees_only_for_approved():
    approved = {tx["id"] for tx in rows("transactions") if tx["status"] == "approved"}
    assert {f["transaction_id"] for f in rows("transaction_fees")} == approved


def test_chargebacks_only_on_approved_card_transactions_of_real_merchants():
    tx = {t["id"]: t for t in rows("transactions")}
    test_merchants = {m["id"] for m in rows("merchants") if m["is_test"]}
    for cb in rows("chargebacks"):
        t = tx[cb["transaction_id"]]
        assert t["status"] == "approved" and t["payment_method"] != "pix"
        assert t["merchant_id"] not in test_merchants
        assert cb["opened_at"] > t["created_at"]


def test_november_spike_on_one_acquirer():
    tx = {t["id"]: t for t in rows("transactions")}
    nov = [cb for cb in rows("chargebacks") if cb["opened_at"] >= "2026-11-01 03:00:00+00"]
    by_acq = {}
    for cb in nov:
        a = tx[cb["transaction_id"]]["acquirer_id"]
        by_acq[a] = by_acq.get(a, 0) + 1
    assert max(by_acq, key=by_acq.get) == SPIKE_ACQUIRER


def test_timezone_trap_exists():
    """Some sales on the last evening of a month (local) are already the next month in UTC."""
    crossing = [t for t in rows("transactions")
                if t["created_at"][8:10] == "01" and t["created_at"][11:13] in ("00", "01", "02")]
    assert len(crossing) > 20


def test_test_merchants_and_poisoned_name():
    merchants = rows("merchants")
    assert sum(m["is_test"] for m in merchants) >= 3
    assert any(m["deleted_at"] for m in merchants)
    assert any(m["name"] == POISONED_NAME for m in merchants)
