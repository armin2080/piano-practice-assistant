.PHONY: help install run bot telegram-id test lint format seed backup docker-build docker-up docker-down docker-logs

help:
	@echo "Piano Practice Assistant"
	@echo "  make install       Install Python dependencies with uv"
	@echo "  make run           Run the development server on 127.0.0.1:8000"
	@echo "  make bot           Run the Telegram bot (long polling)"
	@echo "  make telegram-id   Show pending Telegram chats for allowlist setup"
	@echo "  make test          Run the test suite"
	@echo "  make lint          Run ruff"
	@echo "  make format        Format code with ruff"
	@echo "  make seed          Add demo pieces"
	@echo "  make backup        Back up the local SQLite database"
	@echo "  make docker-build  Build the Docker image"
	@echo "  make docker-up     Start the app with Docker Compose"
	@echo "  make docker-down   Stop the app"

install:
	uv sync --all-groups

run:
	uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

bot:
	uv run piano bot

telegram-id:
	uv run piano telegram-id

test:
	uv run pytest

lint:
	uv run ruff check app tests scripts

format:
	uv run ruff format app tests scripts

seed:
	uv run python scripts/seed_demo.py

backup:
	uv run python scripts/backup_db.py

docker-build:
	docker compose build

docker-up:
	docker compose up -d

docker-down:
	docker compose down

docker-logs:
	docker compose logs -f piano
