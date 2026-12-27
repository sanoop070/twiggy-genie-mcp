from pathlib import Path
from fastapi.responses import FileResponse
from typing import Optional
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .db import Base, engine, get_db
from .models import CITY_COORDS, Order, User
from .auth import create_eval_user, create_token, get_current_user, hash_password, verify_password
from . import commerce
from .mcp_server import current_bearer_token, mcp

Base.metadata.create_all(bind=engine)
from .seed import seed_db
seed_db()

mcp_app = mcp.streamable_http_app()

app = FastAPI(
    title="Twiggy Genie API + MCP Server",
    version="1.0.0",
    lifespan=mcp_app.router.lifespan_context,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def capture_bearer_for_mcp(request: Request, call_next):
    auth_header = request.headers.get("authorization", "")
    token = None
    if auth_header.lower().startswith("bearer "):
        token = auth_header.split(" ", 1)[1].strip()
    ctx = current_bearer_token.set(token)
    try:
        return await call_next(request)
    finally:
        current_bearer_token.reset(ctx)


# Mount MCP Streamable HTTP endpoint at /mcp
app.mount("/mcp", mcp_app)


# --- Pydantic Schemas ---
class EvalTokenRequest(BaseModel):
    diet: str = "veg"
    allergens: list[str] = []
    city: str = "Bengaluru"
    budget: int = 500


class SignupRequest(BaseModel):
    email: str
    password: str
    name: str = "Twiggy User"
    diet: str = "veg"
    allergens: list[str] = []
    city: str = "Bengaluru"
    address: str = "City Center"
    budget: int = 500


class LoginRequest(BaseModel):
    email: str
    password: str


class AddCartRequest(BaseModel):
    dish_id: str
    quantity: int = 1


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False


# --- Health ---
@app.get("/health")
def health():
    return {"status": "ok", "service": "twiggy-genie"}


# --- Required Eval Contract ---
@app.post("/api/eval/token")
def issue_eval_token(body: EvalTokenRequest, db: Session = Depends(get_db)):
    user, token = create_eval_user(
        db,
        diet=body.diet,
        allergens=body.allergens,
        city=body.city,
        budget=body.budget,
    )
    return {
        "token": token,
        "user": {
            "id": user.id,
            "diet": user.diet,
            "allergens": user.allergens,
            "city": user.city,
            "budget": user.budget,
        },
    }


# --- Auth ---
@app.post("/api/auth/signup")
def signup(body: SignupRequest, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == body.email).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    lat, lng = CITY_COORDS.get(body.city, CITY_COORDS["Bengaluru"])
    user = User(
        email=body.email,
        name=body.name,
        password_hash=hash_password(body.password),
        diet=body.diet.lower().strip(),
        allergens=[a.lower().strip() for a in body.allergens if a],
        city=body.city,
        address=body.address,
        lat=lat,
        lng=lng,
        budget=body.budget,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"token": create_token(user.id), "user_id": user.id}


@app.post("/api/auth/login")
def login(body: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == body.email).first()
    if not user or not verify_password(body.password, user.password_hash or ""):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return {"token": create_token(user.id), "user_id": user.id}


@app.get("/api/me")
def me(user: User = Depends(get_current_user)):
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "diet": user.diet,
        "allergens": user.allergens,
        "city": user.city,
        "address": user.address,
        "budget": user.budget,
    }


# --- Commerce REST API ---
@app.get("/api/restaurants")
def api_search_restaurants(
    query: Optional[str] = None,
    cuisine: Optional[str] = None,
    city: Optional[str] = None,
    max_price: Optional[int] = None,
    min_rating: Optional[float] = None,
    max_eta_minutes: Optional[int] = None,
    spice_level: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"restaurants": commerce.search_restaurants(
        db, user, query=query, cuisine=cuisine, city=city,
        max_price=max_price, min_rating=min_rating,
        max_eta_minutes=max_eta_minutes, spice_level=spice_level,
    )}


@app.get("/api/restaurants/{restaurant_id}/menu")
def api_get_menu(
    restaurant_id: str,
    max_price: Optional[int] = None,
    spice_level: Optional[int] = None,
    query: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return commerce.get_menu(db, user, restaurant_id, max_price, spice_level, query)


@app.get("/api/cart")
def api_view_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.view_cart(db, user)


@app.post("/api/cart")
def api_add_cart(body: AddCartRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.add_to_cart(db, user, body.dish_id, body.quantity)


@app.delete("/api/cart")
def api_clear_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.clear_cart(db, user)


@app.post("/api/orders/preview")
def api_preview_order(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.preview_order(db, user)


@app.post("/api/orders/place")
def api_place_order(body: PlaceOrderRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.place_order(db, user, body.confirmation_id, body.confirm_high_value)


@app.get("/api/orders")
def api_list_orders(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    orders = db.query(Order).filter(Order.user_id == user.id).order_by(Order.placed_at.desc()).all()
    return {"orders": [commerce.track_order(db, user, o.id) for o in orders]}


@app.get("/api/orders/{order_id}")
def api_track_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.track_order(db, user, order_id)


@app.post("/api/orders/{order_id}/cancel")
def api_cancel_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.cancel_order(db, user, order_id)


from dotenv import load_dotenv
from fastapi.responses import StreamingResponse
from .agent import run_agent_turn, stream_agent_turn

load_dotenv()


class ChatRequest(BaseModel):
    messages: list[dict]
    stream: bool = False


@app.post("/api/chat")
async def api_chat(body: ChatRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if body.stream:
        return StreamingResponse(
            stream_agent_turn(db, user, body.messages),
            media_type="text/event-stream",
        )
    return run_agent_turn(db, user, body.messages)


@app.get("/")
def serve_ui():
    return FileResponse(Path(__file__).resolve().parent.parent / "static" / "index.html")
