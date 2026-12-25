# Design and walkthrough

The browser sends text to POST /api/chat. A deterministic planner uses an official ClientSession over loopback Streamable HTTP. External clients reach the same /mcp endpoint. Commerce REST requests pass through the same tools. FastMCP derives JSON schemas from annotations and Pydantic return models. The three components run in one process. Keeping one policy implementation avoids different checkout rules across clients.

## State and trust

Seed JSON is read on startup. Only structured catalogue fields are exposed. Restaurant descriptions are dropped before planning. The parser never executes catalogue strings. The UI renders chat and trace with textContent. Allergens are limited to the dataset vocabulary and the code trusts those annotations. This simulator cannot assess cross-contamination or unlisted ingredients.

SQLite stores users with salted scrypt passwords and separate expiring session digests. Each user's JSON state contains profile, cart, preview, conversation flags and order history. BEGIN IMMEDIATE serializes changes. No await occurs inside a state transaction. This simple design rewrites history on updates and does not scale well. A production migration would split orders and lines into indexed tables, rotate credentials, expire guest data and add abuse controls.

## Why keep confirmation in code?

A text instruction is insufficient evidence of an approved basket. A random five-minute ID indexes a user-specific snapshot. Mutations invalidate it. Checkout recalculates restrictions, quantities, price, ETA and address, compares the snapshot and consumes it in the same transaction that creates the order. Two simultaneous attempts can create at most one order. Above ₹2,000 the first call records a challenge. The next must acknowledge it. Genie accepts an affirmative reply only with a pending preview. Third-party MCP clients are responsible for actually obtaining human consent. The server cannot observe their conversations.

## Ask versus act

A missing referent or vague request prompts one question. A recognized dish or constraints trigger search, ranking by rating then ETA and price, cart mutation and a preview. A failed search leaves the cart alone. The default profile budget is a hard total cap. Single-line edits retain recognized dietary and price constraints. “My usual” repeats the latest single-line order into an empty cart. Chat streams tool events and then response fragments. Tracking uses a separate authenticated SSE stream.

The default planner is rule-based. Unsupported paraphrases, multiple simultaneous dishes, complex substitutions, negations and mixed languages can be misunderstood. Review each preview. Chat turns span multiple transactions, so concurrent clients can change the cart between steps.

## ETA and lifecycle

Travel minutes are rounded up from straight-line local distance at 20 km/h. Missing coordinates default to the city restaurant centroid. Address text is displayed but not geocoded. Items prepare in parallel. The slowest determines the ETA. One restaurant per cart. is_open is authoritative. Simulated order status advances every 15 seconds based on persisted creation time and is computed on read, independent of the displayed ETA.

## Debugging example

The first evaluation matched “chicken biryani” across a chicken dish name and a restaurant name containing “Biryani”. That allowed a chicken roll. Search now checks whole queries within a single field and Genie verifies dish words separately. Row 22 recovered. Row 15 now declines instead of adding the wrong meal. Keep that distinction visible in the score.

## Extended planner and group ordering

A model can propose a structured meal through one function, propose_meal. The only modeled actions are add, swap, set quantity and clarify. The planner gets the request and existing line names and quantities. User-entered text may itself contain private information. No profile, bearer token, confirmation ID or restaurant description is appended. The model cannot choose an arbitrary tool. Direct confirmation and cancellation are handled before interpretation. Malformed responses fall back to local parsing. Catalog and profile checks remain authoritative. An incorrect interpretation can still produce a poor suggestion, so the human reviews the snapshot.

The add_to_cart tool accepts optional meal limits. It merges the more restrictive cap and ETA, unions exclusions and preserves vegetarian and Jain restrictions in the same transaction as the change. Manual quantity changes and guest additions run the same checks. Clear the cart to reset meal-specific restrictions.

A group invite is a random 15-minute bearer capability in the URL fragment. The server stores a digest bound to an owner and one restaurant. A signed-in guest or fresh guest can see compatible menu options and add one to five units per call. Guest profile checks apply to that contribution, host profile checks apply to the entire order. No address or host bearer token is shared. Group checkout is host-only. A guest edit invalidates pending confirmation immediately. The host browser polls every four seconds while sharing in the current tab. The host can revoke an invite. Links can be forwarded, so review the basket and revoke sharing before final approval. No split payments.
