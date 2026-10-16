PYTHON := python3.12
VENV := backend/.venv

.PHONY: setup migrate ingest prepare-competition-data import-competition-data \
	import-official-knowledge \
	backend frontend test test-ui check \
	refresh-eufy-data refresh-eufy-full-data postprocess-eufy-full-data \
	refresh-eufy-product-images validate-eufy-full-data test-eufy-data \
	evaluate-competition-demo

setup:
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/pip install -e 'backend[dev]'
	npm --prefix frontend install

backend:
	cd backend && .venv/bin/uvicorn app.main:app --reload

migrate:
	cd backend && .venv/bin/alembic upgrade head

ingest:
	cd backend && .venv/bin/python -m app.manage ingest

prepare-competition-data:
	$(VENV)/bin/python scripts/prepare_competition_data.py

import-competition-data: migrate prepare-competition-data
	cd backend && .venv/bin/python -m app.manage import-competition

import-official-knowledge: migrate
	cd backend && .venv/bin/python -m app.manage import-official-knowledge

frontend:
	npm --prefix frontend run dev

test:
	cd backend && .venv/bin/pytest
	npm --prefix frontend test

test-ui:
	npm --prefix frontend run test:e2e

check:
	cd backend && .venv/bin/ruff check app tests migrations scripts
	$(VENV)/bin/ruff check scripts
	cd backend && .venv/bin/alembic check
	cd backend && .venv/bin/python scripts/export_contracts.py --check
	npm --prefix frontend run typecheck
	npm --prefix frontend run build

contracts:
	cd backend && .venv/bin/python scripts/export_contracts.py

evaluate-agent:
	cd backend && .venv/bin/python scripts/evaluate_agent.py --mode baseline

evaluate-competition-demo:
	cd backend && .venv/bin/python scripts/evaluate_competition_demo.py --mode run

refresh-eufy-data:
	$(PYTHON) scripts/scrape_eufy_service.py

refresh-eufy-full-data:
	$(VENV)/bin/python scripts/scrape_eufy_full_catalog.py \
		--include-article-content \
		--article-scope linked

postprocess-eufy-full-data:
	$(VENV)/bin/python scripts/scrape_eufy_full_catalog.py --postprocess-only

refresh-eufy-product-images:
	$(VENV)/bin/python scripts/scrape_eufy_full_catalog.py --product-images-only

validate-eufy-full-data:
	$(VENV)/bin/python scripts/validate_eufy_full_catalog.py

test-eufy-data:
	$(VENV)/bin/python -m unittest discover -s scripts/tests -p 'test_*.py'
	$(MAKE) validate-eufy-full-data
