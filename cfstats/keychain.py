"""macOS Keychain storage for the Cloudflare API token.

Uses the Security framework directly so the token never appears on a
command line (where `ps` could read it) and save failures are reported.
"""

from __future__ import annotations

import os

import Security
from Foundation import NSData

SERVICE = "CFDomainStats"
ACCOUNT = "cloudflare-api-token"


class KeychainError(RuntimeError):
    pass


def _query(service: str) -> dict:
    return {
        Security.kSecClass: Security.kSecClassGenericPassword,
        Security.kSecAttrService: service,
        Security.kSecAttrAccount: ACCOUNT,
    }


def _read(service: str) -> str:
    query = _query(service)
    query[Security.kSecReturnData] = True
    query[Security.kSecMatchLimit] = Security.kSecMatchLimitOne
    status, data = Security.SecItemCopyMatching(query, None)
    if status != 0 or data is None:
        return ""
    return bytes(data).decode("utf-8").strip()


def _delete(service: str) -> None:
    Security.SecItemDelete(_query(service))


def get_api_token() -> str:
    if os.environ.get("CFSTATS_DEMO"):
        return ""  # demo and screenshot runs never touch the real token
    return _read(SERVICE)


def set_api_token(token: str) -> None:
    token = (token or "").strip()
    if not token:
        delete_api_token()
        return
    data = NSData.dataWithBytes_length_(token.encode("utf-8"), len(token.encode("utf-8")))
    status = Security.SecItemUpdate(_query(SERVICE), {Security.kSecValueData: data})
    if status == Security.errSecItemNotFound:
        item = _query(SERVICE)
        item[Security.kSecValueData] = data
        item[Security.kSecAttrLabel] = "CF Domain Stats: Cloudflare API token"
        status, _ = Security.SecItemAdd(item, None)
    if status != 0:
        raise KeychainError(f"Could not save the token to Keychain (OSStatus {status}).")


def delete_api_token() -> None:
    _delete(SERVICE)
