"""Local administrative commands; never expose staff provisioning over the public API."""

import argparse
import getpass
import hashlib
import json
import unicodedata
from pathlib import Path

import httpx
from pypdf import PdfReader
from sqlalchemy import delete, select

from app.auth import hash_password
from app.competition import import_dataset
from app.config import get_settings
from app.db import Chunk, Document, SessionLocal, User
from app.knowledge_release import build_and_activate_manifest, rollback_manifest
from app.official_knowledge import import_official_knowledge

ROOT = Path(__file__).resolve().parents[2]
MANUAL_URL = (
    "https://salesforce-knowledge-download.s3.us-west-2.amazonaws.com/000018994/en_US/000018994.pdf"
)


def ingest(catalog_only: bool = False) -> None:
    settings = get_settings()
    path = Path(settings.catalog_path)
    if not path.is_absolute():
        path = ROOT / path
    data = json.loads(path.read_text())
    assert data["product"]["model_number"] == "T2080"
    with SessionLocal.begin() as db:
        for kind, items, url_key in [
            ("manual", data["support"]["downloads"], "download_url"),
            ("article", data["support"]["faqs"], "article_url"),
            ("video", data["support"]["videos"], "video_url"),
        ]:
            for item in items:
                url = item[url_key]
                doc_id = hashlib.sha256(url.encode()).hexdigest()[:24]
                old = db.get(Document, doc_id)
                if not old:
                    old = Document(
                        id=doc_id,
                        title=item["title"],
                        url=url,
                        kind=kind,
                        language=item.get("manual_language", item.get("language", "")),
                        product_numbers=["T2080"],
                        product_category="robovac",
                    )
                    db.add(old)
                else:
                    if "T2080" not in old.product_numbers:
                        old.product_numbers = [*old.product_numbers, "T2080"]
                    if not old.product_category:
                        old.product_category = "robovac"
    if catalog_only:
        print("官方资料目录已导入")
        return
    folder = Path(settings.knowledge_dir)
    folder.mkdir(parents=True, exist_ok=True)
    manual = folder / "s1-pro-zh.pdf"
    if not manual.exists():
        with httpx.stream("GET", MANUAL_URL, timeout=90, follow_redirects=False) as response:
            response.raise_for_status()
            temp = manual.with_suffix(".part")
            with temp.open("wb") as output:
                for block in response.iter_bytes():
                    output.write(block)
            temp.replace(manual)
    sha = hashlib.sha256(manual.read_bytes()).hexdigest()
    with SessionLocal.begin() as db:
        doc_id = hashlib.sha256(MANUAL_URL.encode()).hexdigest()[:24]
        if not db.get(Document, doc_id):
            raise RuntimeError("Official manual is missing from verified source catalog")
        db.get(Document, doc_id).sha256 = sha
        db.execute(delete(Chunk).where(Chunk.document_id == doc_id))
        reader = PdfReader(manual)
        count = 0
        for page_number, page in enumerate(reader.pages, 1):
            text = unicodedata.normalize("NFKC", page.extract_text() or "").strip()
            for offset in range(0, len(text), 1100):
                content = text[offset : offset + 1400]
                if len(content.strip()) < 30:
                    continue
                db.add(
                    Chunk(
                        id=f"{doc_id}:{page_number}:{offset}",
                        document_id=doc_id,
                        page=page_number,
                        content=content,
                    )
                )
                count += 1
        print(
            json.dumps(
                {
                    "manual_sha256": sha,
                    "pages": len(reader.pages),
                    "chunks": count,
                    "catalog_items": sum(
                        len(data["support"][k]) for k in ["downloads", "faqs", "videos"]
                    ),
                },
                ensure_ascii=False,
            )
        )


def import_competition(path_value: str | None = None) -> None:
    path = Path(path_value or get_settings().competition_data_dir)
    if not path.is_absolute():
        path = ROOT / path
    with SessionLocal.begin() as db:
        report = import_dataset(db, path)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def import_eufy_official_knowledge(
    path_value: str | None = None,
    *,
    sync_vectors: bool = True,
) -> None:
    path = Path(path_value or get_settings().official_knowledge_dir)
    if not path.is_absolute():
        path = ROOT / path
    with SessionLocal.begin() as db:
        report = import_official_knowledge(db, path)
    if sync_vectors:
        from app.vector_store import stats, sync_all

        vector_report = sync_all()
        report["vector_sync"] = {**vector_report, **stats()}
    else:
        report["vector_sync"] = {
            "status": "skipped",
            "required_before_semantic_retrieval": True,
        }
    print(json.dumps(report, ensure_ascii=False, indent=2))


def vector_sync() -> None:
    """全量重建向量库 published 集合（清空后按 PG 重写），并打印三集合状态。"""
    from app.vector_store import stats, sync_all

    report = sync_all()
    print(json.dumps({**report, **stats()}, ensure_ascii=False, indent=2))


def release_knowledge(reason: str, actor: str, evaluation_report_id: str | None) -> None:
    with SessionLocal.begin() as db:
        manifest = build_and_activate_manifest(
            db,
            actor=actor,
            reason=reason,
            evaluation_report_id=evaluation_report_id,
        )
        report = {
            "index_version": manifest.index_version,
            "manifest_sha256": manifest.manifest_sha256,
            "documents": len(manifest.document_ids),
            "knowledge": len(manifest.knowledge_ids),
            "sops": len(manifest.sop_ids),
            "evaluation_report_id": manifest.evaluation_report_id,
        }
    print(json.dumps(report, ensure_ascii=False, indent=2))


def rollback_knowledge(manifest_id: str, actor: str) -> None:
    with SessionLocal.begin() as db:
        manifest = rollback_manifest(db, manifest_id=manifest_id, actor=actor)
        report = {
            "index_version": manifest.index_version,
            "manifest_sha256": manifest.manifest_sha256,
            "rolled_back": True,
        }
    print(json.dumps(report, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    staff = sub.add_parser("create-staff")
    staff.add_argument("--email", required=True)
    staff.add_argument("--name", required=True)
    sub.add_parser("ingest").add_argument("--catalog-only", action="store_true")
    competition = sub.add_parser("import-competition")
    competition.add_argument("--path")
    official = sub.add_parser("import-official-knowledge")
    official.add_argument("--path")
    official.add_argument("--skip-vector-sync", action="store_true")
    sub.add_parser("vector-sync")
    release = sub.add_parser("knowledge-release")
    release.add_argument("--reason", required=True)
    release.add_argument("--actor", required=True)
    release.add_argument("--evaluation-report-id")
    rollback = sub.add_parser("knowledge-rollback")
    rollback.add_argument("--manifest-id", required=True)
    rollback.add_argument("--actor", required=True)
    args = parser.parse_args()
    if args.command == "ingest":
        ingest(args.catalog_only)
    elif args.command == "import-competition":
        import_competition(args.path)
    elif args.command == "import-official-knowledge":
        import_eufy_official_knowledge(
            args.path,
            sync_vectors=not args.skip_vector_sync,
        )
    elif args.command == "vector-sync":
        vector_sync()
    elif args.command == "knowledge-release":
        release_knowledge(args.reason, args.actor, args.evaluation_report_id)
    elif args.command == "knowledge-rollback":
        rollback_knowledge(args.manifest_id, args.actor)
    else:
        password = getpass.getpass("工作人员密码（至少 10 位）: ")
        if len(password) < 10 or password != getpass.getpass("再次输入密码: "):
            raise SystemExit("密码过短或两次输入不一致")
        with SessionLocal.begin() as db:
            if db.scalar(select(User).where(User.email == args.email.lower())):
                raise SystemExit("账号已存在")
            db.add(
                User(
                    email=args.email.lower(),
                    name=args.name,
                    password=hash_password(password),
                    role="seller",
                )
            )
        print("工作人员账号已创建")


if __name__ == "__main__":
    main()
