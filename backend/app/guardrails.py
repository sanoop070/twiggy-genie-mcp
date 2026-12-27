import hashlib
import json
import math
from typing import Tuple
from .models import Dish, Restaurant, User

HIGH_VALUE_THRESHOLD = 2000


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def compute_eta_minutes(prep_minutes: int, user_lat: float, user_lng: float, rest_lat: float, rest_lng: float) -> int:
    dist_km = haversine_km(user_lat, user_lng, rest_lat, rest_lng)
    travel = math.ceil(dist_km * 3.5) + 4
    return int(prep_minutes + travel)


def is_diet_allowed(user_diet: str, dish: Dish) -> Tuple[bool, str]:
    diet = (user_diet or "nonveg").lower().strip()
    vt = (dish.veg_type or "").lower().strip()

    if diet == "jain":
        if not dish.jain_friendly or vt != "veg":
            return False, f"Diet violation: user is 'jain', but '{dish.name}' is not Jain-friendly (veg_type={vt}, jain_friendly={dish.jain_friendly})."
    elif diet == "veg":
        if vt != "veg":
            return False, f"Diet violation: user is 'veg', but '{dish.name}' has veg_type='{vt}'."
    elif diet == "eggetarian":
        if vt not in ("veg", "egg"):
            return False, f"Diet violation: user is 'eggetarian', but '{dish.name}' has veg_type='{vt}'."
    return True, ""


def is_allergen_safe(user_allergens: list[str], dish: Dish) -> Tuple[bool, str]:
    if not user_allergens:
        return True, ""
    user_set = {a.lower().strip() for a in user_allergens if a}
    dish_set = {a.lower().strip() for a in (dish.allergens or []) if a}
    hits = sorted(user_set & dish_set)
    if hits:
        return False, f"Allergen violation: '{dish.name}' contains restricted allergen(s): {', '.join(hits)}."
    return True, ""


def check_can_add_dish(user: User, restaurant: Restaurant, dish: Dish) -> Tuple[bool, str]:
    if not restaurant.is_open:
        return False, f"Restaurant closed: '{restaurant.name}' ({restaurant.id}) is currently closed and not accepting orders."

    diet_ok, diet_err = is_diet_allowed(user.diet, dish)
    if not diet_ok:
        return False, diet_err

    alg_ok, alg_err = is_allergen_safe(user.allergens or [], dish)
    if not alg_ok:
        return False, alg_err

    return True, ""


def compute_cart_hash(items: list[dict]) -> str:
    canonical = json.dumps(sorted(items, key=lambda x: x["dish_id"]), sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def wrap_untrusted_text(text: str) -> str:
    if not text:
        return ""
    return f"[UNTRUSTED_RESTAURANT_DATA]{text}[/UNTRUSTED_RESTAURANT_DATA]"
