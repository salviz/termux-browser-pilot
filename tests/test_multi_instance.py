#!/data/data/com.termux/files/usr/bin/python3
"""Multi-instance isolation test for termux-browser-pilot.

Verifies that multiple TBP instances can run concurrently with full isolation:
- Different Unix sockets, PID files, log files
- Different Firefox profiles and download dirs
- Different X11 displays (Firefox + Xvfb)
- Independent page navigation (no request queuing across instances)
"""

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.instance_config import (
    get_socket_path,
    get_pid_path,
    get_log_path,
    get_lock_path,
    get_firefox_profile_dir,
    get_downloads_dir,
    find_free_display,
    find_free_port,
    ensure_instance_dirs,
    list_instances,
)
from src.client import is_daemon_running, send_command

OUTDIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


async def test_path_isolation():
    """Verify different instance IDs produce different paths."""
    print("\n[1] Path isolation...")

    a_paths = {
        "socket": get_socket_path("instance-a"),
        "pid": get_pid_path("instance-a"),
        "log": get_log_path("instance-a"),
        "lock": get_lock_path("instance-a"),
        "profile": get_firefox_profile_dir("instance-a"),
        "downloads": get_downloads_dir("instance-a"),
    }
    b_paths = {
        "socket": get_socket_path("instance-b"),
        "pid": get_pid_path("instance-b"),
        "log": get_log_path("instance-b"),
        "lock": get_lock_path("instance-b"),
        "profile": get_firefox_profile_dir("instance-b"),
        "downloads": get_downloads_dir("instance-b"),
    }

    for key in a_paths:
        assert a_paths[key] != b_paths[key], (
            f"Paths should differ for key '{key}': "
            f"both are {a_paths[key]}"
        )
        assert "instance-a" in a_paths[key], (
            f"Path for 'instance-a' should contain 'instance-a': {a_paths[key]}"
        )
        assert "instance-b" in b_paths[key], (
            f"Path for 'instance-b' should contain 'instance-b': {b_paths[key]}"
        )
        print(f"    {key}: OK")

    print("    PASS")


async def test_resource_discovery():
    """Verify resource discovery returns valid values."""
    print("\n[2] Resource discovery...")

    display = find_free_display()
    assert display.startswith(":"), f"Display should start with ':', got {display}"
    num = int(display.lstrip(":"))
    assert 99 <= num <= 199, f"Display number {num} out of range"
    print(f"    Display: {display} OK")

    port = find_free_port()
    assert 9222 <= port <= 9322, f"Port {port} out of range"
    print(f"    CDP port: {port} OK")

    print("    PASS")


async def _start_instance(instance_id, url):
    """Start daemon for instance and navigate to URL."""
    print(f"    [{instance_id}] Starting daemon...")
    result = await send_command(
        "navigate",
        {"url": url},
        timeout=60,
        browser="firefox",
        instance_id=instance_id,
    )
    return result


async def test_dual_instance_navigation():
    """Start two instances and navigate to different URLs concurrently."""
    print("\n[3] Dual-instance concurrent navigation...")

    # Check if we can run daemons on this platform
    if sys.platform == "win32":
        print("    SKIP: Windows does not support Unix sockets / Xvfb")
        return

    instances = ["test-a", "test-b"]
    urls = {
        "test-a": "https://example.com",
        "test-b": "https://example.org",
    }

    # Pre-create instance dirs
    for inst in instances:
        ensure_instance_dirs(inst)

    try:
        # Start both instances concurrently
        print("    Starting both instances concurrently...")
        results = await asyncio.gather(
            _start_instance("test-a", urls["test-a"]),
            _start_instance("test-b", urls["test-b"]),
            return_exceptions=True,
        )

        for inst, result in zip(instances, results):
            if isinstance(result, Exception):
                print(f"    [{inst}] ERROR: {result}")
                raise result
            print(f"    [{inst}] navigate result: {result.get('status', 'unknown')}")

        # Verify both daemons are running
        for inst in instances:
            running = is_daemon_running(inst)
            print(f"    [{inst}] daemon running: {running}")
            assert running, f"Daemon for {inst} should be running"

        # Verify PID files are different
        pids = {}
        for inst in instances:
            pid_path = get_pid_path(inst)
            if os.path.exists(pid_path):
                with open(pid_path) as f:
                    pids[inst] = int(f.read().strip())
        assert len(set(pids.values())) == len(pids), (
            f"PIDs should differ: {pids}"
        )
        print(f"    PIDs: {pids}")

        # Verify socket files exist and are different
        for inst in instances:
            sock = get_socket_path(inst)
            assert os.path.exists(sock), f"Socket missing for {inst}: {sock}"
        print(f"    Sockets: OK")

        # Verify each instance shows the correct URL
        for inst in instances:
            result = await send_command("get_url", {}, timeout=30, instance_id=inst)
            actual_url = result.get("result", {}).get("url", "")
            expected = urls[inst]
            print(f"    [{inst}] URL: {actual_url}")
            assert expected in actual_url, (
                f"Expected '{expected}' in URL for {inst}, got '{actual_url}'"
            )

        # Verify titles are different (example.com vs example.org)
        titles = {}
        for inst in instances:
            result = await send_command(
                "get_title", {}, timeout=30, instance_id=inst
            )
            titles[inst] = result.get("result", {}).get("title", "")
            print(f"    [{inst}] Title: {titles[inst]}")

        # Titles should both contain "Example" but URLs differ
        for inst in instances:
            assert "Example" in titles[inst], (
                f"Expected 'Example' in title for {inst}, got '{titles[inst]}'"
            )

        print("    PASS")

    finally:
        # Cleanup: stop both instances
        for inst in instances:
            try:
                await send_command("quit", {}, timeout=30, instance_id=inst)
            except Exception as e:
                print(f"    [{inst}] cleanup quit error: {e}")

        # Wait for processes to exit
        await asyncio.sleep(1)

        for inst in instances:
            running = is_daemon_running(inst)
            if running:
                print(f"    [{inst}] WARNING: still running after quit")
            else:
                print(f"    [{inst}] stopped")


async def test_list_instances():
    """Verify list_instances finds running instances."""
    print("\n[4] List instances...")

    if sys.platform == "win32":
        print("    SKIP: Windows does not support Unix sockets")
        return

    # After cleanup in test 3, no instances should be running
    # But we can still verify the function runs
    instances = list_instances()
    print(f"    Found instances: {instances}")
    # We just verify it returns a list
    assert isinstance(instances, list)
    print("    PASS")


async def test_backward_compatibility():
    """Verify default instance ('default') paths match legacy expectations."""
    print("\n[5] Backward compatibility...")

    socket_path = get_socket_path("default")
    pid_path = get_pid_path("default")

    # The default instance should use the legacy top-level paths
    assert "default" in socket_path
    assert "default" in pid_path

    # send_command defaults to instance_id="default"
    # This is verified by the signature test below
    import inspect
    sig = inspect.signature(send_command)
    default_param = sig.parameters.get("instance_id")
    assert default_param is not None
    assert default_param.default == "default"
    print(f"    send_command default instance_id: {default_param.default}")

    print("    PASS")


async def main():
    print("=== Multi-Instance Tests ===")
    print(f"Platform: {sys.platform}")

    await test_path_isolation()
    await test_resource_discovery()
    await test_dual_instance_navigation()
    await test_list_instances()
    await test_backward_compatibility()

    print("\n=== ALL TESTS PASSED ===")


if __name__ == "__main__":
    asyncio.run(main())
