// Package grpcserver translates between the protobuf contract and task.Service.
package grpcserver

import (
	"context"
	"encoding/hex"
	"errors"
	"log/slog"
	"strings"

	pb "github.com/quaesum/tt-factory/services/task-manager/gen/task/v1"
	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/types/known/timestamppb"
)

type Server struct {
	pb.UnimplementedTaskServiceServer
	service *task.Service
}

func New(service *task.Service) *Server {
	return &Server{service: service}
}

func message(job task.Task) *pb.Task {
	return &pb.Task{
		Id: job.ID, WorkflowId: job.WorkflowID, Type: string(job.Type),
		Status: string(job.Status), CreatedAt: timestamppb.New(job.CreatedAt),
	}
}

func rpcError(err error) error {
	switch {
	case errors.Is(err, task.ErrInvalidWorkflow):
		return status.Error(codes.InvalidArgument, task.ErrInvalidWorkflow.Error())
	case errors.Is(err, task.ErrNotFound):
		return status.Error(codes.NotFound, task.ErrNotFound.Error())
	case errors.Is(err, task.ErrKeyConflict):
		return status.Error(codes.AlreadyExists, task.ErrKeyConflict.Error())
	case errors.Is(err, context.Canceled), errors.Is(err, context.DeadlineExceeded):
		return status.FromContextError(err).Err()
	default:
		slog.Error("task operation failed", "error", err)
		return status.Error(codes.Internal, "task operation failed")
	}
}

func (s *Server) CreateTask(ctx context.Context, req *pb.CreateTaskRequest) (*pb.Task, error) {
	if strings.TrimSpace(req.IdempotencyKey) == "" {
		return nil, status.Error(codes.InvalidArgument, "idempotency key is required")
	}
	job, err := s.service.CreateWithKey(ctx, req.WorkflowId, req.IdempotencyKey)
	if err != nil {
		return nil, rpcError(err)
	}
	return message(job), nil
}

func (s *Server) GetTask(ctx context.Context, req *pb.GetTaskRequest) (*pb.Task, error) {
	id := strings.ToLower(req.Id)
	if len(id) == 36 && id[8] == '-' && id[13] == '-' && id[18] == '-' && id[23] == '-' {
		id = strings.ReplaceAll(id, "-", "")
	}
	if _, err := hex.DecodeString(id); len(id) != 32 || err != nil {
		return nil, status.Error(codes.InvalidArgument, "expected a UUID")
	}
	job, err := s.service.Get(ctx, id)
	if err != nil {
		return nil, rpcError(err)
	}
	return message(job), nil
}

func (s *Server) ListTasks(ctx context.Context, req *pb.WorkflowRequest) (*pb.ListTasksResponse, error) {
	id := strings.TrimSpace(req.WorkflowId)
	if id == "" {
		return nil, rpcError(task.ErrInvalidWorkflow)
	}
	jobs, err := s.service.ListByWorkflow(ctx, id)
	if err != nil {
		return nil, rpcError(err)
	}
	out := &pb.ListTasksResponse{}
	for _, job := range jobs {
		out.Tasks = append(out.Tasks, message(job))
	}
	return out, nil
}

func (s *Server) CountTasks(ctx context.Context, req *pb.WorkflowRequest) (*pb.CountTasksResponse, error) {
	id := strings.TrimSpace(req.WorkflowId)
	if id == "" {
		return nil, rpcError(task.ErrInvalidWorkflow)
	}
	count, err := s.service.CountByWorkflow(ctx, id)
	if err != nil {
		return nil, rpcError(err)
	}
	return &pb.CountTasksResponse{Count: int64(count)}, nil
}

func (s *Server) HealthCheck(ctx context.Context, req *pb.HealthCheckRequest) (*pb.HealthCheckResponse, error) {
	return &pb.HealthCheckResponse{Status: "SERVING", Version: "0.3.0"}, nil
}
