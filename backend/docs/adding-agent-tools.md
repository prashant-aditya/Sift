# Adding a tool to the research agent

This guide shows how to give Sift's Deep research agents a new tool without changing the agent code. It uses one example the whole way through: a tool that runs a short Python calculation, so the agent can work out a number instead of guessing it.

You need to know some Python and async/await. You don't need to know how the agent loop works inside; [agent-architecture.md](agent-architecture.md) explains that if you're curious.

## How tools work in one minute

In Deep mode, each agent repeats one cycle: it **reasons** about what to do next, **acts** by calling one tool, **observes** the result, and **evaluates** whether it has enough evidence to answer. Each tool is a Python class with:

- a **name**, which the model writes when it chooses the tool;
- a **description**, which tells the model what the tool does and which parameters it takes;
- an async **`run()`** method, which does the work and returns a `ToolResult`.

Sift ships with five tools: `search`, `refine`, `verify`, `recall` and `expand`. The `AGENT_EXTRA_TOOLS` setting adds yours to that list. Every agent (the coordinator and the specialists) can then choose it, and the reasoning panel and agent trace show its calls like any other step.

```mermaid
flowchart LR
    S["AGENT_EXTRA_TOOLS<br/>package.module:ClassName"] --> L["Loaded at first use<br/>(broken entries skipped, with a warning)"]
    L --> R["Tool registry<br/>5 built-in tools + yours"]
    R --> P["Listed in the model's<br/>reasoning prompt"]
    P --> M{"Model picks<br/>your tool?"}
    M -- yes --> X["run(params, state, env)"]
    X --> E["ToolResult: summary shown to the user,<br/>chunks kept as evidence"]
```

## Step 1: Write the tool class

Put the class in any module the server can import. The example lives in [`app/agents/contrib/python_exec.py`](../app/agents/contrib/python_exec.py); this is its outline:

```python
from typing import Any

from app.agents.state import AgentState
from app.agents.tools import AgentTool, ResearchEnv, ToolResult


class PythonExecTool(AgentTool):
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
        if not code:
            return ToolResult(summary="No code to run", error="missing code")
        ...  # run it, then return a ToolResult (Step 3)
```

The rules for each attribute:

| Attribute | Rule |
|---|---|
| `name` | 2–32 characters: lowercase letters, digits and `_`, starting with a letter. It can't be a built-in tool's name (`search`, `refine`, `verify`, `recall`, `expand`) or one of the loop's own actions (`decompose`, `synthesize`, `dispatch`). |
| `description` | Required. One or two sentences saying when to use the tool, then `params: {...}` listing every parameter. The model reads only this, so write it as an instruction. |
| `default_reasoning` | Optional. Shown in the reasoning panel when the model gives no reason for the step. Without it the panel says "Using the run_python tool." |
| `__init__` | Must work with no arguments, because Sift creates a new instance for each agent run. Read any configuration from environment variables. |

## Step 2: Read the inputs

`run()` receives three things.

**`params`** is the JSON object the model wrote. Treat it as untrusted input: the model reads web pages, and a page can try to steer what the model writes (prompt injection). Check types, set limits, and never pass params to a shell.

**`state`** is the agent's progress so far. Read it, but don't change it; the loop folds your result in for you. The useful parts are:

| Field | What it holds |
|---|---|
| `state.original_query` | The user's question. |
| `state.topic` | What searches should be about (for a follow-up, the follow-up plus earlier questions). |
| `state.gathered_knowledge` | The evidence collected so far: a list of `Chunk` objects. |
| `state.completed_steps` | Every step so far, with its params and result summary. |
| `state.iteration`, `state.max_iterations` | How many steps are used and allowed. |

**`env`** is the run's access to Sift's infrastructure. Use it rather than building your own, so per-source limits, statistics and storage keep working:

| Method or field | Use |
|---|---|
| `env.pick(["arxiv"])` | The source adapters to search: the ones you name that the user allowed; failing that, the agent's preferred sources; failing that, every allowed source. |
| `await env.search(adapters, queries, state=state)` | Search through Sift's shared `safe_search` (rate limits, circuit breakers, timeouts). Returns new results and a partial `ToolResult` with per-source stats. |
| `await env.ingest(results)` | Extract, chunk, embed and store results in the session's collection, so follow-ups and recall find them. |
| `env.llm` | The JSON model client, or `None` when no model key is set. Your tool must still work, or fail cleanly, without it. |
| `env.memory`, `env.user_id` | Past research. `user_id` is `None` for signed-out users. |

## Step 3: Return a `ToolResult`

```python
return ToolResult(
    summary="Requests per day: 11574",  # one line, shown in the panel and the trace
    results_count=1,                     # how many things the tool found
    chunks=[chunk],                      # evidence the answer may cite
)
```

| Field | Effect |
|---|---|
| `summary` | Required. One plain sentence about what happened. It's shown to the user in the reasoning panel and saved in the agent trace. |
| `results_count` | Shown next to the step. |
| `chunks` | Evidence passages (`app.ingestion.chunker.Chunk`). The answer is written from these, together with everything searched, and each one can be cited. Give each chunk a stable `chunk_id`. Set `source_url=""` when there's no web page; the app then shows the source without a link. |
| `error` | Set it when the tool couldn't do its job; the agent then tries something else. Don't raise exceptions: the registry catches them, but a clear `error` and `summary` read better in the trace. |
| `searched`, `source_stats`, `tags` | Only for tools that search sources; `env.search()` fills them in for you. |

The example turns the printed output into one passage:

```python
chunk = Chunk(
    chunk_id=f"python:{digest}",   # the same code always gives the same id
    text=f"{purpose}\n\nCode:\n{code}\n\nOutput:\n{output}",
    source_url="",                 # not a web page
    source_name="python",
    source_title=f"Calculation: {purpose}",
    chunk_index=0,
    total_chunks=1,
    fetched_at=datetime.now(timezone.utc),
)
```

## Step 4: Turn it on

Add the class to `backend/.env` as `module:ClassName`. Separate several tools with commas:

```bash
AGENT_EXTRA_TOOLS=app.agents.contrib.python_exec:PythonExecTool
```

Then restart **both** the API and the Celery worker. Specialist agents run in the worker, so it has to load the tool too:

```bash
docker compose restart backend worker
```

At the first Deep research run, the API log should show:

```
Agent tool 'run_python' enabled (app.agents.contrib.python_exec:PythonExecTool)
```

A broken entry never stops research. Sift logs `Skipping agent tool '<entry>': <reason>` once, and the agents keep working with the other tools.

## Step 5: Test it

Test the tool on its own, then inside the loop with a scripted model. Use the fakes in `tests/test_agents/fakes.py`:

```python
from app.agents.evaluator import AgentEvaluator
from app.agents.react_loop import ReActLoop
from app.agents.tools import AgentToolRegistry
from tests.test_agents.fakes import (
    FakeAdapter, FakeRetriever, FakeSynth, ScriptedLLM, make_env, make_state,
)


async def test_agent_uses_the_tool():
    llm = ScriptedLLM(
        agent_reason=[
            {"action": "run_python", "params": {"code": "print(6 * 7)"}},
            {"action": "synthesize"},
        ],
        agent_evaluate={"confidence": 0.6, "addresses_question": True},
    )
    loop = ReActLoop(
        registry=AgentToolRegistry.default(extra=[PythonExecTool()]),
        evaluator=AgentEvaluator(llm),
        retriever=FakeRetriever(),
        synthesizer=FakeSynth(),
        llm=llm,
    )
    state = make_state("What is six times seven?")
    events = [e async for e in loop.run(state, make_env([FakeAdapter("wikipedia")]))]

    assert [e.data["action"] for e in events if e.type == "action"] == ["run_python"]
    assert any(c.source_name == "python" for c in state.gathered_knowledge)
```

`AgentToolRegistry.default(extra=[...])` adds tools directly, so tests don't depend on the setting. The full tests for the example are in [`tests/test_agents/test_extra_tools.py`](../tests/test_agents/test_extra_tools.py). Run them with:

```bash
docker compose exec backend python -m pytest tests/test_agents/test_extra_tools.py -q
```

## Step 6: Check it in the app

1. Start a **Deep** research run with a question that needs your tool, for example "How many requests per second is one billion requests a day?"
2. Turn on **Show agent reasoning**. Your tool's steps appear with its summary.
3. After the answer, open **View agent trace**. Each call is listed with its params, result and confidence change.

If the model never chooses the tool, reword its `description`: say plainly when to use it. Don't edit the agent's prompt; every tool's description is added to it automatically.

## About the code-execution example

The example runs the model's code. Read this section before you turn it on anywhere other than your own machine.

**What the example does to limit harm:**

- runs the snippet in a new process with `python -I -S`: standard library only, no `PYTHON*` variables;
- gives it an empty environment, so API keys in the server's environment aren't passed on;
- runs it in a new temporary folder, which is deleted afterwards;
- sets limits before the snippet starts: 5 s of CPU, 512 MB of memory, 1 MB per written file, and no new processes;
- stops it after 5 s and keeps at most 4,000 characters of output;
- refuses to run on systems without these process limits (Windows).

**What it does not protect against.** It's not a security sandbox:

- the snippet runs as the server's user, so it **can read any file that user can read**, such as `backend/.env`;
- it **can open network connections**, so it could send what it reads elsewhere;
- the no-new-processes limit doesn't apply when the server runs as `root`.

The snippet is written by a model that has just read web pages, so assume a hostile page can influence it.

**Before you use it anywhere shared:** replace `run_snippet()` with a call to a real sandbox, such as a separate container with no network, a read-only file system and no secrets (gVisor or Firecracker are good bases), or a hosted code-sandbox service. The tool class, its description and its `ToolResult` stay the same; only the function that runs the code changes.

## Checklist

- [ ] `name` is lowercase and not already taken; `description` lists every param.
- [ ] `run()` validates `params`, never raises, and returns a one-line `summary`.
- [ ] Evidence is returned as `chunks` with stable ids.
- [ ] The tool finishes in a few seconds. Agents have a time budget: 150 s for the coordinator, about 30 s for each specialist.
- [ ] Searches go through `env.search()` and storage through `env.ingest()`, not around them.
- [ ] Nothing secret or user-private leaves the server without a reason you've reviewed.
- [ ] Tests cover the tool alone and inside the loop.
- [ ] `AGENT_EXTRA_TOOLS` is set where the API **and** the worker can read it, and both were restarted.
