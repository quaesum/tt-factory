# Run from the repository root.
.DEFAULT_GOAL := help
TM := services/task-manager
ARGS ?= -workflow demo -list
COUNT ?= 1
WORKFLOW ?= demo

-include .env
TT_DB_PORT ?= 5433
DB_URL := postgres://tt@127.0.0.1:$(TT_DB_PORT)/tt_tasks?sslmode=disable

.PHONY: help db-up db-down db-status db-logs migrate run test test-integration lint check count

help:
	@echo 'make db-up             Start PostgreSQL and apply schema'
	@echo 'make db-down           Stop PostgreSQL, keep data'
	@echo 'make db-status		  Show PostgreSQL status'
	@echo 'make db-logs		   	  Show PostgreSQL logs'
	@echo 'make migrate           Apply schema to running PostgreSQL'
	@echo 'make run               List demo tasks in PostgreSQL'
	@echo 'make run ARGS="-workflow demo -count"'
	@echo 'make test              Unit tests with race detector'
	@echo 'make test-integration  Start DB, migrate and test PostgreSQL'
	@echo 'make lint              Check formatting and run go vet'
	@echo 'make check             Lint and run both test suites'
	@echo 'make count             Count workflow tasks in PostgreSQL'

db-up:
	docker compose up -d --wait postgres
	$(MAKE) migrate

db-down:
	docker compose stop postgres

migrate:
	docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U tt -d tt_tasks < $(TM)/migrations/001_tasks.sql

db-status:
	docker compose ps postgres

db-logs:
	docker compose logs -f --tail 50 postgres

# pgx reads PGPASSWORD directly. Keep credentials out of printed commands.
run test-integration: export PGPASSWORD := $(POSTGRES_PASSWORD)
run: export DATABASE_URL := $(DB_URL)
run:
	@test -n "$$PGPASSWORD" || { echo 'Set POSTGRES_PASSWORD in .env' >&2; exit 1; }
	cd $(TM) && go run ./cmd/server $(ARGS)

test:
	cd $(TM) && go test -race -count=$(COUNT) ./...

test-integration: export TEST_DATABASE_URL := $(DB_URL)
test-integration: db-up
	cd $(TM) && go test -race -count=$(COUNT) -tags=integration -v ./internal/postgres

lint:
	@cd $(TM) && files=$$(gofmt -l .) && { test -z "$$files" || { echo "$$files"; exit 1; }; }
	cd $(TM) && go vet -tags=integration ./...

check: lint test test-integration

count:
	$(MAKE) run ARGS="-workflow $(WORKFLOW) -count"
