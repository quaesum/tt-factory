package main

import (
	"context"
	"fmt"

	"github.com/jackc/pgx/v5/pgxpool"
)

const demoDatabaseName = "tt_tasks_demo"

func validateDemoDatabase(ctx context.Context, dbPool *pgxpool.Pool) error {
	var database string
	err := dbPool.QueryRow(
		ctx,
		"SELECT current_database()").Scan(&database)
	if err != nil {
		return fmt.Errorf("cannot get database name: %w", err)
	}
	if database != demoDatabaseName {
		return fmt.Errorf("demo executor requires database: %s, got: %s", demoDatabaseName, database)
	}
	return nil
}
