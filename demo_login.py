"""Create an isolated local test login. No real email, shared password or API key."""

import secrets
import httpx


def main():
    credentials = {
        "email": f"judge-{secrets.token_hex(5)}@example.invalid",
        "password": secrets.token_urlsafe(16),
    }
    with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False) as h:
        h.post(
            "/api/signup",
            json={
                **credentials,
                "diet": "veg",
                "allergens": ["peanut"],
                "city": "Bengaluru",
                "budget": 500,
            },
        ).raise_for_status()
        h.post("/api/login", json=credentials).raise_for_status()
    print("Local test account only. Open Profile → Log in.")
    print(credentials["email"])
    print(credentials["password"])


if __name__ == "__main__":
    main()
