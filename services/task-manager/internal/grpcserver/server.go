// Package grpcserver translates between the protobuf contract and task.Service.
package grpcserver

import (
	"context"
	"encoding/hex"
	"errors"
	"log/slog"
	"strings"
	"time"

	pb "github.com/quaesum/tt-factory/services/task-manager/gen/task/v1"
	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/timestamppb"
)

type Server struct {
	pb.UnimplementedTaskServiceServer
	service    *task.Service
	checkReady func(context.Context) error
}

func New(service *task.Service, checkReady func(context.Context) error) *Server {
	return &Server{service: service, checkReady: checkReady}
}

func message(job task.Task) *pb.Task {
	return &pb.Task{
		Id: job.ID, WorkflowId: job.WorkflowID, Type: string(job.Type),
		Status: string(job.Status), CreatedAt: timestamppb.New(job.CreatedAt),
		ProjectRevision: job.ProjectRevision, RequestFingerprint: job.Fingerprint(),
	}
}

func rpcError(err error) error {
	switch {
	case errors.Is(err, task.ErrInvalidWorkflow):
		return status.Error(codes.InvalidArgument, task.ErrInvalidWorkflow.Error())
	case errors.Is(err, task.ErrInvalidPage):
		return status.Error(codes.InvalidArgument, task.ErrInvalidPage.Error())
	case errors.Is(err, task.ErrInvalidRevision):
		return status.Error(codes.InvalidArgument, task.ErrInvalidRevision.Error())
	case errors.Is(err, task.ErrAlreadyFinished):
		return status.Error(codes.FailedPrecondition, task.ErrAlreadyFinished.Error())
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
	job, err := s.service.CreateRevision(ctx, req.WorkflowId, req.IdempotencyKey, req.ProjectRevision)
	if err != nil {
		return nil, rpcError(err)
	}
	return message(job), nil
}

func normalizeID(raw string) (string, error) {
	if len(raw) != 32 && len(raw) != 36 {
		return "", status.Error(codes.InvalidArgument, "expected a UUID")
	}
	id := strings.ToLower(raw)
	if len(id) == 36 && id[8] == '-' && id[13] == '-' && id[18] == '-' && id[23] == '-' {
		id = strings.ReplaceAll(id, "-", "")
	}
	if _, err := hex.DecodeString(id); len(id) != 32 || err != nil {
		return "", status.Error(codes.InvalidArgument, "expected a UUID")
	}
	return id, nil
}

func (s *Server) GetTask(ctx context.Context, req *pb.GetTaskRequest) (*pb.Task, error) {
	id, err := normalizeID(req.Id)
	if err != nil {
		return nil, err
	}
	job, err := s.service.Get(ctx, id)
	if err != nil {
		return nil, rpcError(err)
	}
	return message(job), nil
}

func (s *Server) CancelTask(ctx context.Context, req *pb.CancelTaskRequest) (*pb.Task, error) {
	id, err := normalizeID(req.Id)
	if err != nil {
		return nil, err
	}
	job, err := s.service.Cancel(ctx, id)
	if err != nil {
		return nil, rpcError(err)
	}
	return message(job), nil
}

func (s *Server) ListTaskHistory(ctx context.Context, req *pb.TaskHistoryRequest) (*pb.TaskHistoryResponse, error) {
	id, err := normalizeID(req.Id)
	if err != nil {
		return nil, err
	}
	size := int(req.PageSize)
	if size == 0 {
		size = task.MaxPageSize
	}
	events, next, err := s.service.History(ctx, id, req.AfterEventId, size)
	if err != nil {
		return nil, rpcError(err)
	}
	out := &pb.TaskHistoryResponse{NextAfterEventId: next}
	for _, e := range events {
		event := &pb.TaskEvent{
			EventId: e.ID, OccurredAt: timestamppb.New(e.At), Attempt: e.Attempt,
			PreviousStatus: string(e.Previous), Status: string(e.Status), Reason: e.Reason,
		}
		if e.AvailableAt != nil {
			event.AvailableAt = timestamppb.New(*e.AvailableAt)
		}
		out.Events = append(out.Events, event)
	}
	return out, nil
}

func (s *Server) ListTasks(ctx context.Context, req *pb.WorkflowRequest) (*pb.ListTasksResponse, error) {
	id := strings.TrimSpace(req.WorkflowId)
	if id == "" {
		return nil, rpcError(task.ErrInvalidWorkflow)
	}
	size := int(req.PageSize)
	if size == 0 {
		size = task.MaxPageSize
	}
	after := req.AfterId
	if after != "" {
		var err error
		after, err = normalizeID(after)
		if err != nil {
			return nil, err
		}
	}
	jobs, next, err := s.service.ListPage(ctx, id, after, size)
	if err != nil {
		return nil, rpcError(err)
	}
	if next != "" && req.PageSize == 0 {
		return nil, status.Error(codes.ResourceExhausted, "use page_size and after_id to list all tasks")
	}
	out := &pb.ListTasksResponse{NextAfterId: next}
	for _, job := range jobs {
		out.Tasks = append(out.Tasks, message(job))
	}
	if proto.Size(out) > 4<<20 {
		return nil, status.Error(codes.ResourceExhausted, "reduce page_size")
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
	probe, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	if err := s.checkReady(probe); err != nil {
		if ctx.Err() != nil {
			return nil, status.FromContextError(ctx.Err()).Err()
		}
		slog.Error("readiness check failed", "error", err)
		return nil, status.Error(codes.Unavailable, "task database unavailable")
	}
	return &pb.HealthCheckResponse{Status: "SERVING", Version: "0.3.0"}, nil
}
