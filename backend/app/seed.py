import json
from pathlib import Path
from .db import Base, engine, SessionLocal
from .models import Restaurant, Dish

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "twiggy_genie_v1"


def seed_db():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        restaurants_data = json.loads((DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
        dishes_data = json.loads((DATA_DIR / "dishes.json").read_text(encoding="utf-8"))

        existing_r = {r[0] for r in db.query(Restaurant.id).all()}
        for r in restaurants_data:
            if r["id"] not in existing_r:
                db.add(Restaurant(**r))
        db.commit()

        existing_d = {d[0] for d in db.query(Dish.id).all()}
        for d in dishes_data:
            if d["id"] not in existing_d:
                db.add(Dish(**d))
        db.commit()

        print(f"Seeded OK: {db.query(Restaurant).count()} restaurants, {db.query(Dish).count()} dishes.")
    finally:
        db.close()


if __name__ == "__main__":
    seed_db()
