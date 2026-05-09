"""Daemon client — sends commands to the persistent browser daemon."""

import asyncio
import json
import os
import sys


def is_daemon_running(instance_id="default"):
    """Check if daemon is running."""
    from ._utils import read_pid_file
    from .instance_config import get_pid_path
    pid = read_pid_file(get_pid_path(instance_id))
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


async def ensure_daemon(browser="firefox", instance_id="default"):
    """Start daemon if not running. Waits for socket."""
    from .instance_config import get_socket_path, get_pid_path
    socket_path = get_socket_path(instance_id)
    pid_path = get_pid_path(instance_id)

    if is_daemon_running(instance_id) and os.path.exists(socket_path):
        return

    # Clean stale files
    for p in (socket_path, pid_path):
        try:
            os.unlink(p)
        except FileNotFoundError:
            pass

    # Start daemon in background
    # Use absolute path to package so it works from any CWD
    src_dir = os.path.dirname(os.path.abspath(__file__))
    project_dir = os.path.dirname(src_dir)
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "src.daemon", "start",
        "--browser", browser,
        "--instance", instance_id,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=project_dir,
    )
    _, stderr_bytes = await proc.communicate()

    if proc.returncode and proc.returncode != 0:
        stderr = stderr_bytes.decode() if stderr_bytes else ""
        from .instance_config import get_log_path
        raise RuntimeError(
            f"Daemon failed to start (exit {proc.returncode}). "
            f"{stderr[:200].strip() or f'Check {get_log_path(instance_id)}'}"
        )

    # Wait for socket to appear and become connectable
    for i in range(60):
        if os.path.exists(socket_path):
            # Verify socket is actually listening (not just file created)
            try:
                r, w = await asyncio.open_unix_connection(socket_path)
                w.close()
                await w.wait_closed()
                return
            except (ConnectionRefusedError, OSError):
                pass  # Socket file exists but server not ready yet
        await asyncio.sleep(0.5)

    from .instance_config import get_log_path
    raise RuntimeError(
        "Daemon failed to start within 30s. "
        f"Check {get_log_path(instance_id)} for errors."
    )


async def send_command(action, params=None, timeout=120, browser="firefox",
                       instance_id="default"):
    """Send command to daemon and return response dict.

    Auto-starts daemon if not running.
    """
    from .instance_config import get_socket_path
    socket_path = get_socket_path(instance_id)

    await ensure_daemon(browser=browser, instance_id=instance_id)

    reader, writer = await asyncio.open_unix_connection(
        socket_path, limit=32 * 1024 * 1024)  # 32MB limit for full-page screenshots
    try:
        request = {
            "id": 1,
            "action": action,
            "params": params or {},
        }
        writer.write(json.dumps(request).encode() + b"\n")
        await writer.drain()

        line = await asyncio.wait_for(reader.readline(), timeout=timeout)
        if not line:
            raise ConnectionError("Daemon closed connection")
        return json.loads(line)
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
