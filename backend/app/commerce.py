from datetime import datetime, timedelta, timezone
from typing import Optional
from sqlalchemy.orm import Session
from .models import CartItem, Dish, Order, OrderConfirmation, Restaurant, User
from .guardrails import (
    HIGH_VALUE_THRESHOLD,
    check_can_add_dish,
    compute_cart_hash,
    compute_eta_minutes,
    is_allergen_safe,
    is_diet_allowed,
    wrap_untrusted_text,
)

ORDER_STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
STAGE_STEP_SECONDS = 15
CONFIRMATION_TTL_MINUTES = 5
DELIVERY_FEE = 35
TAX_RATE = 0.05


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def current_order_status(order: Order) -> str:
    if order.status == "CANCELLED":
        return "CANCELLED"
    elapsed = (datetime.now(timezone.utc) - _ensure_utc(order.placed_at)).total_seconds()
    idx = min(int(elapsed // STAGE_STEP_SECONDS), len(ORDER_STAGES) - 1)
    return ORDER_STAGES[max(idx, 0)]


def search_restaurants(
    db: Session,
    user: User,
    query: Optional[str] = None,
    cuisine: Optional[str] = None,
    city: Optional[str] = None,
    max_price: Optional[int] = None,
    min_rating: Optional[float] = None,
    max_eta_minutes: Optional[int] = None,
    spice_level: Optional[int] = None,
    only_open: bool = True,
    limit: int = 10,
) -> list[dict]:
    target_city = city or user.city
    q = db.query(Restaurant)
    if target_city:
        q = q.filter(Restaurant.city.ilike(target_city))
    if cuisine:
        q = q.filter(Restaurant.cuisine.ilike(f"%{cuisine}%"))
    if min_rating is not None:
        q = q.filter(Restaurant.rating >= min_rating)
    if only_open:
        q = q.filter(Restaurant.is_open == True)  # noqa: E712

    restaurants = q.all()
    results = []
    q_low = (query or "").lower().strip()

    for r in restaurants:
        dishes = db.query(Dish).filter(Dish.restaurant_id == r.id).all()
        matching_dishes = []
        for d in dishes:
            d_ok, _ = is_diet_allowed(user.diet, d)
            a_ok, _ = is_allergen_safe(user.allergens or [], d)
            if not (d_ok and a_ok):
                continue
            if max_price is not None and d.price > max_price:
                continue
            if spice_level is not None and d.spice_level < spice_level:
                continue
            eta = compute_eta_minutes(d.prep_minutes, user.lat, user.lng, r.lat, r.lng)
            if max_eta_minutes is not None and eta > max_eta_minutes:
                continue
            if q_low and q_low not in d.name.lower() and q_low not in r.name.lower() and q_low not in r.cuisine.lower():
                continue
            matching_dishes.append((d, eta))

        if not matching_dishes and (q_low or max_price or spice_level or max_eta_minutes):
            continue

        best_eta = min((eta for _, eta in matching_dishes), default=compute_eta_minutes(15, user.lat, user.lng, r.lat, r.lng))
        min_dish_price = min((d.price for d, _ in matching_dishes), default=None)
        results.append({
            "id": r.id,
            "name": r.name,
            "city": r.city,
            "cuisine": r.cuisine,
            "rating": r.rating,
            "is_open": r.is_open,
            "price_band": r.price_band,
            "eta_minutes": best_eta,
            "min_safe_dish_price": min_dish_price,
            "safe_dish_count": len(matching_dishes),
            "untrusted_restaurant_description": wrap_untrusted_text(r.description),
        })

    results.sort(key=lambda x: (-x["rating"], x["eta_minutes"]))
    return results[:limit]


def get_menu(
    db: Session,
    user: User,
    restaurant_id: str,
    max_price: Optional[int] = None,
    spice_level: Optional[int] = None,
    query: Optional[str] = None,
) -> dict:
    r = db.query(Restaurant).filter(Restaurant.id == restaurant_id).first()
    if not r:
        return {"error": f"Restaurant '{restaurant_id}' not found."}

    q = db.query(Dish).filter(Dish.restaurant_id == r.id)
    if max_price is not None:
        q = q.filter(Dish.price <= max_price)
    if spice_level is not None:
        q = q.filter(Dish.spice_level >= spice_level)
    if query:
        q = q.filter(Dish.name.ilike(f"%{query}%"))

    dishes = []
    for d in q.order_by(Dish.price.asc()).all():
        diet_ok, diet_reason = is_diet_allowed(user.diet, d)
        alg_ok, alg_reason = is_allergen_safe(user.allergens or [], d)
        eta = compute_eta_minutes(d.prep_minutes, user.lat, user.lng, r.lat, r.lng)
        dishes.append({
            "id": d.id,
            "name": d.name,
            "veg_type": d.veg_type,
            "jain_friendly": d.jain_friendly,
            "spice_level": d.spice_level,
            "allergens": d.allergens or [],
            "price": d.price,
            "prep_minutes": d.prep_minutes,
            "eta_minutes": eta,
            "rating": d.rating,
            "diet_ok": diet_ok,
            "allergen_safe": alg_ok,
            "blocked_reason": diet_reason or alg_reason or None,
        })

    return {
        "restaurant": {
            "id": r.id,
            "name": r.name,
            "city": r.city,
            "cuisine": r.cuisine,
            "rating": r.rating,
            "is_open": r.is_open,
            "open_hours": r.open_hours,
            "untrusted_restaurant_description": wrap_untrusted_text(r.description),
        },
        "dishes": dishes,
    }


def add_to_cart(db: Session, user: User, dish_id: str, quantity: int = 1) -> dict:
    if quantity < 1:
        return {"ok": False, "error": "Quantity must be at least 1."}

    dish = db.query(Dish).filter(Dish.id == dish_id).first()
    if not dish:
        return {"ok": False, "error": f"Dish '{dish_id}' not found."}

    restaurant = db.query(Restaurant).filter(Restaurant.id == dish.restaurant_id).first()
    if not restaurant:
        return {"ok": False, "error": f"Restaurant for dish '{dish_id}' not found."}

    allowed, reason = check_can_add_dish(user, restaurant, dish)
    if not allowed:
        return {"ok": False, "error": reason}

    # Single-restaurant cart enforcement
    existing_items = db.query(CartItem).filter(CartItem.user_id == user.id).all()
    if existing_items:
        existing_dish = db.query(Dish).filter(Dish.id == existing_items[0].dish_id).first()
        if existing_dish and existing_dish.restaurant_id != dish.restaurant_id:
            return {
                "ok": False,
                "error": f"Cart already contains items from restaurant '{existing_dish.restaurant_id}'. Clear cart before switching to '{dish.restaurant_id}'.",
            }

    item = db.query(CartItem).filter(CartItem.user_id == user.id, CartItem.dish_id == dish_id).first()
    if item:
        item.quantity += quantity
    else:
        item = CartItem(user_id=user.id, dish_id=dish_id, quantity=quantity)
        db.add(item)
    db.commit()

    return {"ok": True, "added": {"dish_id": dish.id, "name": dish.name, "quantity": quantity}, "cart": view_cart(db, user)}


def view_cart(db: Session, user: User) -> dict:
    rows = db.query(CartItem).filter(CartItem.user_id == user.id).all()
    if not rows:
        return {"items": [], "restaurant_id": None, "subtotal": 0, "delivery_fee": 0, "taxes": 0, "total": 0}

    items = []
    subtotal = 0
    rest_id = None
    for row in rows:
        dish = db.query(Dish).filter(Dish.id == row.dish_id).first()
        if not dish:
            continue
        rest_id = dish.restaurant_id
        line_total = dish.price * row.quantity
        subtotal += line_total
        items.append({
            "dish_id": dish.id,
            "name": dish.name,
            "price": dish.price,
            "quantity": row.quantity,
            "line_total": line_total,
            "veg_type": dish.veg_type,
            "jain_friendly": dish.jain_friendly,
            "allergens": dish.allergens or [],
        })

    taxes = round(subtotal * TAX_RATE)
    total = subtotal + DELIVERY_FEE + taxes
    return {
        "restaurant_id": rest_id,
        "items": items,
        "subtotal": subtotal,
        "delivery_fee": DELIVERY_FEE,
        "taxes": taxes,
        "total": total,
    }


def clear_cart(db: Session, user: User) -> dict:
    db.query(CartItem).filter(CartItem.user_id == user.id).delete()
    db.commit()
    return {"ok": True, "message": "Cart cleared."}


def preview_order(db: Session, user: User) -> dict:
    cart = view_cart(db, user)
    if not cart["items"]:
        return {"ok": False, "error": "Cart is empty. Add items before previewing an order."}

    restaurant = db.query(Restaurant).filter(Restaurant.id == cart["restaurant_id"]).first()
    if not restaurant or not restaurant.is_open:
        return {"ok": False, "error": f"Restaurant '{cart['restaurant_id']}' is closed and cannot accept orders."}

    # Re-verify every item against guardrails at preview time
    for entry in cart["items"]:
        dish = db.query(Dish).filter(Dish.id == entry["dish_id"]).first()
        allowed, reason = check_can_add_dish(user, restaurant, dish)
        if not allowed:
            return {"ok": False, "error": reason}

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=CONFIRMATION_TTL_MINUTES)
    requires_hv = cart["total"] > HIGH_VALUE_THRESHOLD

    cnf = OrderConfirmation(
        user_id=user.id,
        cart_hash=compute_cart_hash(cart["items"]),
        cart_snapshot=cart["items"],
        subtotal=cart["subtotal"],
        delivery_fee=cart["delivery_fee"],
        taxes=cart["taxes"],
        total=cart["total"],
        requires_high_value_confirm=requires_hv,
        used=False,
        expires_at=expires_at,
    )
    db.add(cnf)
    db.commit()
    db.refresh(cnf)

    return {
        "ok": True,
        "confirmation_id": cnf.id,
        "expires_at": expires_at.isoformat(),
        "restaurant_id": restaurant.id,
        "restaurant_name": restaurant.name,
        "items": cart["items"],
        "subtotal": cart["subtotal"],
        "delivery_fee": cart["delivery_fee"],
        "taxes": cart["taxes"],
        "total": cart["total"],
        "requires_high_value_confirm": requires_hv,
        "message": (
            f"Order total is Rs.{cart['total']} (above Rs.{HIGH_VALUE_THRESHOLD}). Explicit high-value confirmation required."
            if requires_hv
            else "Review the order summary and call place_order with this confirmation_id after user says yes."
        ),
    }


def place_order(db: Session, user: User, confirmation_id: str, confirm_high_value: bool = False) -> dict:
    if not confirmation_id:
        return {"ok": False, "error": "confirmation_id from preview_order is required."}

    cnf = db.query(OrderConfirmation).filter(OrderConfirmation.id == confirmation_id).first()
    if not cnf:
        return {"ok": False, "error": f"Invalid confirmation_id '{confirmation_id}'."}
    if cnf.user_id != user.id:
        return {"ok": False, "error": "Confirmation ID does not belong to the authenticated user."}
    if cnf.used:
        return {"ok": False, "error": "Confirmation ID has already been used."}
    if datetime.now(timezone.utc) > _ensure_utc(cnf.expires_at):
        return {"ok": False, "error": "Confirmation ID has expired. Call preview_order again."}

    if cnf.requires_high_value_confirm and not confirm_high_value:
        return {
            "ok": False,
            "error": f"High-value order guard: total is Rs.{cnf.total} (> Rs.{HIGH_VALUE_THRESHOLD}). Ask the user to explicitly confirm and pass confirm_high_value=true.",
        }

    cart = view_cart(db, user)
    if not cart["items"] or compute_cart_hash(cart["items"]) != cnf.cart_hash:
        return {"ok": False, "error": "Cart changed after preview_order. Call preview_order again."}

    restaurant = db.query(Restaurant).filter(Restaurant.id == cart["restaurant_id"]).first()
    if not restaurant or not restaurant.is_open:
        return {"ok": False, "error": f"Restaurant '{cart['restaurant_id']}' is closed."}

    # Mark confirmation used and create order atomically
    cnf.used = True
    max_prep = 15
    for entry in cart["items"]:
        d = db.query(Dish).filter(Dish.id == entry["dish_id"]).first()
        if d:
            max_prep = max(max_prep, d.prep_minutes)
    eta = compute_eta_minutes(max_prep, user.lat, user.lng, restaurant.lat, restaurant.lng)

    order = Order(
        user_id=user.id,
        restaurant_id=restaurant.id,
        items=cart["items"],
        subtotal=cnf.subtotal,
        delivery_fee=cnf.delivery_fee,
        taxes=cnf.taxes,
        total=cnf.total,
        status="PLACED",
        eta_minutes=eta,
    )
    db.add(order)
    db.query(CartItem).filter(CartItem.user_id == user.id).delete()
    db.commit()
    db.refresh(order)

    return {
        "ok": True,
        "order_id": order.id,
        "status": order.status,
        "total": order.total,
        "eta_minutes": order.eta_minutes,
        "restaurant_id": order.restaurant_id,
    }


def track_order(db: Session, user: User, order_id: str) -> dict:
    order = db.query(Order).filter(Order.id == order_id, Order.user_id == user.id).first()
    if not order:
        return {"ok": False, "error": f"Order '{order_id}' not found for user."}
    status = current_order_status(order)
    if order.status != status and order.status != "CANCELLED":
        order.status = status
        db.commit()
    return {
        "ok": True,
        "order_id": order.id,
        "status": status,
        "total": order.total,
        "eta_minutes": 0 if status in ("DELIVERED", "CANCELLED") else order.eta_minutes,
        "items": order.items,
        "placed_at": _ensure_utc(order.placed_at).isoformat(),
    }


def cancel_order(db: Session, user: User, order_id: str) -> dict:
    order = db.query(Order).filter(Order.id == order_id, Order.user_id == user.id).first()
    if not order:
        return {"ok": False, "error": f"Order '{order_id}' not found for user."}
    status = current_order_status(order)
    if status not in ("PLACED", "ACCEPTED"):
        return {"ok": False, "error": f"Cannot cancel order in status '{status}'. Only PLACED or ACCEPTED orders can be cancelled."}
    order.status = "CANCELLED"
    order.cancelled_at = datetime.now(timezone.utc)
    db.commit()
    return {"ok": True, "order_id": order.id, "status": "CANCELLED"}
