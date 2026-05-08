"""Instance-aware configuration and resource discovery for multi-instance TBP.

Each browser instance gets isolated resources (socket, PID file, display,
profile directory). The default instance ID is \"default\" for backward
compatibility.
"""

import glob
import os
import socket

BASE_DIR = os.path.expanduser("~/.tbp")
INSTANCES_DIR = os.path.join(BASE_DIR, "instances")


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
    lock_file = f"/tmp/.X{display_num}-lock"
    unix_socket = f"/tmp/.X11-unix/X{display_num}"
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
    return False


def find_free_display(start=99, end=199):
    """Find the first available X11 display number.

    Scans /tmp for existing X11 lock files and Unix sockets.
    Returns display string like \":99\".
    """
    for display_num in range(start, end + 1):
        if not _is_display_in_use(display_num):
            return f":{display_num}"
    raise RuntimeError(
        f"No free X11 display found in range :{start}-:{end}"
    )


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
