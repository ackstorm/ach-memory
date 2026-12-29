"""The MCP transport: health, protocol negotiation, advertised tool set, host allowlist."""

import asyncio

import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from memory.mcp.server import build_mcp, create_app

_EXPECTED_TOOLS = sorted([
    "correct", "delete_memory", "forget", "get_memory", "get_operation", "history",
    "list_access", "list_families", "list_memories", "list_projects", "load_context", "pin", "recall",
    "reflect", "rename_project", "restore", "retain", "set_families", "share_project", "unshare_project",
    "whoami",
])


def test_health_returns_ok():
    async def scenario():
        transport = httpx2.ASGITransport(app=create_app())
        async with httpx2.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            response = await client.get("/health")
            assert response.status_code == 200
            assert response.json() == {"status": "ok"}

    asyncio.run(scenario())


def test_the_plugin_tarball_is_served_revalidated(tmp_path, monkeypatch):
    """Without `cache-control`, a release never reaches anyone who already installed.

    The URL is constant, so npm's request cache answers from `~/.npm/_cacache` under
    heuristic freshness and the new bundle is simply never fetched: the host keeps
    running the old plugin with nothing to say why. Observed on 0.7.2, where a cleared
    package directory still reinstalled 0.7.1.
    """
    tarball = tmp_path / "plugin.tgz"
    tarball.write_bytes(b"not really a tarball")
    monkeypatch.setattr("memory.mcp.server.PLUGIN_TARBALL", tarball)

    async def scenario():
        transport = httpx2.ASGITransport(app=create_app())
        async with httpx2.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            response = await client.get("/plugin")
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-cache"
            assert response.headers["etag"]  # revalidation needs something to revalidate with

    asyncio.run(scenario())


def test_initialize_without_a_protocol_version_header_succeeds():
    """LiteLLM's client sends no `mcp-protocol-version` header on `initialize`; a raw
    request omitting it (never setting it, rather than trusting the SDK client not to)
    must still be accepted."""

    async def scenario():
        app = create_app()
        async with app.router.lifespan_context(app):
            transport = httpx2.ASGITransport(app=app)
            async with httpx2.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
                response = await client.post(
                    "/mcp/",
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-06-18",
                            "capabilities": {},
                            "clientInfo": {"name": "test", "version": "1"},
                        },
                    },
                    headers={"accept": "application/json, text/event-stream"},
                )
                assert response.status_code == 200
                assert "error" not in response.json()

    asyncio.run(scenario())


def test_tools_list_returns_exactly_the_advertised_set():
    async def scenario():
        app = create_app()
        transport = httpx2.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client,
            streamable_http_client("http://127.0.0.1/mcp/", http_client=client) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            listed = await session.list_tools()
            assert sorted(t.name for t in listed.tools) == _EXPECTED_TOOLS

    asyncio.run(scenario())


def test_retain_schema_declares_operation_id_as_a_uuid():
    tools = asyncio.run(build_mcp().list_tools())
    retain = next(t for t in tools if t.name == "retain")
    assert retain.input_schema["properties"]["operation_id"]["format"] == "uuid"


def test_every_tool_says_whether_it_reads_adds_or_destroys():
    hints = {t.name: t.annotations for t in asyncio.run(build_mcp().list_tools())}
    writes = {name: h.destructive_hint for name, h in hints.items() if not h.read_only_hint}
    assert {name for name, destructive in writes.items() if destructive} == {
        "forget", "correct", "delete_memory", "set_families", "rename_project", "unshare_project",
    }
    assert {name for name, destructive in writes.items() if destructive is False} == {
        "retain", "restore", "pin", "share_project",
    }


def test_host_outside_the_allowlist_is_rejected():
    async def scenario():
        app = create_app()
        async with app.router.lifespan_context(app):
            transport = httpx2.ASGITransport(app=app)
            async with httpx2.AsyncClient(transport=transport, base_url="http://evil.example.com") as client:
                response = await client.post(
                    "/mcp/",
                    json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                    headers={"accept": "application/json, text/event-stream"},
                )
                assert response.status_code == 421

    asyncio.run(scenario())
