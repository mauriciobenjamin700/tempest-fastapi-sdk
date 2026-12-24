---
description: "Use to check that the proxy forwards the visitor's IP, fix two Nginx in a row, and see why the honeypot does not ban a private-network IP."
---

# The visitor's IP behind a proxy

Use to check that the proxy forwards the visitor's IP, fix two Nginx in a row, and see why the honeypot does not ban a private-network IP.

Part of the [HTTP layer](../http.md) recipe.

`HoneypotBanMiddleware`, the rate limit and the access log tell visitors apart by
the IP the proxy reports in `X-Real-IP`. If the proxy reports its **own** IP, all
visitors become one: they share a limit, and the log does not say who asked.

## Check it in a minute

Mount a route that returns the IP the app sees:

```python
# src/api/app.py
from fastapi import FastAPI, Request

from tempest_fastapi_sdk.utils import get_client_ip

app: FastAPI = FastAPI()


@app.get("/whoami")
async def whoami(request: Request) -> dict[str, str]:
    """Return the IP the app sees."""
    return {"ip": get_client_ip(request, trusted_header="x-real-ip")}
```

Call it **from outside**, through every proxy, and compare with your public IP:

```bash
curl https://api.example.com/whoami
```

| `/whoami` answers | What it means |
| --- | --- |
| your public IP | the proxy forwards the visitor |
| a private IP (`10.x`, `172.16`–`172.31.x`, `192.168.x`, `127.0.0.1`) | some proxy put its own address in its place |
| the same public IP for two people on different networks | the same, with a proxy on a public IP (a CDN, for example) |

!!! tip "Remove the route afterwards"
    It is only for the check.

## Two Nginx in a row

The most common case: one Nginx at the edge, which receives the visitor, and
another inside `docker compose`, in front of the app. Both have the same line:

```nginx
proxy_set_header X-Real-IP $remote_addr;
```

`$remote_addr` is **whoever opened the connection to that Nginx**. At the edge it
is the visitor. On the inner one it is the edge Nginx, so the second line erases
the right value the first one wrote.

At the edge, keep the line. It also discards an `X-Real-IP` the visitor may have
sent:

```nginx
# Edge Nginx
server {
    listen 80;

    location / {
        proxy_pass http://inner;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

On the inner one, say whose address to accept, and `$remote_addr` becomes the
visitor:

```nginx
# Inner Nginx
server {
    listen 80;
    set_real_ip_from 172.31.77.2;  # the edge Nginx's IP on this network
    real_ip_header X-Real-IP;

    location / {
        proxy_pass http://app:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

Measured with `docker run nginx:alpine` (nginx 1.31.11), two in a row in front of
an app with the SDK; the visitor is `203.0.113.10` and the edge is `172.31.77.2`:

| Inner Nginx | The app sees | Someone who talks straight to the inner one and sends `X-Real-IP: 9.9.9.9` |
| --- | --- | --- |
| `X-Real-IP $remote_addr`, no `set_real_ip_from` | `172.31.77.2`, for everyone | is seen by their own IP |
| no `X-Real-IP` line at all | `203.0.113.10` | is seen as `9.9.9.9` |
| `set_real_ip_from` with the whole **network** (`172.31.77.0/24`) | `203.0.113.10` | is seen as `9.9.9.9` |
| `set_real_ip_from` with the edge's IP only | `203.0.113.10` | is seen by their own IP |

In all four, a visitor who sends `X-Real-IP: 9.9.9.9` **through the edge** fools
nobody: the edge overwrites the value.

!!! warning "Removing the line works, but trusts everyone"
    Without the line, the inner Nginx forwards the header as it came. That is
    fine when only the edge reaches the inner one. If another machine reaches it
    too, that machine picks the IP the app will see.

## What the SDK does with an IP that is not public

None of this fixes the proxy, but it keeps the mistake from taking the API down.

**`HoneypotBanMiddleware`** refuses the probe with `403` and **writes no ban**
*(v1.10.0+)*. Up to 1.9.0 it did: with the wrong proxy, a scanner's first probe
banned the IP that was everyone's, and the API answered `403` to all for 24 h. Such
a ban already in Redis stops counting; the key expires by itself. In place of the
ban there is one `ERROR` per IP in each process:

```text
honeypot: refused ip=172.31.77.2 target=/.git/config method=GET without a ban, because the IP is not public (trusted_ip_header=x-real-ip). The proxy is probably not forwarding the visitor's address, and then every visitor shares this IP. Fix the proxy, or pass ban_private_ips=True if clients reach this service over a private network
```

The next probes from the same IP go to the usual `WARNING`.

Not public means `10/8`, `172.16/12`, `192.168/16`, `127/8`, `::1`, `fc00::/7`,
link-local (`169.254/16` and `fe80::/10`) and `100.64/10`, the shared CGNAT range,
which overlay networks also use. IPv4 inside IPv6 (`::ffff:172.18.0.1`) follows
the same rule.

**The rate limit** (`RateLimitMiddleware`, `make_rate_limit_dependency` and the
`key_by_*` functions) does not change the limit. With a trusted header configured,
it writes one `WARNING` per process when the header carries a non-public IP, and
one when the header did not come and the connection's IP is not public.

### A service reached directly over the internal network

There the private IP **is** the client, and banning makes sense. Turn it on:

```python
# src/api/app.py
from fastapi import FastAPI

from tempest_fastapi_sdk.api import HoneypotBanMiddleware, MemoryBanStore

app: FastAPI = FastAPI()

app.add_middleware(
    HoneypotBanMiddleware,
    store=MemoryBanStore(),
    ban_private_ips=True,
)
```

## Recap

- Check with a route that returns `get_client_ip(...)`, called **from outside**: your public IP must come back.
- Only the edge writes `X-Real-IP` from `$remote_addr`; the inner Nginx uses `set_real_ip_from` with the edge's IP.
- A probe from a non-public IP gets `403` with no ban, and the `ERROR` points at the proxy. `ban_private_ips=True` is for a service reached directly over the internal network.
- The header name lives in one place: [`TRUSTED_IP_HEADER`](../security.md#one-setting-for-all-of-them-trusted_ip_header).
