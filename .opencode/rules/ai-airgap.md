# AI Air-Gap Rules

## Core Import Restrictions

`core/` MUST NEVER import `ai`, `ollama`, `httpx`, `requests`, or `edgar`.

## omlx Safety

All omlx calls MUST use Pydantic `model_json_schema()`, `temperature=0.0`, and default to `VETO` on any timeout, connection error, or schema validation failure. The LLM server is omlx on m4-max (Tailscale `100.92.57.68:11434`), not Ollama.