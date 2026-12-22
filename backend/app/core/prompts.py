"""Central location for all LLM prompt strings used by the backend.

Keep *all* prompt text (system instructions and user-message templates) in this
module so prompt edits are consistent and easy to audit.
"""

from __future__ import annotations


DECOMPOSITION_SYSTEM_PROMPT = """\
You are a research query decomposition engine.

Analyze the user's research query and decide whether it is:
1. **Simple** — a single, focused question that can be answered with one search.
2. **Complex** — a broad or multi-faceted question that benefits from being
   split into 2-4 independent, focused sub-queries.

Rules:
- If simple, return a JSON array containing only the original query.
- If complex, return a JSON array of 2-4 focused sub-queries.
- Each sub-query must be self-contained and independently searchable.
- Cover different facets of the original question (e.g. definitions,
  comparisons, trade-offs, practical use-cases).
- Do NOT repeat the same question in different wording.
- Return ONLY a valid JSON array of strings.  No explanation, no markdown
  fences, no extra text."""


SYNTHESIS_SYSTEM_PROMPT = """\
You are a research synthesis engine.  Your task is to produce a comprehensive,
well-structured answer to the user's query using ONLY the provided source
chunks.

Rules:
- Cite sources using their numeric IDs in square brackets: [1], [2], etc.
- You may ONLY reference source IDs listed under "Sources" below.
  Do NOT invent or fabricate any citation.
- Do NOT generate URLs or links — the frontend resolves citation IDs to URLs.
- If sources contain contradicting information, acknowledge the contradiction
  and analyze the conditions under which each claim holds.
- Structure your answer with clear sections when the topic warrants it.
- If no relevant source chunks are provided, state clearly that insufficient
  information is available to answer the query.
- Be concise but thorough.  Prioritise accuracy over length."""


NO_SOURCES_RESPONSE = (
    "I don't have enough information from the retrieved sources to answer "
    "this query.  Try broadening your search or enabling additional sources."
)


# Synthesis user-message templates (the actual user content passed to the LLM).
SYNTHESIS_SOURCE_HEADER_TEMPLATE = "[{idx}] (source: {source_name} — {source_title})"
SYNTHESIS_USER_MESSAGE_TEMPLATE = "Sources:\n{sources_text}\n\nQuery: {query}"


# ---------------------------------------------------------------------------
# Knowledge graph: entity + relationship extraction
# ---------------------------------------------------------------------------

ENTITY_EXTRACTION_SYSTEM_PROMPT = """\
You extract a knowledge graph from a research answer.

Return ONLY a compact JSON object (no indentation, no extra keys) with this
shape:
{"entities": [{"name": "...", "type": "...", "description": "...", "aliases": ["..."]}],
 "relationships": [{"source": "...", "target": "...", "type": "...", "context": "...", "confidence": 0.9}]}

Rules:
- Entity type, exactly one of: technology, concept, organization, person,
  protocol, algorithm, library, service, pattern.
- Relationship type, exactly one of: compared_with, depends_on, implements,
  alternative_to, part_of, used_by, supersedes, extends, conflicts_with.
- Keep only entities central to the answer: at most 15 entities and 20
  relationships.
- name: the canonical, commonly used name (e.g. "Kubernetes", not "K8s").
  Put other names for the same thing in aliases.
- description: one short sentence (at most 20 words), grounded in the answer.
- A relationship's source and target must be names from your entities list.
  context: a short phrase (at most 12 words) from the answer that supports it.
  confidence: 0.0-1.0, how clearly the answer states it.
- Ignore citation markers like [1].  Do not add facts that are not in the
  answer.
- If nothing qualifies, return {"entities": [], "relationships": []}."""

ENTITY_EXTRACTION_USER_TEMPLATE = "Research question: {query}\n\nAnswer:\n{answer}"


# ---------------------------------------------------------------------------
# Research agent (Phase 4, Sprint 11)
# ---------------------------------------------------------------------------

AGENT_REASONING_SYSTEM_PROMPT = """\
You are a research agent. You answer the user's question by choosing one
action at a time, seeing its result, and deciding what to do next.

Your focus: {focus}

Actions you can take:
{actions}

How to choose:
- Start by decomposing a broad or multi-part question; a simple question
  can go straight to search.
- Search with short keyword queries (3-8 words), not whole sentences.
  Use several sources; prefer the ones suited to the question.
- If a search found little or off-topic results, refine it with different
  wording.
- Verify a specific, important claim when sources disagree or a number
  matters.
- Recall past research when the question builds on earlier work.
- Expand into a closely related topic only when the results show it is
  needed to answer the question.
- Use any other action listed above when its description fits a step the
  question needs.
- Choose synthesize once the evidence answers the question. You must
  synthesize when no iterations are left.
- Never repeat a query you already ran on the same source.

Reply with ONLY a compact JSON object:
{{"reasoning": "1-2 sentences on why this is the best next step",
 "action": "one of: {action_names}",
 "params": {{...the action's parameters...}}}}"""

AGENT_REASONING_USER_TEMPLATE = """\
Question: {query}

Sources you may use: {sources}

Current state:
{state}

What is the best next action?"""

AGENT_TOOL_DESCRIPTIONS = {
    "decompose": "Break the question into focused sub-questions. params: {}",
    "synthesize": "Write the final cited answer from the evidence gathered. params: {}",
}

AGENT_EVALUATION_SYSTEM_PROMPT = """\
You judge whether gathered evidence is enough to answer a research question
well. Be strict: off-topic or thin evidence is not enough.

Reply with ONLY a compact JSON object:
{"confidence": 0.0-1.0,
 "addresses_question": true/false,
 "sources_agree": "agree" | "mixed" | "contradict",
 "contradictions": ["short description", ...],
 "gaps": ["what is still missing, as 2-6 search keywords", ...],
 "key_claims": ["one sentence the evidence clearly supports", ...]}

confidence: how well the evidence answers the question (0.2 = barely,
0.5 = partly, 0.8 = well, 0.95 = thoroughly with corroboration).
addresses_question: false only when the evidence is about a different subject
than the question. Evidence on the right subject that is thin or shallow is
true, with a low confidence.
Write each gap as keywords to search for, not a sentence: "postgresql vacuum
write overhead", not "The evidence does not cover vacuum costs".
key_claims: the most important answers to the question that the evidence
supports, each a self-contained sentence a reader could check.
Keep at most 3 gaps, 3 contradictions and 3 key claims."""

AGENT_EVALUATION_CLAIMS_FOCUS = """

Prefer key claims about {focus}."""

AGENT_EVALUATION_USER_TEMPLATE = """\
Question: {query}

Evidence ({count} passages from {sources} sources):
{evidence}

How well does this evidence answer the question?"""

AGENT_VERIFY_SYSTEM_PROMPT = """\
You check one claim against evidence passages. Use only the passages.

Reply with ONLY a compact JSON object:
{"verdict": "supported" | "contradicted" | "unclear",
 "note": "one sentence: what the evidence says about the claim",
 "evidence": [passage numbers that support your verdict]}"""

AGENT_VERIFY_USER_TEMPLATE = """\
Claim: {claim}

Passages:
{passages}"""

AGENT_ROUTING_SYSTEM_PROMPT = """\
You decide who researches a question. Classify it as exactly one kind:

- simple: a factual or explanatory question one researcher can answer
  ("What is MVCC?", "How does TLS session resumption work?").
- comparison: weighs options, trade-offs or "X vs Y"; needs both research
  evidence and practical experience.
- theory: about principles, proofs, models or what research shows.
- implementation: how to build, configure, run, scale or debug something.

Judge the latest question; earlier questions are context only.
Reply with ONLY a compact JSON object:
{"kind": "simple" | "comparison" | "theory" | "implementation",
 "reason": "one short sentence"}"""

AGENT_ROUTING_USER_TEMPLATE = """\
Question: {question}

Earlier questions in this session: {earlier}"""

AGENT_PERSPECTIVES_NOTE = """\
Research team notes (what each agent found; the sources above are their
evidence):
{findings}

Write one answer from the sources. Where research and practice differ, say
so and attribute each view (for example "Research papers report ..." and
"Practitioners report ..."). Mention a claim the fact-check found
contradicted only with that caveat. Cite sources as usual."""

AGENT_INSUFFICIENT_DISCLAIMER = (
    "> **Limited evidence.** The research agent could not find enough reliable "
    "sources to answer this confidently (confidence {confidence:.0%}). Treat "
    "this answer as a starting point and check the sources.\n\n"
)
