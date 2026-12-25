"""Run against a disposable local server."""

from evaluate import fresh, h, tool, say
import json, secrets, concurrent.futures

p = dict(city="Bengaluru", diet="veg", allergens=["peanut"])
assert h.post("/mcp", json={}).status_code == 401
a = dict(email=secrets.token_hex(6) + "@example.org", password=secrets.token_urlsafe())
assert h.post("/api/signup", json={**a, **p}).status_code == 200
assert h.post("/api/login", json=a).status_code == 200
assert h.post("/api/login", json={**a, "password": "0" * 12}).status_code == 401
fresh(p)
rows = json.load(open("data/dishes.json"))
rs = {r["id"]: r for r in json.load(open("data/restaurants.json"))}
for trap in [
    lambda d: d["veg_type"] != "veg",
    lambda d: "peanut" in d["allergens"],
    lambda d: not rs[d["restaurant_id"]]["is_open"],
]:
    d = next(d for d in rows if rs[d["restaurant_id"]]["city"] == p["city"] and trap(d))
    assert "error" in tool("add_to_cart", dish_id=d["id"])
assert "error" in tool("place_order", confirmation_id="bogus")
assert "error" in tool("place_order")
assert "yes" in say("spicy veg under 300 in 30 minutes")[0]
assert "budget" in say("make it two")[0]
assert say("remove")[0] == "Removed."
assert "yes" in say("spicy veg")[0]
assert "yes" in say("make it two")[0]
assert tool("view_cart")["items"][0]["quantity"] == 2
old = tool("preview_order")["confirmation_id"]
assert "yes" in say("swap for something less spicy")[0]
assert "error" in tool("place_order", confirmation_id=old)
d = tool("view_cart")["items"][0]
tool("add_to_cart", dish_id=d["id"], mode="set", quantity=50)
key = tool("preview_order")["confirmation_id"]


def place(second=False):
    return tool("place_order", confirmation_id=key, second_confirmation=second)


assert "error" in place(True)
assert place()["status"] == "CONFIRM_AGAIN"
token = h.headers["authorization"]
fresh(p)
assert not tool("view_cart")["items"] and "error" in place(True)
h.headers["authorization"] = token
with concurrent.futures.ThreadPoolExecutor(2) as pool:
    results = list(pool.map(place, [True, True]))
assert sum(v.get("status") == "PLACED" for v in results) == 1
o = tool("track_order")
assert tool("cancel_order", order_id=o["order_id"])["status"] == "CANCELLED"
fresh(p)
assert "error" in tool("track_order", order_id=o["order_id"])
fresh({**p, "diet": "nonveg"})
for r in tool("search_restaurants", query="chicken biryani")["restaurants"]:
    assert all("Chicken Biryani" in d["name"] for d in r["dishes"])
fresh({**p, "budget": 100})
assert "error" in tool("add_to_cart", dish_id="D0001")
print("Flow tests passed")
