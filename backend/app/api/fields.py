"""Checked field types shared by the request bodies that start a research."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, StringConstraints

# Spaces around a question don't count, so one made only of spaces is refused.
QueryText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)
]

SourceNames = Annotated[
    list[Annotated[str, StringConstraints(max_length=100)]], Field(max_length=50)
]
