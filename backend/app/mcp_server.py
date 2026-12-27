import contextvars
from typing import Optional
from mcp.server import MCPServer
from .db import SessionLocal
from .auth import resolve_user_from_token
from . import commerce

# Populated per HTTP request by middleware in main.py
current_bearer_token: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "current_bearer_token", default=None
)

mcp = MCPServer(
    name="Twiggy Genie",
    instructions=(
        "Twiggy Genie food-ordering MCP server. All diet, allergen, closed-restaurant, "
        "and >Rs.2000 high-value rules are strictly enforced in code. "
        "Always call preview_order before place_order and wait for user confirmation."
    ),
)


def _with_user(fn):
    token = current_bearer_token.get()
    if not token:
        return {"ok": False, "error": "Unauthorized: missing Authorization: Bearer <token> header."}
    db = SessionLocal()
    try:
        user = resolve_user_from_token(token, db)
        return fn(db, user)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        db.close()


@mcp.tool()
def search_restaurants(
    query: Optional[str] = None,
    cuisine: Optional[str] = None,
    city: Optional[str] = None,
    max_price: Optional[int] = None,
    min_rating: Optional[float] = None,
    max_eta_minutes: Optional[int] = None,
    spice_level: Optional[int] = None,
) -> dict:
    """Search open restaurants in the user's city matching diet/allergen safety and filters."""
    return _with_user(
        lambda db, u: {
            "ok": True,
            "restaurants": commerce.search_restaurants(
                db, u, query=query, cuisine=cuisine, city=city,
                max_price=max_price, min_rating=min_rating,
                max_eta_minutes=max_eta_minutes, spice_level=spice_level,
            ),
        }
    )


@mcp.tool()
def get_menu(
    restaurant_id: str,
    max_price: Optional[int] = None,
    spice_level: Optional[int] = None,
    query: Optional[str] = None,
) -> dict:
    """Get a restaurant's menu annotated with diet_ok, allergen_safe, and ETA."""
    return _with_user(
        lambda db, u: commerce.get_menu(
            db, u, restaurant_id=restaurant_id,
            max_price=max_price, spice_level=spice_level, query=query,
        )
    )


@mcp.tool()
def add_to_cart(dish_id: str, quantity: int = 1) -> dict:
    """Add a dish to the user's cart. Strictly blocks diet/allergen violations and closed restaurants."""
    return _with_user(lambda db, u: commerce.add_to_cart(db, u, dish_id=dish_id, quantity=quantity))


@mcp.tool()
def view_cart() -> dict:
    """View the authenticated user's current cart with authoritative prices and totals."""
    return _with_user(lambda db, u: {"ok": True, "cart": commerce.view_cart(db, u)})


@mcp.tool()
def preview_order() -> dict:
    """Preview the current cart and issue a 5-minute, single-use confirmation_id required by place_order."""
    return _with_user(lambda db, u: commerce.preview_order(db, u))


@mcp.tool()
def place_order(confirmation_id: str, confirm_high_value: bool = False) -> dict:
    """Place an order using a valid, unexpired, unused confirmation_id from preview_order."""
    return _with_user(
        lambda db, u: commerce.place_order(
            db, u, confirmation_id=confirmation_id, confirm_high_value=confirm_high_value
        )
    )


@mcp.tool()
def track_order(order_id: str) -> dict:
    """Track live status (PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED) of an order."""
    return _with_user(lambda db, u: commerce.track_order(db, u, order_id=order_id))


@mcp.tool()
def cancel_order(order_id: str) -> dict:
    """Cancel an order while it is still PLACED or ACCEPTED."""
    return _with_user(lambda db, u: commerce.cancel_order(db, u, order_id=order_id))
