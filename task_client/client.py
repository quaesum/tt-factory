"""Local CLI for the generated TaskService stub."""
import argparse
import sys

import grpc
from google.protobuf.json_format import MessageToJson

from task_client.v1 import tasks_pb2 as pb
from task_client.v1.tasks_pb2_grpc import TaskServiceStub


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("-port", type=int, default=50051)
    parser.add_argument("-timeout", type=float, default=3)
    parser.add_argument("-workflow")
    parser.add_argument("-page-size", type=int, default=100)
    parser.add_argument("-after-id", default="")
    parser.add_argument("-after-event-id", type=int, default=0)
    parser.add_argument("-revision", default="", help="immutable project revision for -key")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("-key", help="create a render task using this key")
    action.add_argument("-get", metavar="ID")
    action.add_argument("-cancel", metavar="ID")
    action.add_argument("-history", metavar="ID")
    action.add_argument("-count", action="store_true")
    action.add_argument("-list", action="store_true")
    action.add_argument("-health", action="store_true")
    args = parser.parse_args()
    if (args.key is not None or args.list or args.count) and not args.workflow:
        parser.error("-workflow is required")
    if args.revision and args.key is None:
        parser.error("-revision requires -key")

    with grpc.insecure_channel(f"127.0.0.1:{args.port}") as channel:
        stub = TaskServiceStub(channel)
        if args.health:
            method = stub.HealthCheck
            request = pb.HealthCheckRequest()
        elif args.get is not None:
            method, request = stub.GetTask, pb.GetTaskRequest(id=args.get)
        elif args.cancel is not None:
            method, request = stub.CancelTask, pb.CancelTaskRequest(id=args.cancel)
        elif args.history is not None:
            method = stub.ListTaskHistory
            request = pb.TaskHistoryRequest(id=args.history, page_size=args.page_size,
                                            after_event_id=args.after_event_id)
        elif args.key is not None:
            method = stub.CreateTask
            request = pb.CreateTaskRequest(workflow_id=args.workflow, idempotency_key=args.key,
                                           project_revision=args.revision)
        else:
            method = stub.CountTasks if args.count else stub.ListTasks
            request = pb.WorkflowRequest(workflow_id=args.workflow)
            if args.list:
                request.page_size = args.page_size
                request.after_id = args.after_id
        try:
            response = method(request, timeout=args.timeout)
        except grpc.RpcError as exc:
            print(f"{exc.code().name}: {exc.details()}", file=sys.stderr)
            return 1
        print(MessageToJson(response, preserving_proto_field_name=True,
                            always_print_fields_with_no_presence=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
