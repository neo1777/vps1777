"""
Rate-limit per-IP a finestra scorrevole — stdlib-only, testabile.

Difesa best-effort (in-memory, si azzera al restart) sugli endpoint di
autenticazione pubblici — `/token`, `/register`, `/app/auth` — che finora
avevano solo il lockout del login admin. Non è l'unica difesa (PKCE, initData
firmata, password forte), ma ferma la raffica da singola sorgente.

Nota: l'IP è quello che il gateway vede (`request.client.host`). Da quando
`forwarded_allow_ips` è ristretto al proxy locale (default 127.0.0.1), l'XFF è
attendibile: uno spoof da un peer non fidato viene ignorato → il limiter conta
sull'IP reale. `now` è iniettabile per i test.
"""
from __future__ import annotations

import ipaddress
from collections import defaultdict

# Tetto alle chiavi tenute in memoria. Dentro la finestra c'è una voce per ogni IP visto, e con
# IPv6 gli indirizzi non finiscono: oltre il tetto si fa pulizia e, se non basta, un IP NUOVO
# si conta con la sua rete più larga (/24, o /48 in IPv6): prima si rifiutava, e chi ha una rete IPv6 riempiva
# l'elenco da solo chiudendo fuori tutti gli altri. Solo se si riempie anche quello, un IP nuovo si rifiuta.
MAX_CHIAVI = 20_000


def chiave(ip: str) -> str:
    """La chiave del conto per un indirizzo. IPv4: l'indirizzo. IPv6: la sua rete /64.

    Chi ha una connessione IPv6 riceve di norma un /64 intero (2^64 indirizzi): contando per
    indirizzo bastava cambiarlo a ogni richiesta per non essere mai limitati. Un IPv4 scritto
    dentro un IPv6 (`::ffff:a.b.c.d`) conta come quell'IPv4. Ciò che non è un indirizzo resta
    com'è (i test passano etichette; un valore strano ha comunque il suo conto)."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if a.version == 4:
        return str(a)
    if a.ipv4_mapped is not None:
        return str(a.ipv4_mapped)
    return str(ipaddress.ip_network((int(a) >> 64 << 64, 64)))


def chiave_larga(ip: str) -> str:
    """La rete più larga di `chiave`: /24 in IPv4, /48 in IPv6. Per quando le sorgenti sono troppe per contarle."""
    try:
        a = ipaddress.ip_network(ip, strict=False)
    except ValueError:
        return "larga:altro"
    return f"larga:{a.supernet(new_prefix=24 if a.version == 4 else 48)}"


class RateLimiter:
    """Max `max_calls` richieste per IP entro `window_s` secondi."""

    def __init__(self, max_calls: int, window_s: float) -> None:
        self._max = max_calls
        self._window = window_s
        self._hits: dict[str, list[float]] = defaultdict(list)
        self._chiamate = 0
        self._pulito = float("-inf")

    def allow(self, ip: str, now: float) -> bool:
        """True se la chiamata è ammessa (e la registra); False se oltre soglia."""
        # `sweep` non la chiamava nessuno: una voce per ogni IP visto, fino al riavvio.
        # Ogni 256 chiamate si tolgono le voci senza richieste nella finestra.
        ip = chiave(ip)
        self._chiamate += 1
        if self._chiamate % 256 == 0:
            self.sweep(now)
        if ip not in self._hits and len(self._hits) >= MAX_CHIAVI:
            if not 0 <= now - self._pulito < 1:     # a elenco pieno costa millisecondi: una al secondo basta
                self.sweep(now)
                self._pulito = now
            if len(self._hits) >= MAX_CHIAVI:
                ip = chiave_larga(ip)
                if ip not in self._hits and len(self._hits) >= 2 * MAX_CHIAVI:
                    return False
        q = self._hits[ip]
        cutoff = now - self._window
        # pota le vecchie in-place (memoria limitata alla finestra)
        i = 0
        for t in q:
            if t > cutoff:
                break
            i += 1
        if i:
            del q[:i]
        if len(q) >= self._max:
            return False
        q.append(now)
        return True

    def sweep(self, now: float) -> None:
        """Rimuove gli IP senza hit recenti (housekeeping opzionale)."""
        cutoff = now - self._window
        for ip in [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]:
            del self._hits[ip]
