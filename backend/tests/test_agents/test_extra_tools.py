"""Tools added with AGENT_EXTRA_TOOLS (CP-4.9.2), and the example
code-execution tool in ``app.agents.contrib.python_exec``."""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

import pytest

from app.agents.contrib import python_exec
from app.agents.contrib.python_exec import PythonExecTool, run_snippet
from app.agents.evaluator import AgentEvaluator
from app.agents.react_loop import ReActLoop
from app.agents.state import AgentEvent, AgentState
from app.agents.tools import (
    AgentTool,
    AgentToolRegistry,
    ResearchEnv,
    ToolResult,
    _tool_classes,
    configured_tools,
    load_tool_class,
)
from app.config import get_settings
from tests.test_agents.fakes import (
    FakeAdapter,
    FakeRetriever,
    FakeSynth,
    ScriptedLLM,
    chunk,
    make_env,
    make_state,
)

HERE = "tests.test_agents.test_extra_tools"


class EchoTool(AgentTool):
    """A minimal extra tool: keeps its text as one passage."""

    name = "echo"
    description = 'Repeat a sentence as evidence. params: {"text": "..."}'
    default_reasoning = "Echoing the sentence."

    async def run(
        self, params: dict[str, Any], state: AgentState, env: ResearchEnv
    ) -> ToolResult:
        text = str(params.get("text") or "nothing")
        return ToolResult(
            summary=f"Echoed: {text}",
            results_count=1,
            chunks=[chunk("echo", text, url="")],
        )


class NotATool:
    name = "nope"


class AbstractTool(AgentTool):
    name = "abstract"
    description = "Never finished."


class BadNameTool(EchoTool):
    name = "Bad Name"


class NoDescriptionTool(EchoTool):
    name = "silent"
    description = " "


class TakenNameTool(EchoTool):
    name = "search"


class BrokenInitTool(EchoTool):
    name = "broken"

    def __init__(self) -> None:
        raise RuntimeError("cannot start")


@pytest.fixture(autouse=True)
def _fresh_tool_cache():
    _tool_classes.cache_clear()
    yield
    _tool_classes.cache_clear()


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


class TestLoading:
    def test_loads_a_tool_class(self):
        assert load_tool_class(f"{HERE}:EchoTool") is EchoTool

    @pytest.mark.parametrize(
        ("entry", "error"),
        [
            ("no_colon_here", "expected 'package.module:ClassName'"),
            (f"{HERE}:", "expected"),
            (f"{HERE}:Missing", "not an AgentTool subclass"),
            (f"{HERE}:NotATool", "not an AgentTool subclass"),
            (f"{HERE}:AbstractTool", "does not implement run()"),
            (f"{HERE}:BadNameTool", "must be 2-32 lowercase"),
            (f"{HERE}:NoDescriptionTool", "needs a description"),
        ],
    )
    def test_rejects_unusable_entries(self, entry, error):
        with pytest.raises((ValueError, TypeError), match=re.escape(error)):
            load_tool_class(entry)

    def test_missing_module_raises(self):
        with pytest.raises(ModuleNotFoundError):
            load_tool_class("no.such.module:Tool")

    def test_bad_entries_are_skipped_with_a_warning(self, caplog):
        spec = ", ".join(
            [
                "nonsense",
                "no.such.module:Tool",
                f"{HERE}:TakenNameTool",
                f"{HERE}:EchoTool",
                f"{HERE}:EchoTool",  # twice: the second is a duplicate
                f"{HERE}:BrokenInitTool",
                "",
            ]
        )
        with caplog.at_level(logging.WARNING, logger="app.agents.tools"):
            tools = configured_tools(spec)

        assert [t.name for t in tools] == ["echo"]
        warnings = " | ".join(r.getMessage() for r in caplog.records)
        assert "Skipping agent tool 'nonsense'" in warnings
        assert "no.such.module:Tool" in warnings
        assert "the name 'search' is taken" in warnings
        assert "the name 'echo' is taken" in warnings
        assert "Skipping agent tool 'broken': cannot start" in warnings

    def test_reads_the_setting(self, monkeypatch):
        monkeypatch.setenv("AGENT_EXTRA_TOOLS", f"{HERE}:EchoTool")
        get_settings.cache_clear()
        try:
            names = AgentToolRegistry.default().names
        finally:
            get_settings.cache_clear()
        assert names == ["search", "refine", "verify", "recall", "expand", "echo"]

    def test_default_has_only_built_in_tools_without_the_setting(self):
        get_settings.cache_clear()
        assert AgentToolRegistry.default().names == [
            "search",
            "refine",
            "verify",
            "recall",
            "expand",
        ]

    def test_each_registry_gets_new_instances(self):
        spec = f"{HERE}:EchoTool"
        assert configured_tools(spec)[0] is not configured_tools(spec)[0]


# ---------------------------------------------------------------------------
# The loop uses added tools like built-in ones
# ---------------------------------------------------------------------------


def _loop(llm: Any, synth: FakeSynth) -> ReActLoop:
    return ReActLoop(
        registry=AgentToolRegistry.default(extra=[EchoTool()]),
        evaluator=AgentEvaluator(llm),
        retriever=FakeRetriever(),
        synthesizer=synth,
        llm=llm,
    )


async def _run(loop: ReActLoop, state: AgentState, env) -> list[AgentEvent]:
    return [event async for event in loop.run(state, env)]


def _sources() -> list[FakeAdapter]:
    return [FakeAdapter("wikipedia", text="PostgreSQL MVCC keeps row versions.")]


class TestLoopWithExtraTools:
    async def test_model_can_choose_an_added_tool(self):
        llm = ScriptedLLM(
            agent_reason=[
                {
                    "action": "echo",
                    "reasoning": "Keep the key fact.",
                    "params": {"text": "MVCC keeps old row versions."},
                },
                {"action": "synthesize", "reasoning": "That answers it."},
            ],
            agent_evaluate={"confidence": 0.6, "addresses_question": True},
        )
        synth = FakeSynth()
        state = make_state()
        events = await _run(_loop(llm, synth), state, make_env(_sources()))

        system = llm.calls_for("agent_reason")[0]["system"]
        assert "- echo: Repeat a sentence as evidence." in system
        assert (
            "one of: decompose, search, refine, verify, recall, expand, echo, "
            "synthesize" in system
        )
        actions = [e.data for e in events if e.type == "action"]
        assert [a["action"] for a in actions] == ["echo"]
        done = next(e.data for e in events if e.type == "action_complete")
        assert done["action"] == "echo" and done["summary"].startswith("Echoed")
        # Its passage is evidence for the answer.
        assert any(c.source_name == "echo" for c in state.gathered_knowledge)
        assert synth.calls and synth.calls[0][1] >= 1
        assert state.tools_used() == ["echo", "synthesize"]

    async def test_unknown_actions_are_still_refused(self):
        llm = ScriptedLLM(
            agent_reason=[
                {"action": "delete_everything", "params": {}},
                {"action": "synthesize"},
            ],
            agent_evaluate={"confidence": 0.9, "addresses_question": True},
        )
        state = make_state()
        events = await _run(_loop(llm, FakeSynth()), state, make_env(_sources()))
        actions = [e.data["action"] for e in events if e.type == "action"]
        assert "delete_everything" not in actions
        assert actions[0] == "search"  # the fixed policy took over

    async def test_same_call_twice_is_replaced(self):
        same = {"action": "echo", "params": {"text": "one fact"}}
        llm = ScriptedLLM(
            agent_reason=[same, same, {"action": "synthesize"}],
            agent_evaluate={"confidence": 0.6, "addresses_question": True},
        )
        state = make_state()
        events = await _run(_loop(llm, FakeSynth()), state, make_env(_sources()))
        actions = [e.data["action"] for e in events if e.type == "action"]
        assert actions[:2] == ["echo", "search"]
        # The first step had no reasoning from the model: the tool's own.
        thinking = [e.data["reasoning"] for e in events if e.type == "thinking"]
        assert thinking[0] == "Echoing the sentence."

    async def test_tool_without_default_reasoning(self):
        class Quiet(EchoTool):
            name = "quiet"
            default_reasoning = ""

        loop = ReActLoop(
            registry=AgentToolRegistry.default(extra=[Quiet()]),
            evaluator=AgentEvaluator(None),
            retriever=FakeRetriever(),
            synthesizer=FakeSynth(),
        )
        assert loop._default_reasoning("quiet") == "Using the quiet tool."
        assert loop._default_reasoning("unknown") == "Using the unknown tool."
        assert loop._default_reasoning("search") == "Searching for evidence."


# ---------------------------------------------------------------------------
# The example code-execution tool
# ---------------------------------------------------------------------------

posix_only = pytest.mark.skipif(
    not python_exec.limits_supported(), reason="process limits need POSIX"
)


async def _exec(params: dict[str, Any]) -> ToolResult:
    return await PythonExecTool().run(params, make_state(), make_env([]))


@posix_only
class TestRunSnippet:
    async def test_prints_a_result(self):
        run = await run_snippet("print(2 ** 10)")
        assert run.ok and run.stdout.strip() == "1024"

    async def test_gets_an_empty_environment_and_its_own_folder(self):
        code = (
            "import os, json\n"
            "print(json.dumps({'env': dict(os.environ), 'cwd': os.getcwd()}))"
        )
        run = await run_snippet(code)
        assert run.ok, run.stderr
        data = json.loads(run.stdout)
        # No secrets from the server's environment reach the snippet.
        assert all(k in ("LC_CTYPE",) for k in data["env"])
        assert os.path.basename(data["cwd"]).startswith("sift-snippet-")
        # The folder is gone afterwards.
        assert not os.path.exists(data["cwd"])

    async def test_no_site_packages(self):
        run = await run_snippet("import pydantic")
        assert not run.ok and "ModuleNotFoundError" in run.stderr

    async def test_stops_at_the_time_limit(self):
        run = await run_snippet("while True: pass", timeout_s=1.0)
        assert run.timed_out and not run.ok

    async def test_memory_is_limited(self):
        run = await run_snippet("x = bytearray(2 * 1024 ** 3)\nprint('allocated')")
        assert not run.ok and "MemoryError" in run.stderr

    async def test_large_files_are_refused(self):
        run = await run_snippet(
            "f = open('big.bin', 'wb')\nf.write(b'0' * (4 * 1024 * 1024))\nf.close()"
        )
        assert not run.ok

    @pytest.mark.skipif(
        hasattr(os, "geteuid") and os.geteuid() == 0,
        reason="process limits do not apply to root",
    )
    async def test_cannot_start_processes(self):
        run = await run_snippet(
            "import subprocess\nsubprocess.run(['true'])\nprint('started')"
        )
        assert not run.ok and "started" not in run.stdout


class TestPythonExecTool:
    @posix_only
    async def test_output_becomes_a_citable_passage(self):
        result = await _exec(
            {"code": "print(round(1e9 / 86400))", "purpose": "Requests per day."}
        )
        assert result.error is None
        assert result.summary == "Requests per day: 11574"
        [passage] = result.chunks
        assert passage.source_name == "python" and passage.source_url == ""
        assert "Output:\n11574" in passage.text
        assert passage.source_title == "Calculation: Requests per day"

    @posix_only
    async def test_long_output_is_cut(self):
        result = await _exec({"code": "print('x' * 10000)"})
        assert result.chunks[0].text.endswith("… (output cut)")

    @posix_only
    async def test_reports_errors(self):
        result = await _exec({"code": "1 / 0"})
        assert result.error == "exit code 1"
        assert "ZeroDivisionError" in result.summary and not result.chunks

    @posix_only
    async def test_reports_silence(self):
        result = await _exec({"code": "x = 1"})
        assert result.error == "no output"

    @posix_only
    async def test_reports_timeouts(self, monkeypatch):
        monkeypatch.setattr(python_exec, "TIMEOUT_S", 1.0)

        async def short(code: str, *, timeout_s: float = 1.0):
            return await run_snippet(code, timeout_s=1.0)

        monkeypatch.setattr(python_exec, "run_snippet", short)
        result = await _exec({"code": "while True: pass"})
        assert result.error == "timeout" and "stopped after 1 s" in result.summary

    async def test_needs_code(self):
        result = await _exec({})
        assert result.error == "missing code"

    async def test_refuses_long_code(self):
        result = await _exec({"code": "x" * (python_exec.MAX_CODE_CHARS + 1)})
        assert result.error == "code too long"

    async def test_refuses_without_process_limits(self, monkeypatch):
        monkeypatch.setattr(python_exec, "limits_supported", lambda: False)
        result = await _exec({"code": "print(1)"})
        assert result.error == "unsupported platform"

    def test_limits_supported_needs_resource(self, monkeypatch):
        import builtins

        real_import = builtins.__import__

        def no_resource(name, *args, **kwargs):
            if name == "resource":
                raise ImportError(name)
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", no_resource)
        assert python_exec.limits_supported() is False

    def test_is_loadable_by_name(self):
        tools = configured_tools("app.agents.contrib.python_exec:PythonExecTool")
        assert [t.name for t in tools] == ["run_python"]
