# Spark 4 runs on Java 17 or 21.
JAVA_HOME ?= $(shell /usr/libexec/java_home -v 21 2>/dev/null)
export JAVA_HOME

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
