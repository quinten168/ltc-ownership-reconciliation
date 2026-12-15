"""CRM API client. The only module that talks to the CRM.

Only applier.py may call the write methods. Writes are never retried automatically: a lost response does not
mean the write did not happen.
"""
from __future__ import annotations

import os
import time

import requests
from dotenv import load_dotenv

PAGE_SIZE = 50


class CRMClient:
    def __init__(self, token: str | None = None, base_url: str | None = None):
        load_dotenv()
        self.base_url = (base_url or os.environ["CRM_BASE_URL"]).rstrip("/")
        token = token or os.environ["CRM_TOKEN"]
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token}"

    def _get(self, path: str, params: dict | None = None, retries: int = 3) -> dict:
        url = f"{self.base_url}/{path.lstrip('/')}"
        for attempt in range(retries):
            try:
                r = self.session.get(url, params=params, timeout=20)
                if r.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                r.raise_for_status()
                return r.json()
            except (requests.ConnectionError, requests.Timeout):
                if attempt == retries - 1:
                    raise
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError("unreachable")

    def _paginate(self, path: str, params: dict | None = None) -> list[dict]:
        rows: list[dict] = []
        page = 1
        while True:
            d = self._get(path, {**(params or {}), "page": page, "page_size": PAGE_SIZE})
            rows.extend(d["data"])
            if not d["data"] or len(rows) >= d["total"]:
                return rows
            page += 1

    def list_accounts(self, **filters) -> list[dict]:
        return self._paginate("accounts", filters)

    def get_account(self, account_id: str) -> dict:
        d = self._get(f"accounts/{account_id}")
        return d.get("data", d)

    def list_contacts(self, **filters) -> list[dict]:
        return self._paginate("contacts", filters)

    def _write(self, method: str, path: str, body: dict) -> tuple[int, dict | str]:
        """Return (status_code, body) without raising on HTTP errors, so the caller can log it."""
        r = self.session.request(method, f"{self.base_url}/{path}", json=body, timeout=20)
        try:
            data = r.json()
        except ValueError:
            data = r.text
        return r.status_code, data

    def create_account(self, fields: dict) -> tuple[int, dict | str]:
        return self._write("POST", "accounts", fields)

    def update_account(self, account_id: str, fields: dict) -> tuple[int, dict | str]:
        return self._write("PATCH", f"accounts/{account_id}", fields)

    def create_contact(self, fields: dict) -> tuple[int, dict | str]:
        return self._write("POST", "contacts", fields)

    def update_contact(self, contact_id: str, fields: dict) -> tuple[int, dict | str]:
        return self._write("PATCH", f"contacts/{contact_id}", fields)

    def dump(self, path: str = "data/crm_dump.json") -> dict:
        """Save all accounts and contacts to one JSON file ({'accounts': [...], 'contacts': [...]})."""
        import json
        out = {"accounts": self.list_accounts(), "contacts": self.list_contacts()}
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w") as f:
            json.dump(out, f, indent=1)
        return out
