import pytest

from app import vector_store
from app.db import Chunk, Document, SessionLocal


class FakeCollection:
    def __init__(self, events):
        self.upserts = []
        self.events = events

    def count(self):
        return 0

    def upsert(self, **payload):
        self.events.append("upsert")
        self.upserts.append(payload)


def test_sync_all_batches_only_public_chunks(monkeypatch):
    with SessionLocal.begin() as db:
        db.add_all(
            [
                Document(
                    id="public-a",
                    title="Public A",
                    url="https://example.test/a",
                    kind="official_article",
                    source_layer="official",
                    language="en",
                    visibility="public",
                ),
                Document(
                    id="public-b",
                    title="Public B",
                    url="https://example.test/b",
                    kind="competition_qa",
                    source_layer="competition",
                    language="en",
                    visibility="public",
                ),
                Document(
                    id="shadow-c",
                    title="Shadow C",
                    url="https://example.test/c",
                    kind="official_article",
                    source_layer="official",
                    language="en",
                    visibility="duplicate_shadow",
                ),
            ]
        )
        db.flush()
        db.add_all(
            [
                Chunk(id="public-a:1", document_id="public-a", page=1, content="A one"),
                Chunk(id="public-a:2", document_id="public-a", page=2, content="A two"),
                Chunk(id="public-b:1", document_id="public-b", page=1, content="B one"),
                Chunk(id="shadow-c:1", document_id="shadow-c", page=1, content="C one"),
            ]
        )

    events = []
    collection = FakeCollection(events)
    monkeypatch.setattr(vector_store, "VECTOR_SYNC_WRITE_BATCH", 2)
    monkeypatch.setattr(vector_store, "clear", lambda _role: events.append("clear"))
    monkeypatch.setattr(vector_store, "get_collection", lambda _role="published": collection)

    def encode(values):
        events.append("encode")
        return [
            [float(index)] * vector_store.EMBEDDING_DIM
            for index, _ in enumerate(values)
        ]

    monkeypatch.setattr(
        vector_store,
        "_encode",
        encode,
    )

    report = vector_store.sync_all()

    assert report == {
        "documents": 2,
        "chunks_indexed": 3,
        "write_batches": 2,
        "stale_removed": 0,
    }
    assert events[:3] == ["encode", "encode", "clear"]
    assert [chunk_id for call in collection.upserts for chunk_id in call["ids"]] == [
        "public-a:1",
        "public-a:2",
        "public-b:1",
    ]


def test_sync_all_preserves_published_collection_when_encoding_fails(monkeypatch):
    with SessionLocal.begin() as db:
        db.add(
            Document(
                id="public-a",
                title="Public A",
                url="https://example.test/a",
                kind="official_article",
                source_layer="official",
                language="en",
                visibility="public",
            )
        )
        db.flush()
        db.add_all(
            [
                Chunk(id="public-a:1", document_id="public-a", page=1, content="A one"),
                Chunk(id="public-a:2", document_id="public-a", page=2, content="A two"),
            ]
        )

    events = []
    collection = FakeCollection(events)
    monkeypatch.setattr(vector_store, "VECTOR_SYNC_WRITE_BATCH", 1)
    monkeypatch.setattr(vector_store, "clear", lambda _role: events.append("clear"))
    monkeypatch.setattr(vector_store, "get_collection", lambda _role="published": collection)

    calls = 0

    def fail_second_batch(values):
        nonlocal calls
        calls += 1
        events.append("encode")
        if calls == 2:
            raise RuntimeError("encoding failed")
        return [[0.0] * vector_store.EMBEDDING_DIM for _ in values]

    monkeypatch.setattr(vector_store, "_encode", fail_second_batch)

    with pytest.raises(RuntimeError, match="encoding failed"):
        vector_store.sync_all()

    assert events == ["encode", "encode"]
    assert collection.upserts == []
