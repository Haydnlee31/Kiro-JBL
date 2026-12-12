"""Create a caregiver and a confirmed patient link through the HTTP API."""

from contextlib import asynccontextmanager

import httpx
from conftest import Client


@asynccontextmanager
async def caregiver(name):
    from kiro_api.main import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        response = await http.post(
            "/v1/auth/caregiver/signup",
            json={"display_name": name, "email": f"{name.lower()}@demo.kiro", "password": "family-demo-2026"},
        )
        assert response.status_code == 201, response.text
        yield Client(http, response.json())


def ok(response):
    assert response.is_success, response.text
    return response.json()


async def link_pair(patient, member):
    invite = ok(await patient.post("/v1/family/invitations"))
    link = ok(await member.post("/v1/family/invitations/accept", {"code": invite["code"]}))
    assert not any(link["grants"].values())
    link = ok(
        await patient.post(f"/v1/family/links/{link['id']}/confirm", {"expected_version": link["version"]})
    )
    agent = ok(await member.post(f"/v1/family/links/{link['id']}/agents", {"name": "Evening companion"}))
    return link, agent
