package config

import (
	"flag"
	"os"
)

type Config struct {
	WorkflowID  string
	TaskID      string
	Key         string
	List        bool
	Count       bool
	DatabaseURL string
}

func Parse() Config {
	var cfg Config
	cfg.DatabaseURL = os.Getenv("DATABASE_URL")
	flag.StringVar(&cfg.WorkflowID, "workflow", os.Getenv("TT_WORKFLOW_ID"), "workflow ID")
	flag.StringVar(&cfg.Key, "key", "", "reuse the task for this request key")
	flag.BoolVar(&cfg.List, "list", false, "show workflow tasks without creating one")
	flag.BoolVar(&cfg.Count, "count", false, "count workflow tasks")
	flag.StringVar(&cfg.TaskID, "get", "", "show a specific task by ID")
	flag.Parse()
	return cfg
}
