import asyncio
import socket
import httpx
import pytest
from app.services.research import _ssrf_request_hook


@pytest.mark.asyncio
async def test_ssrf_hook_blocks_private_and_loopback_ips(monkeypatch):
    loop = asyncio.get_running_loop()

    async def fake_getaddrinfo_private(host, port, **kwargs):
        if host == "internal.example":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
        if host == "metadata.example":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo_private)

    with pytest.raises(httpx.ConnectError):
        await _ssrf_request_hook(httpx.Request("GET", "https://internal.example"))

    with pytest.raises(httpx.ConnectError):
        await _ssrf_request_hook(httpx.Request("GET", "http://metadata.example"))

    # Public IP succeeds
    await _ssrf_request_hook(httpx.Request("GET", "https://public.example"))
