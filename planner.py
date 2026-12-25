"""Optional, unprivileged language adapter. Never pass credentials or checkout data to the model."""

import os, re, json
from typing import Literal
import httpx
from pydantic import BaseModel, Field, ConfigDict


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["add", "swap", "set", "clarify"]
    dish: str = Field(default="", pattern=r"^[a-zA-Z ]{0,60}$")
    target: str = Field(default="", pattern=r"^[a-zA-Z ]{0,60}$")
    quantity: int | None = Field(default=None, ge=1, le=100)
    max_total: int | None = Field(default=None, ge=1, le=100000)
    max_minutes: int | None = Field(default=None, ge=1, le=500)
    diet: Literal["veg", "jain", "any"] = "any"
    spice: Literal["mild", "spicy", "less spicy", "any"] = "any"
    avoid: list[
        Literal["peanut", "egg", "soy", "shellfish", "tree_nut", "gluten", "dairy"]
    ] = []


def translate(text):
    for pattern, word in [
        (r"\b(ek|one)\b", "1"),
        (r"\b(two|do(?= (?:plate|portion|kar|dosa|idli|biryani)))\b", "2"),
        (r"\b(three|teen)\b", "3"),
        (r"\b(four|chaar)\b", "4"),
        (r"\b(\d+)\s*(?:rupaye|rs|rupees|₹)?\s*(?:ke andar|se kam|tak)\b", r"under \1"),
        (r"\b(?:ise |isko )?(\d+) kar do\b", r"make it \1"),
        (r"\b(?:bina|bagair)\b", "without"),
        (r"\b(?:moongfali|mungfali|groundnuts?)\b", "peanut"),
        (r"\b(?:doodh|milk)\b", "dairy"),
        (r"\b(?:anda|ande)\b", "egg"),
        (r"\b(?:kam (?:teekha|tikha)|halka)\b", "mild"),
        (r"\b(?:teekha|teekhi|tikha|tikhha|tikka nahi spicy)\b", "spicy"),
        (r"\b(?:meetha|mithai)\b", "dessert"),
        (r"\b(?:shakahari|shaakahari)\b", "veg"),
        (r"\b(?:mujhe|please)\s+", ""),
        (r"\b(?:plates?|portions?)\b", ""),
        (r"\b(?:biryanis|biriyani)\b", "biryani"),
        (r"\b(dosa|idli|roll|paratha)s\b", r"\1"),
        (r"\bno (?:meat|non[- ]?veg)\b", "veg"),
        (r"\bnon[- ]veg\b", "nonveg"),
    ]:
        text = re.sub(pattern, word, text)
    return " ".join(text.split())


async def interpret(text, items, notify):
    key = os.getenv("GENIE_API_KEY")
    if not key:
        return None
    spec = {
        "name": "propose_meal",
        "description": "Structure a meal request for server validation.",
        "parameters": Plan.model_json_schema(),
    }
    body = {
        "model": os.getenv("GENIE_MODEL", "gpt-4o-mini"),
        "messages": [
            {
                "role": "system",
                "content": "Extract a single Indian food request, including Hinglish. Use English dish keywords only. Set target to the existing dish being edited. Preserve allergies, quantities and total budget. Clarify ambiguity, non-food commands and unsupported restrictions. Never confirm, cancel, or execute orders.",
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "message": text,
                        "lines": [[i["name"], i["quantity"]] for i in items],
                    }
                ),
            },
        ],
        "tools": [{"type": "function", "function": spec}],
        "tool_choice": {"type": "function", "function": {"name": "propose_meal"}},
    }
    try:
        async with httpx.AsyncClient(timeout=8, trust_env=False) as h:
            res = await h.post(
                os.getenv(
                    "GENIE_ENDPOINT", "https://api.openai.com/v1/chat/completions"
                ),
                json=body,
                headers={"Authorization": "Bearer " + key},
            )
            data = res.raise_for_status().json()
            fn = data["choices"][0]["message"]["tool_calls"][0]["function"]
            if fn["name"] != "propose_meal":
                raise ValueError()
            plan = Plan.model_validate_json(fn["arguments"])
            usage = data.get("usage") or {}
            notify(
                {
                    "planner": "model",
                    "usage": {
                        k: usage.get(k) for k in ("prompt_tokens", "completion_tokens")
                    },
                }
            )
            return plan
    except (
        httpx.HTTPError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
    ):
        notify({"planner": "fallback"})
        return None
