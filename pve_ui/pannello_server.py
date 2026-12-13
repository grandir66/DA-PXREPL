#!/usr/bin/env python3
"""
DA-PXREPL — servizio sul nodo Proxmox per il pannello della VM (13/12/2026).

Il browser chiama questo servizio (porta 8009, certificato di Proxmox) con il cookie
PVEAuthCookie; il servizio:
  1. chiede a pveproxy locale i permessi del ticket su /vms/<vmid>:
     VM.Audit per vedere i job, VM.Backup per «Avvia ora»;
  2. chiama il DA-PXREPL (/api/pannello-pve/*) con la chiave di servizio, che sta
     solo qui, in /etc/dapxrepl-ui/pannello.json (0600), mai nel browser.
Il ticket di Proxmox non esce dal nodo. Le scritture vogliono l'Origin della UI
(:8006) e l'intestazione X-DAPXREPL (difesa CSRF).

Solo libreria standard: deve girare su qualunque Proxmox senza pip.
"""
from __future__ import annotations

import hashlib
import http.server
import json
import logging
import os
import re
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PORT = int(os.environ.get("DAPXREPL_UI_PORT", "8009"))
CONF = Path(os.environ.get("DAPXREPL_UI_CONF", "/etc/dapxrepl-ui/pannello.json"))
PVE_API = "https://127.0.0.1:8006/api2/json"
MEMBERS = Path("/etc/pve/.members")

log = logging.getLogger("dapxrepl-ui")
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


def _ctx_senza_verifica() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def conf() -> dict:
    d = json.loads(CONF.read_text())
    if not d.get("url", "").startswith("https://") or not d.get("chiave", "").startswith("dapxpve_"):
        raise RuntimeError("configurazione del pannello incompleta")
    return d


def ctx_dapxrepl(c: dict) -> ssl.SSLContext:
    # Con «ca» il certificato del DA-PXREPL si verifica; senza, la connessione è cifrata
    # ma non verificata (rete interna; aperto in TASKS.md).
    if c.get("ca"):
        ctx = ssl.create_default_context(cafile=c["ca"])
        ctx.check_hostname = bool(c.get("verifica_nome", True))
        return ctx
    return _ctx_senza_verifica()


def estrai_ticket(cookie: str | None) -> str | None:
    for parte in (cookie or "").split(";"):
        nome, _, valore = parte.strip().partition("=")
        if nome == "PVEAuthCookie" and valore:
            return urllib.parse.unquote(valore)
    return None


def utente(ticket: str) -> str:
    p = ticket.split(":")
    return p[1] if len(p) > 2 else "?"


def permessi(ticket: str, vmid: int) -> dict:
    """Privilegi del ticket su /vms/<vmid>, chiesti a pveproxy locale. {} = ticket non valido."""
    chiave = hashlib.sha256(f"{ticket}|{vmid}".encode()).hexdigest()
    with _lock:
        hit = _cache.get(chiave)
        if hit and time.time() - hit[0] < 30:
            return hit[1]
    path = f"/vms/{vmid}"
    req = urllib.request.Request(f"{PVE_API}/access/permissions?path={urllib.parse.quote(path)}",
                                 headers={"Cookie": "PVEAuthCookie=" + urllib.parse.quote(ticket)})
    try:
        with urllib.request.urlopen(req, context=_ctx_senza_verifica(), timeout=5) as r:
            data = json.load(r).get("data") or {}
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise
        data = {}
    privs = data.get(path) or {}
    with _lock:
        _cache[chiave] = (time.time(), privs)
    return privs


def membri() -> list[str]:
    """Nomi e indirizzi dei nodi di questo cluster (o di questo nodo, se è da solo)."""
    fuori = {socket.gethostname().split(".")[0]}
    try:
        m = json.loads(MEMBERS.read_text())
        fuori.add(m.get("nodename", ""))
        for nome, info in (m.get("nodelist") or {}).items():
            fuori.add(nome)
            if info.get("ip"):
                fuori.add(info["ip"])
    except (OSError, ValueError):
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            fuori.add(ip)
    except OSError:
        pass
    return sorted(x for x in fuori if x)


def chiama_dapxrepl(metodo: str, percorso: str, utente_pve: str) -> tuple[int, bytes]:
    c = conf()
    q = urllib.parse.urlencode([("membri", m) for m in membri()])
    req = urllib.request.Request(f"{c['url'].rstrip('/')}{percorso}?{q}", method=metodo,
                                 data=b"" if metodo == "POST" else None,
                                 headers={"X-DAPX-Pannello": c["chiave"], "X-PVE-Utente": utente_pve,
                                          "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, context=ctx_dapxrepl(c), timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class Gestore(http.server.BaseHTTPRequestHandler):
    server_version = "DAPXREPL-UI"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _origini(self) -> set[str]:
        return {f"https://{(self.headers.get('Host') or '').rsplit(':', 1)[0]}:8006"}

    def _risposta(self, codice: int, corpo: bytes, tipo="application/json; charset=utf-8"):
        self.send_response(codice)
        o = self.headers.get("Origin")
        if o and o in self._origini():
            self.send_header("Access-Control-Allow-Origin", o)
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Vary", "Origin")
        self.send_header("Content-Type", tipo)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def _json(self, codice: int, dati):
        self._risposta(codice, json.dumps(dati, ensure_ascii=False).encode())

    def do_OPTIONS(self):
        self.send_response(204)
        o = self.headers.get("Origin")
        if o and o in self._origini():
            self.send_header("Access-Control-Allow-Origin", o)
            self.send_header("Access-Control-Allow-Credentials", "true")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "X-DAPXREPL")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self._gestisci("GET")

    def do_POST(self):
        self._gestisci("POST")

    def _gestisci(self, metodo: str):
        url = urllib.parse.urlsplit(self.path)
        if url.path in ("/", "/ok"):
            self._risposta(200, "<!doctype html><meta charset=utf-8><p>Servizio DA-PXREPL raggiungibile. "
                                "Chiudi questa scheda e ricarica la UI di Proxmox.</p>".encode(),
                           "text/html; charset=utf-8")
            return
        m = re.fullmatch(r"/vm/(\d{1,9})(?:/avvia/([a-z_]{1,20})/(\d{1,9}))?", url.path)
        if not m or (metodo == "POST") != bool(m.group(2)):
            self._json(404, {"errore": "Percorso sconosciuto."})
            return
        vmid = int(m.group(1))
        scrittura = metodo == "POST"
        if scrittura and (self.headers.get("Origin") not in self._origini()
                          or self.headers.get("X-DAPXREPL") != "1"):
            self._json(403, {"errore": "Richiesta non partita dalla UI di Proxmox."})
            return
        ticket = estrai_ticket(self.headers.get("Cookie"))
        if not ticket:
            self._json(401, {"errore": "Nessun ticket di Proxmox: apri il pannello dalla UI di Proxmox."})
            return
        try:
            privs = permessi(ticket, vmid)
        except Exception as e:
            log.warning("verifica permessi fallita: %s", e)
            self._json(502, {"errore": "Non riesco a verificare il ticket con Proxmox."})
            return
        if not privs:
            self._json(401, {"errore": "Ticket di Proxmox non valido o scaduto: ricarica la pagina."})
            return
        serve = "VM.Backup" if scrittura else "VM.Audit"
        if not privs.get(serve):
            self._json(403, {"errore": f"Il tuo utente non ha {serve} sulla VM {vmid}."})
            return
        chi = utente(ticket)
        percorso = f"/api/pannello-pve/vm/{vmid}"
        if scrittura:
            percorso += f"/avvia/{m.group(2)}/{m.group(3)}"
        try:
            codice, corpo = chiama_dapxrepl(metodo, percorso, chi)
        except Exception as e:
            log.warning("DA-PXREPL non raggiungibile: %s", e)
            self._json(502, {"errore": "DA-PXREPL non risponde dal nodo."})
            return
        if scrittura:
            log.info("avvia da %s: VM %s, %s %s -> %s", chi, vmid, m.group(2), m.group(3), codice)
        if codice == 401:
            self._json(502, {"errore": "DA-PXREPL ha rifiutato la chiave del pannello: va rifatta dall'admin."})
            return
        self._risposta(codice, corpo)


def contesto_tls() -> ssl.SSLContext:
    base = Path("/etc/pve/local")
    for cert, chiave in (("pveproxy-ssl.pem", "pveproxy-ssl.key"), ("pve-ssl.pem", "pve-ssl.key")):
        if (base / cert).exists() and (base / chiave).exists():
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(base / cert, base / chiave)
            return ctx
    raise SystemExit("Nessun certificato di Proxmox in /etc/pve/local: il servizio non parte.")


def main():
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(levelname)s %(message)s")
    conf()  # senza configurazione non si parte
    server = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Gestore)
    server.socket = contesto_tls().wrap_socket(server.socket, server_side=True)
    log.info("DA-PXREPL UI in ascolto su :%d", PORT)
    server.serve_forever()


if __name__ == "__main__":
    main()
