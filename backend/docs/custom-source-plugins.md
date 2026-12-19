# Creating a custom source plugin

Sift searches several sources for every question. Built-in adapters cover
the web (DuckDuckGo), Wikipedia, Hacker News, arXiv and Reddit. To add a
source, add a folder under `backend/plugins/`. You don't change any core
code.

This guide walks through the Stack Overflow plugin that ships in
`backend/plugins/stackoverflow/`.

## How plugins are loaded

At startup, the API and the Celery workers each scan the plugins folder.
By default that's `backend/plugins/`; set `PLUGINS_DIR` to use another
folder.

- **What counts as a plugin:** every sub-folder that contains a
  `config.yaml`. Folders whose names start with `_` or `.` are ignored, so
  `_template/` is a safe place for drafts.
- **When a plugin breaks:** an invalid config, an import error, or a name
  that is already taken means that plugin is skipped. A warning is logged:

  ```
  WARNING Skipping source plugin 'my_api': config.yaml: base_url: must start with https:// or http://
  ```

  The app still starts with every other source.
- **What happens after loading:** loaded plugins are listed by
  `GET /api/v1/sources` with `"kind": "plugin"`. The web app shows them as
  source chips, and research requests can name them in `sources`.

Restart the backend and worker after adding or changing a plugin. With
Docker Compose:

```bash
docker compose restart backend worker
```

> **Plugins run inside the API and worker processes.** A plugin's
> `__init__.py` is ordinary Python code, so only install plugins you trust.

## Folder layout

```
backend/plugins/
  stackoverflow/
    config.yaml        # required: name, API, rate limit, auth, field mapping
    __init__.py        # optional: a SourcePlugin subclass for custom logic
    requirements.txt   # optional: extra pip packages (see below)
```

## Option 1: a config-only plugin

Many search APIs take a query and return JSON with a list of items. For
those, `config.yaml` is enough:

```yaml
name: stackoverflow                 # id used in API requests: a-z, 0-9, _
display_name: Stack Overflow        # shown in the web app
description: Programming questions and answers from Stack Overflow.
base_url: https://api.stackexchange.com/2.3

rate_limit:                         # shared by all workers (Redis token bucket)
  requests_per_second: 1
  burst: 5

auth:
  type: api_key                     # none | api_key | bearer | oauth
  env_var: SO_API_KEY               # read from the environment / .env
  param: key                        # send as ?key=... (or use `header: X-Api-Key`)
  required: false                   # false: the source works without the key

max_results: 5                      # default results per sub-query
timeout_seconds: 10

search:
  path: /search/advanced            # GET {base_url}{path}
  params:                           # {query} and {max_results} are filled in
    q: "{query}"
    site: stackoverflow
    order: desc
    sort: relevance
    pagesize: "{max_results}"
    filter: withbody
  results_path: items               # dotted path to the list in the response
  strip_html: true                  # remove tags and decode &amp; etc.
  fields:                           # dotted paths inside each item
    title: title
    url: link                       # items without an http(s) URL are skipped
    snippet: excerpt                # optional
    content: body                   # optional: full text for retrieval
    published: creation_date        # optional: Unix seconds or ISO-8601
    metadata:                       # optional: copied into result metadata
      score: score
      tags: tags
```

Dotted paths can index into lists, too: `owner.links.0.href`.

### Config reference

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | Unique id: 2–40 characters (lowercase letters, digits, `_`), starting with a letter. It can't reuse a built-in name. |
| `display_name` | yes | Label in the UI. |
| `description` | no | One line, shown in `GET /sources`. |
| `base_url` | yes | `https://…` or `http://…`; a trailing `/` is removed. |
| `rate_limit.requests_per_second` | no (1) | Token refill rate. |
| `rate_limit.burst` | no (5) | Bucket size. |
| `auth.type` | no (`none`) | `api_key`: the key goes in `param` or `header`. `bearer`: sent as `Authorization: Bearer …`. `oauth`: needs a class that overrides `auth_headers()`. |
| `auth.env_var` | for keys | Environment variable that holds the secret. |
| `auth.required` | no (true) | If true and the variable is unset, the source is listed as unavailable with the reason `needs SO_API_KEY`. |
| `max_results` | no (5) | 1–50. |
| `timeout_seconds` | no (10) | Per request. |
| `enabled` | no (true) | Set false to keep the folder but hide the source from search. |
| `search` | see below | Needed unless your class implements `search()`. |

## Option 2: add Python for custom logic

Put one `SourcePlugin` subclass in `__init__.py`. The loader finds it and
builds it from `config.yaml` with `from_config()`. If the folder defines more
than one subclass, the plugin is skipped. The shipped Stack Overflow plugin
uses this to write a better snippet and to drop closed, unanswered questions:

```python
from typing import Any, Optional

from app.sources.base import SourceResult
from app.sources.plugin import SourcePlugin


class StackOverflowPlugin(SourcePlugin):
    def parse_item(self, item: dict[str, Any]) -> Optional[SourceResult]:
        result = super().parse_item(item)        # applies config `fields`
        if result is None:
            return None
        if not item.get("answer_count") and item.get("closed_date"):
            return None                          # skip this item
        score = int(item.get("score") or 0)
        return result.model_copy(update={"snippet": f"Score {score}. {result.snippet}"})
```

You can override these hooks:

| Method | Override to… |
|---|---|
| `build_params(query, max_results)` | Compute query parameters in code. |
| `parse_item(item)` | Map one response item to a `SourceResult`, or return `None` to skip it. |
| `auth_headers()` | Add headers, e.g. for OAuth tokens. |
| `search(query, max_results)` | Replace the whole request. You can use any client library or protocol; `search` in the config is then optional. |
| `unavailable_reason()` | Report a missing setting. Return `None` when the source is ready. |

### Rules for `search()`

The orchestrator relies on this contract:

- **No results:** return `[]` when the source has nothing for the query.
- **Failure:** raise `app.sources.base.SourceError("short reason")` when it
  failed (blocked, rate-limited, down). The message is shown to the user
  next to the source, e.g. `rate limited (HTTP 429)`.
  `http_error_message(exc)` formats `httpx` status errors for you.
- **Request headers:** send `source_headers()` so requests carry Sift's
  `SOURCE_USER_AGENT`.

## Extra Python packages

If the plugin needs a library that the backend doesn't install, list it in
the plugin's `requirements.txt`. Then add the same line to
`backend/requirements.txt`, or install it in your own image layer, and
rebuild:

```bash
docker compose build backend worker
```

Plugin requirements are not installed automatically.

## Check that it works

1. **Restart** the backend and worker. The API log should show
   `Loaded source plugin stackoverflow (Stack Overflow)`.
2. **List the sources:**

   ```bash
   curl -s localhost:8000/api/v1/sources | jq '.[] | select(.kind=="plugin")'
   ```

   ```json
   {"name": "stackoverflow", "display_name": "Stack Overflow",
    "description": "Programming questions and answers from Stack Overflow.",
    "kind": "plugin", "available": true, "unavailable_reason": null}
   ```

3. **Search it on its own:**

   ```bash
   curl -N localhost:8000/api/v1/research -H 'Content-Type: application/json' \
     -d '{"query": "How does PostgreSQL MVCC work?", "sources": ["stackoverflow"]}'
   ```

   The stream should include `source_complete` for `stackoverflow`. A
   `source_error` event carries the reason instead.

4. **Test the parsing** without the network. Mock the HTTP response with
   `respx`, as `backend/tests/test_sources/test_plugin_loader.py` does for
   this plugin.
