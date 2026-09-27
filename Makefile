PYTHON := python3.12
VENV := backend/.venv

.PHONY: setup migrate ingest backend frontend test test-ui check \
	refresh-eufy-data refresh-eufy-full-data postprocess-eufy-full-data \
	validate-eufy-full-data test-eufy-data build-eufy-frontend-catalog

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

frontend:
	npm --prefix frontend run dev

test:
	cd backend && .venv/bin/pytest
	npm --prefix frontend test

test-ui:
	npm --prefix frontend run test:e2e

check:
	cd backend && .venv/bin/ruff check app tests migrations
	$(VENV)/bin/ruff check scripts
	cd backend && .venv/bin/alembic check
	npm --prefix frontend run typecheck
	npm --prefix frontend run build

refresh-eufy-data:
	$(PYTHON) scripts/scrape_eufy_service.py

refresh-eufy-full-data:
	$(PYTHON) scripts/scrape_eufy_full_catalog.py \
		--include-article-content \
		--article-scope linked
	$(PYTHON) scripts/build_eufy_frontend_catalog.py

postprocess-eufy-full-data:
	$(PYTHON) scripts/scrape_eufy_full_catalog.py --postprocess-only
	$(PYTHON) scripts/build_eufy_frontend_catalog.py

build-eufy-frontend-catalog:
	$(PYTHON) scripts/build_eufy_frontend_catalog.py

validate-eufy-full-data:
	$(PYTHON) scripts/validate_eufy_full_catalog.py

test-eufy-data:
	$(PYTHON) -m unittest discover -s scripts/tests -p 'test_*.py'
	$(MAKE) validate-eufy-full-data
