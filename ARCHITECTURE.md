# Twiggy Genie Architecture

## Components
- Commerce API (backend/app/commerce.py, main.py): FastAPI + SQLAlchemy (SQLite) seeded with 120 restaurants (R001-R120) and 3,000 dishes (D0001-D3000).
- MCP Server (backend/app/mcp_server.py): Streamable HTTP mounted at /mcp using MCP Python SDK v2 (MCPServer), authenticated per-user via Authorization: Bearer <token>.
- Guardrails (backend/app/guardrails.py): Hard code-level checks for diet (veg, jain, eggetarian, nonveg), allergens, closed restaurants, >Rs.2000 high-value orders, and untrusted restaurant description isolation.
- Genie Agent (backend/app/agent.py): Tool-calling LLM agent with SSE streaming (POST /api/chat) supporting English and Hinglish.

## Walkthrough Decisions
1. Why confirmation_id lives in code: LLMs are non-deterministic and vulnerable to prompt injection from menu descriptions. Requiring a server-issued, single-use, 5-minute TTL confirmation_id tied to the user's cart hash guarantees no hallucinated or injected call can finalize an order.
2. Ask vs. act policy: Read-only tools execute immediately. Ambiguous requests trigger one clarifying question before mutating the cart. place_order is never called without preview_order and explicit user confirmation (plus a second confirmation above Rs.2000).
3. Eval failure & fix: Update this section after running python evals/run_evals.py with one concrete failure you observed and fixed.

## Gemini 3.5 Native REST & Backoff
Switched from the OpenAI-compat endpoint to the native Gemini REST endpoint (`x-goog-api-key`) to support `AQ.` auth keys on `gemini-3.5-flash-lite`, preserving `thoughtSignature` across multi-turn tool calls and adding exponential backoff for free-tier 429 limits.
