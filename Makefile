.PHONY: test lint db dagster

# A throwaway PostGIS database, needed by the tests and by real runs.
db:
	docker compose up -d --wait

test:
	uv run pytest -q

lint:
	uv run ruff check .
	uv run ruff format --check .

# The pipeline in a browser: http://localhost:3000
dagster:
	uv run dagster dev -m flood.schedule
