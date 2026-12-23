"""Run the existing local Qwen model over a private Unix socket."""
import fcntl
import json
import os
import shutil
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from sources import ROOT

MODEL = ROOT / "reference/models/Qwen3-4B-Q4_K_M.gguf"
MAC_SERVER = Path(
    "/Applications/Docker.app/Contents/Resources/model-runner/bin/com.docker.llama-server"
)

def server_binary():
    return os.getenv("KAMCO_LLAMA_SERVER") or shutil.which("llama-server") or str(MAC_SERVER)


@contextmanager
def model_session(binary, model, *, wait=True):
    with (ROOT / "web/data/.qwen.lock").open("a") as lock, tempfile.TemporaryDirectory(prefix="km-", dir="/tmp") as temp:
        fcntl.flock(lock, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        socket = temp + "/q.sock"

        def request(endpoint, payload=None, timeout=75):
            args = [
                "curl",
                "--silent",
                "--show-error",
                "--fail",
                "--unix-socket",
                socket,
                "--max-time",
                str(timeout),
                "http://localhost/" + endpoint,
            ]
            if payload is not None:
                args.extend(
                    ["-H", "Content-Type: application/json", "--data-binary", "@-"]
                )
            response = subprocess.run(
                args,
                input=json.dumps(payload),
                text=True,
                capture_output=True,
                check=True,
            )
            return json.loads(response.stdout)

        proc = subprocess.Popen(
            [
                binary,
                "-m",
                str(model),
                "--offline",
                "--host",
                socket,
                "--no-webui",
                "--parallel",
                "1",
                "-c",
                "4096",
                "--reasoning",
                "off",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            startup_deadline = time.monotonic() + 60
            while time.monotonic() < startup_deadline:
                if proc.poll() is not None:
                    raise RuntimeError("Local Qwen model exited during startup")
                try:
                    if request("health", timeout=2).get("status") == "ok":
                        break
                except (subprocess.SubprocessError, ValueError):
                    time.sleep(0.4)
            else:
                raise RuntimeError("Local Qwen model startup timed out")
            yield request
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
