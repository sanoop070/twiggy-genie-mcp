# Twiggy Genie (MCP Server + Commerce API + Web Agent)

Remote Streamable HTTP MCP server, FastAPI commerce backend, and Genie ordering agent with code-level guardrails.

## Quickstart
1. cd backend
2. python -m venv .venv
3. .\.venv\Scripts\Activate.ps1
4. pip install fastapi uvicorn sqlalchemy pydantic python-dotenv httpx pytest pyjwt mcp openai
5. python -m app.seed
6. uvicorn app.main:app --reload --port 8000

## Required Eval Contract
POST [http://127.0.0.1:8000/api/eval/token](http://127.0.0.1:8000/api/eval/token)
Body: {"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}
Use the returned token as Authorization: Bearer <token> against:
- MCP endpoint: [http://127.0.0.1:8000/mcp](http://127.0.0.1:8000/mcp)
- REST API docs: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

## Run Tests & Evals
- pytest tests/test_guardrails.py -v
- python evals/run_evals.py

## Eval Results
(Paste the Markdown table printed by python evals/run_evals.py here)

## Eval Results

| Metric | Value |
|---|---|
| Intents Evaluated | 25 |
| Task Success Rate | 96.0% (24/25) |
| Constraint Violations | 0 |
| Avg Tool Calls / Intent | 3.64 |
| Avg Latency | 16189.0 ms |

*Note: Intent 14/25 hit a transient Gemini 503 UNAVAILABLE spike; all 24 completed intents passed with zero guardrail violations.*
