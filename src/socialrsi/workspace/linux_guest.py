"""Linux child bootstrap. Never load a model program until both kernel filters are active.

This file is started with -I -S, in a fresh directory. It uses only the standard
library and system libseccomp. No preexec_fn is used in the threaded parent.
"""
from __future__ import annotations

import ctypes as c
import errno
import os
from pathlib import Path
import platform
import resource
import runpy
import signal
import sys


# linux/landlock.h. ABI 3 includes truncate. All rights through bit 14 are handled.
_READ = (1 << 2) | (1 << 3)
_EXECUTE = 1
_FILE_RW = (1 << 1) | (1 << 2) | (1 << 14)
_WORK = _READ | _FILE_RW | (1 << 4) | (1 << 5) | (1 << 7) | (1 << 8) | (1 << 13)
_FS = (1 << 15) - 1


class _Beneath(c.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", c.c_uint64), ("parent_fd", c.c_int32)]


def _check(result):
    if result < 0:
        code = c.get_errno()
        raise OSError(code, os.strerror(code))
    return result


def _restrict_files(libc, libraries, tests):
    if platform.machine() not in ("x86_64", "aarch64"):
        raise RuntimeError("supported Linux architectures are x86_64 and aarch64")
    create, add, restrict = 444, 445, 446
    abi = libc.syscall(create, 0, 0, 1)
    if abi < 3:
        raise RuntimeError(f"Landlock ABI >= 3 required, got {abi}. Check the enclosing sandbox/kernel.")
    rights = c.c_uint64(_FS)
    rules = _check(libc.syscall(create, c.byref(rights), c.sizeof(rights), 0))

    def allow(path, access):
        fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
        try:
            rule = _Beneath(access, fd)
            _check(libc.syscall(add, rules, 1, c.byref(rule), 0))
        finally:
            os.close(fd)

    try:
        allow(".", _WORK)
        allow(os.environ["TMPDIR"], _WORK)
        allow("/dev/null", _FILE_RW & ~(1 << 14))
        for directory in {*libraries, "/usr/lib", "/usr/lib64", "/lib", "/lib64"}:
            if Path(directory).is_dir():
                allow(directory, _READ)
        if tests:
            # Only the checked policy workflow needs a separate pytest interpreter.
            allow(sys.executable, _EXECUTE | (1 << 2))
            config = Path(sys.executable).parent.parent / "pyvenv.cfg"
            if config.exists():
                allow(config, 1 << 2)
            for loader in ("/lib64/ld-linux-x86-64.so.2", "/lib/ld-linux-aarch64.so.1"):
                if os.path.exists(loader):
                    allow(loader, _EXECUTE | (1 << 2))
            if Path("/etc/ld.so.cache").is_file():
                allow("/etc/ld.so.cache", 1 << 2)
        _check(libc.syscall(restrict, rules, 0))
    finally:
        os.close(rules)


def _restrict_syscalls(lib, tests):
    """Default-deny, including sockets, ptrace, signalling peers and changing process groups."""
    allow = 0x7FFF0000
    # ENOSYS permits libc to use its older syscall paths on mixed kernel/libc versions.
    lib.seccomp_init.restype = c.c_void_p
    ctx = c.c_void_p(lib.seccomp_init(0x00050000 | errno.ENOSYS))
    if not ctx:
        raise RuntimeError("seccomp_init failed")
    names = """
        read write readv writev pread64 pwrite64 fstat newfstatat stat lstat statx statfs fstatfs
        open openat close close_range lseek fcntl dup dup2 dup3 getdents64 readlink readlinkat
        access faccessat faccessat2 ftruncate truncate fsync fdatasync getcwd chdir fchdir
        rename renameat renameat2 unlink unlinkat rmdir mkdir mkdirat umask utimensat
        brk mmap mremap mprotect munmap madvise mlock munlock futex set_tid_address
        set_robust_list rseq arch_prctl rt_sigaction rt_sigprocmask rt_sigreturn sigaltstack
        getpid getppid gettid getuid geteuid getgid getegid getgroups getpgrp
        clock_gettime clock_nanosleep gettimeofday time nanosleep sched_yield sched_getaffinity
        getrandom getrusage times uname sysinfo getrlimit restart_syscall
        select pselect6 poll ppoll epoll_create1 epoll_ctl epoll_wait epoll_pwait
        exit exit_group
    """.split()
    if tests:
        names += "pipe pipe2 vfork execve wait4 waitid".split()
        if platform.machine() == "aarch64":
            names.append("clone")  # No vfork syscall on arm64.
    try:
        for name in names:
            number = lib.seccomp_syscall_resolve_name(name.encode())
            if number >= 0 and lib.seccomp_rule_add(ctx, allow, number, 0):
                raise RuntimeError(f"seccomp rule failed for {name}")
        if lib.seccomp_load(ctx):
            raise RuntimeError("seccomp_load failed")
    finally:
        lib.seccomp_release(ctx)


def main():
    libc = c.CDLL(None, use_errno=True)
    seccomp = c.CDLL("libseccomp.so.2")
    _check(libc.prctl(1, signal.SIGKILL, 0, 0, 0))  # PR_SET_PDEATHSIG
    _check(libc.prctl(38, 1, 0, 0, 0))  # PR_SET_NO_NEW_PRIVS
    for kind, value in ((resource.RLIMIT_AS, 512 << 20), (resource.RLIMIT_CORE, 0),
                        (resource.RLIMIT_FSIZE, 8 << 20), (resource.RLIMIT_NOFILE, 64),
                        (resource.RLIMIT_CPU, 300)):
        hard = resource.getrlimit(kind)[1]
        limit = value if hard == resource.RLIM_INFINITY else min(value, hard)
        resource.setrlimit(kind, (limit, limit))
    worker, mode, *packages = sys.argv[1:]
    tests = mode == "checked"
    libraries = [p for p in sys.path if p and Path(p).is_dir()] + packages
    _restrict_files(libc, libraries, tests)
    _restrict_syscalls(seccomp, tests)
    sys.path.extend(packages)
    sys.argv = [worker]
    runpy.run_path(worker, run_name="__main__")


if __name__ == "__main__":
    main()
