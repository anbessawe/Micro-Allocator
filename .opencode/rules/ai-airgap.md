# AI Air-Gap Rules

## Core Import Restrictions

`core/` MUST NEVER import `ai`, `ollama`, `httpx`, `requests`, or `edgar`.

## Ollama Safety

All Ollama calls MUST use Pydantic `model_json_schema()`, `temperature=0.0`, and default to `VETO` on any timeout, connection error, or schema validation failure.