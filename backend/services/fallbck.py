"""FallBCK: backup consapevoli delle applicazioni verso PBS (alpha, 3.56.0).

FallBCK (github.com/OSShield/fallbck, AGPL) resta un programma a sé: qui non se ne copia
codice, lo si comanda dalla sua API REST. Il server gira accanto al prodotto (a Domarc
nell'LXC del DA-PXREPL, ascolta su 127.0.0.1:8080); gli agenti sugli host da salvare
(SQL Server, PostgreSQL, Docker) gli parlano da un proxy TLS che espone solo le loro rotte.

Nasce spenta (`fallbck_enabled`). L'indirizzo è `fallbck_url`; la chiave API, se il server
ne vuole una, sta cifrata in `fallbck_api_key` e non torna mai indietro dalle rotte.
"""
import json
import logging
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)

URL_PREDEFINITO = "http://127.0.0.1:8080"
TEMPO_S = 15
INTERVALLO_S = 900            # avvisi sulle corse: un giro ogni quarto d'ora
_CHIAVE_VISTE = "fallbck_corse_avvisate"
ESITI_ROTTI = ("failed", "error", "canceled", "cancelled", "timed_out", "terminated")
IN_CORSO = ("running", "pending", "queued", "scheduled")
TIPI_JOB = ("database", "docker")
MOTORI = ("mssql", "postgres", "mysql", "mongodb")


class ErroreFallbck(Exception):
    """FallBCK non risponde o rifiuta: il messaggio si può mostrare (niente segreti)."""


# ------------------------------------------------------------------ configurazione

def _riga(db, chiave):
    from database import SystemConfig  # noqa: PLC0415
    return db.query(SystemConfig).filter(SystemConfig.key == chiave).first()


def _scrivi(db, chiave, valore, tipo="string", descrizione=""):
    from database import SystemConfig  # noqa: PLC0415
    riga = _riga(db, chiave)
    if not riga:
        riga = SystemConfig(key=chiave, value_type=tipo, category="fallbck", description=descrizione)
        db.add(riga)
    riga.value = valore
    db.commit()


def accesa(db) -> bool:
    riga = _riga(db, "fallbck_enabled")
    return bool(riga and str(riga.value).lower() == "true")


def imposta(db, acceso: bool) -> None:
    _scrivi(db, "fallbck_enabled", "true" if acceso else "false", "bool",
            "FallBCK, backup delle applicazioni (alpha)")


def url(db) -> str:
    riga = _riga(db, "fallbck_url")
    return (riga.value.strip().rstrip("/") if riga and riga.value else URL_PREDEFINITO)


def imposta_url(db, valore: str) -> None:
    valore = (valore or "").strip().rstrip("/")
    if not (valore.startswith("http://") or valore.startswith("https://")) or " " in valore:
        raise ValueError("Indirizzo di FallBCK non valido: deve iniziare con http:// o https://")
    _scrivi(db, "fallbck_url", valore, "string", "Indirizzo dell'API di FallBCK")


CA_PREDEFINITA = "/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt"


def url_agenti(db) -> str:
    """L'indirizzo che gli agenti usano (il proxy TLS), diverso da quello dell'API locale."""
    riga = _riga(db, "fallbck_url_agenti")
    return riga.value.strip().rstrip("/") if riga and riga.value else ""


def imposta_url_agenti(db, valore: str) -> None:
    valore = (valore or "").strip().rstrip("/")
    if valore and (not valore.startswith("https://") or " " in valore):
        raise ValueError("L'indirizzo per gli agenti deve iniziare con https://")
    _scrivi(db, "fallbck_url_agenti", valore, "string", "Indirizzo di FallBCK per gli agenti (proxy TLS)")


def certificato_ca(db) -> Optional[str]:
    """Il certificato della CA del proxy TLS, da dare agli agenti con --ca-cert. Pubblico."""
    riga = _riga(db, "fallbck_ca_path")
    percorso = riga.value.strip() if riga and riga.value else CA_PREDEFINITA
    try:
        with open(percorso, encoding="ascii") as f:
            testo = f.read(20000)
    except OSError:
        return None
    return testo if "BEGIN CERTIFICATE" in testo else None


def ha_chiave(db) -> bool:
    riga = _riga(db, "fallbck_api_key")
    return bool(riga and riga.value)


def imposta_chiave(db, chiave: Optional[str]) -> None:
    from services.secrets import encrypt_secret  # noqa: PLC0415
    _scrivi(db, "fallbck_api_key", encrypt_secret(chiave) if chiave else "", "secret",
            "Chiave API di FallBCK (cifrata)")


def _chiave(db) -> Optional[str]:
    from services.secrets import decrypt_secret, is_encrypted  # noqa: PLC0415
    riga = _riga(db, "fallbck_api_key")
    if not riga or not riga.value:
        return None
    testo = decrypt_secret(riga.value)
    if not testo or is_encrypted(testo):
        raise ErroreFallbck("La chiave API di FallBCK non si decifra: reimpostala")
    return testo


# ------------------------------------------------------------------ chiamate

async def chiama(db, metodo: str, percorso: str, corpo: Optional[dict] = None) -> Any:
    """Una chiamata all'API di FallBCK. Errori di rete e risposte non 2xx diventano ErroreFallbck."""
    intestazioni = {"X-Requested-With": "fallbck", "Accept": "application/json"}
    chiave = _chiave(db)
    if chiave:
        intestazioni["Authorization"] = f"Bearer {chiave}"
    base = url(db)
    try:
        async with httpx.AsyncClient(timeout=TEMPO_S) as c:
            r = await c.request(metodo, f"{base}/api/v1{percorso}", headers=intestazioni, json=corpo)
    except httpx.HTTPError as e:
        raise ErroreFallbck(f"FallBCK non risponde su {base}: {type(e).__name__}") from e
    if r.status_code >= 400:
        try:
            msg = r.json().get("error") or r.text
        except ValueError:
            msg = r.text
        raise ErroreFallbck(f"FallBCK ha risposto {r.status_code}: {str(msg)[:300]}")
    if not r.content:
        return None
    try:
        return r.json()
    except ValueError as e:
        raise ErroreFallbck("FallBCK ha risposto con un testo che non è JSON") from e


def _lista(x) -> List[dict]:
    if isinstance(x, list):
        return [e for e in x if isinstance(e, dict)]
    if isinstance(x, dict):
        for k in ("items", "data", "runs", "jobs", "agents", "targets"):
            if isinstance(x.get(k), list):
                return [e for e in x[k] if isinstance(e, dict)]
    return []


async def stato(db) -> Dict[str, Any]:
    """Salute, versione e conteggi. Non solleva: un FallBCK spento è uno stato, non un errore."""
    out: Dict[str, Any] = {"accesa": accesa(db), "url": url(db), "ha_chiave": ha_chiave(db),
                           "url_agenti": url_agenti(db), "ha_ca": certificato_ca(db) is not None,
                           "raggiungibile": False, "versione": None, "errore": None}
    if not out["accesa"]:
        return out
    try:
        salute = await chiama(db, "GET", "/health")
        out["raggiungibile"] = True
        out["versione"] = (salute or {}).get("version")
    except ErroreFallbck as e:
        out["errore"] = str(e)
    return out


def agente_json(a: dict) -> dict:
    return {
        "id": a.get("id"), "nome": a.get("hostname") or a.get("name"), "stato": a.get("status"),
        "sistema": a.get("os") or a.get("os_type"), "versione": a.get("version") or a.get("agent_version"),
        "ultimo_battito": a.get("last_heartbeat") or a.get("last_seen"),
        "capacita": a.get("capabilities") or a.get("db_engines"),
    }


def job_json(j: dict) -> dict:
    db_cfg = j.get("db_config") or {}
    return {
        "id": j.get("id"), "nome": j.get("name"), "tipo": j.get("job_type"),
        "agente_id": j.get("agent_id"), "target_id": j.get("target_id"),
        "orario": j.get("schedule_cron") or "", "acceso": bool(j.get("enabled")),
        "motore": db_cfg.get("engine"), "host": db_cfg.get("host"),
        "database": db_cfg.get("databases") or [],
        "modo": ((db_cfg.get("mssql") or {}).get("mode") or (db_cfg.get("postgres") or {}).get("mode")),
    }


def _secondi(inizio, fine) -> Optional[int]:
    try:
        a = datetime.fromisoformat(str(inizio).replace("Z", "+00:00"))
        b = datetime.fromisoformat(str(fine).replace("Z", "+00:00"))
        return max(0, int((b - a).total_seconds()))
    except (TypeError, ValueError):
        return None


def corsa_json(r: dict) -> dict:
    return {
        "id": r.get("id"), "job_id": r.get("job_id"), "job": r.get("job_name"),
        "agente": r.get("agent_name"), "stato": r.get("status"),
        "inizio": r.get("start_time") or r.get("created_at"), "fine": r.get("end_time"),
        "durata_s": _secondi(r.get("start_time"), r.get("end_time")),
        "letti": r.get("bytes_scanned"), "inviati": r.get("bytes_uploaded"),
        "snapshot": r.get("pbs_snapshot_id") or None, "errore": r.get("error_message") or None,
    }


async def agenti(db) -> List[dict]:
    return [agente_json(a) for a in _lista(await chiama(db, "GET", "/agents"))]


async def jobs(db) -> List[dict]:
    return [job_json(j) for j in _lista(await chiama(db, "GET", "/jobs"))]


async def targets(db) -> List[dict]:
    return [{"id": t.get("id"), "nome": t.get("name"), "datastore": t.get("datastore"),
             "namespace": t.get("namespace"), "endpoint": t.get("endpoint"),
             "token": (t.get("token_check") or {}).get("status")}
            for t in _lista(await chiama(db, "GET", "/targets"))]


async def corse(db, limite: int = 100) -> List[dict]:
    righe = [corsa_json(r) for r in _lista(await chiama(db, "GET", "/runs"))]
    righe.sort(key=lambda r: str(r.get("inizio") or ""), reverse=True)
    return righe[:limite]


async def corsa(db, rid: str) -> dict:
    r = await chiama(db, "GET", f"/runs/{rid}") or {}
    out = corsa_json(r)
    dettaglio = r.get("detail") or r.get("details") or {}
    man = dettaglio.get("manifest") if isinstance(dettaglio, dict) else None
    if isinstance(man, dict):
        out["file"] = [{"percorso": f.get("path"), "byte": f.get("size_bytes")} for f in man.get("files") or []]
        out["ripristino"] = (man.get("restore") or {}).get("commands") or []
        insiemi = (man.get("mssql") or {}).get("backup_sets") or []
        out["insiemi"] = [{"tipo": s.get("type"), "database": s.get("database"), "motivo": s.get("reason")}
                          for s in insiemi if isinstance(s, dict)]
    return out


async def esegui(db, job_id: str) -> None:
    await chiama(db, "POST", f"/jobs/{job_id}/run")


async def elimina_job(db, job_id: str) -> None:
    await chiama(db, "DELETE", f"/jobs/{job_id}")


async def nuovo_gettone(db, nome: str) -> dict:
    """Gettone d'uso singolo per registrare un agente, valido 24 ore. Il valore torna una volta sola."""
    r = await chiama(db, "POST", "/tokens", {"name": nome[:60], "max_uses": 1}) or {}
    if not r.get("raw_token"):
        raise ErroreFallbck("FallBCK non ha restituito il gettone")
    return {"gettone": r["raw_token"], "scade": r.get("expires_at")}


_LOCALI = {"", "localhost", "127.0.0.1", "::1"}


def gruppo_pbs(motore: str, host: str, nome_agente: Optional[str]) -> Optional[str]:
    """Gruppo PBS di un job di database. FallBCK lo chiama db-<motore>-<host>: con host locale due
    macchine diverse finirebbero nello stesso gruppo (13/12/2026, .41 e .42 in db-postgres-localhost,
    conservazione contata insieme). Con host locale si usa il nome dell'agente."""
    h = (host or "").strip().lower()
    if h.startswith("/") or h in _LOCALI:
        pulito = re.sub(r"[^a-z0-9._-]+", "-", (nome_agente or "").split(".")[0].lower()).strip(".-_")
        return f"db-{motore}-{pulito}" if pulito else None
    return None


def corpo_job(dati: Dict[str, Any], nome_agente: Optional[str] = None) -> dict:
    """Dal modulo semplice del prodotto al corpo di POST /jobs. Solleva ValueError con una frase."""
    nome = str(dati.get("nome") or "").strip()
    tipo = dati.get("tipo")
    if not nome:
        raise ValueError("Manca il nome del job")
    if tipo not in TIPI_JOB:
        raise ValueError("Tipo di job non previsto")
    if not dati.get("agente_id") or not dati.get("target_id"):
        raise ValueError("Scegli agente e destinazione PBS")
    corpo: Dict[str, Any] = {
        "name": nome[:80], "agent_id": dati["agente_id"], "target_id": dati["target_id"],
        "job_type": tipo, "schedule_cron": str(dati.get("orario") or "").strip(),
        "enabled": True, "direct_pbs": False,
    }
    if tipo == "database":
        motore = dati.get("motore")
        if motore not in MOTORI:
            raise ValueError("Motore di database non previsto")
        cfg: Dict[str, Any] = {
            "engine": motore, "host": str(dati.get("host") or "localhost").strip(),
            "profile": str(dati.get("profilo") or "").strip(),
            "databases": [d.strip() for d in (dati.get("database") or []) if str(d).strip()],
            "tls": {"mode": dati.get("tls") or "disable"},
        }
        if motore == "mssql":
            # copy_only: i piani di manutenzione già presenti sul server restano la catena buona.
            cfg["mssql"] = {"mode": dati.get("modo") or "full", "copy_only": dati.get("copy_only", True),
                            "include_log": bool(dati.get("include_log", False))}
        elif motore == "postgres":
            cfg["postgres"] = {"mode": "dump"}
        gruppo = gruppo_pbs(motore, cfg["host"], nome_agente)
        if gruppo:
            cfg["backup_id"] = gruppo
        corpo["db_config"] = cfg
    else:
        corpo["docker_config"] = {
            "host_paths": [p.strip() for p in (dati.get("cartelle") or []) if str(p).strip()],
            "exclude_containers": [c.strip() for c in (dati.get("escludi") or []) if str(c).strip()],
        }
    return corpo


async def crea_job(db, dati: Dict[str, Any]) -> dict:
    nome_agente = next((a["nome"] for a in await agenti(db) if a.get("id") == dati.get("agente_id")), None)
    r = await chiama(db, "POST", "/jobs", corpo_job(dati, nome_agente)) or {}
    return job_json(r)


# ------------------------------------------------------------------ avvisi

def corse_da_avvisare(righe: List[dict], gia: Dict[str, str]) -> List[dict]:
    """Le corse finite male non ancora avvisate (una volta per corsa)."""
    return [r for r in righe if str(r.get("stato") or "").lower() in ESITI_ROTTI and r.get("id") not in gia]


async def controlla_e_avvisa(db, adesso: datetime) -> int:
    """Un giro: legge le corse, avvisa sulle nuove non riuscite. Torna quante ne ha avvisate."""
    from services.notification_service import avviso_partito, notification_service  # noqa: PLC0415
    righe = await corse(db, 200)
    riga = _riga(db, _CHIAVE_VISTE)
    try:
        gia = json.loads(riga.value) if riga and riga.value else {}
    except json.JSONDecodeError:
        gia = {}
    if riga is None:
        # Primo giro: si segnano le vecchie senza avvisare, altrimenti l'accensione manda lo storico.
        gia = {r["id"]: adesso.isoformat() for r in righe if r.get("id")}
        _scrivi(db, _CHIAVE_VISTE, json.dumps(gia), "json", "Corse di FallBCK già avvisate")
        return 0
    nuove = corse_da_avvisare(righe, gia)
    if not nuove:
        return 0
    dettagli = "\n".join(f"• {r.get('job')} su {r.get('agente')} — {r.get('stato')}"
                         + (f": {str(r['errore'])[:200]}" if r.get("errore") else "") for r in nuove[:20])
    esito = await notification_service.send_job_notification(
        job_name=(f"FallBCK: {nuove[0].get('job')} non riuscito" if len(nuove) == 1
                  else f"FallBCK: {len(nuove)} backup di applicazioni non riusciti"),
        status="failed", source="FallBCK", destination="PBS", details=dettagli,
        is_scheduled=True, notify_mode="always", job_type="backup", esito_registrato=True)
    if avviso_partito(esito, "Corse di FallBCK"):
        for r in nuove:
            gia[r["id"]] = adesso.isoformat()
        tenute = {r["id"] for r in righe if r.get("id")}
        gia = {k: v for k, v in gia.items() if k in tenute}
        _scrivi(db, _CHIAVE_VISTE, json.dumps(gia), "json", "Corse di FallBCK già avvisate")
        return len(nuove)
    return 0
