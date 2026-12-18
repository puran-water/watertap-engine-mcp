"""Background Job Manager for WaterTAP Solver Operations.

Handles long-running solve operations in background processes with:
- Job submission and tracking
- Status polling
- Result retrieval
- Crash recovery
"""
import json
import os
import subprocess
import sys
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

class JobStatus(Enum):
    """Status of a background job."""
    PENDING = 'pending'
    RUNNING = 'running'
    COMPLETED = 'completed'
    FAILED = 'failed'
    CANCELLED = 'cancelled'

@dataclass
class Job:
    """Background job specification."""
    job_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    session_id: str = ''
    job_type: str = ''
    status: JobStatus = JobStatus.PENDING
    progress: float = 0.0
    message: str = ''
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    result: Optional[Dict] = None
    error: Optional[str] = None
    pid: Optional[int] = None
    resume_attempts: int = 0
    resume_pending: bool = False
    lease: Optional[str] = None

    def to_dict(self) -> Dict:
        """Convert to dictionary."""
        d = asdict(self)
        d['status'] = self.status.value
        return d

    @classmethod
    def from_dict(cls, data: Dict) -> 'Job':
        """Create from dictionary."""
        data = data.copy()
        data['status'] = JobStatus(data['status'])
        return cls(**data)
JOB_LEASE_NAME = 'watertap_engine_job'
MAX_RESUME_ATTEMPTS = 2
RESUME_RULE = "a job a restart killed is relaunched from its persisted params under its own id when its status is next asked for, at most MAX_RESUME_ATTEMPTS times; a running job's worker holds a long-run lease the deploy drain waits for (HOUSE-RESUMABLE-SIMULATIONS-20261119)"
START_CHECK_RULING_ID = 'HOUSE-LAPTOP-ENGINE-JOBS-AND-RO-OPTIONS-START-CHECK-REFUSAL-NAMES-OCI-20261120'
SERVER_NAME = 'watertap-engine-mcp'

class JobStartRefused(Exception):
    """The laptop's memory start check refused a job before it started: nothing ran and nothing was recorded. Not a
    RuntimeError: a capacity rejection is one, and callers answer the two differently. ``refusal`` is the answer."""

    def __init__(self, refusal: Dict[str, Any]):
        super().__init__(refusal.get('message') or 'job start refused')
        self.refusal = refusal

def start_refusal(what: str) -> Optional[Dict[str, Any]]:
    """The laptop's memory start check for one job about to start: None when it may start, else the refusal to hand
    the agent that asked (suite_lock.engine_job_refusal). Asked at every start; nothing here remembers a pass."""
    try:
        from puran_mcp_support.engineering.engine_job_start import refusal
    except Exception:
        return None
    return refusal(SERVER_NAME, what)

class JobManager:
    """Manager for background jobs.

    Jobs are executed in subprocess to avoid blocking the MCP server.
    Job state is persisted to allow recovery after crashes.
    """

    def __init__(self, jobs_dir: Path, worker_script: Optional[Path]=None, max_concurrent_jobs: int=3):
        """Initialize job manager.

        Args:
            jobs_dir: Directory for job state persistence
            worker_script: Path to worker script (optional)
            max_concurrent_jobs: Maximum live solver subprocesses for this runtime
        """
        if max_concurrent_jobs < 1:
            raise ValueError('max_concurrent_jobs must be at least 1')
        self.jobs_dir = Path(jobs_dir)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.worker_script = worker_script or Path(__file__).parent.parent / 'watertap_engine_mcp.worker.py'
        self.max_concurrent_jobs = max_concurrent_jobs
        self._jobs: Dict[str, Job] = {}
        self._processes: Dict[str, subprocess.Popen] = {}
        self._lock = threading.Lock()
        self._load_jobs()

    def _params_path(self, job_id: str) -> Path:
        return self.jobs_dir / f'{job_id}_params.json'

    def _job_path(self, job_id: str) -> Path:
        """Get path for job state file."""
        return self.jobs_dir / f'{job_id}.json'

    def _load_jobs(self) -> None:
        """Load existing jobs from disk."""
        for path in self.jobs_dir.glob('*.json'):
            try:
                with open(path) as f:
                    data = json.load(f)
                job = Job.from_dict(data)
                self._jobs[job.job_id] = job
                interrupted = job.status == JobStatus.PENDING or (job.status == JobStatus.RUNNING and (not self._pid_is_running(job.pid)))
                if interrupted and self._params_path(job.job_id).exists() and (job.resume_attempts < MAX_RESUME_ATTEMPTS):
                    job.status = JobStatus.PENDING
                    job.resume_pending = True
                    job.error = 'Job interrupted (server restart or crash); relaunched when next asked for'
                    self._save_job(job)
                elif job.status == JobStatus.PENDING:
                    job.status = JobStatus.FAILED
                    job.error = 'Job interrupted before worker start'
                    self._save_job(job)
                elif job.status == JobStatus.RUNNING and (not self._pid_is_running(job.pid)):
                    job.status = JobStatus.FAILED
                    job.error = 'Job interrupted or worker exited unexpectedly'
                    self._save_job(job)
            except (json.JSONDecodeError, KeyError, TypeError):
                continue

    def _pid_is_running(self, pid: Optional[int]) -> bool:
        """Return True when a recorded worker PID still exists."""
        if not pid:
            return False
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    def _save_job(self, job: Job) -> None:
        """Save job state to disk."""
        path = self._job_path(job.job_id)
        _write_json_atomic(path, job.to_dict())

    def _job_log_path(self, job_id: str) -> Path:
        """Get path for a job log file."""
        return self.jobs_dir / f'{job_id}.log'

    def submit(self, session_id: str, job_type: str, params: Optional[Dict]=None) -> Job:
        """Submit a new background job.

        Args:
            session_id: Associated session ID
            job_type: Type of job ("solve", "initialize", "diagnose")
            params: Job-specific parameters

        Returns:
            Created Job instance

        Raises:
            JobStartRefused: on the laptop, available memory is under the house floor (START_CHECK_RULING_ID);
                nothing was recorded or started.
            RuntimeError: the runtime is at its concurrency limit.
        """
        refusal = start_refusal(f'a {job_type} job')
        if refusal is not None:
            raise JobStartRefused(refusal)
        with self._lock:
            active = self._active_job_count()
            if active >= self.max_concurrent_jobs:
                raise RuntimeError(f'Max concurrent jobs ({self.max_concurrent_jobs}) reached. Poll the active solve before submitting another.')
            job = Job(session_id=session_id, job_type=job_type)
            self._jobs[job.job_id] = job
            self._save_job(job)
            self._start_worker(job, params or {})
            return job

    def _active_job_count(self) -> int:
        """Refresh persisted states and count live/pending solver jobs.

        Workers update JSON out of process. Reading those records here avoids
        holding a slot until a client happens to poll ``get_status``.
        """
        active = 0
        for job_id, job in list(self._jobs.items()):
            path = self._job_path(job_id)
            if path.exists():
                try:
                    with open(path) as f:
                        job = Job.from_dict(json.load(f))
                    self._jobs[job_id] = job
                except (json.JSONDecodeError, KeyError, TypeError):
                    pass
            if job.status == JobStatus.PENDING and (not job.resume_pending):
                active += 1
            elif job.status == JobStatus.RUNNING and self._pid_is_running(job.pid):
                active += 1
        return active

    def _start_worker(self, job: Job, params: Dict) -> None:
        """Start a worker process for the job.

        Args:
            job: Job to execute
            params: Job parameters
        """
        params_file = self.jobs_dir / f'{job.job_id}_params.json'
        _write_json_atomic(params_file, {'job_id': job.job_id, 'session_id': job.session_id, 'job_type': job.job_type, 'params': params})
        lease_fd = None
        try:
            try:
                from puran_mcp_support.engineering.long_run_lease import child_lease
                lease_fd, lease_path = child_lease(JOB_LEASE_NAME, job.job_id)
            except Exception:
                lease_fd, lease_path = (None, None)
            log_path = self._job_log_path(job.job_id)
            log_handle = open(log_path, 'ab')
            process = subprocess.Popen([sys.executable, str(self.worker_script), str(params_file)], stdout=log_handle, stderr=log_handle, cwd=str(self.jobs_dir.parent), start_new_session=True, pass_fds=(lease_fd,) if lease_fd is not None else ())
            log_handle.close()
            if lease_fd is not None:
                from puran_mcp_support.engineering.long_run_lease import note_pid
                note_pid(lease_fd, process.pid)
                job.lease = str(lease_path)
            self._processes[job.job_id] = process
            job.status = JobStatus.RUNNING
            job.started_at = datetime.now(timezone.utc).isoformat()
            job.pid = process.pid
            self._save_job(job)
        except Exception as e:
            job.status = JobStatus.FAILED
            job.error = str(e)
            self._save_job(job)
        finally:
            if lease_fd is not None:
                os.close(lease_fd)

    def _relaunch(self, job: Job) -> Job:
        """RESUME_RULE: run an interrupted job again from its persisted params, under its own id. A relaunch is a
        job start: on the laptop it asks the memory start check first (START_CHECK_RULING_ID), and refused, the job
        stays pending for its next status call, its attempt unspent, its message the refusal's."""
        refusal = start_refusal(f'the relaunch of interrupted {job.job_type or 'engine'} job {job.job_id}')
        if refusal is not None:
            job.message = refusal['message']
            self._jobs[job.job_id] = job
            self._save_job(job)
            return job
        payload = json.loads(self._params_path(job.job_id).read_text())
        job.resume_attempts += 1
        job.resume_pending = False
        job.error = None
        job.message = f'relaunched after an interruption (attempt {job.resume_attempts})'
        self._jobs[job.job_id] = job
        self._start_worker(job, payload.get('params') or {})
        return job

    def get_status(self, job_id: str) -> Optional[Job]:
        """Get current status of a job.

        Args:
            job_id: Job ID to query

        Returns:
            Job instance or None if not found
        """
        with self._lock:
            path = self._job_path(job_id)
            if path.exists():
                try:
                    with open(path) as f:
                        data = json.load(f)
                    self._jobs[job_id] = Job.from_dict(data)
                except (json.JSONDecodeError, KeyError, TypeError):
                    pass
            job = self._jobs.get(job_id)
            if job and job.resume_pending:
                job = self._relaunch(job)
            if job and job_id in self._processes:
                process = self._processes[job_id]
                if process.poll() is not None:
                    path = self._job_path(job_id)
                    if path.exists():
                        with open(path) as f:
                            data = json.load(f)
                        job = Job.from_dict(data)
                        self._jobs[job_id] = job
                    del self._processes[job_id]
            elif job and job.status == JobStatus.RUNNING and (not self._pid_is_running(job.pid)):
                path = self._job_path(job_id)
                if path.exists():
                    try:
                        with open(path) as f:
                            data = json.load(f)
                        reloaded = Job.from_dict(data)
                        if reloaded.status == JobStatus.RUNNING:
                            reloaded.status = JobStatus.FAILED
                            reloaded.error = 'Job exited without final status'
                            self._save_job(reloaded)
                        self._jobs[job_id] = reloaded
                        job = reloaded
                    except (json.JSONDecodeError, KeyError, TypeError):
                        pass
            if job and job.lease and (job.status not in (JobStatus.PENDING, JobStatus.RUNNING)):
                from puran_mcp_support.engineering.long_run_lease import release
                release(Path(job.lease))
            return job

    def get_result(self, job_id: str) -> Optional[Dict]:
        """Get result of a completed job.

        Args:
            job_id: Job ID to query

        Returns:
            Result dict or None if not available
        """
        job = self.get_status(job_id)
        if job and job.status == JobStatus.COMPLETED:
            return job.result
        return None

    def cancel(self, job_id: str) -> bool:
        """Cancel a running job.

        Args:
            job_id: Job to cancel

        Returns:
            True if cancelled, False if not found or not cancellable
        """
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return False
            if job.status not in (JobStatus.PENDING, JobStatus.RUNNING):
                return False
            if job_id in self._processes:
                process = self._processes[job_id]
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                del self._processes[job_id]
            job.status = JobStatus.CANCELLED
            job.completed_at = datetime.now(timezone.utc).isoformat()
            job.message = 'Job was cancelled'
            job.error = 'Job was cancelled'
            self._save_job(job)
            return True

    def list_jobs(self, session_id: Optional[str]=None, status: Optional[JobStatus]=None) -> List[Job]:
        """List jobs with optional filtering.

        Args:
            session_id: Filter by session
            status: Filter by status

        Returns:
            List of matching jobs
        """
        with self._lock:
            jobs = list(self._jobs.values())
            if session_id is not None:
                jobs = [j for j in jobs if j.session_id == session_id]
            if status is not None:
                jobs = [j for j in jobs if j.status == status]
            return sorted(jobs, key=lambda j: j.created_at, reverse=True)

    def cleanup_old_jobs(self, max_age_hours: int=24) -> int:
        """Remove jobs older than max_age_hours.

        Args:
            max_age_hours: Maximum age in hours

        Returns:
            Number of jobs removed
        """
        with self._lock:
            removed = 0
            cutoff = datetime.now(timezone.utc).timestamp() - max_age_hours * 3600
            for job_id, job in list(self._jobs.items()):
                if job.status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED):
                    try:
                        created = datetime.fromisoformat(job.created_at.replace('Z', '+00:00'))
                        if created.timestamp() < cutoff:
                            path = self._job_path(job_id)
                            if path.exists():
                                path.unlink()
                            params_file = self.jobs_dir / f'{job_id}_params.json'
                            if params_file.exists():
                                params_file.unlink()
                            del self._jobs[job_id]
                            removed += 1
                    except (ValueError, TypeError):
                        continue
            return removed

    def update_job(self, job_id: str, status: Optional[JobStatus]=None, progress: Optional[float]=None, message: Optional[str]=None, result: Optional[Dict]=None, error: Optional[str]=None) -> None:
        """Update job state (called by worker process).

        Args:
            job_id: Job to update
            status: New status
            progress: Progress percentage (0-100)
            message: Status message
            result: Final result (for completed jobs)
            error: Error message (for failed jobs)
        """
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            if status is not None:
                job.status = status
            if progress is not None:
                job.progress = progress
            if message is not None:
                job.message = message
            if result is not None:
                job.result = result
            if error is not None:
                job.error = error
            if status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED):
                job.completed_at = datetime.now(timezone.utc).isoformat()
            self._save_job(job)

def _write_json_atomic(path: Path, data: Dict[str, Any]) -> None:
    """Write JSON atomically to avoid leaving truncated job files behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f'.{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp')
    payload = json.dumps(data, indent=2, default=str)
    try:
        with open(tmp_path, 'w') as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass

def update_job_from_worker(jobs_dir: Path, job_id: str, **kwargs) -> None:
    """Update job state from worker process.

    This writes directly to the job file since the worker is a separate process.

    Args:
        jobs_dir: Jobs directory
        job_id: Job to update
        **kwargs: Fields to update
    """
    job_path = jobs_dir / f'{job_id}.json'
    if not job_path.exists():
        return
    with open(job_path) as f:
        data = json.load(f)
    for key, value in kwargs.items():
        if key == 'status':
            data[key] = value.value if isinstance(value, JobStatus) else value
        else:
            data[key] = value
    if data.get('status') in ('completed', 'failed', 'cancelled'):
        data['completed_at'] = datetime.now(timezone.utc).isoformat()
    _write_json_atomic(job_path, data)
