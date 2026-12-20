"""Agentic research (Phase 4): a ReAct loop that plans, searches, checks its
own evidence and decides when it knows enough to answer.

``depth="deep"`` research runs through :class:`app.agents.react_loop.ReActLoop`;
quick and standard keep the fixed pipeline in ``app.core.orchestrator``.
"""
