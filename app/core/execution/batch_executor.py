"""BatchExecutor - Google Cloud Batch execution backend.

This executor sends payloads to GCP Batch Jobs.
It leverages specialized hardware for heavy GIS tasks.
"""

import asyncio
import json
import logging
import re
from .base import BaseGCPExecutor, DispatchError
from .workspace import BATCH_SSD_ROOT
from app.core.logging import logger
from app.core.config import settings
from app.core.execution.payload import TaskPayload
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type, before_sleep_log
from google.api_core import exceptions as gcp_exceptions

# GCP local SSDs are physically allocated in 375GB units
GCP_LOCAL_SSD_UNIT_GB = 375
BATCH_CREATE_RETRYABLE_EXCEPTIONS = (
    gcp_exceptions.InternalServerError,
    gcp_exceptions.ServiceUnavailable,
    gcp_exceptions.TooManyRequests,
    gcp_exceptions.DeadlineExceeded,
    gcp_exceptions.GatewayTimeout,
    ConnectionError,
    TimeoutError,
)


def _infer_machine_capacity(machine_type: str | None) -> tuple[int | None, int | None]:
    """Infer vCPU/RAM from common GCP machine names for Batch task requests."""
    if not machine_type:
        return None, None

    match = re.search(r"-(standard|highmem|highcpu)-(\d+)$", machine_type)
    if not match:
        return None, None

    family, cpu_text = match.groups()
    cpu = int(cpu_text)
    mib_per_cpu = {
        "standard": 4096,
        "highmem": 8192,
        "highcpu": 1024,
    }[family]
    return cpu, cpu * mib_per_cpu


def _runner_entrypoint_and_commands(overlay_uri: str | None) -> tuple[str, list[str]]:
    """Return the Batch container command, optionally hot-loading a code overlay."""
    if not overlay_uri:
        return "python3", ["scripts/deploy/cloud_run_runner.py"]

    if not overlay_uri.startswith("gs://"):
        logger.warning("batch_runner_code_overlay_ignored_invalid_uri", overlay_uri=overlay_uri)
        return "python3", ["scripts/deploy/cloud_run_runner.py"]

    overlay_literal = json.dumps(overlay_uri)
    script = f"""set -uo pipefail
LOG_PATH=/tmp/griidai-batch-runner.log

run_griidai_batch() (
set -euo pipefail
python3 - <<'PY'
import json
import os
import shutil
import tarfile
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

uri = {overlay_literal}
bucket_name, object_name = uri[5:].split("/", 1)
archive_path = Path(tempfile.gettempdir()) / "griidai-runner-code-overlay.tar.gz"

def _metadata_access_token() -> str:
    req = urllib.request.Request(
        "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",
        headers={{"Metadata-Flavor": "Google"}},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))["access_token"]

def _download_gcs_object(bucket: str, name: str, target: Path) -> None:
    token = _metadata_access_token()
    encoded_name = urllib.parse.quote(name, safe="")
    url = f"https://storage.googleapis.com/storage/v1/b/{{bucket}}/o/{{encoded_name}}?alt=media"
    req = urllib.request.Request(url, headers={{"Authorization": f"Bearer {{token}}"}})
    with urllib.request.urlopen(req, timeout=180) as resp, target.open("wb") as fh:
        shutil.copyfileobj(resp, fh)

_download_gcs_object(bucket_name, object_name, archive_path)

root = Path("/app").resolve()
with tarfile.open(archive_path, "r:gz") as tar:
    for member in tar.getmembers():
        target = (root / member.name).resolve()
        if target != root and not str(target).startswith(str(root) + os.sep):
            raise RuntimeError(f"Unsafe code overlay member: {{member.name}}")
    tar.extractall(root)

print(f"batch_code_overlay_applied={{uri}}")
PY
python3 scripts/deploy/cloud_run_runner.py
)

run_griidai_batch > >(tee "$LOG_PATH") 2>&1
status=$?

python3 - "$status" <<'PY' || true
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

status = sys.argv[1] if len(sys.argv) > 1 else "unknown"
payload = {{}}
try:
    payload = json.loads(os.environ.get("TASK_PAYLOAD_JSON") or "{{}}")
except Exception:
    payload = {{}}

task_id = (payload.get("context") or {{}}).get("task_id") or "unknown-task"
bucket_name = os.environ.get("GCS_BUCKET") or "griidai-assets"
log_path = Path("/tmp/griidai-batch-runner.log")
body = f"exit_status={{status}}\\ntask_id={{task_id}}\\n"
if log_path.exists():
    body += log_path.read_text(encoding="utf-8", errors="replace")
else:
    body += "runner log file was not created\\n"

object_name = f"batch-runner-logs/{{task_id}}.log"

def _metadata_access_token() -> str:
    req = urllib.request.Request(
        "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",
        headers={{"Metadata-Flavor": "Google"}},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))["access_token"]

def _upload_gcs_text(bucket: str, name: str, text: str) -> None:
    token = _metadata_access_token()
    encoded_bucket = urllib.parse.quote(bucket, safe="")
    encoded_name = urllib.parse.quote(name, safe="")
    url = (
        f"https://storage.googleapis.com/upload/storage/v1/b/{{encoded_bucket}}/o"
        f"?uploadType=media&name={{encoded_name}}"
    )
    data = text.encode("utf-8", errors="replace")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={{
            "Authorization": f"Bearer {{token}}",
            "Content-Type": "text/plain; charset=utf-8",
            "Content-Length": str(len(data)),
        }},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        resp.read()

_upload_gcs_text(bucket_name, object_name, body)
print(f"batch_runner_log_uploaded=gs://{{bucket_name}}/{{object_name}}")
PY

exit "$status"
"""
    return "bash", ["-lc", script]


def _configured_code_overlay_uri() -> str:
    """Resolve the optional dev-only code overlay URI for Batch runner jobs."""
    configured = settings.execution.batch_runner_code_overlay_gcs_uri
    if configured:
        return configured

    try:
        from pathlib import Path

        marker = Path("/app/.batch_runner_code_overlay_uri")
        if marker.exists():
            return marker.read_text(encoding="utf-8").strip()
    except Exception as exc:
        logger.warning("batch_runner_code_overlay_marker_read_failed", error=str(exc))

    return ""


class BatchExecutor(BaseGCPExecutor):
    """GCP Batch-based executor. Triggers a job execution with payload as env var."""

    def __init__(
        self,
        project_id: str | None = None,
        location: str = "us-east1",
        image_uri: str = None
    ):
        super().__init__(project_id=project_id, location=location)
        from google.cloud import batch_v1

        # Prefer the environment-provided runner image so preprod/prod can use
        # their own Artifact Registry repo instead of the legacy hardcoded path.
        self.image_uri = (
            image_uri
            or settings.execution.batch_runner_image_uri
            or f"{self.location}-docker.pkg.dev/{self.project_id}/griidai-docker/griidai-runner:latest"
        )
        transport = settings.execution.batch_executor_transport or None
        if transport:
            self.client = batch_v1.BatchServiceClient(transport=transport, credentials=self.credentials)
        else:
            self.client = batch_v1.BatchServiceClient(credentials=self.credentials)
        logger.info(
            "batch_executor_client_configured",
            transport=transport or "default",
            project_id=self.project_id,
            location=self.location,
            image_uri=self.image_uri,
        )

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=4),
        retry=retry_if_exception_type(BATCH_CREATE_RETRYABLE_EXCEPTIONS),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )
    def _create_job_with_retry(self, request):
        return self.client.create_job(request=request)

    def _get_existing_job_name(self, *, parent: str, job_id: str) -> str | None:
        from google.cloud import batch_v1

        job_name = f"{parent}/jobs/{job_id}"
        try:
            existing = self.client.get_job(request=batch_v1.GetJobRequest(name=job_name))
            return existing.name
        except Exception as lookup_err:
            logger.error(f"BatchExecutor: get_job after AlreadyExists failed for {job_name}: {lookup_err}")
            return None

    async def send(self, payload_json: str) -> str:
        """Trigger a GCP Batch Job execution with the payload."""
        if not self.project_id:
            raise DispatchError("GCP Project ID not found for BatchExecutor.")

        from google.cloud import batch_v1

        # 1. Parse payload to extract task metadata for machine sizing
        try:
            payload = TaskPayload.from_json(payload_json)
            payload_dict = payload.model_dump()
            task_id = payload.context.task_id or "unknown"
            config = payload.config.model_dump()

            machine_type = config.get("machine_type") or settings.execution.default_batch_machine
            provisioning_model = config.get("provisioning_model", "STANDARD")
            ssd_count = config.get("ssd_count", 0)

            # Physical capacity — now lives in config, not compute
            requested_cpu = config.get("cpu_count", 2)
            requested_mem = config.get("memory_mib", 4096)

            inferred_cpu, inferred_mem = _infer_machine_capacity(machine_type)
            if inferred_cpu and inferred_cpu > requested_cpu:
                requested_cpu = inferred_cpu
            if inferred_mem and inferred_mem > requested_mem:
                requested_mem = inferred_mem

        except Exception as e:
            logger.warning(f"BatchExecutor: Failed to parse payload for sizing: {e}")
            task_id = "unknown"
            machine_type = settings.execution.default_batch_machine
            provisioning_model = "STANDARD"
            ssd_count = 0
            requested_cpu = 2
            requested_mem = 4096

        job_id = f"griidai-batch-{task_id}"

        runnables = []

        # 🚀 SSD Integration: Step 1 - Permission Setup
        # Local SSDs are mounted as root. We must open permissions for the container user.
        if ssd_count > 0:
            setup_runnable = batch_v1.Runnable()
            setup_runnable.script = batch_v1.Runnable.Script()
            setup_runnable.script.text = f"#!/bin/bash\nmkdir -p {BATCH_SSD_ROOT} && chmod 777 {BATCH_SSD_ROOT}"
            runnables.append(setup_runnable)

        # 🚀 SSD Integration: Step 2 - Main Container Runnable
        runnable = batch_v1.Runnable()
        runnable.container = batch_v1.Runnable.Container()
        runnable.container.image_uri = self.image_uri
        overlay_uri = _configured_code_overlay_uri()
        entrypoint, commands = _runner_entrypoint_and_commands(overlay_uri)
        runnable.container.entrypoint = entrypoint
        runnable.container.commands = commands

        if ssd_count > 0:
            # 🔹 Correct GCP Batch Volume Mount Pattern:
            # The format MUST be "device_name:mount_path" to link to the task_spec volumes
            runnable.container.volumes = [f"ssd0:{BATCH_SSD_ROOT}"]

        # Unified Environment Construction
        env_vars = self._get_standard_env_vars(payload_dict)
        env_vars["TASK_PAYLOAD_JSON"] = payload_json
        if overlay_uri:
            env_vars["BATCH_RUNNER_CODE_OVERLAY_GCS_URI"] = overlay_uri

        # 🚀 SSD Integration: Set workspace to SSD mount if available
        if ssd_count > 0:
            env_vars["GRIIDAI_WORKSPACE"] = str(BATCH_SSD_ROOT)
            env_vars["GDAL_TMPDIR"] = str(BATCH_SSD_ROOT)
            env_vars["CPL_TMPDIR"] = str(BATCH_SSD_ROOT)

        runnable.environment = batch_v1.Environment()
        runnable.environment.variables = env_vars
        runnables.append(runnable)

        # 3. Define Task Spec
        task_spec = batch_v1.TaskSpec()
        task_spec.runnables = runnables

        # 🚀 SSD Integration: Define Job Volume (Host VM level)
        if ssd_count > 0:
            volume = batch_v1.Volume()
            volume.device_name = "ssd0"
            volume.mount_path = str(BATCH_SSD_ROOT)
            task_spec.volumes = [volume]

        # Explicitly set compute resources to match the machine capacity
        task_spec.compute_resource = batch_v1.ComputeResource()
        task_spec.compute_resource.cpu_milli = int(requested_cpu) * 1000
        task_spec.compute_resource.memory_mib = int(requested_mem)

        task_spec.max_run_duration = f"{settings.execution.code_execution_timeout}s"

        # 4. Define Task Group
        group = batch_v1.TaskGroup()
        group.task_count = 1
        group.task_spec = task_spec

        # 5. Define Allocation Policy (Machine Type + Service Account)
        policy = batch_v1.AllocationPolicy()

        sa_email = (
            settings.execution.batch_job_service_account_email
            or getattr(self.credentials, "service_account_email", None)
        )
        if sa_email:
            policy.service_account = batch_v1.ServiceAccount(email=sa_email)

        instance_policy = batch_v1.AllocationPolicy.InstancePolicy()
        instance_policy.machine_type = machine_type
        instance_policy.provisioning_model = provisioning_model

        # 🚀 SSD Integration: Attach Local SSDs to the VM policy
        if ssd_count > 0:
            lssd_disk = batch_v1.AllocationPolicy.Disk()
            lssd_disk.type_ = "local-ssd"
            lssd_disk.size_gb = GCP_LOCAL_SSD_UNIT_GB * ssd_count

            attached_disk = batch_v1.AllocationPolicy.AttachedDisk()
            attached_disk.new_disk = lssd_disk
            attached_disk.device_name = "ssd0"
            instance_policy.disks = [attached_disk]

        # Standard boot disk for Batch
        boot_disk = batch_v1.AllocationPolicy.Disk()
        boot_disk.size_gb = 100
        boot_disk.type_ = "pd-balanced"
        instance_policy.boot_disk = boot_disk

        logger.info(f"BatchExecutor: Provisioning {machine_type} ({requested_cpu}c / {requested_mem}MB / {ssd_count}x SSD)")

        instance_policy_orn = batch_v1.AllocationPolicy.InstancePolicyOrTemplate()
        instance_policy_orn.policy = instance_policy
        policy.instances = [instance_policy_orn]

        # 6. Build the Job
        job = batch_v1.Job()
        job.task_groups = [group]
        job.allocation_policy = policy
        job.logs_policy = batch_v1.LogsPolicy()
        job.logs_policy.destination = batch_v1.LogsPolicy.Destination.CLOUD_LOGGING

        # 7. Submit Job
        try:
            parent = f"projects/{self.project_id}/locations/{self.location}"
            request = batch_v1.CreateJobRequest(
                parent=parent,
                job_id=job_id,
                job=job,
            )
            response = self._create_job_with_retry(request)

            logger.info("batch_executor_sent", extra={"job_id": job_id, "name": response.name})
            return response.name
        except gcp_exceptions.AlreadyExists:
            existing_name = self._get_existing_job_name(parent=parent, job_id=job_id)
            if existing_name:
                logger.warning(
                    "batch_executor_job_already_exists",
                    extra={"job_id": job_id, "name": existing_name},
                )
                return existing_name
            raise DispatchError(
                f"Failed to trigger GCP Batch job: job '{job_id}' already exists but could not be resolved."
            )
        except Exception as e:
            logger.error(f"BatchExecutor send failed: {e}")
            raise DispatchError(f"Failed to trigger GCP Batch job: {e}") from e

    async def revoke(self, external_id: str) -> None:
        """Cancel a running GCP Batch Job."""
        if not external_id or external_id == "unknown":
            return

        try:
            from google.cloud import batch_v1
            request = batch_v1.CancelJobRequest(name=external_id)
            self.client.cancel_job(request=request)
            logger.info(f"batch_executor_cancelled: {external_id}")
        except Exception as e:
            logger.error(f"BatchExecutor cancel failed for {external_id}: {e}")

    async def get_runtime_status(self, external_id: str) -> str | None:
        """Check whether Cloud Batch already considers the job terminal."""
        if not external_id or external_id == "unknown":
            return None
        try:
            from google.cloud import batch_v1

            request = batch_v1.GetJobRequest(name=external_id)
            job = await asyncio.to_thread(self.client.get_job, request=request)

            state = getattr(getattr(job, "status", None), "state", None)
            state_name = getattr(state, "name", "") or str(state)
            if state_name == "SUCCEEDED":
                return "SUCCESS"
            if state_name == "FAILED":
                return "FAILURE"
            if state_name in {"CANCELLED", "DELETION_IN_PROGRESS"}:
                return "CANCELLED"
            return None
        except Exception as e:
            logger.debug(f"BatchExecutor: runtime status probe failed for {external_id}: {e}")
            return None

    async def get_failure_code(self, external_id: str) -> str | None:
        """Query the Batch Jobs API to detect terminal resource failures.

        GCP Batch exit 125 with 'unexpected EOF' means the Docker daemon was
        SIGKILL'd while waiting for the container — the canonical signal for a
        VM-level cgroup OOM kill. Exit 137 is the direct OOM kill code.
        Neither reaches state.finalize() because the entire VM dies; the zombie
        reaper calls this to recover the signal so resource-failure escalation can trigger.
        """
        if not external_id or external_id == "unknown":
            return None
        try:
            from google.cloud import batch_v1

            request = batch_v1.GetJobRequest(name=external_id)
            job = await asyncio.to_thread(self.client.get_job, request=request)

            # The Job-level status has a list of status events with descriptions.
            for event in (job.status.status_events or []):
                description = (getattr(event, "description", "") or "").lower()
                if (
                    "exit code 137" in description
                    or "exit status 137" in description
                    or "oom" in description
                    or "out of memory" in description
                    or "exit code 125" in description   # Docker daemon killed = VM OOM
                    or "exit status 125" in description
                ):
                    return "OOM"
                if (
                    "no space left on device" in description
                    or "enospc" in description
                    or "errno 28" in description
                    or "disk quota exceeded" in description
                ):
                    return "DISK_SPACE"

            return None
        except Exception as e:
            logger.debug(f"BatchExecutor: get_failure_code probe failed for {external_id}: {e}")
            return None
