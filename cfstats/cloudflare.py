"""Cloudflare REST and GraphQL Analytics client."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

API_BASE = "https://api.cloudflare.com/client/v4"
GRAPHQL_URL = f"{API_BASE}/graphql"


class CloudflareError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, retry_after: int | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class CloudflareClient:
    def __init__(self, token: str, timeout: int = 45):
        self.token = (token or "").strip()
        self.timeout = timeout
        self.last_budget: int | None = None
        self.last_cost: int | None = None
        if not self.token:
            raise CloudflareError("Add a Cloudflare API token in Settings.")

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _request(self, method: str, url: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers=self._headers(), method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8")
                parsed = json.loads(body) if body else {}
                return parsed if isinstance(parsed, dict) else {"result": parsed}
        except urllib.error.HTTPError as exc:
            retry_after = None
            try:
                retry_after = int(exc.headers.get("Retry-After") or 0) or None
            except (TypeError, ValueError):
                retry_after = None
            detail = exc.read().decode("utf-8", errors="replace")
            message = f"Cloudflare HTTP {exc.code}"
            try:
                parsed = json.loads(detail)
                errors = parsed.get("errors") or []
                if errors:
                    message = "; ".join(
                        str(item.get("message") or item) for item in errors if item
                    ) or message
                elif parsed.get("error"):
                    message = str(parsed["error"])
            except json.JSONDecodeError:
                if detail.strip():
                    message = detail.strip()[:400]
            if exc.code == 429:
                wait = retry_after or 300
                raise CloudflareError(
                    f"Cloudflare rate limit reached. Wait about {wait} seconds and try again.",
                    status=429,
                    retry_after=wait,
                ) from exc
            raise CloudflareError(message, status=exc.code, retry_after=retry_after) from exc
        except urllib.error.URLError as exc:
            raise CloudflareError(f"Could not reach Cloudflare: {exc.reason}") from exc

    def rest(self, path: str, params: dict[str, Any] | None = None) -> Any:
        query = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})
        url = f"{API_BASE}{path}"
        if query:
            url = f"{url}?{query}"
        payload = self._request("GET", url)
        if payload.get("success") is False:
            errors = payload.get("errors") or []
            message = "; ".join(str(item.get("message") or item) for item in errors) or "Cloudflare request failed."
            raise CloudflareError(message)
        return payload.get("result")

    def rest_pages(self, path: str, params: dict[str, Any] | None = None) -> list[Any]:
        page = 1
        items: list[Any] = []
        while True:
            query = dict(params or {})
            query.update({"page": page, "per_page": query.get("per_page", 50)})
            query_string = urllib.parse.urlencode(query)
            payload = self._request("GET", f"{API_BASE}{path}?{query_string}")
            if payload.get("success") is False:
                errors = payload.get("errors") or []
                message = "; ".join(str(item.get("message") or item) for item in errors) or "Cloudflare request failed."
                raise CloudflareError(message)
            result = payload.get("result") or []
            if isinstance(result, list):
                items.extend(result)
            info = payload.get("result_info") or {}
            total_pages = int(info.get("total_pages") or 1)
            if page >= total_pages:
                break
            page += 1
        return items

    def graphql(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = self._request(
            "POST",
            GRAPHQL_URL,
            {"query": query, "variables": variables or {}},
        )
        errors = payload.get("errors") or []
        if errors:
            message = "; ".join(str(item.get("message") or item) for item in errors)
            raise CloudflareError(message)
        data = payload.get("data") or {}
        self.last_cost = data.get("cost") if isinstance(data.get("cost"), int) else payload.get("cost")
        viewer = data.get("viewer") or {}
        budget = viewer.get("budget")
        if isinstance(budget, int):
            self.last_budget = budget
        return data

    def verify_token(self) -> dict[str, Any]:
        result = self.rest("/user/tokens/verify")
        if not isinstance(result, dict):
            raise CloudflareError("Cloudflare did not return token details.")
        status = str(result.get("status") or "")
        if status and status != "active":
            raise CloudflareError(f"This API token is {status}.")
        return result

    def list_accounts(self) -> list[dict[str, Any]]:
        rows = self.rest_pages("/accounts")
        accounts = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            accounts.append(
                {
                    "id": str(row.get("id") or ""),
                    "name": str(row.get("name") or row.get("id") or ""),
                }
            )
        return [item for item in accounts if item["id"]]

    def list_zones(self, account_id: str = "") -> list[dict[str, Any]]:
        params: dict[str, Any] = {"status": "active"}
        if account_id:
            params["account.id"] = account_id
        rows = self.rest_pages("/zones", params)
        zones = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            account = row.get("account") or {}
            plan = row.get("plan") or {}
            zones.append(
                {
                    "id": str(row.get("id") or ""),
                    "name": str(row.get("name") or ""),
                    "account_id": str(account.get("id") or ""),
                    "account_name": str(account.get("name") or ""),
                    "plan": str(plan.get("name") or ""),
                    "status": str(row.get("status") or ""),
                }
            )
        return [item for item in zones if item["id"] and item["name"]]

    def zone_settings(self, zone_id: str, nodes: list[str]) -> dict[str, dict[str, Any]]:
        fields = "\n".join(
            f"{node} {{ enabled maxDuration maxNumberOfFields maxPageSize notOlderThan }}"
            for node in nodes
        )
        query = f"""
        query ZoneSettings($zoneTag: string!) {{
          viewer {{
            zones(filter: {{ zoneTag: $zoneTag }}) {{
              settings {{
                {fields}
              }}
            }}
          }}
        }}
        """
        data = self.graphql(query, {"zoneTag": zone_id})
        zones = ((data.get("viewer") or {}).get("zones") or [])
        if not zones:
            return {}
        settings = zones[0].get("settings") or {}
        return {key: value for key, value in settings.items() if isinstance(value, dict)}

    def account_settings(self, account_id: str, nodes: list[str]) -> dict[str, dict[str, Any]]:
        fields = "\n".join(
            f"{node} {{ enabled maxDuration maxNumberOfFields maxPageSize notOlderThan }}"
            for node in nodes
        )
        query = f"""
        query AccountSettings($accountTag: string!) {{
          viewer {{
            accounts(filter: {{ accountTag: $accountTag }}) {{
              settings {{
                {fields}
              }}
            }}
          }}
        }}
        """
        data = self.graphql(query, {"accountTag": account_id})
        accounts = ((data.get("viewer") or {}).get("accounts") or [])
        if not accounts:
            return {}
        settings = accounts[0].get("settings") or {}
        return {key: value for key, value in settings.items() if isinstance(value, dict)}


def with_retry(fn, attempts: int = 2, pause: float = 1.5):
    last_error: Exception | None = None
    for index in range(attempts):
        try:
            return fn()
        except CloudflareError as exc:
            last_error = exc
            if exc.status == 429 or index == attempts - 1:
                raise
            time.sleep(pause)
    if last_error:
        raise last_error
    raise CloudflareError("Cloudflare request failed.")
