.PHONY: setup up down test eval

# Copy .env.example, install the API (uv) and the web app (npm).
setup:
	test -f .env || cp .env.example .env
	cd apps/api && uv sync --all-groups
	npm ci

# API on :8000, web on :3000, Mongo on localhost:27017.
up:
	docker compose up --build

down:
	docker compose down

test:
	cd apps/api && uv run ruff check app evaluation tests && uv run pytest -q

# Replay the frozen v2 cases through the verification graph. No model key.
eval:
	cd apps/api && uv run python -m evaluation.executor \
		--case-directory ../../evals/cases/v2 \
		--snapshot-root ../../evals/snapshots/v2 \
		--mode replay \
		--seed 0 \
		--baseline ../../evals/reports/v2-baseline.json \
		--thresholds ../../evals/thresholds/v2.json \
		--output ../../evals/reports/eval-report.json
