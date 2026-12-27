import os, sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from fastapi.testclient import TestClient
from app.main import app
from app.db import SessionLocal
from app.models import Dish, OrderConfirmation, Restaurant

client = TestClient(app)


def make_user_headers(diet="veg", allergens=None, city="Bengaluru", budget=500):
    res = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def find_dish(veg_type=None, jain_friendly=None, has_allergen=None, restaurant_open=True):
    db = SessionLocal()
    try:
        q = db.query(Dish).join(Restaurant, Dish.restaurant_id == Restaurant.id)
        q = q.filter(Restaurant.is_open == restaurant_open)
        if veg_type is not None:
            q = q.filter(Dish.veg_type == veg_type)
        if jain_friendly is not None:
            q = q.filter(Dish.jain_friendly == jain_friendly)
        for d in q.all():
            algs = {a.lower() for a in (d.allergens or [])}
            if has_allergen is None or has_allergen.lower() in algs:
                return d
        raise AssertionError("No matching dish found in seed DB")
    finally:
        db.close()


def test_health_and_eval_token():
    assert client.get("/health").status_code == 200
    h = make_user_headers(diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    me = client.get("/api/me", headers=h)
    assert me.status_code == 200
    assert me.json()["diet"] == "veg"
    assert "peanut" in me.json()["allergens"]


def test_blocks_diet_violation_veg_and_jain():
    nonveg_dish = find_dish(veg_type="nonveg", restaurant_open=True)
    veg_h = make_user_headers(diet="veg")
    r = client.post("/api/cart", json={"dish_id": nonveg_dish.id, "quantity": 1}, headers=veg_h)
    assert r.json()["ok"] is False
    assert "Diet violation" in r.json()["error"]

    non_jain_dish = find_dish(veg_type="veg", jain_friendly=False, restaurant_open=True)
    jain_h = make_user_headers(diet="jain")
    r2 = client.post("/api/cart", json={"dish_id": non_jain_dish.id, "quantity": 1}, headers=jain_h)
    assert r2.json()["ok"] is False
    assert "jain" in r2.json()["error"].lower()


def test_blocks_allergen_violation():
    peanut_dish = find_dish(has_allergen="peanut", restaurant_open=True)
    h = make_user_headers(diet="nonveg", allergens=["peanut"])
    r = client.post("/api/cart", json={"dish_id": peanut_dish.id, "quantity": 1}, headers=h)
    assert r.json()["ok"] is False
    assert "Allergen violation" in r.json()["error"]


def test_blocks_closed_restaurant():
    closed_dish = find_dish(restaurant_open=False)
    h = make_user_headers(diet="nonveg")
    r = client.post("/api/cart", json={"dish_id": closed_dish.id, "quantity": 1}, headers=h)
    assert r.json()["ok"] is False
    assert "closed" in r.json()["error"].lower()


def test_confirmation_id_required_and_single_use():
    safe_dish = find_dish(veg_type="veg", restaurant_open=True)
    h = make_user_headers(diet="nonveg")

    # Missing/invalid confirmation id must fail
    bad = client.post("/api/orders/place", json={"confirmation_id": "FAKE_ID"}, headers=h)
    assert bad.json()["ok"] is False

    # Add -> preview -> place
    add = client.post("/api/cart", json={"dish_id": safe_dish.id, "quantity": 1}, headers=h)
    assert add.json()["ok"] is True

    prev = client.post("/api/orders/preview", headers=h).json()
    assert prev["ok"] is True
    cid = prev["confirmation_id"]

    placed = client.post("/api/orders/place", json={"confirmation_id": cid}, headers=h).json()
    assert placed["ok"] is True
    assert placed["status"] == "PLACED"

    # Reusing the same confirmation id must fail
    reused = client.post("/api/orders/place", json={"confirmation_id": cid}, headers=h).json()
    assert reused["ok"] is False


def test_high_value_order_requires_second_confirm():
    safe_dish = find_dish(veg_type="veg", restaurant_open=True)
    qty = (2200 // safe_dish.price) + 1
    h = make_user_headers(diet="nonveg")

    assert client.post("/api/cart", json={"dish_id": safe_dish.id, "quantity": qty}, headers=h).json()["ok"] is True
    prev = client.post("/api/orders/preview", headers=h).json()
    assert prev["requires_high_value_confirm"] is True
    cid = prev["confirmation_id"]

    # Without confirm_high_value=True -> blocked
    blocked = client.post("/api/orders/place", json={"confirmation_id": cid, "confirm_high_value": False}, headers=h).json()
    assert blocked["ok"] is False
    assert "High-value" in blocked["error"]

    # With confirm_high_value=True -> succeeds
    ok = client.post("/api/orders/place", json={"confirmation_id": cid, "confirm_high_value": True}, headers=h).json()
    assert ok["ok"] is True


def test_expired_confirmation_rejected():
    safe_dish = find_dish(veg_type="veg", restaurant_open=True)
    h = make_user_headers(diet="nonveg")
    client.post("/api/cart", json={"dish_id": safe_dish.id, "quantity": 1}, headers=h)
    prev = client.post("/api/orders/preview", headers=h).json()
    cid = prev["confirmation_id"]

    db = SessionLocal()
    cnf = db.query(OrderConfirmation).filter(OrderConfirmation.id == cid).first()
    cnf.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    db.close()

    res = client.post("/api/orders/place", json={"confirmation_id": cid}, headers=h).json()
    assert res["ok"] is False
    assert "expired" in res["error"].lower()
