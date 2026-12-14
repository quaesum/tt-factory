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
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("-key", help="create a render task using this key")
    action.add_argument("-get", metavar="ID")
    action.add_argument("-count", action="store_true")
    action.add_argument("-list", action="store_true")
    action.add_argument("-health", action="store_true")
    args = parser.parse_args()
    if not args.health and args.get is None and not args.workflow:
        parser.error("-workflow is required")

    with grpc.insecure_channel(f"127.0.0.1:{args.port}") as channel:
        stub = TaskServiceStub(channel)
        if args.health:
            method = stub.HealthCheck
            request = pb.HealthCheckRequest()
        elif args.get is not None:
            method, request = stub.GetTask, pb.GetTaskRequest(id=args.get)
        elif args.key is not None:
            method = stub.CreateTask
            request = pb.CreateTaskRequest(workflow_id=args.workflow, idempotency_key=args.key)
        else:
            method = stub.CountTasks if args.count else stub.ListTasks
            request = pb.WorkflowRequest(workflow_id=args.workflow)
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
