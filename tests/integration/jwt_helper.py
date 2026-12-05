"""Decode a JWT payload without verification (test inspection only)."""

import base64
import json


def decode(token: str) -> dict:
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
