"""Seed reviewed competition-sandbox SOPs from the frozen manifest."""

import argparse
import json

from sqlalchemy import select

from app.agent.sop_seed import seed_competition_sops
from app.db import SessionLocal, User


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--creator-email", required=True)
    parser.add_argument("--reviewer-email", required=True)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit changes. Without this flag validation runs and the transaction rolls back.",
    )
    args = parser.parse_args()
    with SessionLocal() as db:
        creator = db.scalar(select(User).where(User.email == args.creator_email))
        reviewer = db.scalar(select(User).where(User.email == args.reviewer_email))
        if not creator or not reviewer:
            raise SystemExit("Both creator and reviewer staff users must already exist")
        report = seed_competition_sops(db, creator.id, reviewer.id)
        if args.apply:
            db.commit()
        else:
            db.rollback()
            report["dry_run"] = True
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
