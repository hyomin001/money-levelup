"""database.py 의 안전장치 테스트 (실제 MongoDB는 건드리지 않고 가짜 컬렉션 사용)."""
import utils.database as db


class FakeCollection:
    def __init__(self):
        self.deleted = []
        self.updated = []
        self.replaced = []

    def delete_one(self, query):
        self.deleted.append(query)

    def update_one(self, query, update, upsert=False):
        self.updated.append((query, update))

    def replace_one(self, query, doc, upsert=False):
        self.replaced.append((query, doc))


def test_delete_doc_calls_delete_one(monkeypatch):
    col = FakeCollection()
    monkeypatch.setattr(db, "_col", lambda name: col)
    assert db.delete_doc("users", "tester_1999") is True
    assert col.deleted == [{"_id": "tester_1999"}]


def test_update_fields_sets_only_given_fields(monkeypatch):
    col = FakeCollection()
    monkeypatch.setattr(db, "_col", lambda name: col)
    assert db.update_fields("users", "u", {"pin_guard": {"fails": 1}}) is True
    query, update = col.updated[0]
    assert query == {"_id": "u"}
    assert update == {"$set": {"pin_guard": {"fails": 1}}}


def test_get_secret_without_secrets_file_uses_env(monkeypatch):
    monkeypatch.setattr(db, "_secrets_files_exist", lambda: False)
    monkeypatch.setenv("MONGO_URI_TEST", "mongodb://example")
    assert db.get_secret("MONGO_URI_TEST", "default") == "mongodb://example"


def test_get_secret_without_file_or_env_returns_default(monkeypatch):
    monkeypatch.setattr(db, "_secrets_files_exist", lambda: False)
    monkeypatch.delenv("NO_SUCH_SECRET", raising=False)
    assert db.get_secret("NO_SUCH_SECRET", "default") == "default"


def test_db_unavailable_without_uri(monkeypatch):
    """MONGO_URI가 없으면 DB 없이 동작해야 한다(앱이 죽지 않아야 함)."""
    monkeypatch.setattr(db, "get_secret", lambda name, default=None: default)
    assert db.db_available() is False
    assert db.load_doc("users", "x", {"d": 1}) == {"d": 1}
    assert db.save_doc("users", "x", {"a": 1}) is False
    assert db.delete_doc("users", "x") is False
    assert db.update_fields("users", "x", {"a": 1}) is False
