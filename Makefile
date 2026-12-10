.PHONY: build up down restart recreate logs shell db-shell seed seed-meta seed-meta-pro seed-counters-official seed-meta-tournaments seed-builds-official seed-matches seed-items train-embeddings compute-matrices clean migrate migrate-create test

build:
	docker compose build

up:
	docker compose up -d

down:
	docker compose down

restart:
	docker compose restart

recreate:
	docker compose up --build -d --force-recreate

logs:
	docker compose logs -f

logs-bot:
	docker compose logs -f bot

shell:
	docker compose exec bot bash

db-shell:
	docker compose exec db psql -U $${POSTGRES_USER} -d $${POSTGRES_DB}

seed:
	docker compose exec bot python -m app.seeds.seed

seed-meta:
	docker compose exec bot python -m app.seeds.seed_meta

seed-meta-pro:
	docker compose exec bot python -m app.seeds.seed_meta_pro

seed-counters-official:
	docker compose exec bot python -m app.seeds.seed_counters_official

seed-meta-tournaments:
	docker compose exec bot python -m app.seeds.seed_meta_tournaments

seed-builds-official:
	docker compose exec bot python -m app.seeds.seed_builds_official

seed-matches:
	docker compose exec bot python -m app.seeds.seed_matches

seed-items:
	docker compose exec bot python -m app.seeds.seed_items_and_builds

compute-matrices:
	docker compose exec bot python -m app.services.analytics.compute_all

train-embeddings:
	docker compose exec bot python -m app.services.analytics.train

migrate:
	docker compose exec bot alembic upgrade head

migrate-create:
	docker compose exec bot alembic revision --autogenerate -m "$(msg)"

test:
	docker compose exec bot python -m pytest tests/ -v

clean:
	docker compose down -v
