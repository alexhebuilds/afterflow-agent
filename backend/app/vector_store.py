"""向量库控制模块：Chroma 三集合架构 + 本地 bge-m3 嵌入，负责知识向量的增删查改。

集合职责（对齐《知识库与数据处理方案》6.1）：
- knowledge_published  已发布知识，线上检索唯一入口
- knowledge_candidate  未审核候选，仅治理后台使用
- knowledge_archive    失效和回滚版本，审计只读

硬边界：query() 只检索 published，在线检索禁止跨越候选索引。
数据流：PG documents/chunks 为唯一事实来源，向量化后写入向量库；
中英文统一走 bge-m3（同一向量空间，跨语言可召回）；产品过滤在
Python 侧后置完成（Chroma metadata 不支持列表值）。
"""

import threading
from pathlib import Path
from typing import Literal

import chromadb
from chromadb.config import Settings as ChromaSettings
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import Chunk, Document, SessionLocal
from app.knowledge import product_numbers as resolve_product_numbers

BACKEND_ROOT = Path(__file__).resolve().parents[1]
EMBEDDING_DIM = 1024
VECTOR_SYNC_WRITE_BATCH = 512
CollectionRole = Literal["published", "candidate", "archive"]
COLLECTION_NAMES: dict[CollectionRole, str] = {
    "published": "knowledge_published",
    "candidate": "knowledge_candidate",
    "archive": "knowledge_archive",
}

_client: chromadb.api.ClientAPI | None = None
_client_lock = threading.Lock()
_embedder = None
_embedder_lock = threading.Lock()


def _resolve(path_value: str) -> Path:
    path = Path(path_value)
    return path if path.is_absolute() else BACKEND_ROOT / path


def get_client() -> chromadb.api.ClientAPI:
    """单例 Chroma 客户端（关闭遥测，路径来自配置）。"""
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                directory = _resolve(get_settings().vector_store_dir)
                directory.mkdir(parents=True, exist_ok=True)
                _client = chromadb.PersistentClient(
                    path=str(directory),
                    settings=ChromaSettings(anonymized_telemetry=False),
                )
    return _client


def get_collection(role: CollectionRole = "published") -> chromadb.api.Collection:
    """按角色获取集合（cosine 空间，bge-m3 输出已归一化）。"""
    if role not in COLLECTION_NAMES:
        raise ValueError(f"unknown collection role: {role}")
    return get_client().get_or_create_collection(
        name=COLLECTION_NAMES[role],
        metadata={"hnsw:space": "cosine", "dimension": EMBEDDING_DIM},
    )


def _get_embedder():
    """懒加载本地 bge-m3；GPU 不可用时回退 CPU。"""
    global _embedder
    if _embedder is None:
        with _embedder_lock:
            if _embedder is None:
                from sentence_transformers import SentenceTransformer

                settings = get_settings()
                model_path = _resolve(settings.embedding_model_path)
                try:
                    _embedder = SentenceTransformer(
                        str(model_path),
                        device=settings.embedding_device,
                        local_files_only=True,
                    )
                except RuntimeError:
                    _embedder = SentenceTransformer(
                        str(model_path), device="cpu", local_files_only=True
                    )
    return _embedder


def _encode(texts: list[str]) -> list[list[float]]:
    """批量编码并归一化，与 cosine 空间配套。"""
    settings = get_settings()
    vectors = _get_embedder().encode(
        texts,
        batch_size=settings.embedding_batch_size,
        normalize_embeddings=True,
        show_progress_bar=False,
    )
    return [v.tolist() for v in vectors]


def _to_metadata(document: Document, chunk: Chunk) -> dict:
    """Chroma metadata 仅支持标量，产品号列表转逗号分隔字符串。"""
    return {
        "document_id": document.id,
        "page": chunk.page,
        "title": document.title,
        "url": document.url,
        "kind": document.kind,
        "source_layer": document.source_layer,
        "source_record_id": document.source_record_id or "",
        "knowledge_type": document.knowledge_type or "",
        "dataset_sha256": document.dataset_sha256 or "",
        "language": document.language or "",
        "sha256": document.sha256 or "",
        "content_sha256": document.content_sha256 or "",
        "product_category": document.product_category or "",
        "product_ids": ",".join(sorted(document.product_ids or [])),
        "product_numbers": ",".join(sorted(document.product_numbers or [])),
        "visibility": document.visibility,
    }


def _row_url(metadata: dict) -> str:
    """与 knowledge.py 保持一致的可定位链接。"""
    if metadata.get("kind") == "competition_qa":
        return f"{metadata['url']}#row={metadata.get('page')}"
    if metadata.get("kind") == "official_article":
        return str(metadata["url"])
    return f"{metadata['url']}#page={metadata.get('page')}"


def _assert_dimension(role: CollectionRole) -> None:
    """防止不同维度向量混入同一集合（换嵌入模型必须先重建）。"""
    collection = get_collection(role)
    if collection.count() == 0:
        return
    stored = collection.get(limit=1, include=["embeddings"])
    dim = len(stored["embeddings"][0])
    if dim != EMBEDDING_DIM:
        raise RuntimeError(
            f"集合 {COLLECTION_NAMES[role]} 现有向量维度 {dim} 与当前嵌入模型维度 "
            f"{EMBEDDING_DIM} 不一致；请先 vector-sync 全量重建（会清空旧向量）"
        )


# ---------------- 增 / 改 ----------------


def upsert_document(db: Session, document_id: str, role: CollectionRole = "published") -> int:
    """把 PG 中单个文档的全部分块向量化写入指定集合（幂等覆盖，增改共用）。"""
    document = db.get(Document, document_id)
    if document is None:
        raise ValueError(f"document not found: {document_id}")
    chunks = list(
        db.scalars(select(Chunk).where(Chunk.document_id == document_id).order_by(Chunk.id))
    )
    if not chunks:
        return 0
    _assert_dimension(role)
    get_collection(role).upsert(
        ids=[c.id for c in chunks],
        embeddings=_encode([c.content for c in chunks]),
        documents=[c.content for c in chunks],
        metadatas=[_to_metadata(document, c) for c in chunks],
    )
    return len(chunks)


def sync_all() -> dict:
    """全量重建 published 集合：清空后按 PG 重写，并同步清理 candidate/archive 孤儿。

    换嵌入模型或数据集版本变更后执行；旧的 512 维等异构向量会被整体替换。
    数据库快照先物化并关闭会话，避免 GPU 编码期间持有长事务。
    """
    with SessionLocal() as db:
        document_ids = sorted(
            db.scalars(select(Document.id).where(Document.visibility == "public"))
        )
        rows = [
            {
                "id": chunk.id,
                "content": chunk.content,
                "metadata": _to_metadata(document, chunk),
            }
            for chunk, document in db.execute(
                select(Chunk, Document)
                .join(Document)
                .where(Document.visibility == "public")
                .order_by(Chunk.id)
            )
        ]

    encoded_batches = []
    for offset in range(0, len(rows), VECTOR_SYNC_WRITE_BATCH):
        batch = rows[offset : offset + VECTOR_SYNC_WRITE_BATCH]
        encoded_batches.append(
            {
                "ids": [item["id"] for item in batch],
                "embeddings": _encode([item["content"] for item in batch]),
                "documents": [item["content"] for item in batch],
                "metadatas": [item["metadata"] for item in batch],
            }
        )

    clear("published")
    collection = get_collection("published")
    for batch in encoded_batches:
        collection.upsert(**batch)

    stale_removed = 0
    document_id_set = set(document_ids)
    for role in ("candidate", "archive"):
        collection = get_collection(role)  # type: ignore[arg-type]
        if collection.count() == 0:
            continue
        stored = collection.get(include=["metadatas"])
        stale = {
            chunk_id
            for chunk_id, metadata in zip(stored["ids"], stored["metadatas"], strict=True)
            if metadata.get("document_id") not in document_id_set
        }
        if stale:
            collection.delete(ids=list(stale))
            stale_removed += len(stale)
    return {
        "documents": len(document_ids),
        "chunks_indexed": len(rows),
        "write_batches": (len(rows) + VECTOR_SYNC_WRITE_BATCH - 1) // VECTOR_SYNC_WRITE_BATCH,
        "stale_removed": stale_removed,
    }


# ---------------- 删 ----------------


def delete_document(document_id: str, role: CollectionRole = "published") -> int:
    """按文档删除全部向量（PG 侧删除文档后必须调用，避免脏召回）。"""
    collection = get_collection(role)
    before = collection.count()
    collection.delete(where={"document_id": document_id})
    return before - collection.count()


def delete_chunks(chunk_ids: list[str], role: CollectionRole = "published") -> None:
    """按分块 ID 删除（内容更新前局部失效用）。"""
    if chunk_ids:
        get_collection(role).delete(ids=chunk_ids)


# ---------------- 查（仅 published） ----------------


def query(text: str, limit: int = 5, product: str = "", category: str = "") -> list[dict]:
    """语义检索：只查 knowledge_published，禁止跨候选索引。

    中英文统一编码；product 传入产品名或 PN，category 传入产品类别（robovac/
    breast_pump/security），均在 Python 侧后置过滤（Chroma metadata 不支持列表值）。
    返回行结构与 knowledge.retrieve 对齐，额外带 score（cosine 相似度）。
    """
    requested = resolve_product_numbers(product)
    category_key = category.strip().casefold()
    n_results = limit * 6
    result = get_collection("published").query(
        query_embeddings=_encode([text]),
        n_results=max(n_results, 1),
        include=["metadatas", "documents", "distances"],
    )
    rows = []
    seen_documents: set[str] = set()
    for chunk_id, metadata, content, distance in zip(
        result["ids"][0],
        result["metadatas"][0],
        result["documents"][0],
        result["distances"][0],
        strict=True,
    ):
        stored_products = {p for p in metadata.get("product_numbers", "").split(",") if p}
        stored_category = (metadata.get("product_category") or "").casefold()
        if requested and not requested.intersection(stored_products):
            continue
        if category_key and stored_category and stored_category != category_key:
            continue
        document_id = str(metadata["document_id"])
        if document_id in seen_documents:
            continue
        seen_documents.add(document_id)
        rows.append(
            {
                "id": chunk_id,
                "document_id": document_id,
                "title": metadata.get("title", ""),
                "kind": metadata.get("kind", ""),
                "source_layer": metadata.get("source_layer", ""),
                "source_record_id": metadata.get("source_record_id", ""),
                "knowledge_type": metadata.get("knowledge_type", ""),
                "dataset_sha256": metadata.get("dataset_sha256", ""),
                "url": _row_url(metadata),
                "page": metadata.get("page"),
                "content": content,
                "sha256": metadata.get("sha256", ""),
                "content_sha256": metadata.get("content_sha256", ""),
                "product_category": metadata.get("product_category", ""),
                "product_ids": [
                    value for value in metadata.get("product_ids", "").split(",") if value
                ],
                "product_numbers": sorted(stored_products),
                "score": round(1.0 - distance, 4),
            }
        )
        if len(rows) >= limit:
            break
    return rows


# ---------------- 集合间流转（治理操作） ----------------


def move_document(document_id: str, from_role: CollectionRole, to_role: CollectionRole) -> int:
    """把文档向量从一个集合移动到另一个（候选发布、失效入档），不重新编码。"""
    source = get_collection(from_role)
    stored = source.get(
        where={"document_id": document_id},
        include=["embeddings", "documents", "metadatas"],
    )
    if not stored["ids"]:
        return 0
    _assert_dimension(to_role)
    get_collection(to_role).upsert(
        ids=list(stored["ids"]),
        embeddings=[e for e in stored["embeddings"]],
        documents=list(stored["documents"]),
        metadatas=list(stored["metadatas"]),
    )
    source.delete(ids=list(stored["ids"]))
    return len(stored["ids"])


# ---------------- 运维 ----------------


def clear(role: CollectionRole) -> None:
    """清空指定集合并按当前配置重建（全量重建入口）。"""
    client = get_client()
    try:
        client.delete_collection(COLLECTION_NAMES[role])
    except chromadb.errors.NotFoundError:
        pass
    get_collection(role)


def stats() -> dict:
    """三集合数量与嵌入模型状态。"""
    import torch

    settings = get_settings()
    return {
        "collections": {role: get_collection(role).count() for role in COLLECTION_NAMES},
        "embedding_model": str(_resolve(settings.embedding_model_path)),
        "embedding_dim": EMBEDDING_DIM,
        "embedding_device": _get_embedder_device(),
        "gpu_available": torch.cuda.is_available(),
        "store_dir": str(_resolve(settings.vector_store_dir)),
    }


def _get_embedder_device() -> str:
    try:
        return _get_embedder().device.type
    except Exception:
        return get_settings().embedding_device
