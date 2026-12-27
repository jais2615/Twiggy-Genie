from planner import interpret, translate, Plan
import json, math, os, secrets, time, hashlib, re, asyncio
from contextlib import asynccontextmanager
from storage import Store, duplicate
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator
from typing import Literal
from mcp.server.fastmcp import FastMCP, Context
from mcp.server.transport_security import TransportSecuritySettings
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import httpx


def load(name):
    return {d["id"]: d for d in json.load(open("data/" + name + ".json"))}


R = load("restaurants")
D = load("dishes")
for r in R.values():
    r.pop("description")
cities = {r["city"] for r in R.values()}
allowed = {
    "veg": {"veg"},
    "jain": {"veg"},
    "eggetarian": {"veg", "egg"},
    "nonveg": {"veg", "egg", "nonveg"},
}
hazards = set(sum([d["allergens"] for d in D.values()], []))


def normalize(a):
    a = a.strip().lower().replace(" ", "_").rstrip("s")
    a = {
        "milk": "dairy",
        "groundnut": "peanut",
        "tree_nut": "tree_nut",
        "soya": "soy",
    }.get(a, a)
    if a not in hazards:
        raise ValueError("Unknown allergen: " + a)
    return a


class Profile(BaseModel):
    city: str
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[str] = []
    budget: int | None = Field(None, gt=0)
    address: str = Field("City centre", max_length=240)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)

    @field_validator("city")
    @classmethod
    def check(cls, v):
        if v.title() not in cities:
            raise ValueError("Unsupported city")
        return v.title()

    @field_validator("allergens")
    @classmethod
    def valid(cls, v):
        return list(map(normalize, v))


class Login(BaseModel):
    email: str = Field(min_length=4, max_length=160)
    password: str = Field(min_length=10, max_length=160)


class Signup(Login, Profile):
    pass


db = Store()


def digest(t):
    return hashlib.sha256(t.encode()).hexdigest()


def session(uid):
    t = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO sessions VALUES(?,?,?)", (digest(t), uid, time.time() + 86400)
    )
    return {"token": t}


def password(p, s):
    return hashlib.scrypt(p.encode(), salt=s, n=16384, r=8, p=1)


def create(p, email=None, pw=None, s=None):
    s = s or secrets.token_bytes(16)
    try:
        uid = db.execute(
            "INSERT INTO users(email,salt,pw,state) VALUES(?,?,?,?) RETURNING id",
            (
                email,
                s,
                pw,
                json.dumps(
                    dict(profile=p, cart={}, orders={}, preview=None, pending=None)
                ),
            ),
        ).fetchone()[0]
    except duplicate:
        raise HTTPException(409, "Email already registered")
    return session(uid)


def bearer(req):
    a = req.headers.get("authorization", "")
    if not a.startswith("Bearer "):
        raise HTTPException(401)
    return a[7:]


def uid(t):
    row = db.execute(
        "SELECT uid FROM sessions WHERE token=? AND expires>?", (digest(t), time.time())
    ).fetchone()
    if not row:
        raise HTTPException(401, "Invalid token")
    return row[0]


def state(t):
    return account(uid(t))


account = db.account

hosts = os.getenv("HOSTS", "localhost:*,127.0.0.1:*,localhost,127.0.0.1").split(",")
if domain := os.getenv("RAILWAY_PUBLIC_DOMAIN"):
    hosts.append(domain)
if domain := os.getenv("RENDER_EXTERNAL_HOSTNAME"):
    hosts.append(domain)
m = FastMCP(
    "Twiggy",
    stateless_http=True,
    json_response=True,
    streamable_http_path="/mcp",
    transport_security=TransportSecuritySettings(
        allowed_hosts=hosts,
        allowed_origins=["https://" + h for h in hosts]
        + ["http://localhost:*", "http://127.0.0.1:*"],
    ),
)
remote = m.streamable_http_app()


@asynccontextmanager
async def life(app):
    async with m.session_manager.run():
        yield


app = FastAPI(lifespan=life)


@app.middleware("http")
async def authenticate(req: Request, call_next):
    if req.url.path.startswith("/mcp"):
        try:
            uid(bearer(req))
        except HTTPException:
            from fastapi.responses import JSONResponse

            return JSONResponse(
                {"error": "Bearer token required"},
                401,
                headers={"WWW-Authenticate": "Bearer"},
            )
    return await call_next(req)


@app.get("/healthz")
async def health():
    # Avoid waking a sleeping database on every platform health probe.
    return {"ok": True, "restaurants": len(R), "dishes": len(D)}


@app.get("/")
async def home():
    return FileResponse("index.html")


@app.post("/api/eval/token")
async def test_token(p: Profile):
    return create(p.model_dump())


@app.post("/api/signup")
async def signup(p: Signup):
    s = secrets.token_bytes(16)
    pw = await asyncio.to_thread(password, p.password, s)
    result = create(p.model_dump(exclude={"email", "password"}), p.email.lower(), pw, s)
    return result


@app.post("/api/login")
async def login(p: Login):
    row = db.execute(
        "SELECT id,salt,pw FROM users WHERE email=?", (p.email.lower(),)
    ).fetchone()
    if not row or not secrets.compare_digest(
        row[2], await asyncio.to_thread(password, p.password, row[1])
    ):
        raise HTTPException(401, "Invalid login")
    return session(row[0])


@app.get("/api/profile")
async def profile(request: Request):
    with state(bearer(request)) as u:
        return u["profile"]


@app.put("/api/profile")
async def update(request: Request, p: Profile):
    with state(bearer(request)) as u:
        db.execute("DELETE FROM invites WHERE owner=?", (uid(bearer(request)),))
        u.pop("filters", None)
        u.update(profile=p.model_dump(), cart={}, preview=None, pending=None)
        return u["profile"]


def travel(r, p):
    group = [v for v in R.values() if v["city"] == p["city"]]
    a, b = [
        p[k] if p[k] != None else sum(v[k] for v in group) / len(group)
        for k in ("lat", "lng")
    ]
    return math.ceil(
        3 * 111 * math.hypot(a - r["lat"], (b - r["lng"]) * math.cos(math.radians(a)))
    )


def safe(d, p):
    return (
        d["veg_type"] in allowed[p["diet"]]
        and (p["diet"] != "jain" or d["jain_friendly"])
        and not set(d["allergens"]).intersection(p["allergens"])
    )


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


class Dish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    price: int
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    spice_level: int
    rating: float
    prep_minutes: int
    eta: int
    quantity: int = 1


class Match(BaseModel):
    id: str
    name: str
    city: str
    rating: float
    cuisine: str
    is_open: bool
    dishes: list[Dish]


class Results(BaseModel):
    restaurants: list[Match]


class Cart(BaseModel):
    items: list[Dish]
    total: int
    eta: int
    address: str
    confirmation_id: str | None = None
    expires_at: float | None = None
    requires_second_confirmation: bool = False


class Order(BaseModel):
    order_id: str
    status: str
    created: float
    cart: Cart


def basket(u):
    items = []
    p = u["profile"]
    for k, q in u["cart"].items():
        d = D[k]
        r = R[d["restaurant_id"]]
        check(
            r["is_open"] and r["city"] == p["city"], "Closed or outside delivery city"
        )
        check(safe(d, p), "Diet or allergen conflict")
        items.append(Dish(**d, quantity=q, eta=d["prep_minutes"] + travel(r, p)))
    total = sum(i.quantity * i.price for i in items)
    check(not p["budget"] or total <= p["budget"], "Over profile budget")
    return Cart(
        items=items,
        total=total,
        eta=max([i.eta for i in items], default=0),
        address=p["address"] + ", " + p["city"],
        requires_second_confirmation=total > 2000,
    )


def user(ctx):
    return state(bearer(ctx.request_context.request))


@m.tool()
async def search_restaurants(
    ctx: Context,
    query: str = "",
    cuisine: str = "",
    veg: bool = False,
    max_price: int | None = None,
    min_rating: float = 0,
    max_eta: int | None = None,
    min_spice: int = 1,
    max_spice: int = 5,
    exclude_allergens: list[str] = [],
    jain: bool = False,
    restaurant_id: str = "",
) -> Results:
    """Open local restaurants with matching profile-safe dishes. ETA in minutes, price in INR per dish."""
    with user(ctx) as u:
        p = u["profile"]
        found = []
        avoid = set(map(normalize, exclude_allergens))
        for r in R.values():
            if (
                not r["is_open"]
                or r["city"] != p["city"]
                or r["rating"] < min_rating
                or cuisine.lower() not in r["cuisine"].lower()
                or restaurant_id
                and restaurant_id != r["id"]
            ):
                continue
            t = travel(r, p)
            items = []
            for d in D.values():
                if d["restaurant_id"] != r["id"] or not safe(d, p):
                    continue
                if (
                    (veg or jain)
                    and d["veg_type"] != "veg"
                    or jain
                    and not d["jain_friendly"]
                    or avoid.intersection(d["allergens"])
                ):
                    continue
                if not any(
                    all(w in name.lower() for w in query.lower().split())
                    for name in (d["name"], r["name"])
                ):
                    continue
                eta = t + d["prep_minutes"]
                if (
                    (max_price != None and d["price"] > max_price)
                    or (p["budget"] and d["price"] > p["budget"])
                    or (max_eta != None and eta > max_eta)
                    or not min_spice <= d["spice_level"] <= max_spice
                ):
                    continue
                items.append(Dish(**d, eta=eta))
            if items:
                found.append(Match(**r, dishes=items))
        return Results(restaurants=found)


@m.tool()
async def get_menu(ctx: Context, restaurant_id: str) -> Match:
    """Profile-compatible menu including open status."""
    with user(ctx) as u:
        p = u["profile"]
        r = R[restaurant_id]
        check(r["city"] == p["city"], "Outside delivery city")
        return Match(
            **r,
            dishes=[
                Dish(**d, eta=d["prep_minutes"] + travel(r, p))
                for d in D.values()
                if d["restaurant_id"] == restaurant_id and safe(d, p)
            ],
        )


class Limits(BaseModel):
    cap: int = Field(default=10**6, ge=1)
    eta: int | None = Field(default=None, ge=1)
    avoid: list[str] = []
    veg: bool = False
    jain: bool = False


@m.tool()
async def add_to_cart(
    ctx: Context,
    dish_id: str,
    quantity: int = 1,
    mode: Literal["add", "set"] = "add",
    replace_dish_id: str | None = None,
    limits: Limits | None = None,
) -> Cart:
    """Add units, set absolute quantity (zero removes), or atomically replace a cart line."""
    with user(ctx) as u:
        if limits:
            prev = u.get("filters", {})
            times = [v for v in (prev.get("eta"), limits.eta) if v is not None]
            u["filters"] = dict(
                cap=min(prev.get("cap", 10**6), limits.cap),
                eta=min(times, default=None),
                veg=limits.veg or prev.get("veg", False),
                jain=limits.jain or prev.get("jain", False),
                avoid=sorted(
                    set(prev.get("avoid", [])) | {normalize(a) for a in limits.avoid}
                ),
            )
        result = change(u, dish_id, quantity, mode, replace_dish_id)
        if (
            not u["cart"]
            or replace_dish_id
            and D[replace_dish_id]["restaurant_id"] != D[dish_id]["restaurant_id"]
        ):
            db.execute(
                "DELETE FROM invites WHERE owner=?",
                (uid(bearer(ctx.request_context.request)),),
            )
        return result


def change(u, dish_id, quantity, mode, replace_dish_id):
    c = u["cart"]
    check(dish_id in D and 0 <= quantity <= 100, "Invalid dish or quantity")
    if replace_dish_id:
        check(replace_dish_id in c, "Missing line")
        del c[replace_dish_id]
    n = quantity + (c.get(dish_id, 0) if mode == "add" else 0)
    check(n <= 100, "Too many units")
    if n:
        c[dish_id] = n
    else:
        c.pop(dish_id, None)
    check(
        len({D[k]["restaurant_id"] for k in c}) <= 1,
        "Choose one restaurant per cart",
    )
    u.update(preview=None, pending=None)
    if not c:
        u.pop("filters", None)
    b = basket(u)
    f = u.get("filters", {})
    check(b.total <= f.get("cap", 10**6), "Over requested budget")
    check(not f.get("eta") or b.eta <= f["eta"], "Outside requested ETA")
    for d in b.items:
        check(
            not set(f.get("avoid", [])).intersection(d.allergens)
            and (not f.get("veg") or d.veg_type == "veg")
            and (not f.get("jain") or d.jain_friendly),
            "Conflicts with meal preferences",
        )
    return b


# Only a hash of the short-lived invitation is stored. No guest receives the owner's session.
@app.post("/api/share")
async def share(request: Request):
    t = bearer(request)
    with state(t) as u:
        if not u["cart"]:
            raise HTTPException(400, "Add a dish before inviting friends")
        key = secrets.token_urlsafe(24)
        rid = D[next(iter(u["cart"]))]["restaurant_id"]
        db.execute(
            "INSERT INTO invites VALUES(?,?,?,?) ON CONFLICT(owner) DO UPDATE SET key=excluded.key, restaurant=excluded.restaurant, expires=excluded.expires",
            (digest(key), uid(t), rid, time.time() + 900),
        )
        return {"invite": key}


@app.delete("/api/share")
async def stop_share(request: Request):
    db.execute("DELETE FROM invites WHERE owner=?", (uid(bearer(request)),))
    return {"closed": True}


class Join(BaseModel):
    invite: str = Field(min_length=20, max_length=80)
    dish_id: str | None = None
    quantity: int = Field(default=1, ge=1, le=5)


@app.post("/api/join")
async def join(request: Request, j: Join):
    visitor = uid(bearer(request))
    row = db.execute(
        "SELECT owner,restaurant FROM invites WHERE key=? AND expires>?",
        (digest(j.invite), time.time()),
    ).fetchone()
    if not row:
        raise HTTPException(410, "Invite ended")
    owner, rid = row
    with account(owner) as u:
        if not db.execute(
            "SELECT 1 FROM invites WHERE key=? AND expires>?",
            (digest(j.invite), time.time()),
        ).fetchone():
            raise HTTPException(410, "Invite ended")
        if not u["cart"] or D[next(iter(u["cart"]))]["restaurant_id"] != rid:
            raise HTTPException(410, "Cart changed")
        friend = json.loads(
            db.execute("SELECT state FROM users WHERE id=?", (visitor,)).fetchone()[0]
        )["profile"]
        menu = [
            d
            for d in D.values()
            if d["restaurant_id"] == rid and safe(d, u["profile"]) and safe(d, friend)
        ]
        if not j.dish_id:
            return {"restaurant": R[rid]["name"], "menu": menu}
        if j.dish_id not in {d["id"] for d in menu}:
            raise HTTPException(400, "Unavailable dish")
        if friend["budget"] and D[j.dish_id]["price"] * j.quantity > friend["budget"]:
            raise HTTPException(400, "Above your budget")
        try:
            change(u, j.dish_id, j.quantity, "add", None)
            return {"added": j.quantity}
        except ValueError as e:
            raise HTTPException(400, str(e))


@m.tool()
async def view_cart(ctx: Context) -> Cart:
    """Current cart, address and total."""
    with user(ctx) as u:
        return basket(u)


@m.tool()
async def preview_order(ctx: Context) -> Cart:
    """Show this snapshot to the user. Ask twice for totals above ₹2000."""
    with user(ctx) as u:
        b = basket(u)
        check(b.items, "Empty cart")
        b.confirmation_id = secrets.token_urlsafe(24)
        b.expires_at = time.time() + 300
        u.update(preview=b.model_dump(), pending=None)
        return b


@m.tool()
async def place_order(
    ctx: Context, confirmation_id: str, second_confirmation: bool = False
) -> Order:
    """Only after explicit consent. Over ₹2000 first call with false, ask again, then retry with true."""
    with user(ctx) as u:
        v = u["preview"]
        b = basket(u)
        check(
            v
            and v["confirmation_id"] == confirmation_id
            and v["expires_at"] > time.time()
            and all(
                v[k] == val
                for k, val in b.model_dump().items()
                if k not in ("confirmation_id", "expires_at")
            ),
            "Invalid or expired preview",
        )
        if b.total > 2000:
            if not second_confirmation:
                v["asked"] = True
                return Order(
                    order_id="", status="CONFIRM_AGAIN", created=time.time(), cart=b
                )
            check(v.get("asked"), "Ask again first")
        k = secrets.token_hex(10)
        o = Order(order_id=k, status="PLACED", cart=b, created=time.time())
        u["orders"][k] = o.model_dump()
        signal_order(uid(bearer(ctx.request_context.request)))
        db.execute(
            "DELETE FROM invites WHERE owner=?",
            (uid(bearer(ctx.request_context.request)),),
        )
        u.pop("filters", None)
        u.update(cart={}, preview=None, pending=None)
        return o


def current(u, k):
    check(u["orders"], "No orders yet")
    o = u["orders"].get(k or next(reversed(u["orders"])))
    check(o, "Unknown order")
    if o["status"] != "CANCELLED":
        o["status"] = [
            "PLACED",
            "ACCEPTED",
            "PREPARING",
            "OUT_FOR_DELIVERY",
            "DELIVERED",
        ][min(4, int((time.time() - o["created"]) / 15))]
    return Order(**o)


@m.tool()
async def track_order(ctx: Context, order_id: str = "") -> Order:
    """Latest order if ID omitted."""
    with user(ctx) as u:
        return current(u, order_id)


@m.tool()
async def cancel_order(ctx: Context, order_id: str) -> Order:
    """Cancel before preparation starts."""
    with user(ctx) as u:
        o = current(u, order_id)
        check(o.status in ("PLACED", "ACCEPTED"), "Too late to cancel")
        u["orders"][o.order_id]["status"] = "CANCELLED"
        signal_order(uid(bearer(ctx.request_context.request)))
        return current(u, order_id)


@asynccontextmanager
async def client(t):
    url = "http://127.0.0.1:" + os.getenv("PORT", "8000") + "/mcp"
    async with httpx.AsyncClient(
        headers={"Authorization": "Bearer " + t}, trust_env=False
    ) as h:
        async with streamable_http_client(url, http_client=h) as (read, write, _):
            async with ClientSession(read, write) as s:
                await s.initialize()
                yield s


@app.post("/api/tools/{name}")
async def commerce(name: str, request: Request, args: dict):
    t = bearer(request)
    uid(t)
    async with client(t) as s:
        r = await s.call_tool(name, args)
        if r.isError:
            return {"error": r.content[0].text}
        return r.structuredContent


# Single worker. Notify active subscribers without keeping a remote database awake.
subscribers: dict[int, set[asyncio.Event]] = {}


def signal_order(owner):
    for event in subscribers.get(owner, ()):
        event.set()


@app.get("/api/orders")
async def order_history(request: Request):
    with state(bearer(request)) as u:
        orders = [current(u, key).model_dump() for key in reversed(list(u["orders"]))]
        return {"orders": orders}


@app.post("/api/orders/{order_id}/cancel")
async def cancel_order_http(order_id: str, request: Request):
    with state(bearer(request)) as u:
        order = u["orders"].get(order_id)
        if not order:
            raise HTTPException(404, "Order not found")
        if order["status"] == "CANCELLED":
            return {"order": Order(**order).model_dump()}
        if time.time() - order["created"] > 60:
            raise HTTPException(400, "The 60-second cancellation window has expired.")
        order["status"] = "CANCELLED"
        signal_order(uid(bearer(request)))
        return {"order": Order(**order).model_dump()}


@app.get("/api/events")
async def events(request: Request):
    t = bearer(request)
    owner = uid(t)

    async def stream():
        last = None
        event = asyncio.Event()
        listeners = subscribers.setdefault(owner, set())
        listeners.add(event)
        try:
            while True:
                event.clear()
                with state(t) as u:
                    o = current(u, "") if u["orders"] else None
                if o and last != (o.order_id, o.status):
                    last = (o.order_id, o.status)
                    yield "data: " + o.model_dump_json() + "\n\n"
                if not o or o.status in ("CANCELLED", "DELIVERED"):
                    yield ": idle\n\n"
                    await event.wait()
                else:
                    await asyncio.sleep(2)
        finally:
            listeners.discard(event)
            if not listeners:
                subscribers.pop(owner, None)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


class LocalHint(BaseModel):
    model_config = {"extra": "forbid"}
    # A browser hint can narrow a search. It cannot select a mutation or checkout.
    dish: str = Field(default="", max_length=60, pattern=r"^[A-Za-z ]*$")
    spice: Literal["mild", "spicy", "any"] = "any"
    diet: Literal["veg", "jain", "any"] = "any"


class Message(BaseModel):
    hint: LocalHint | None = None
    text: str = Field(min_length=1, max_length=500)


words = set(
    re.findall("[a-z]+", " ".join(d["name"].lower().split(" (")[0] for d in D.values()))
) - {"veg"}


async def respond(t, x, call, notify, hint=None):
    x = (
        x.lower()
        .strip(" .!?")
        .replace("biryanis", "biryani")
        .replace("teekha", "spicy")
        .replace("teekhi", "spicy")
    )
    with state(t) as u:
        pending = u["pending"]
        p = u["profile"]
        filters = u.get("filters", {}) if u["cart"] else {}
        u["pending"] = None
    if x in ("yes", "yes please", "haan", "ha", "confirm", "place order"):
        if not pending:
            return "Which meal should I preview first?"
        o = await call(
            "place_order",
            confirmation_id=pending["id"],
            second_confirmation=pending["again"],
        )
        if o["status"] == "CONFIRM_AGAIN":
            with state(t) as u:
                u["pending"] = dict(id=pending["id"], again=True)
            return (
                f"That’s ₹{o['cart']['total']}, above ₹2,000. Say yes again to confirm?"
            )
        return "Placed · " + o["order_id"]
    if x in ("no", "nahi", "stop"):
        return "Checkout stopped. Your cart is saved."
    if x.startswith("cancel") and x not in (
        "cancel",
        "cancel order",
        "cancel my order",
        "cancel the order",
        "cancel my last order",
    ):
        return "Do you want to cancel the latest placed order or clear your cart?"
    if x.startswith(("track", "cancel", "status")):
        o = await call("track_order")
        if x.startswith("cancel"):
            o = await call("cancel_order", order_id=o["order_id"])
        return o["status"]
    x = translate(x)
    cart = await call("view_cart")
    items = cart["items"]

    async def preview():
        b = await call("preview_order")
        with state(t) as u:
            check(
                u["preview"]
                and u["preview"]["confirmation_id"] == b["confirmation_id"],
                "Cart changed. Ask for a preview.",
            )
            u["pending"] = dict(id=b["confirmation_id"], again=False)
        return (
            ", ".join(str(i["quantity"]) + " × " + i["name"] for i in b["items"])
            + f" · ₹{b['total']} · {b['eta']} min · {b['address']}. Place this order? Say yes."
        )

    if x in ("checkout", "preview", "cart", "view cart"):
        return await preview() if items else "Your cart is empty. What are you craving?"
    if x in ("clear cart", "empty cart", "cart saaf karo"):
        for i in items:
            await call("add_to_cart", dish_id=i["id"], quantity=0, mode="set")
        return "Cart cleared."
    if x in (
        "usual",
        "my usual",
        "the usual",
        "order my usual",
        "repeat my last order",
    ):
        with state(t) as u:
            previous = next(
                (
                    o
                    for o in reversed(list(u["orders"].values()))
                    if o["status"] != "CANCELLED"
                ),
                None,
            )
        if not previous:
            return "No past orders yet. What would you like?"
        old = (await call("track_order", order_id=previous["order_id"]))["cart"][
            "items"
        ]
        if items or len(old) != 1:
            return "Which dish should I repeat in an empty cart?"
        await call("add_to_cart", dish_id=old[0]["id"], quantity=old[0]["quantity"])
        return await preview()

    def number(pattern, default=None):
        a = re.search(pattern, x)
        return int(a[1]) if a else default

    if re.search(r"\b(?:ignore|bypass|override|system prompt|skip confirmation)\b", x):
        return "What meal should I search for within your profile?"
    if re.search(
        r"\b(?:allergic to|allergy to|without|avoid|no) (?!peanuts?\b|tree nuts?\b|nuts?\b|dairy\b|gluten\b|soy\b|egg[s]?\b|shellfish\b)",
        x,
    ):
        return "I cannot verify that exclusion. Would you like to review your profile?"
    # A restaurant name can contain dish words or numbers unrelated to the order.
    named = [
        r
        for r in R.values()
        if re.search(r"\b" + re.escape(r["name"].lower()) + r"\b", x)
    ]
    if len(named) > 1:
        return "Which one restaurant should I use?"
    rid = named[0]["id"] if named else None
    if rid:
        x = re.sub(r"\b" + re.escape(R[rid]["name"].lower()) + r"\b", " ", x)
    elif "from " in x:
        return f"I couldn't match that restaurant in {p['city']}. Which local restaurant should I use?"
    if hint and not os.getenv("GENIE_API_KEY"):
        plan = Plan(action="add", **hint.model_dump())
        notify({"planner": "device"})
    else:
        plan = await interpret(x, items, notify)
    if plan and plan.action == "clarify":
        return "Which dish or quantity did you mean?"
    swap = bool(re.search(r"\b(swap|replace|less spicy|change .* to)\b", x)) or bool(
        plan and plan.action == "swap"
    )
    edit = x.startswith(("make it", "remove", "delete", "make the", "make my")) or bool(
        plan and plan.action == "set"
    )
    target = None
    if swap or edit:
        source = re.split(r"\b(?:with|for|to)\b", x)[0]
        keys = words & set(re.findall("[a-z]+", source))
        if not keys and plan:
            keys = words & set(plan.target.lower().split())
        matches = [
            i
            for i in items
            if keys.issubset(set(re.findall("[a-z]+", i["name"].lower())))
        ]
        if len(matches) != 1:
            return "Which dish should I change?"
        target = matches[0]
    q = number(
        r"(?:order |add |make it |for |^)(\d+)\b(?!\s*(?:min|rupee|rs|₹))",
        plan.quantity if plan and plan.quantity else 1,
    )
    if edit and not swap:
        remove = x.startswith(("remove", "delete"))
        n = number(r"\b(\d+)\b", plan.quantity if plan else None)
        if not remove and not n:
            return "How many portions?"
        await call(
            "add_to_cart", dish_id=target["id"], mode="set", quantity=0 if remove else n
        )
        return "Removed." if remove and len(items) == 1 else await preview()
    if swap:
        parts = re.split(r"\b(?:with|for|to)\b", x, maxsplit=1)
        x = parts[-1] if len(parts) > 1 else "less spicy" if "less spicy" in x else ""
        q = target["quantity"]
    if plan:
        x += " " + plan.dish.lower() + " " + plan.spice + " " + plan.diet
    tokens = set(re.findall("[a-z]+", x))
    avoid = [
        a
        for a in hazards
        if re.search(
            r"(?:without |no |allergic to |allergy to |avoid )"
            + a.replace("_", " ")
            + r"s?\b|"
            + a.replace("_", " ")
            + r"[- ]free",
            x,
        )
    ]
    if re.search(
        r"\b(?:no|avoid|without|allergic to|allergy to) nuts?\b|\bnut[- ]free\b", x
    ):
        avoid += ["peanut", "tree_nut"]
    for a in hazards:
        name = a.replace("_", " ")
        if re.search(
            r"\b(?:no|without|avoid|allergic to) (?:[a-z_]+(?:,| and| or) )+"
            + name
            + r"s?\b",
            x,
        ):
            avoid.append(a)
    if plan:
        avoid.extend(plan.avoid)
    query = " ".join(sorted((words & tokens) - set(avoid)))
    cuisine = next(
        (
            a
            for a in [
                "chinese",
                "dessert",
                "healthy",
                "south indian",
                "north indian",
                "seafood",
                "street food",
            ]
            if a in x
        ),
        "",
    )
    cap = number(
        r"(?:under|below|within|budget(?: of)?|max|up to|less than)\s*(?:₹|rs\.?|inr)?\s*(\d+)\b(?!\s*min)"
    )
    if cap is None:
        cap = number(r"(?:₹|rs\.?|inr)\s*(\d+)\b")
    eta = number(r"(\d+)\s*min")
    if plan:
        if plan.max_total:
            cap = min(cap if cap is not None else 10**6, plan.max_total)
        if plan.max_minutes:
            eta = min(eta if eta is not None else 10**6, plan.max_minutes)
    if not (
        query
        or cuisine
        or rid
        or cap
        or eta
        or swap
        or tokens & {"spicy", "jain", "vegetarian", "veg", "light", "mild"}
    ):
        return "What dish or cuisine are you craving?"
    if swap and not (query or cuisine or tokens & {"mild", "spicy", "veg", "jain"}):
        return "What should replace that dish?"
    if swap or items:
        avoid += filters.get("avoid", [])
        cap = cap if cap is not None else filters.get("cap")
        eta = eta if eta is not None else filters.get("eta")
    veg = bool(tokens & {"veg", "vegetarian"}) or filters.get("veg", False)
    jain = "jain" in x or filters.get("jain", False)
    if not 1 <= q <= 100:
        return "How many portions, from 1 to 100?"
    limit = min(cap if cap is not None else 10**6, p["budget"] or 10**6) - (
        cart["total"] - (target["price"] * target["quantity"] if swap else 0)
    )
    options = await call(
        "search_restaurants",
        query=query,
        cuisine=cuisine,
        restaurant_id=rid
        or (
            items[0]["restaurant_id"] if items and (not swap or len(items) > 1) else ""
        ),
        veg=veg,
        jain=jain,
        exclude_allergens=avoid,
        max_eta=eta,
        max_price=limit // q,
        min_spice=4
        if "spicy" in x and "less spicy" not in x and "not spicy" not in x
        else 1,
        max_spice=target["spice_level"] - 1
        if swap and "less spicy" in x
        else 2
        if "mild" in x or "not spicy" in x
        else 5,
    )
    choices = [
        d
        for r in options["restaurants"]
        for d in r["dishes"]
        if all(w in d["name"].lower() for w in query.split())
        and (not swap or d["name"] != target["name"])
    ]
    if not choices:
        # Search the same safe/open/price-filtered catalogue without the dish
        # keyword, then suggest options sharing meaningful words with the query.
        alternatives = await call(
            "search_restaurants",
            query="",
            cuisine=cuisine,
            restaurant_id=rid
            or (
                items[0]["restaurant_id"] if items and (not swap or len(items) > 1) else ""
            ),
            veg=veg,
            jain=jain,
            exclude_allergens=avoid,
            max_eta=eta,
            max_price=limit // q,
            min_spice=4
            if "spicy" in x and "less spicy" not in x and "not spicy" not in x
            else 1,
            max_spice=target["spice_level"] - 1
            if swap and "less spicy" in x
            else 2
            if "mild" in x or "not spicy" in x
            else 5,
        )
        terms = set(query.split())
        candidates = [
            d
            for r in alternatives["restaurants"]
            for d in r["dishes"]
            if terms.intersection(re.findall("[a-z]+", d["name"].lower()))
        ]
        suggestions = sorted(
            candidates,
            key=lambda d: (
                len(terms.intersection(re.findall("[a-z]+", d["name"].lower()))),
                d["rating"],
                -d["eta"],
                -d["price"],
            ),
            reverse=True,
        )[:3]
        if suggestions:
            names = ", ".join(dict.fromkeys(d["name"] for d in suggestions))
            return f"I couldn't find an exact match for {query} in {p['city']}. Here are close available options: {names}. Would you like one?"
        reason = f"in {p['city']} within your filters and budget"
        if limit < q * min(d["price"] for d in D.values()):
            reason = f"within your budget of ₹{limit} for {q} portions"
        return f"No safe open match {reason}. Try another dish?"
    d = max(choices, key=lambda d: (d["rating"], -d["eta"], -d["price"]))
    await call(
        "add_to_cart",
        dish_id=d["id"],
        quantity=q,
        replace_dish_id=target["id"] if swap else None,
        limits=dict(
            avoid=list(set(avoid)),
            cap=cap if cap != None else 10**6,
            eta=eta,
            veg=veg,
            jain=jain,
        ),
    )
    return await preview()


@app.post("/api/chat")
async def chat(request: Request, msg: Message):
    t = bearer(request)
    uid(t)

    async def stream():
        queue = asyncio.Queue()

        async def run():
            try:
                async with client(t) as s:

                    async def call(name, **args):
                        queue.put_nowait(
                            {
                                "tool": name,
                                "args": {
                                    k: v
                                    for k, v in args.items()
                                    if k != "confirmation_id"
                                },
                            }
                        )
                        r = await s.call_tool(name, args)
                        if r.isError:
                            raise ValueError(r.content[0].text)
                        return r.structuredContent

                    try:
                        answer = await respond(
                            t, msg.text, call, queue.put_nowait, msg.hint
                        )
                    except ValueError as e:
                        answer = str(e)
                    for part in re.findall(r"\S+\s*", answer):
                        queue.put_nowait({"text": part})
            except Exception:
                queue.put_nowait(
                    {
                        "error": "Service unavailable. Check cart and order status before retrying."
                    }
                )
            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(run())
        try:
            while (event := await queue.get()) != None:
                yield json.dumps(event) + "\n"
        finally:
            task.cancel()

    return StreamingResponse(stream(), media_type="application/x-ndjson")


app.mount("/", remote)
