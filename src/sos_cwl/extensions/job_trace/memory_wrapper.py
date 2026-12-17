"""Wraps a job's command to trace its memory. Run as a script (no imports from the package):

    python -I -S memory_wrapper.py RESULTS COMMAND [ARG...]

It runs COMMAND, writes the kernel's peak of its largest process (ru_maxrss) to RESULTS/<its own pid> if that is
above what COMMAND inherits (the memory of this script's forked process, measured right before the exec), and exits
as COMMAND did. The runner's own child would inherit the runner's peak instead, which is much larger.

COMMAND gets SIGTERM from this script (cwltool's time limit) and dies with it (cwltool kills its commands on exit).
"""

import ctypes
import os
import resource
import signal
import sys

PR_SET_PDEATHSIG = 1
EXEC_MARGIN_KIB = 4096  # what the forked process still maps in execvp, and the kernel's counters' inaccuracy


def own_peak() -> int:
    """The peak memory of this script's process since its exec (VmHWM), in KiB."""
    with open("/proc/self/status") as status:
        return next(int(line.split()[1]) for line in status if line.startswith("VmHWM:"))


def main(results: str, command: list[str]) -> None:
    wrapper = os.getpid()
    for sig in (signal.SIGINT, signal.SIGQUIT):  # left to COMMAND: they reach the whole process group
        signal.signal(sig, signal.SIG_IGN)
    prctl = ctypes.CDLL(None, use_errno=True).prctl  # loaded before the fork, so the child only calls it
    os.get_exec_path()  # imports what execvp needs before the fork, so the child does not
    inherited_read, inherited_write = os.pipe()  # closed at exec
    pid = os.fork()
    if pid == 0:  # the command
        for sig in (signal.SIGINT, signal.SIGQUIT):
            signal.signal(sig, signal.SIG_DFL)
        prctl(PR_SET_PDEATHSIG, signal.SIGKILL)
        if os.getppid() != wrapper:  # died before prctl
            os._exit(128 + signal.SIGKILL)
        os.write(inherited_write, str(own_peak()).encode())  # what COMMAND inherits: as late as possible
        try:
            os.execvp(command[0], command)
        except OSError as e:  # as a shell: not found 127, not executable 126
            os.write(inherited_write, b" no exec")
            print(f"{command[0]}: {e.strerror}", file=sys.stderr)
            os._exit(127 if isinstance(e, FileNotFoundError) else 126)
    os.close(inherited_write)
    signal.signal(signal.SIGTERM, lambda sig, _: os.kill(pid, sig))
    with open(inherited_read, "rb") as pipe:
        inherited = pipe.read()  # until the exec closes it; not digits if the child did not get that far
    _, status, usage = os.wait4(pid, 0)  # retried by Python when SIGTERM interrupts it
    with open(os.path.join(results, str(wrapper)), "w") as f:
        if inherited.isdigit() and usage.ru_maxrss > int(inherited) + EXEC_MARGIN_KIB:
            f.write(str(usage.ru_maxrss * 1024))  # KiB
    if os.WIFSIGNALED(status):
        sig = os.WTERMSIG(status)
        if sig != signal.SIGKILL:  # has no handler to reset
            signal.signal(sig, signal.SIG_DFL)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))  # no core dump of this script
        os.kill(wrapper, sig)
    sys.exit(os.waitstatus_to_exitcode(status))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
