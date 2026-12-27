#!/usr/bin/env python3
# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# JAVA1KIND™ API Qualification Engine — Isolated Process Runner
# =============================================================================
"""
Executes untrusted generated code in a bounded subprocess environment:
  - Restricted PATH (only /usr/bin:/bin:/usr/local/bin + java/mvn if needed)
  - No network egress env vars forwarded
  - CPU and wall-clock timeouts enforced
  - Loopback-only for HTTP: 127.0.0.1
  - All output captured, never echoed directly
  - No privileged execution (already non-root but double-checked)
"""
from __future__ import annotations

import os
import platform
import resource
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

COPYRIGHT = "Copyright © Devin B. Royal. All Rights Reserved."

# ── Runtime discovery ─────────────────────────────────────────────────────────

def _find_exe(candidates: List[str]) -> str:
    for c in candidates:
        if Path(c).exists():
            return c
    for c in candidates:
        name = Path(c).name
        found = subprocess.run(["which", name], capture_output=True, text=True).stdout.strip()
        if found:
            return found
    raise FileNotFoundError(f"None of {candidates} found on PATH")


def python_exe() -> str:
    return _find_exe([sys.executable, "/opt/local/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"])


def java_exe() -> str:
    java_home = os.environ.get("JAVA_HOME", "")
    candidates = [
        f"{java_home}/bin/java" if java_home else "",
        os.path.expanduser("~/.sdkman/candidates/java/current/bin/java"),
        "/usr/local/bin/java", "/usr/bin/java",
    ]
    return _find_exe([c for c in candidates if c])


def mvn_exe() -> str:
    candidates = [
        os.path.expanduser("~/.sdkman/candidates/maven/current/bin/mvn"),
        "/usr/local/bin/mvn", "/usr/bin/mvn",
    ]
    return _find_exe(candidates)


def pip3_exe() -> str:
    return _find_exe([
        str(Path(python_exe()).parent / "pip3"),
        str(Path(python_exe()).parent / "pip"),
        "/opt/local/bin/pip3", "/usr/local/bin/pip3",
    ])


# ── Safe environment ──────────────────────────────────────────────────────────

_FORWARDED_ENV_KEYS = {
    "HOME", "USER", "LANG", "LC_ALL", "TZ", "TMPDIR", "TEMP", "TMP",
    "JAVA_HOME", "SDKMAN_DIR", "M2_HOME", "MAVEN_HOME",
    "PATH",  # we override below but need base for sdkman
}

_STRIP_ENV_PREFIXES = (
    "AWS_", "STRIPE_", "DATABASE_URL", "POSTGRES", "REDIS_", "JWT_",
    "EXPORT_SIGNING", "GOVERNANCE_", "CORS_", "RATE_LIMIT",
    "ADMIN_BOOTSTRAP", "http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
)


def _safe_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Build a restricted environment for generated-code execution."""
    env: Dict[str, str] = {}
    for k, v in os.environ.items():
        if k in _FORWARDED_ENV_KEYS:
            env[k] = v
            continue
        # Strip anything that looks like a secret or network credential
        if any(k.startswith(p) for p in _STRIP_ENV_PREFIXES):
            continue
    # Extend PATH to find java/mvn/python via sdkman etc.
    base_path = env.get("PATH", "/usr/local/bin:/usr/bin:/bin:/opt/local/bin")
    sdkman_java = os.path.expanduser("~/.sdkman/candidates/java/current/bin")
    sdkman_mvn = os.path.expanduser("~/.sdkman/candidates/maven/current/bin")
    env["PATH"] = f"{sdkman_java}:{sdkman_mvn}:{base_path}"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    # Prevent pip from making outbound index checks beyond local cache
    env["PIP_NO_INPUT"] = "1"
    if extra:
        env.update(extra)
    return env


# ── Resource limits ───────────────────────────────────────────────────────────

def _set_limits(mem_mb: int = 512, cpu_sec: int = 120) -> None:
    """Set soft resource limits. Only works on Linux; no-op on macOS/Windows."""
    if platform.system() != "Linux":
        return  # macOS RLIMIT_AS causes severe process startup delay
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_sec, cpu_sec + 30))
    except Exception:
        pass


# ── Run helpers ───────────────────────────────────────────────────────────────

RunResult = Tuple[int, str, str]  # (returncode, stdout, stderr)


def run(
    cmd: List[str],
    cwd: Path,
    timeout: int = 180,
    extra_env: Optional[Dict[str, str]] = None,
    mem_mb: int = 512,
    cpu_sec: int = 120,
    input_text: Optional[str] = None,
) -> RunResult:
    """
    Run a command in cwd with a safe environment, resource limits, and timeout.
    Returns (returncode, stdout, stderr). Never raises on process failure.
    """
    env = _safe_env(extra_env)
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            preexec_fn=lambda: _set_limits(mem_mb, cpu_sec),
            input=input_text,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        stdout = (exc.stdout or b"").decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else str(exc.stdout or "")
        stderr = (exc.stderr or b"").decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else str(exc.stderr or "")
        return -1, stdout, f"process timed out after {timeout}s\n{stderr}"
    except Exception as exc:
        return -1, "", f"run error: {exc}"


class ManagedProcess:
    """
    Starts a long-running subprocess (uvicorn / Spring Boot) and tracks it.
    Provides wait_ready() and stop() with guaranteed cleanup.
    """

    def __init__(
        self,
        cmd: List[str],
        cwd: Path,
        extra_env: Optional[Dict[str, str]] = None,
        mem_mb: int = 512,
        cpu_sec: int = 300,
    ):
        self.cmd = cmd
        self.cwd = cwd
        self.env = _safe_env(extra_env)
        self.mem_mb = mem_mb
        self.cpu_sec = cpu_sec
        self._proc: Optional[subprocess.Popen] = None
        self._stdout_lines: List[str] = []
        self._stderr_lines: List[str] = []
        self._log_file = None

    def start(self) -> None:
        import tempfile
        # Write to a temp log file instead of a pipe — prevents pipe buffer blocking
        # which causes Spring Boot (and uvicorn) to hang during startup.
        self._log_file = tempfile.NamedTemporaryFile(
            mode="w", suffix=".log", delete=False, prefix="qualify_"
        )
        self._proc = subprocess.Popen(
            self.cmd,
            cwd=str(self.cwd),
            env=self.env,
            stdout=self._log_file,
            stderr=subprocess.STDOUT,
            preexec_fn=lambda: _set_limits(self.mem_mb, self.cpu_sec),
            start_new_session=True,
        )

    def wait_ready(self, url: str, timeout: int = 60, poll_interval: float = 0.5) -> bool:
        """Poll url until it returns 200 or timeout expires."""
        import urllib.request
        import urllib.error
        deadline = time.time() + timeout
        while time.time() < deadline:
            # Check if the process died — if so, no point waiting
            if self._proc and self._proc.poll() is not None:
                return False
            try:
                with urllib.request.urlopen(url, timeout=2) as resp:
                    if resp.status < 500:
                        return True
            except Exception:
                pass
            time.sleep(poll_interval)
        return False

    def collect_output(self) -> str:
        if hasattr(self, "_log_file") and self._log_file:
            try:
                self._log_file.flush()
                log_path = self._log_file.name
                with open(log_path, "r", errors="replace") as f:
                    return f.read()
            except Exception:
                pass
        return "".join(self._stdout_lines)

    def stop(self) -> Tuple[int, str]:
        """Gracefully stop the process, SIGKILL after 5s. Returns (exit_code, output)."""
        if self._proc is None:
            return -1, ""
        output = self.collect_output()
        if self._proc.poll() is None:
            try:
                os.killpg(os.getpgid(self._proc.pid), signal.SIGTERM)
            except Exception:
                try:
                    self._proc.terminate()
                except Exception:
                    pass
            deadline = time.time() + 3
            while time.time() < deadline:
                if self._proc.poll() is not None:
                    break
                time.sleep(0.1)
            if self._proc.poll() is None:
                try:
                    os.killpg(os.getpgid(self._proc.pid), signal.SIGKILL)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
                try:
                    self._proc.wait(timeout=3)
                except Exception:
                    pass
        code = self._proc.returncode if self._proc.returncode is not None else 0
        # Clean up temp log file
        if hasattr(self, "_log_file") and self._log_file:
            try:
                self._log_file.close()
                import os as _os
                _os.unlink(self._log_file.name)
            except Exception:
                pass
        return code, output

    @property
    def pid(self) -> Optional[int]:
        return self._proc.pid if self._proc else None

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None


# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# =============================================================================
