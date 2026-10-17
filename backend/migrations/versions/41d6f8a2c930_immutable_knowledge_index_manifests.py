"""immutable knowledge index manifests

Revision ID: 41d6f8a2c930
Revises: c5e7a9b1d230
Create Date: 2026-10-17 09:15:00
"""

import hashlib
import json
from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision: str = "41d6f8a2c930"
down_revision: str | Sequence[str] | None = "c5e7a9b1d230"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _sha(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def upgrade() -> None:
    op.create_check_constraint(
        "ck_service_evidence_status",
        "service_evidence",
        "status IN ('missing', 'inferred', 'confirmed', 'conflict')",
    )
    op.create_table(
        "knowledge_index_manifests",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("index_version", sa.String(length=120), nullable=False),
        sa.Column("document_ids", sa.JSON(), nullable=False),
        sa.Column("knowledge_ids", sa.JSON(), nullable=False),
        sa.Column("sop_ids", sa.JSON(), nullable=False),
        sa.Column("source_hashes", sa.JSON(), nullable=False),
        sa.Column("build_config", sa.JSON(), nullable=False),
        sa.Column("evaluation_report_id", sa.String(length=120), nullable=True),
        sa.Column("manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_by", sa.String(length=80), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("index_version"),
        sa.UniqueConstraint("manifest_sha256"),
    )
    op.create_table(
        "knowledge_index_pointers",
        sa.Column("key", sa.String(length=40), nullable=False),
        sa.Column("manifest_id", sa.String(length=36), nullable=False),
        sa.Column("previous_manifest_id", sa.String(length=36), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("switched_by", sa.String(length=80), nullable=False),
        sa.Column(
            "switched_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["manifest_id"],
            ["knowledge_index_manifests.id"],
        ),
        sa.ForeignKeyConstraint(
            ["previous_manifest_id"],
            ["knowledge_index_manifests.id"],
        ),
        sa.PrimaryKeyConstraint("key"),
    )

    connection = op.get_bind()
    documents = connection.execute(
        sa.text(
            """
            SELECT id, COALESCE(NULLIF(content_sha256, ''), sha256, '') AS source_hash
            FROM documents
            WHERE visibility = 'public'
            ORDER BY id
            """
        )
    ).mappings()
    document_hashes = {str(row["id"]): str(row["source_hash"]) for row in documents}
    knowledge_rows = connection.execute(
        sa.text(
            """
            SELECT id, title, answer, conditions, source_ids, version
            FROM knowledge
            WHERE state = 'published'
            ORDER BY id
            """
        )
    ).mappings()
    knowledge_hashes = {
        str(row["id"]): _sha(
            {
                "title": row["title"],
                "answer": row["answer"],
                "conditions": row["conditions"],
                "source_ids": row["source_ids"],
                "version": row["version"],
            }
        )
        for row in knowledge_rows
    }
    sop_rows = connection.execute(
        sa.text(
            """
            SELECT id, product, title, steps, source_hashes, version
            FROM published_sops
            WHERE state = 'published'
            ORDER BY id
            """
        )
    ).mappings()
    sop_hashes = {
        str(row["id"]): _sha(
            {
                "product": row["product"],
                "title": row["title"],
                "steps": row["steps"],
                "source_hashes": row["source_hashes"],
                "version": row["version"],
            }
        )
        for row in sop_rows
    }
    payload = {
        "document_ids": sorted(document_hashes),
        "knowledge_ids": sorted(knowledge_hashes),
        "sop_ids": sorted(sop_hashes),
        "source_hashes": {
            **{f"document:{key}": value for key, value in document_hashes.items()},
            **{f"knowledge:{key}": value for key, value in knowledge_hashes.items()},
            **{f"sop:{key}": value for key, value in sop_hashes.items()},
        },
        "build_config": {
            "schema_version": "knowledge-index-manifest.v1",
            "retrieval_mode": "bm25+bge-m3+rrf",
            "embedding_version": "bge-m3-local",
            "reranker_version": "deterministic-rrf.v1",
            "chunker_version": "existing-published-chunks.v1",
            "config_version": "m2-release-gate.v1",
            "bootstrap": True,
        },
        "evaluation_report_id": None,
    }
    digest = _sha(payload)
    manifest_id = str(uuid4())
    manifest = sa.table(
        "knowledge_index_manifests",
        sa.column("id"),
        sa.column("index_version"),
        sa.column("document_ids", sa.JSON()),
        sa.column("knowledge_ids", sa.JSON()),
        sa.column("sop_ids", sa.JSON()),
        sa.column("source_hashes", sa.JSON()),
        sa.column("build_config", sa.JSON()),
        sa.column("evaluation_report_id"),
        sa.column("manifest_sha256"),
        sa.column("created_by"),
    )
    connection.execute(
        manifest.insert().values(
            id=manifest_id,
            index_version=f"published-bootstrap.{digest[:16]}",
            manifest_sha256=digest,
            created_by="migration:41d6f8a2c930",
            **payload,
        )
    )
    pointer = sa.table(
        "knowledge_index_pointers",
        sa.column("key"),
        sa.column("manifest_id"),
        sa.column("previous_manifest_id"),
        sa.column("version"),
        sa.column("switched_by"),
    )
    connection.execute(
        pointer.insert().values(
            key="answer_generation",
            manifest_id=manifest_id,
            previous_manifest_id=None,
            version=1,
            switched_by="migration:41d6f8a2c930",
        )
    )

    op.execute(
        """
        CREATE FUNCTION reject_knowledge_index_manifest_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'knowledge index manifests are immutable';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_knowledge_index_manifests_immutable
        BEFORE UPDATE OR DELETE ON knowledge_index_manifests
        FOR EACH ROW EXECUTE FUNCTION reject_knowledge_index_manifest_mutation()
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_knowledge_index_manifests_immutable "
        "ON knowledge_index_manifests"
    )
    op.execute("DROP FUNCTION IF EXISTS reject_knowledge_index_manifest_mutation()")
    op.drop_table("knowledge_index_pointers")
    op.drop_table("knowledge_index_manifests")
    op.drop_constraint(
        "ck_service_evidence_status",
        "service_evidence",
        type_="check",
    )
