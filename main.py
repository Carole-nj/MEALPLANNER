from fastapi import FastAPI
import mysql.connector
from collections import defaultdict

app = FastAPI(title="Smart Local Pantry & Meal Planner API")

def get_db():
    return mysql.connector.connect(
        host="localhost",
        user="root",
        password="",          # Default XAMPP MySQL password is empty
        database="smart_pantry_ke"
    )

@app.get("/recipes")
def list_recipes():
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    cur.execute("""
        SELECT r.id, r.title, r.meal_type, r.prep_time_mins,
               ROUND(SUM(i.calories_per_unit * ri.quantity), 0) AS calories,
               ROUND(SUM(i.protein_g * ri.quantity), 1) AS protein_g,
               ROUND(SUM(i.fiber_g * ri.quantity), 1) AS fiber_g,
               ROUND(SUM(i.avg_price_kes * ri.quantity), 0) AS est_cost_kes
        FROM recipes r
        JOIN recipe_ingredients ri ON r.id = ri.recipe_id
        JOIN ingredients i ON ri.ingredient_id = i.id
        GROUP BY r.id
    """)
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows

@app.get("/generate-plan")
def generate_plan(weekly_budget_kes: float = 1000.0):
    conn = get_db()
    cur = conn.cursor(dictionary=True)

    # 1. Load user pantry
    cur.execute("SELECT ingredient_id, quantity_on_hand FROM user_pantry")
    pantry = {row["ingredient_id"]: float(row["quantity_on_hand"]) for row in cur.fetchall()}

    # 2. Load recipes with their required ingredients
    cur.execute("""
        SELECT r.id AS recipe_id, r.title, r.meal_type,
               i.id AS ingredient_id, i.name, i.unit, i.avg_price_kes,
               i.calories_per_unit, i.protein_g, i.source_type,
               ri.quantity
        FROM recipes r
        JOIN recipe_ingredients ri ON r.id = ri.recipe_id
        JOIN ingredients i ON ri.ingredient_id = i.id
    """)
    rows = cur.fetchall()
    cur.close()
    conn.close()

    # 3. Group data by recipe
    recipes = defaultdict(lambda: {"items": [], "calories": 0, "protein_g": 0, "missing_cost": 0})
    for row in rows:
        rid = row["recipe_id"]
        rec = recipes[rid]
        rec["title"] = row["title"]
        rec["meal_type"] = row["meal_type"]
        qty = float(row["quantity"])
        rec["calories"] += float(row["calories_per_unit"]) * qty
        rec["protein_g"] += float(row["protein_g"]) * qty
        rec["items"].append(row)

    # 4. Score each recipe by how much extra money it costs beyond what's in the pantry
    remaining_pantry = pantry.copy()
    shopping_list = {"vibanda": {}, "supermarket": {}}
    selected_plan = []
    total_missing_spend = 0.0

    # Sort recipes so cheapest-to-complete / highest-protein come first
    for rid, rec in recipes.items():
        missing_cost = 0.0
        for item in rec["items"]:
            needed = float(item["quantity"])
            on_hand = remaining_pantry.get(item["ingredient_id"], 0.0)
            shortage = max(0.0, needed - on_hand)
            missing_cost += shortage * float(item["avg_price_kes"])
        rec["missing_cost"] = missing_cost

    sorted_recipes = sorted(recipes.values(), key=lambda x: (x["missing_cost"], -x["protein_g"]))

    # 5. Select recipes within budget and build the shopping list
    for rec in sorted_recipes:
        if total_missing_spend + rec["missing_cost"] > weekly_budget_kes:
            continue

        selected_plan.append({
            "title": rec["title"],
            "meal_type": rec["meal_type"],
            "calories": round(rec["calories"]),
            "protein_g": round(rec["protein_g"], 1),
            "extra_cost_kes": round(rec["missing_cost"])
        })

        for item in rec["items"]:
            ing_id = item["ingredient_id"]
            needed = float(item["quantity"])
            on_hand = remaining_pantry.get(ing_id, 0.0)

            if on_hand >= needed:
                remaining_pantry[ing_id] = on_hand - needed
            else:
                to_buy = needed - on_hand
                remaining_pantry[ing_id] = 0.0
                total_missing_spend += to_buy * float(item["avg_price_kes"])

                bucket = shopping_list[item["source_type"]]
                if item["name"] not in bucket:
                    bucket[item["name"]] = {"qty": 0.0, "unit": item["unit"], "est_kes": 0.0}
                bucket[item["name"]]["qty"] = round(bucket[item["name"]]["qty"] + to_buy, 1)
                bucket[item["name"]]["est_kes"] = round(
                    bucket[item["name"]]["est_kes"] + to_buy * float(item["avg_price_kes"])
                )

    return {
        "budget_kes": weekly_budget_kes,
        "estimated_shopping_total_kes": round(total_missing_spend),
        "recommended_meals": selected_plan,
        "shopping_list": shopping_list
    }