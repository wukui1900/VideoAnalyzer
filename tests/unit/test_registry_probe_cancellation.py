"""Cancellation remains optional for CLI probes and interrupts GUI subprocesses."""
from __future__ import annotations

import subprocess
import sys
from threading import Event, Thread

import pytest

from video_analyzer.adapters import registry
from video_analyzer.adapters.ffmpeg.runner import CancelToken, Cancelled


def test_precancelled_probe_never_starts_tool_discovery(monkeypatch):
    token = CancelToken()
    token.cancel()

    def unexpected_lookup(_name):
        pytest.fail("a cancelled startup probe still searched for tools")

    monkeypatch.setattr(registry.shutil, "which", unexpected_lookup)
    with pytest.raises(Cancelled):
        registry.probe(cancel=token)


def test_default_probe_execution_keeps_synchronous_subprocess_contract(monkeypatch):
    result = subprocess.CompletedProcess(["tool", "--help"], 0, "help", "")
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return result

    monkeypatch.setattr(registry.subprocess, "run", run)
    assert registry._run_probe(["tool", "--help"], timeout=20) is result
    assert calls == [(["tool", "--help"], {
        "capture_output": True, "text": True, "timeout": 20, "check": False,
    })]


def test_cancelling_tool_probe_terminates_the_running_process(monkeypatch):
    token = CancelToken()
    started = Event()
    processes = []
    errors = []
    popen = subprocess.Popen

    def record_process(*args, **kwargs):
        process = popen(*args, **kwargs)
        processes.append(process)
        started.set()
        return process

    def probe():
        try:
            registry._run_probe(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                timeout=20, cancel=token,
            )
        except Exception as exc:
            errors.append(exc)

    monkeypatch.setattr(subprocess, "Popen", record_process)
    thread = Thread(target=probe)
    thread.start()
    try:
        assert started.wait(2)
        token.cancel()
        thread.join(2)
        assert not thread.is_alive(), "cancel waited for the 20-second probe timeout"
        assert len(errors) == 1 and isinstance(errors[0], Cancelled)
        assert processes[0].poll() is not None
    finally:
        token.cancel()
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=2)
        thread.join(2)
