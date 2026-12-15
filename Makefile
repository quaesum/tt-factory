# Run from the repository root.
.DEFAULT_GOAL := help
TM := services/task-manager
ARGS ?= -workflow demo -list
COUNT ?= 1
WORKFLOW ?= demo
PY := .venv/bin/python
MODULE := github.com/quaesum/tt-factory/services/task-manager
PORT ?= 50051

-include .env
TT_DB_PORT ?= 5433
DB_URL := postgres://tt@127.0.0.1:$(TT_DB_PORT)/tt_tasks?sslmode=disable
TEST_DB_URL := postgres://tt@127.0.0.1:$(TT_DB_PORT)/tt_tasks_test?sslmode=disable

.PHONY: help db-up db-down db-status db-logs migrate run test test-integration lint check count proto server client test-grpc health

help:
	@echo 'make proto             Generate Go and Python bindings'
	@echo 'make server            Start local gRPC server (requires db-up)'
	@echo 'make client            Call gRPC; e.g. ARGS="-workflow demo -list"'
	@echo 'make test-grpc         Test the Python client against Go and PostgreSQL'
	@echo 'make db-up             Start PostgreSQL and apply schema'
	@echo 'make db-down           Stop PostgreSQL, keep data'
	@echo 'make db-status         Show PostgreSQL status'
	@echo 'make db-logs           Show PostgreSQL logs'
	@echo 'make migrate           Apply schema to running PostgreSQL'
	@echo 'make run               List demo tasks in PostgreSQL'
	@echo 'make run ARGS="-workflow demo -count"'
	@echo 'make test              Unit tests with race detector'
	@echo 'make test-integration  Prepare the test database and run PostgreSQL tests'
	@echo 'make lint              Check formatting and run go vet'
	@echo 'make check             Lint and run both test suites'
	@echo 'make count             Count workflow tasks in PostgreSQL'
	@echo 'make health			  Show server status'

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
run test-integration server test-grpc: export PGPASSWORD := $(POSTGRES_PASSWORD)
run server test-grpc: export DATABASE_URL := $(DB_URL)
run:
	@test -n "$$PGPASSWORD" || { echo 'Set POSTGRES_PASSWORD in .env' >&2; exit 1; }
	cd $(TM) && go run ./cmd/server $(ARGS)

test:
	cd $(TM) && go test -race -count=$(COUNT) ./...

test-integration: export TEST_DATABASE_URL := $(TEST_DB_URL)
test-integration: db-up
	@printf '%s\n' "SELECT 'CREATE DATABASE tt_tasks_test' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'tt_tasks_test')" '\gexec' | \
		docker compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -U tt -d postgres
	cd $(TM) && go test -race -count=$(COUNT) -tags=integration -v ./internal/postgres

lint:
	@cd $(TM) && files=$$(gofmt -l .) && { test -z "$$files" || { echo "$$files"; exit 1; }; }
	cd $(TM) && go vet -tags=integration ./...

check: lint test test-integration test-grpc

count: export TT_WORKFLOW_ID := $(WORKFLOW)
count: ARGS := -count
count: run

.venv/.grpc-ready: task_client/requirements.txt
	python3 -m venv .venv
	$(PY) -m pip install -q -r $<
	touch $@

proto: .venv/.grpc-ready
	GOBIN=$(CURDIR)/tools/bin go install google.golang.org/protobuf/cmd/protoc-gen-go@v1.36.11
	GOBIN=$(CURDIR)/tools/bin go install google.golang.org/grpc/cmd/protoc-gen-go-grpc@v1.6.1
	PATH="$(CURDIR)/tools/bin:$$PATH" $(PY) -m grpc_tools.protoc -Iproto \
		--go_out=$(TM) --go_opt=module=$(MODULE) \
		--go-grpc_out=$(TM) --go-grpc_opt=module=$(MODULE) \
		--python_out=. --grpc_python_out=. proto/task_client/v1/tasks.proto

server:
	cd $(TM) && go run ./cmd/grpc -port $(PORT)

client: .venv/.grpc-ready
	$(PY) -m task_client.client -port $(PORT) $(ARGS)

test-grpc: db-up .venv/.grpc-ready
	cd $(TM) && go build -o ../../tools/bin/task-grpc ./cmd/grpc
	$(PY) -m unittest -v task_client.test_grpc

health: ARGS := -health
health: client
