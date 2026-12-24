---
description: "Use para conferir se o proxy repassa o IP do visitante, corrigir dois Nginx em sequência e entender por que o honeypot não bane IP de rede privada."
---

# IP do visitante atrás de proxy

Use para conferir se o proxy repassa o IP do visitante, corrigir dois Nginx em sequência e entender por que o honeypot não bane IP de rede privada.

Parte da receita [Camada HTTP](../http.md).

O `HoneypotBanMiddleware`, o rate limit e o log de acesso separam os visitantes
pelo IP que o proxy informa em `X-Real-IP`. Se o proxy informar o **próprio** IP,
todos os visitantes viram um só: dividem um limite, e o log não diz quem pediu.

## Confira em um minuto

Suba uma rota que devolve o IP que a app enxerga:

```python
# src/api/app.py
from fastapi import FastAPI, Request

from tempest_fastapi_sdk.utils import get_client_ip

app: FastAPI = FastAPI()


@app.get("/whoami")
async def whoami(request: Request) -> dict[str, str]:
    """Devolve o IP que a app enxerga."""
    return {"ip": get_client_ip(request, trusted_header="x-real-ip")}
```

Chame **de fora**, passando por todos os proxies, e compare com o seu IP público:

```bash
curl https://api.example.com/whoami
```

| `/whoami` responde | O que significa |
| --- | --- |
| o seu IP público | o proxy repassa o visitante |
| um IP privado (`10.x`, `172.16`–`172.31.x`, `192.168.x`, `127.0.0.1`) | algum proxy pôs o próprio endereço no lugar |
| o mesmo IP público para duas pessoas em redes diferentes | idem, com um proxy de IP público (uma CDN, por exemplo) |

!!! tip "Tire a rota depois"
    Ela só serve para a conferência.

## Dois Nginx em sequência

O caso mais comum: um Nginx na borda, que recebe o visitante, e outro dentro do
`docker compose`, na frente da app. Os dois têm a mesma linha:

```nginx
proxy_set_header X-Real-IP $remote_addr;
```

`$remote_addr` é **quem abriu a conexão com aquele Nginx**. Na borda é o
visitante. No de dentro é o Nginx da borda, então a segunda linha apaga o valor
certo que a primeira escreveu.

Na borda, mantenha a linha. Ela também descarta um `X-Real-IP` que o visitante
tenha mandado:

```nginx
# Nginx da borda
server {
    listen 80;

    location / {
        proxy_pass http://inner;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

No de dentro, diga de quem aceitar o endereço, e `$remote_addr` passa a ser o
visitante:

```nginx
# Nginx de dentro
server {
    listen 80;
    set_real_ip_from 172.31.77.2;  # o IP do Nginx da borda nesta rede
    real_ip_header X-Real-IP;

    location / {
        proxy_pass http://app:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

Medido com `docker run nginx:alpine` (nginx 1.31.11), dois em sequência na frente
de uma app com o SDK; o visitante é `203.0.113.10` e a borda é `172.31.77.2`:

| Nginx de dentro | A app vê | Quem fala direto com o de dentro e manda `X-Real-IP: 9.9.9.9` |
| --- | --- | --- |
| `X-Real-IP $remote_addr`, sem `set_real_ip_from` | `172.31.77.2`, para todos | é visto pelo próprio IP |
| sem nenhuma linha de `X-Real-IP` | `203.0.113.10` | é visto como `9.9.9.9` |
| `set_real_ip_from` com a **rede** inteira (`172.31.77.0/24`) | `203.0.113.10` | é visto como `9.9.9.9` |
| `set_real_ip_from` só com o IP da borda | `203.0.113.10` | é visto pelo próprio IP |

Nos quatro casos, um visitante que manda `X-Real-IP: 9.9.9.9` **pela borda** não
engana ninguém: ela sobrescreve o valor.

!!! warning "Apagar a linha funciona, mas confia em todo mundo"
    Sem a linha, o Nginx de dentro repassa o header como veio. Serve quando só a
    borda alcança o de dentro. Se outra máquina também alcança, ela escolhe o IP
    que a app vai ver.

## O que o SDK faz com um IP que não é público

Nada disso conserta o proxy, mas evita que o erro derrube a API.

**`HoneypotBanMiddleware`** recusa a sonda com `403` e **não grava ban** *(v1.10.0+)*.
Até a 1.9.0 ele gravava: com o proxy errado, a primeira sonda de um scanner
bania o IP que era de todos, e a API respondia `403` a todo mundo por 24 h. Um
ban desses que já esteja no Redis deixa de valer; a chave expira sozinha. No
lugar do ban sai um `ERROR`, uma vez por IP em cada processo:

```text
honeypot: refused ip=172.31.77.2 target=/.git/config method=GET without a ban, because the IP is not public (trusted_ip_header=x-real-ip). The proxy is probably not forwarding the visitor's address, and then every visitor shares this IP. Fix the proxy, or pass ban_private_ips=True if clients reach this service over a private network
```

As sondas seguintes do mesmo IP saem no `WARNING` de sempre.

Conta como não público: `10/8`, `172.16/12`, `192.168/16`, `127/8`, `::1`,
`fc00::/7`, link-local (`169.254/16` e `fe80::/10`) e `100.64/10`, a faixa
compartilhada do CGNAT, que redes de overlay também usam. IPv4 dentro de IPv6
(`::ffff:172.18.0.1`) segue a mesma regra.

**O rate limit** (`RateLimitMiddleware`, `make_rate_limit_dependency` e os
`key_by_*`) não muda o limite. Com um header confiável configurado, ele avisa em
`WARNING`, uma vez por processo, quando o header traz um IP não público, e uma vez
quando o header não veio e o IP da conexão não é público.

### Serviço acessado direto pela rede interna

Ali o IP privado **é** o cliente, e banir faz sentido. Ligue a opção:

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

- Confira com uma rota que devolve `get_client_ip(...)`, chamada **de fora**: tem que voltar o seu IP público.
- Só a borda escreve `X-Real-IP` a partir de `$remote_addr`; o Nginx de dentro usa `set_real_ip_from` com o IP dela.
- Sonda de IP não público recebe `403` sem ban, e o `ERROR` aponta o proxy. `ban_private_ips=True` é para serviço acessado direto pela rede interna.
- O nome do header mora em um lugar só: [`TRUSTED_IP_HEADER`](../security.md#um-setting-para-todos-trusted_ip_header).
