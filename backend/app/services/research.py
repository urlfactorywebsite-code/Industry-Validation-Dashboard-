import asyncio
import ipaddress
import re
import socket
import httpx
from bs4 import BeautifulSoup

GENERIC_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "yahoo.co.uk",
    "yahoo.co.in",
    "ymail.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "msn.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "proton.me",
    "protonmail.com",
    "mail.com",
    "gmx.com",
    "zoho.com",
    "rediffmail.com",
}


def _is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped:
        return _is_blocked_ip(ip_obj.ipv4_mapped)
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


async def _ssrf_request_hook(request: httpx.Request) -> None:
    host = request.url.host
    if not host:
        raise httpx.ConnectError("Missing host in request URL", request=request)
    port = request.url.port or (443 if request.url.scheme == "https" else 80)
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise httpx.ConnectError(f"Could not resolve host {host}: {exc}", request=request) from exc
    if not infos:
        raise httpx.ConnectError(f"No addresses resolved for host {host}", request=request)
    for info in infos:
        addr_str = info[4][0].split("%", 1)[0]
        ip_obj = ipaddress.ip_address(addr_str)
        if _is_blocked_ip(ip_obj):
            raise httpx.ConnectError(
                f"Blocked outbound request to non-public IP address ({addr_str}) for {host}",
                request=request,
            )


def _candidate_urls(domain: str) -> list[str]:
    clean = domain.strip().lower().rstrip(".")
    hosts = [clean] if clean.startswith("www.") else [clean, f"www.{clean}"]
    urls = []
    for host in hosts:
        urls.append(f"https://{host}")
        urls.append(f"http://{host}")
    return urls


async def fetch_company_text(domain: str) -> dict:
    clean_domain = (domain or "").strip().lower()
    if clean_domain in GENERIC_DOMAINS:
        return {"url": None, "text": "", "status": "generic_email_provider"}

    headers = {"User-Agent": "IndustryValidationResearchBot/1.0 (internal business classification)"}
    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=12.0,
        headers=headers,
        event_hooks={"request": [_ssrf_request_hook]},
    ) as client:
        for url in _candidate_urls(clean_domain):
            try:
                response = await client.get(url)
                if response.status_code >= 400:
                    continue
                content_type = (response.headers.get("content-type") or "").lower()
                if content_type and any(
                    content_type.startswith(prefix)
                    for prefix in ("image/", "video/", "audio/", "application/pdf", "application/zip", "application/octet-stream")
                ):
                    continue
                soup = BeautifulSoup(response.text[:1_500_000], "html.parser")
                for tag in soup(["script", "style", "noscript", "svg", "nav", "footer"]):
                    tag.decompose()
                title = soup.title.get_text(" ", strip=True) if soup.title else ""
                meta = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
                description = (meta.get("content", "") if meta else "").strip()
                body = soup.get_text(" ", strip=True)
                parts = [p for p in (title, description, body) if p and p.strip()]
                if not parts:
                    continue
                text = re.sub(r"\s+", " ", ". ".join(parts)).strip()[:10000]
                if text:
                    return {"url": str(response.url), "text": text, "status": "fetched"}
            except Exception:
                continue
    return {"url": None, "text": "", "status": "website_unavailable"}
