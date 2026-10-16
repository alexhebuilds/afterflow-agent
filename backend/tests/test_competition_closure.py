"""Frozen competition closure contracts that do not claim production quality."""

from types import SimpleNamespace

from sqlalchemy import select

from app.agent.domain import find_sops
from app.agent.graph import normalize_request
from app.agent.schemas import IntentCandidate, Understanding, VisualObservation, VisualRegion
from app.agent.sop_seed import (
    load_competition_sop_manifest,
    seed_competition_sops,
)
from app.agent.understanding import resolve_routes
from app.db import SOP, Document, SessionLocal, User


def test_visual_region_evidence_is_bound_to_attachment():
    parsed = Understanding(
        intents=[IntentCandidate(intent="troubleshoot")],
        symptom="侧刷区域异常",
        visual_observations=[
            VisualObservation(
                observation_type="error_code",
                region_label="App 错误提示",
                description="画面中可见 E4",
                quality="clear",
                visible_text="E4",
                product_number="T2080",
                attachment_index=0,
                region=VisualRegion(
                    x_bps=1000,
                    y_bps=1500,
                    width_bps=6000,
                    height_bps=2500,
                ),
                confidence_bps=9300,
            )
        ],
    )
    normalized = normalize_request(
        parsed,
        source_message_id="message-visual-001",
        content="还是坏的",
        images=[
            SimpleNamespace(
                id="attachment-visual-001",
                sha256="a" * 64,
            )
        ],
    )
    evidence = normalized.visual_evidence[0]
    assert evidence.attachment_ref == "attachment-visual-001"
    assert evidence.observation_id.startswith("visual-")
    assert evidence.region.width_bps == 6000
    assert normalized.facts[-1].evidence_refs == ["attachment-visual-001"]


def test_unauthorized_dealer_route_is_terminal_referral_candidate():
    intent = IntentCandidate(
        intent="after_sales",
        action="replacement",
        request_item_id="request-item-unauthorized",
        route_key="after_sales_replacement",
    )
    decision = resolve_routes(
        [intent],
        country="US",
        order_lookup_status="not_found",
        dealer_authorization="unauthorized",
        available_fields={"product", "country", "seller", "purchase_proof"},
    )[0]
    assert decision.route_id == "unauthorized_dealer_referral"
    assert decision.service_path == "seller_referral"
    assert decision.reason_codes == ["UNAUTHORIZED_DEALER_REFERRED"]


def test_competition_sop_manifest_requires_two_staff_and_is_idempotent():
    manifest, manifest_sha256 = load_competition_sop_manifest()
    creator = User(
        id="competition-sop-creator",
        email="competition-sop-creator@test.invalid",
        name="Competition SOP Creator",
        password="not-used",
        role="seller",
    )
    reviewer = User(
        id="competition-sop-reviewer",
        email="competition-sop-reviewer@test.invalid",
        name="Competition SOP Reviewer",
        password="not-used",
        role="seller",
    )
    with SessionLocal.begin() as db:
        db.add_all([creator, reviewer])
        source_products = {
            source_id: item.product
            for item in manifest.sops
            for source_id in item.source_ids
        }
        db.add_all(
            [
                Document(
                    id=source_id,
                    title=f"Competition source {source_id}",
                    url=f"competition://fixture/{source_id}",
                    kind="competition_qa",
                    language="en",
                    sha256="a" * 64,
                    product_numbers=[product],
                    visibility="public",
                )
                for source_id, product in source_products.items()
            ]
        )
    with SessionLocal.begin() as db:
        first = seed_competition_sops(db, creator.id, reviewer.id)
    with SessionLocal.begin() as db:
        second = seed_competition_sops(db, creator.id, reviewer.id)
        rows = list(db.scalars(select(SOP).order_by(SOP.id)))
        colloquial_matches = find_sops(
            db,
            "T2080",
            "扫地机器人 S1 Pro 充不上电，指示灯闪烁",
        )
    assert first["created"] == len(manifest.sops)
    assert second["existing"] == len(manifest.sops)
    assert first["manifest_sha256"] == manifest_sha256
    assert all(row.state == "published" for row in rows)
    assert all(row.published_by != row.reviewed_by for row in rows)
    assert [item.id for item in colloquial_matches] == [
        "competition-sop-t2080-charge-v1"
    ]
