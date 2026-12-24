.PHONY: test lint db

# A throwaway PostGIS database, needed by the tests and by real runs.
db:
	docker compose up -d --wait

test:
	uv run pytest -q

lint:
	uv run ruff check .
	uv run ruff format --check .
