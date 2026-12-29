//go:build integration

package postgres

import (
	"context"
	"crypto/rand"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

const testDB = "tt_tasks_test"

func newTestRepository(t *testing.T) *Repository {
	t.Helper()
	url := os.Getenv("TEST_DATABASE_URL")
	if url == "" {
		t.Fatal("TEST_DATABASE_URL is required")
	}

	config, err := pgxpool.ParseConfig(url)
	if err != nil {
		t.Fatal(err)
	}
	if config.ConnConfig.Database != testDB {
		t.Fatalf("expected database %q, got %q", testDB, config.ConnConfig.Database)
	}

	ctx, ctxCancel := context.WithTimeout(t.Context(), 30*time.Second)
	defer ctxCancel()

	admin, err := pgx.Connect(ctx, url)
	if err != nil {
		t.Fatal(err)
	}

	t.Cleanup(func() {
		cleanupCtx, cancel := context.WithTimeout(
			context.Background(),
			5*time.Second,
		)
		defer cancel()

		if err := admin.Close(cleanupCtx); err != nil {
			t.Errorf("close admin connection: %v", err)
		}
	})

	schema := "test_" + strings.ToLower(rand.Text())
	identifier := pgx.Identifier{schema}.Sanitize()

	_, err = admin.Exec(
		ctx,
		"CREATE SCHEMA "+identifier,
	)

	if err != nil {
		t.Fatal("error creating schema: ", err)
	}

	t.Cleanup(func() {
		cleanupCtx, cancel := context.WithTimeout(
			context.Background(),
			5*time.Second,
		)
		defer cancel()
		_, err = admin.Exec(
			cleanupCtx,
			"DROP SCHEMA "+identifier+" CASCADE",
		)

		if err != nil {
			t.Errorf("drop schema: %v", err)
		}
	})

	config.ConnConfig.RuntimeParams["search_path"] = schema

	pool, err := pgxpool.NewWithConfig(ctx, config)
	if err != nil {
		t.Fatal(err)
	}

	t.Cleanup(func() {
		pool.Close()
	})

	files, err := filepath.Glob("../../migrations/*.sql")

	if err != nil {
		t.Fatal(err)
	}

	if len(files) == 0 {
		t.Fatal("no migrations found")
	}

	for _, file := range files {
		migration, err := os.ReadFile(file)
		if err != nil {
			t.Fatalf("read migration: %s: %v", file, err)
		}

		if _, err := pool.Exec(ctx, string(migration)); err != nil {
			t.Fatalf("apply migration: %s: %v", file, err)
		}
	}

	return NewRepository(pool)
}
