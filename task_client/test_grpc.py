"""Run with make test-grpc. Use an isolated database and an ephemeral TCP port."""
import json
import os
from pathlib import Path
import subprocess
import unittest
import uuid

import grpc

from task_client.v1 import tasks_pb2 as pb
from task_client.v1.tasks_pb2_grpc import TaskServiceStub


class TaskAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db = "grpc_test_" + uuid.uuid4().hex
        docker = ["docker", "compose", "exec", "-T", "postgres"]
        subprocess.run(docker + ["createdb", "-U", "tt", db], check=True)
        cls.addClassCleanup(subprocess.run, docker + ["dropdb", "-U", "tt", db], check=True)
        directory = Path("services/task-manager/migrations")
        migrations = sorted(directory.glob("*.sql"))
        if len(migrations) == 0:
            raise RuntimeError("no migrations found")
        for migration in migrations:
            try:
                subprocess.run(
                    docker + [
                        "psql", "-X", "-U", "tt",
                        "-d", db, "-v", "ON_ERROR_STOP=1",
                    ],
                    input=migration.read_bytes(),
                    check=True,
                )
            except (OSError, subprocess.CalledProcessError) as exc:
                raise RuntimeError(
                    f"failed to apply migration: {migration}"
                ) from exc
        url = os.environ["DATABASE_URL"].replace("/tt_tasks?", f"/{db}?")
        if f"/{db}?" not in url:
            raise RuntimeError("expected local Compose URL")
        server = subprocess.Popen(["tools/bin/task-grpc", "-port", "0"],
                                  env=dict(os.environ, DATABASE_URL=url),
                                  stdout=subprocess.PIPE, text=True)
        cls.addClassCleanup(server.stdout.close)
        cls.addClassCleanup(server.wait, timeout=10)
        cls.addClassCleanup(server.terminate)
        ready = json.loads(server.stdout.readline())
        if "address" not in ready:
            raise RuntimeError(ready)
        channel = grpc.insecure_channel(ready["address"])
        cls.addClassCleanup(channel.close)
        cls.stub = TaskServiceStub(channel)

    def test_cancel_revision_and_history(self):
        create = pb.CreateTaskRequest(workflow_id="cancel", idempotency_key=uuid.uuid4().hex,
                                      project_revision="v1")
        job = self.stub.CreateTask(create, timeout=3)
        self.assertEqual(len(job.request_fingerprint), 64)
        self.assertEqual(job.project_revision, "v1")
        cancel = pb.CancelTaskRequest(id=job.id)
        stopped = self.stub.CancelTask(cancel, timeout=3)
        self.assertEqual(stopped.status, "cancelled")
        self.assertEqual(stopped, self.stub.CancelTask(cancel, timeout=3))
        self.assertEqual(stopped, self.stub.CreateTask(create, timeout=3))
        create.project_revision = "v2"
        with self.assertRaises(grpc.RpcError) as err:
            self.stub.CreateTask(create, timeout=3)
        self.assertEqual(err.exception.code(), grpc.StatusCode.ALREADY_EXISTS)
        request = pb.TaskHistoryRequest(id=job.id, page_size=1)
        first = self.stub.ListTaskHistory(request, timeout=3)
        self.assertEqual(first.events[0].reason, "created")
        self.assertEqual(first.events[0].event_id, first.next_after_event_id)
        request.after_event_id = first.next_after_event_id
        last = self.stub.ListTaskHistory(request, timeout=3)
        self.assertEqual(last.events[0].status, "cancelled")
        self.assertEqual(last.events[0].previous_status, "queued")
        self.assertEqual(last.next_after_event_id, 0)

    def test_pagination(self):
        workflow = "page-" + uuid.uuid4().hex
        ids = set()
        for i in range(3):
            job = self.stub.CreateTask(pb.CreateTaskRequest(
                workflow_id=workflow, idempotency_key=f"{workflow}:{i}"), timeout=3)
            ids.add(job.id)
        request = pb.WorkflowRequest(workflow_id=workflow, page_size=2)
        first = self.stub.ListTasks(request, timeout=3)
        self.assertEqual(len(first.tasks), 2)
        self.assertEqual(first.next_after_id, first.tasks[-1].id)
        request.after_id = first.next_after_id
        last = self.stub.ListTasks(request, timeout=3)
        self.assertEqual(len(last.tasks), 1)
        self.assertFalse(last.next_after_id)
        self.assertEqual(ids, {job.id for job in [*first.tasks, *last.tasks]})

    def test_round_trip(self):
        request = pb.CreateTaskRequest(workflow_id="demo", idempotency_key="demo:1")
        job = self.stub.CreateTask(request, timeout=3)
        self.assertEqual(job.status, "queued")
        self.assertEqual(job, self.stub.CreateTask(request, timeout=3))
        self.assertEqual(job, self.stub.GetTask(pb.GetTaskRequest(id=job.id), timeout=3))
        workflow = pb.WorkflowRequest(workflow_id="demo")
        self.assertEqual([job], list(self.stub.ListTasks(workflow, timeout=3).tasks))
        self.assertEqual(1, self.stub.CountTasks(workflow, timeout=3).count)
        request.workflow_id = "other"
        with self.assertRaises(grpc.RpcError) as err:
            self.stub.CreateTask(request, timeout=3)
        self.assertEqual(err.exception.code(), grpc.StatusCode.ALREADY_EXISTS)

    def test_errors(self):
        for method, request, code in [
            (self.stub.GetTask, pb.GetTaskRequest(id="bad"), grpc.StatusCode.INVALID_ARGUMENT),
            (self.stub.CancelTask, pb.CancelTaskRequest(id="bad"), grpc.StatusCode.INVALID_ARGUMENT),
            (self.stub.CancelTask, pb.CancelTaskRequest(id="0" * 32), grpc.StatusCode.NOT_FOUND),
            (self.stub.ListTaskHistory, pb.TaskHistoryRequest(id="0" * 32), grpc.StatusCode.NOT_FOUND),
            (self.stub.ListTaskHistory, pb.TaskHistoryRequest(id="0" * 32, after_event_id=-1),
             grpc.StatusCode.INVALID_ARGUMENT),
            (self.stub.GetTask, pb.GetTaskRequest(id="0" * 32), grpc.StatusCode.NOT_FOUND),
            (self.stub.CreateTask, pb.CreateTaskRequest(workflow_id="demo"), grpc.StatusCode.INVALID_ARGUMENT),
            (self.stub.ListTasks, pb.WorkflowRequest(), grpc.StatusCode.INVALID_ARGUMENT),
            (self.stub.CountTasks, pb.WorkflowRequest(), grpc.StatusCode.INVALID_ARGUMENT),
        ]:
            with self.subTest(request=request), self.assertRaises(grpc.RpcError) as err:
                method(request, timeout=3)
            self.assertEqual(err.exception.code(), code)

    def test_health_check(self):
        request = pb.HealthCheckRequest()
        response = self.stub.HealthCheck(request, timeout=3)
        self.assertEqual(response.status, "SERVING")
        self.assertEqual(response.version, "0.3.0")

    def test_empty_workflow(self):
        workflow = pb.WorkflowRequest(
            workflow_id=f"empty-{uuid.uuid4().hex}"
        )
        self.assertEqual(0, self.stub.CountTasks(workflow, timeout=3).count)
        self.assertEqual([], list(self.stub.ListTasks(workflow, timeout=3).tasks))
