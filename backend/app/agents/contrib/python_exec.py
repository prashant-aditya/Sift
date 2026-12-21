"""An example agent tool: run a short Python snippet (CP-4.9.2).

Off by default. Turn it on with::

    AGENT_EXTRA_TOOLS=app.agents.contrib.python_exec:PythonExecTool

The agent can then calculate (sizes, rates, unit conversions, small
simulations) instead of guessing. The printed output becomes a passage the
answer can cite, like a search result.

How the snippet runs:

- in a new process (``python -I -S``: no site-packages, no ``PYTHON*``
  variables, standard library only), in an empty temporary folder that is
  deleted afterwards, with an empty environment, so no API keys are passed on;
- with limits set before it starts: CPU time, memory, file size, no new
  processes (Linux and macOS; on other systems the tool refuses to run);
- stopped after ``TIMEOUT_S`` seconds; output is cut to ``MAX_OUTPUT_CHARS``.

**This is not a security sandbox.** The snippet still runs as the server's
user: it can read any file that user can read and open network connections.
Snippets are written by the model, and the model reads web pages, so a page
can try to steer what it writes (prompt injection). Only turn this on where
that is acceptable, such as a local machine with no secrets on disk, or
replace ``run_snippet`` with a call to a real sandbox. See
docs/adding-agent-tools.md.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from app.agents.state import AgentState
from app.agents.tools import AgentTool, ResearchEnv, ToolResult
from app.ingestion.chunker import Chunk

#: Longest snippet accepted.
MAX_CODE_CHARS = 4000
#: Output kept (stdout, then stderr).
MAX_OUTPUT_CHARS = 4000
#: Wall-clock limit; CPU time is limited to the same.
TIMEOUT_S = 5.0
#: Address-space limit for the snippet's process.
MEMORY_BYTES = 512 * 1024 * 1024
#: Largest file the snippet may write.
FILE_BYTES = 1024 * 1024

# Runs first in the new process: sets the limits, then replaces itself with
# the snippet. Doing this in the child (not with ``preexec_fn``) is safe in a
# server with threads.
_LAUNCHER = """\
import os, resource, sys
cpu, mem, fsize, script = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
for limit, value in (
    (resource.RLIMIT_CPU, cpu),
    (resource.RLIMIT_AS, mem),
    (resource.RLIMIT_FSIZE, fsize),
    (resource.RLIMIT_NPROC, 0),
    (resource.RLIMIT_CORE, 0),
):
    soft, hard = resource.getrlimit(limit)
    if hard != resource.RLIM_INFINITY:
        value = min(value, hard)
    resource.setrlimit(limit, (value, value))
os.execv(sys.executable, [sys.executable, "-I", "-S", script])
"""


@dataclass
class SnippetRun:
    stdout: str
    stderr: str
    exit_code: Optional[int]
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


def limits_supported() -> bool:
    """Whether this system can limit the snippet's process (POSIX only)."""
    try:
        import resource  # noqa: F401
    except ImportError:
        return False
    return os.name == "posix"


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "\n… (output cut)"


async def run_snippet(code: str, *, timeout_s: float = TIMEOUT_S) -> SnippetRun:
    """Run *code* with the limits above and return what it printed."""
    workdir = tempfile.mkdtemp(prefix="sift-snippet-")
    script = os.path.join(workdir, "snippet.py")
    try:
        with open(script, "w", encoding="utf-8") as f:
            f.write(code)
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-S",
            "-c",
            _LAUNCHER,
            str(int(timeout_s) + 1),
            str(MEMORY_BYTES),
            str(FILE_BYTES),
            script,
            cwd=workdir,
            env={},
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        except asyncio.TimeoutError:
            proc.kill()
            out, err = await proc.communicate()
            return SnippetRun(
                stdout=out.decode("utf-8", "replace"),
                stderr=err.decode("utf-8", "replace"),
                exit_code=None,
                timed_out=True,
            )
        return SnippetRun(
            stdout=out.decode("utf-8", "replace"),
            stderr=err.decode("utf-8", "replace"),
            exit_code=proc.returncode,
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


class PythonExecTool(AgentTool):
    """Run a short Python calculation and keep its printed output as
    evidence."""

    name = "run_python"
    description = (
        "Run a short Python 3 snippet (standard library only; do not use the "
        "network or files; 5 s limit) to calculate something the question "
        "needs, and read what it prints. Use print() for results. "
        'params: {"code": "python source", "purpose": "what it calculates"}'
    )
    default_reasoning = "Calculating this instead of estimating it."

    async def run(
        self, params: dict[str, Any], state: AgentState, env: ResearchEnv
    ) -> ToolResult:
        code = str(params.get("code") or "").strip()
        purpose = (
            str(params.get("purpose") or "").strip()[:120].rstrip(" .:;")
            or "Calculation"
        )
        if not code:
            return ToolResult(summary="No code to run", error="missing code")
        if len(code) > MAX_CODE_CHARS:
            return ToolResult(
                summary=f"Code is longer than {MAX_CODE_CHARS} characters",
                error="code too long",
            )
        if not limits_supported():
            return ToolResult(
                summary="Running code needs Linux or macOS (process limits)",
                error="unsupported platform",
            )

        run = await run_snippet(code)
        output = _clip(run.stdout.strip(), MAX_OUTPUT_CHARS)
        if run.timed_out:
            return ToolResult(
                summary=f"{purpose}: stopped after {TIMEOUT_S:.0f} s",
                error="timeout",
            )
        if not run.ok:
            last = (run.stderr.strip().splitlines() or ["no output"])[-1]
            return ToolResult(
                summary=f"{purpose}: failed ({last[:160]})",
                error=f"exit code {run.exit_code}",
            )
        if not output:
            return ToolResult(
                summary=f"{purpose}: ran, printed nothing", error="no output"
            )

        digest = hashlib.sha256(code.encode("utf-8")).hexdigest()[:16]
        chunk = Chunk(
            chunk_id=f"python:{digest}",
            text=f"{purpose}\n\nCode:\n{code}\n\nOutput:\n{output}",
            # Not a web page: the client shows it without a link.
            source_url="",
            source_name="python",
            source_title=f"Calculation: {purpose}",
            chunk_index=0,
            total_chunks=1,
            fetched_at=datetime.now(timezone.utc),
        )
        first_line = output.splitlines()[0][:120]
        return ToolResult(
            summary=f"{purpose}: {first_line}",
            results_count=1,
            chunks=[chunk],
        )
