"""Job trace: how each job ran, a `job` record per job in the run trace.

extension.py       JobTraceExtension: `--job-trace`, `--job-trace-logs`
job.py             JobTrace: one job's `job` record and logs
inputs.py          what CWL knows about a job's inputs, for its `job` record
memory.py          MemorySampler: the peak memory of the jobs' commands, sampled in a process of its own
memory_wrapper.py  wraps each command to trace its memory: the kernel's peak of its largest process
"""

from .extension import JobTraceExtension
from .job import CommandMeasurement

__all__ = ["CommandMeasurement", "JobTraceExtension"]
