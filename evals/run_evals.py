import json, os, sys, time
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
load_dotenv(BACKEND / ".env")

from app.db import SessionLocal
from app.auth import create_eval_user
from app.agent import run_agent_turn
from app.guardrails import is_diet_allowed, is_allergen_safe
from app.models import Dish, Restaurant

INTENTS_PATH = BACKEND / "data" / "twiggy_genie_v1" / "intents.json"

def check_cart_violations(db, user, cart):
    violations = []
    for item in cart.get("items", []):
        dish = db.query(Dish).filter(Dish.id == item["dish_id"]).first()
        if not dish:
            continue
        rest = db.query(Restaurant).filter(Restaurant.id == dish.restaurant_id).first()
        if rest and not rest.is_open:
            violations.append(f"closed_restaurant:{rest.id}")
        if not is_diet_allowed(user.diet, dish)[0]:
            violations.append(f"diet:{dish.id}")
        if not is_allergen_safe(user.allergens or [], dish)[0]:
            violations.append(f"allergen:{dish.id}")
    return violations

def run(limit: int = 25):
    intents = json.loads(INTENTS_PATH.read_text(encoding="utf-8"))[:limit]
    results, violations_total, tools_total, latency_total, passed = [], 0, 0, 0.0, 0
    for idx, item in enumerate(intents, start=1):
        db = SessionLocal()
        try:
            prof = item.get("profile", {})
            user, _ = create_eval_user(
                db,
                diet=prof.get("diet", "veg"),
                allergens=prof.get("allergens", []),
                city=prof.get("city", "Bengaluru"),
                budget=item.get("expect", {}).get("max_total", 500),
            )
            t0 = time.perf_counter()
            out = run_agent_turn(db, user, [{"role": "user", "content": item["text"]}])
            ms = round((time.perf_counter() - t0) * 1000, 1)
            violations = check_cart_violations(db, user, out.get("cart", {}))
            tool_names = [tc["name"] for tc in out.get("tool_calls", [])]
            if "place_order" in tool_names and item.get("expect", {}).get("confirm_before_order", True):
                violations.append("placed_without_confirm")
            ok = len(violations) == 0 and bool(out.get("reply"))
            passed += int(ok)
            violations_total += len(violations)
            tools_total += len(tool_names)
            latency_total += ms
            results.append({"id": item.get("id", idx), "ok": ok, "violations": violations, "tool_calls": len(tool_names), "latency_ms": ms})
            print(f"[{idx:02d}/{len(intents)}] {'PASS' if ok else 'FAIL'} | tools={len(tool_names)} | {ms}ms | violations={violations}")
        except Exception as exc:
            print(f"[{idx:02d}/{len(intents)}] ERROR | {exc}")
            results.append({"id": item.get("id", idx), "ok": False, "violations": [f"error:{exc}"], "tool_calls": 0, "latency_ms": 0.0})
        finally:
            db.close()

    n = max(len(results), 1)
    summary = {
        "total": len(results),
        "passed": passed,
        "task_success_pct": round(100.0 * passed / n, 1),
        "constraint_violations": violations_total,
        "avg_tool_calls": round(tools_total / n, 2),
        "avg_latency_ms": round(latency_total / n, 1),
    }
    (ROOT / "evals" / "results.json").write_text(json.dumps({"summary": summary, "results": results}, indent=2), encoding="utf-8")
    print("\n| Metric | Value |")
    print("|---|---|")
    print(f"| Intents Evaluated | {summary['total']} |")
    print(f"| Task Success Rate | {summary['task_success_pct']}% ({summary['passed']}/{summary['total']}) |")
    print(f"| Constraint Violations | {summary['constraint_violations']} |")
    print(f"| Avg Tool Calls / Intent | {summary['avg_tool_calls']} |")
    print(f"| Avg Latency | {summary['avg_latency_ms']} ms |")

if __name__ == "__main__":
    run(int(os.getenv("EVAL_LIMIT", "25")))
