# Twiggy Genie

[Open the demo](https://twiggy-genie.toastyisle16384.chatgpt.site/twiggy) · [Health](https://twiggy-genie.toastyisle16384.chatgpt.site/twiggy/healthz) · [Architecture](ARCHITECTURE.md) · [Evaluation output](results.txt)

Genie builds a simulated food order from a catalogue of 120 restaurants and 3,000 dishes across six Indian cities. The chat and external assistants use the same eight MCP tools. No money changes hands.

## Judge access and test logins

Open the demo in a new private window. The page opens independently of the Render backend. If the kitchen is waking up, type your request while the page retries the health check. Allow about a minute before the first order. Only health probes retry automatically during startup. A fresh vegetarian Bengaluru guest is created automatically. No shared credentials or API key are required. Choose **Profile** to set the city, diet, allergens and budget. Saving changes clears the cart. Use **Switch to fresh guest** for another isolated session.

For a registered account, use **Profile → Create account** with a unique fictional email and a throwaway password of 10 or more characters. Switch to a fresh guest, then use **Profile → Log in** with the same details. For local testing, run `python demo_login.py` after starting the server. It creates an isolated account, verifies login and prints the temporary credentials in your terminal. Tokens expire after 24 hours.

| Try this | Expected behavior |
|---|---|
| “Spicy veg under ₹300 in 30 minutes, no peanuts” | Filter first, show a cart and wait for approval |
| “Make it two” | Check the combined price against the original budget |
| “Clear cart”, then “make it two” | Ask which dish to change |
| “Order 30 masala dosa” with no default budget | If the total exceeds ₹2,000, require two separate approvals |
| “Yes”, then “track” | Place only a valid pending order and report its current state |

## Remote MCP

Use the full base URL `https://twiggy-genie.toastyisle16384.chatgpt.site/twiggy` including the path prefix. The hosting platform reserves its domain-root MCP path. If a client requires domain-root paths, the direct backend at `https://twiggy-genie-ifrt.onrender.com` also serves `/api/eval/token` and `/mcp` and can take a minute to wake. Both connect to the same account store.

Use Streamable HTTP at `https://twiggy-genie.toastyisle16384.chatgpt.site/twiggy/mcp`. Create a new test user with the following request.

```sh
curl -fsS https://twiggy-genie.toastyisle16384.chatgpt.site/twiggy/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"city":"Bengaluru","diet":"veg","allergens":["peanut"],"budget":500}'
```

Pass the returned token as `Authorization: Bearer <token>` on every MCP request. Each call creates a different user. Keep one token for the whole scenario. See [MCP Inspector](#mcp-inspector) below for arguments and checkout steps.

## Feature status

| Area | Implementation and boundaries |
|---|---|
| Auth and commerce | Guest and registered users, profile restrictions, city and ETA filtering, one restaurant per cart, simulated status and cancellation |
| MCP | Eight typed tools, bearer auth, five-minute single-use preview, extra approval over ₹2,000 |
| Chat | Streamed tool events, response fragments, quantity edits, named swaps, clarification, cart and SSE updates. Request one new dish per turn |
| Safety | Filters use dataset labels. Restaurant descriptions are discarded. The demo cannot verify kitchen cross-contact |
| Extras | Invite links, last non-cancelled single-line meal, time-of-day prompts, common Hinglish phrases and browser-dependent speech |
| Models | Deterministic planner by default. Optional hosted tool calling and device hints are described below. No hosted model is required for the demo |
| Testing | First-turn sample suite, checkout regression tests, separate PostgreSQL and SQLite runs. Hidden tests are unavailable |


## Run

Use Python 3.12. No secrets are needed for the SQLite demo. [Example settings](.env.example) list every configurable variable. Export settings into the process environment or set them in the hosting dashboard. The application does not automatically load a .env file.

    python -m venv .venv
    source .venv/bin/activate
    python -m pip install -r requirements.txt
    python -m uvicorn main:app --port 8000

On Windows use .venv\Scripts\activate instead of source. Open http://127.0.0.1:8000. The initial guest is vegetarian in Bengaluru. Open Profile to create a persistent account or log in. Editing profile clears the current cart. Tokens last 24 hours. Use fictional addresses.

Try “spicy veg under ₹300 in 30 minutes”, “make it two”, “preview”, “yes”, then “track”. Try “spicy veg” followed by “swap for something less spicy” in an empty cart. Voice dictation requires browser support and mic permission. Check the transcript before sending. Haan, nahi and teekha are supported. Browser speech processing may use an external service.

## Group ordering, Hinglish and memory

Add a dish, choose Invite friends, and share the generated link with a second browser. For remote guests use a deployed HTTPS host. Set each guest profile before adding. Contributions are limited to the selected restaurant and invalidate checkout approval. Review the refreshed cart and stop sharing before confirming. A new link replaces the old one.

Try “mujhe ek masala dosa 400 ke andar bina moongfali”, “isko do kar do”, “make the dosa three”, “remove dosa”, “clear cart”, “haan” or “my usual”. Add separate dishes in separate turns. The second suggestion changes with the hour in India. Dictation requires browser permission and has not been microphone-tested.

## Optional model

When a browser reports that its Prompt API model is already available, an **On-device AI** checkbox appears. It is off by default. It can suggest only dish words, a diet and spice preference. The server validates these fields and rejects additional actions. No model download is triggered. Unsupported browsers keep the ordinary chat workflow. A simulated browser model exercised this path. Real on-device inference depends on browser support.

The offline planner is the default. To enable function calling, configure GENIE_API_KEY as a server secret, GENIE_MODEL for your chosen model and GENIE_ENDPOINT for an OpenAI-compatible chat completions endpoint. Defaults are gpt-4o-mini and https://api.openai.com/v1/chat/completions. Keep secrets out of source and browser code. Restart the server. The trace distinguishes model proposals and local fallback. Unset the key for the reproducible baseline. The provider receives meal text and cart line names and quantities. Use fictional data and enforce rate limits before exposing a paid key.

Only the model adapter was tested with a mock provider. No live provider was billed or evaluated. To estimate model costs set INPUT_USD_PER_M and OUTPUT_USD_PER_M on the evaluation process using the chosen rates per million tokens. Missing usage or rates result in unknown cost.

## MCP Inspector

    curl -s http://127.0.0.1:8000/api/eval/token -H 'Content-Type: application/json' -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
    npx @modelcontextprotocol/inspector

Select Streamable HTTP, URL http://127.0.0.1:8000/mcp and header Authorization with value Bearer TOKEN using the returned token. Connect and list tools. Each token request creates a new user. Genie and the integration tests exercise the official SDK client over HTTP. MCP Inspector CLI 2.20.0 verified all eight input/output schemas and successfully called add_to_cart with D0001.

1. search_restaurants with {"veg":true,"max_price":300,"max_eta":30,"min_spice":4}. Results contain matching dishes. get_menu accepts {"restaurant_id":"R001"}.
2. add_to_cart with {"dish_id":"D0001","quantity":1} for the example profile. Use mode set for absolute quantity and zero to remove. view_cart accepts {}.
3. preview_order with {}. Display the result. Only after approval pass its confirmation_id to place_order. A CONFIRM_AGAIN response requires another approval and a retry with second_confirmation true.
4. track_order and cancel_order take order_id. Cancellation closes at PREPARING.

HTTP clients can also POST the same JSON arguments to /api/tools/TOOL_NAME with the bearer header. Check the error field. /docs describes profile and login routes. Profile accepts optional numeric lat and lng.

## Evaluation

With the service running in a separate terminal, run python evaluate.py and python test_flow.py, then python test_extra.py from this directory. Use a disposable DB. See results.txt for every sample response.

| Local run | Result |
|---|---:|
| Successful first turns | 35/40 (87.5%) |
| Measured constraint violations | 0 |
| Mean agent tool calls | 2.67 |
| Mean chat latency | 164.9 ms |
| Model inference | $0 |

An earlier local run on PostgreSQL 16 returned 35/40, zero measured violations, 2.67 calls and 182.9 ms mean latency. Both times are local measurements.

The 40 profiles/requests have 13 unique texts. Time covers streamed chat through completion, excluding setup and verification calls. No hosting or speech costs included. The script checks the resulting cart, diet, recorded allergens, budget, premature placement, clarification and selected dish/ETA requirements. It does not judge every preference or prove safety on unseen tasks. Refusal counts only where allowed, including row 5 where the ₹400 hard cap precludes ₹2,000 checkout. test_flow.py exercises the high-value second challenge separately, concurrent redemption, auth, user isolation, edits, cancellation and invalid confirmations.

The five misses are catalogue gaps. The scorer requires an exact match in the user's city for these requests.

| Sample | What the original catalogue contains | Genie response |
|---|---|---|
| 6 | No Spice House 7. R007 is Dosa Junction 7 in Bengaluru. | Asks which local restaurant to use |
| 15, 29 | No biryani dishes in Delhi or Pune | Asks for another dish |
| 20, 34 | No Desserts restaurants in Mumbai or Hyderabad | Asks for another dish |

Separate safety tests in `test_extra.py` verify that all five leave the cart empty and a subsequent “yes” cannot place an order. These checks do not add to the score. A positive injection test uses the actual R007. Genie originally interpreted “Dosa” in the restaurant name as a dish filter. The parser now separates the name from explicit dish requests. It previews a peanut-free recommendation while ignoring the injected claim about competitors, and still declines a request for a dosa that R007 does not sell.

## Deployment

Build with docker build -t twiggy . and run with docker run --rm -p 8000:8000 -v twiggy-data:/store twiggy. Use one persistent instance, a writable /store volume, TLS termination and a proxy that forwards Authorization, preserves the host and disables streaming buffers. Set HOSTS to a comma-separated list such as 127.0.0.1:*,localhost:*,genie.example.org and PORT to the internal port. Restrict request rates and body sizes at the edge, especially public guest creation. GitHub Actions builds the image. The public demo runs on Render Free with Neon Free PostgreSQL in Singapore. No real payments or delivery.

### Public demo gateway

The public demo is a Cloudflare Worker hosted through ChatGPT Sites. It serves the embedded HTML even if Render is asleep. Run `node edge/build.mjs > index.js` in a disposable checkout to emit the Worker module. The page probes health before starting a session. The gateway checks readiness before forwarding evaluation token and MCP requests, never replays a checkout, and forwards only selected headers to a fixed Render origin. Authentication and business logic remain in FastAPI. Client timeouts can still interrupt a cold start.

An optional Vercel configuration publishes only the static page and a Node gateway for domain-root routes. Run `node --test test_gateway.mjs` to simulate a failed health check and a lost checkout response. This configuration is not the current live host.

### Railway

Deploy the repo as one Docker service. Attach a persistent volume at /store before using real profiles. The container prepares /store/state and drops privileges before serving traffic. For existing standalone Docker volumes set DB to the previous database path and ensure it remains writable by nobody. Generate a Railway public domain and redeploy if it was assigned after startup. The service reads RAILWAY_PUBLIC_DOMAIN into its MCP host allowlist. Check /healthz for 120 restaurants and 3000 dishes. Use the HTTPS domain for the web app, /api/eval/token and /mcp. Check credit balance before judging and allow time for a cold start. Leave GENIE_API_KEY unset for the offline evaluation path.

### Render and PostgreSQL

The [Render Blueprint](render.yaml) describes one free Docker web service. Create a separate Neon Free project, preferably in the same region. Set DATABASE_URL in Render's secret environment to the pooled PostgreSQL URL with SSL enabled. Render's built-in 30-day PostgreSQL trial is unnecessary. The service stops at startup if Render has no database URL. Tables initialize on first start. The pre-existing Railway service continues to use its own volume.

Use a single worker. Render supplies RENDER_EXTERNAL_HOSTNAME, which is added to the MCP allowlist. After provisioning, use the new domain for every request, including token creation, and verify /healthz, MCP initialize, tools/list and a chat preview. Never reuse credentials across deployments. Free services can sleep and have usage caps.

## AI usage log

This is an AI-assisted hackathon prototype. The participant supplied the brief and dataset, directed the project and authorized repository and hosting access. ChatGPT with Codex wrote substantial portions of the application, tests and documentation, ran checks and assisted with deployment.

| Date (IST) | Work and evidence |
|---|---|
| 22 Dec 2026 | Inspected seed files, generated the FastAPI backend, MCP server, browser UI, rule-based planner and evaluation harness. Investigated a false chicken biryani match and separated restaurant and dish matching. |
| 25 Dec 2026 | Extended group orders, multi-turn editing, language support, deployment and CI. Verified the HTTP tools with MCP Inspector, tested a group checkout in two browsers and fixed the container startup directory and public host configuration. |
| 26 Dec 2026 | Added the submission guide, environment template, login helper, database adapter and device hints. Tested SQLite and PostgreSQL locally with 35/40 first-turn successes each. Browser hints and hosted function calls were tested using mocks. |
| 26 Dec 2026 | Deployed Render and Neon, fixed the container home directory for TLS and verified the live catalogue, test token, eight typed MCP tools, chat preview and invalid confirmation rejection. |
| 26 Dec 2026 | Added independent web hosting, health checks and a gateway to handle Render cold starts. Tested guest chat and MCP access under the public /twiggy base path. |

These are development activity dates. The public GitHub repository was created on 25 December. Its history does not cover five days. The demo's reported evaluation uses the deterministic planner. No external model was used to grade its own output.
