"""Instance-aware configuration and resource discovery for multi-instance TBP.

Each browser instance gets isolated resources (socket, PID file, display,
profile directory). The default instance ID is "default" for backward
compatibility.
"""

import glob
import os
import socket
import tempfile

try:
    import fcntl
except ImportError:
    fcntl = None

BASE_DIR = os.path.expanduser("~/.tbp")
INSTANCES_DIR = os.path.join(BASE_DIR, "instances")
DISPLAY_ALLOC_DIR = os.path.join(BASE_DIR, ".display_alloc")
DISPLAY_ALLOC_LOCK = os.path.join(BASE_DIR, ".display_alloc.lock")


def get_instance_dir(instance_id="default"):
    """Return the base directory for an instance."""
    return os.path.join(INSTANCES_DIR, instance_id)


def get_socket_path(instance_id="default"):
    return os.path.join(get_instance_dir(instance_id), "daemon.sock")


def get_pid_path(instance_id="default"):
    return os.path.join(get_instance_dir(instance_id), "daemon.pid")


def get_log_path(instance_id="default"):
    return os.path.join(get_instance_dir(instance_id), "daemon.log")


def get_lock_path(instance_id="default"):
    return os.path.join(get_instance_dir(instance_id), ".lock")


def get_firefox_profile_dir(instance_id="default"):
    return os.path.join(get_instance_dir(instance_id), "firefox_profile")


def get_downloads_dir(instance_id="default"):
    return os.path.join(get_instance_dir(instance_id), "downloads")


def get_sessions_dir():
    return os.path.join(BASE_DIR, "sessions")


def get_profiles_dir():
    return os.path.join(BASE_DIR, "profiles")


def get_auth_dir():
    return os.path.join(BASE_DIR, "auth")


def ensure_instance_dirs(instance_id="default"):
    """Create all required directories for an instance."""
    d = get_instance_dir(instance_id)
    for sub in ("", "firefox_profile", "downloads"):
        os.makedirs(os.path.join(d, sub), mode=0o700, exist_ok=True)
    return d


def list_instances():
    """Return list of existing instance IDs (directories under ~/.tbp/instances)."""
    if not os.path.isdir(INSTANCES_DIR):
        return []
    return sorted(
        name for name in os.listdir(INSTANCES_DIR)
        if os.path.isdir(os.path.join(INSTANCES_DIR, name))
    )


def _is_display_in_use(display_num):
    """Check if an X11 display number is currently in use."""
    tmpdir = tempfile.gettempdir()
    lock_file = os.path.join(tmpdir, f".X{display_num}-lock")
    unix_socket = os.path.join(tmpdir, f".X11-unix/X{display_num}")
    if os.path.exists(lock_file) or os.path.exists(unix_socket):
        # Verify the lock file references a live process
        if os.path.exists(lock_file):
            try:
                with open(lock_file, "r") as f:
                    pid_str = f.read().strip()
                if pid_str:
                    # Xvfb lock files may contain PID as hex or decimal
                    pid = int(pid_str, 0)
                    os.kill(pid, 0)
                    return True
            except (ValueError, OSError, ProcessLookupError):
                # Stale lock file
                pass
        # Socket exists but lock file is stale/missing — still in use
        if os.path.exists(unix_socket):
            return True

    # Check our reservation file (prevents race when two instances start
    # simultaneously and Xvfb hasn't written its lock file yet).
    reserve_file = os.path.join(DISPLAY_ALLOC_DIR, str(display_num))
    if os.path.exists(reserve_file):
        try:
            with open(reserve_file, "r") as f:
                pid_str = f.read().strip()
            if pid_str:
                pid = int(pid_str, 0)
                os.kill(pid, 0)
                return True
        except (ValueError, OSError, ProcessLookupError):
            # Stale reservation — clean it up
            try:
                os.unlink(reserve_file)
            except OSError:
                pass

    return False


def _find_and_reserve_display(start, end):
    """Find and atomically reserve a free display number."""
    os.makedirs(DISPLAY_ALLOC_DIR, exist_ok=True)
    for display_num in range(start, end + 1):
        if not _is_display_in_use(display_num):
            reserve_file = os.path.join(DISPLAY_ALLOC_DIR, str(display_num))
            with open(reserve_file, "w") as f:
                f.write(str(os.getpid()))
            return f":{display_num}"
    raise RuntimeError(
        f"No free X11 display found in range :{start}-:{end}"
    )


def find_free_display(start=99, end=199):
    """Find the first available X11 display number.

    Scans $TMPDIR (or /tmp) for existing X11 lock files and Unix sockets,
    plus internal reservation files to avoid races during concurrent startup.
    Returns display string like ":99".
    """
    # Serialize concurrent display allocation via flock so two processes
    # can't reserve the same display before Xvfb writes its lock file.
    if fcntl is not None:
        os.makedirs(os.path.dirname(DISPLAY_ALLOC_LOCK), exist_ok=True)
        with open(DISPLAY_ALLOC_LOCK, "w") as lock_f:
            fcntl.flock(lock_f, fcntl.LOCK_EX)
            return _find_and_reserve_display(start, end)
    else:
        return _find_and_reserve_display(start, end)


def release_display(display):
    """Remove the reservation for a display number (e.g. ':99')."""
    display_num = display.lstrip(":")
    reserve_file = os.path.join(DISPLAY_ALLOC_DIR, str(display_num))
    try:
        os.unlink(reserve_file)
    except FileNotFoundError:
        pass


def _is_port_free(port):
    """Check if a TCP port is available on 127.0.0.1."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def find_free_port(start=9222, end=9322):
    """Find the first available TCP port for CDP.

    Tests by briefly binding to each port.
    """
    for port in range(start, end + 1):
        if _is_port_free(port):
            return port
    raise RuntimeError(
        f"No free port found in range {start}-{end}"
    )
