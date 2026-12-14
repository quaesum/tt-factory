package config

import (
	"flag"
	"os"
)

type Config struct {
	WorkflowID string
}

func Parse() Config {
	var cfg Config
	flag.StringVar(&cfg.WorkflowID, "workflow", os.Getenv("TT_WORKFLOW_ID"), "workflow ID for the in-memory demo")
	flag.Parse()
	return cfg
}
