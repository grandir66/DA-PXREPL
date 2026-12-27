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
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)

URL_PREDEFINITO = "http://127.0.0.1:8080"
TEMPO_S = 15
INTERVALLO_S = 900            # avvisi sulle corse: un giro ogni quarto d'ora
_CHIAVE_VISTE = "fallbck_corse_avvisate"
_CHIAVE_FERMI = "fallbck_backup_fermi"
MARGINE_FERMO = timedelta(hours=3)       # tempo per partire e per un fuso diverso sul server FallBCK
CORSA_APPESA = timedelta(hours=24)       # oltre, una corsa «in corso» non scusa più il ritardo
AGENTE_MUTO = timedelta(hours=1)
SERVER_MUTO = timedelta(minutes=30)      # due giri: un riavvio del server non fa rumore
CORSE_LISTA = 50                         # GET /runs di FallBCK ne dà al massimo 50, senza parametri
ESITI_ROTTI = ("failed", "partial", "error", "canceled", "cancelled", "timed_out", "terminated")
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
    if acceso and not accesa(db):
        # Riaccendere non deve mandare lo storico del periodo in cui era spenta.
        for chiave in (_CHIAVE_VISTE, _CHIAVE_FERMI):
            if _riga(db, chiave):
                _scrivi(db, chiave, "", "json")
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
        "ultimo_battito": a.get("last_seen_at") or a.get("last_heartbeat") or a.get("last_seen"),
        "capacita": a.get("capabilities") or a.get("db_engines"),
    }


def job_json(j: dict) -> dict:
    db_cfg = j.get("db_config") or {}
    docker = j.get("docker_config") or {}
    return {
        "id": j.get("id"), "nome": j.get("name"), "tipo": j.get("job_type"),
        "agente_id": j.get("agent_id"), "target_id": j.get("target_id"),
        "orario": j.get("schedule_cron") or "", "acceso": bool(j.get("enabled")),
        "motore": db_cfg.get("engine"), "host": db_cfg.get("host"),
        "database": db_cfg.get("databases") or [],
        "cartelle": docker.get("host_paths") or [], "escludi": docker.get("exclude_containers") or [],
        "creato": j.get("created_at"), "aggiornato": j.get("updated_at"),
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


_PG_RESTORE = re.compile(r"^pg_restore --create --clean --if-exists --dbname=postgres (.*?)(\S+)$")


def comandi_di_prova(comandi: List[str]) -> List[str]:
    """Gli stessi dump PostgreSQL in un database nuovo `prova_<nome>`. I comandi di FallBCK usano
    --create --clean: cancellano e ricreano il database vero. Una riga di forma diversa non si
    riscrive: meglio nessun comando di prova che uno sbagliato."""
    out: List[str] = []
    for c in comandi:
        m = _PG_RESTORE.match(str(c).strip())
        if not m:
            continue
        nome = m.group(2).rsplit("/", 1)[-1].rsplit(".", 1)[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,50}", nome):
            continue
        out += [f"createdb prova_{nome}", f"pg_restore --dbname=prova_{nome} {m.group(1)}{m.group(2)}"]
    return out


async def corsa(db, rid: str) -> dict:
    r = await chiama(db, "GET", f"/runs/{rid}") or {}
    out = corsa_json(r)
    dettaglio = r.get("detail") or r.get("details") or {}
    man = dettaglio.get("manifest") if isinstance(dettaglio, dict) else None
    if isinstance(man, dict):
        out["file"] = [{"percorso": f.get("path"), "byte": f.get("size_bytes")} for f in man.get("files") or []]
        out["ripristino"] = (man.get("restore") or {}).get("commands") or []
        out["ripristino_prova"] = comandi_di_prova(out["ripristino"])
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


def corpo_modifica(attuale: dict, dati: Dict[str, Any]) -> dict:
    """PUT /jobs sostituisce il job intero: si parte da quello letto e si cambiano solo i campi
    dati, così restano gruppo PBS, etichette e opzioni che il prodotto non mostra."""
    corpo = json.loads(json.dumps(attuale))
    for k in ("last_run", "agent_name", "target_name"):
        corpo.pop(k, None)
    if dati.get("nome") is not None:
        nome = str(dati["nome"]).strip()
        if not nome:
            raise ValueError("Manca il nome del job")
        corpo["name"] = nome[:80]
    if dati.get("orario") is not None:
        corpo["schedule_cron"] = str(dati["orario"]).strip()
    if dati.get("acceso") is not None:
        corpo["enabled"] = bool(dati["acceso"])

    def pulita(x):
        return [str(v).strip() for v in x if str(v).strip()]
    if dati.get("database") is not None and corpo.get("job_type") == "database":
        corpo.setdefault("db_config", {})["databases"] = pulita(dati["database"])
    if corpo.get("job_type") == "docker":
        for campo, chiave in (("cartelle", "host_paths"), ("escludi", "exclude_containers")):
            if dati.get(campo) is not None:
                corpo["docker_config"] = corpo.get("docker_config") or {}
                corpo["docker_config"][chiave] = pulita(dati[campo])
    return corpo


async def modifica_job(db, job_id: str, dati: Dict[str, Any]) -> dict:
    attuale = await chiama(db, "GET", f"/jobs/{job_id}")
    if not isinstance(attuale, dict) or not attuale.get("id"):
        raise ErroreFallbck("FallBCK non ha restituito il job da modificare")
    return job_json(await chiama(db, "PUT", f"/jobs/{job_id}", corpo_modifica(attuale, dati)) or {})


# ------------------------------------------------------------------ backup fermi

def _utc(x) -> Optional[datetime]:
    """Data ISO di FallBCK in UTC senza fuso, come il resto del prodotto."""
    try:
        d = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


def _ora(d: datetime) -> str:
    from services.cron_tz import SCHEDULER_TZ  # noqa: PLC0415
    return d.replace(tzinfo=timezone.utc).astimezone(SCHEDULER_TZ).strftime("%d/%m/%Y %H:%M")


def slot_atteso(orario: str, adesso: datetime) -> Optional[datetime]:
    """L'ultimo momento (UTC) in cui il job doveva partire, passato da almeno MARGINE_FERMO.
    None se l'orario non si legge."""
    from services.cron_tz import prev_run_before  # noqa: PLC0415
    limite = adesso - MARGINE_FERMO
    testo = (orario or "").strip()
    if testo.startswith("@every"):
        pezzi = re.findall(r"(\d+(?:\.\d+)?)(h|m|s)", testo)
        secondi = sum(float(n) * {"h": 3600, "m": 60, "s": 1}[u] for n, u in pezzi)
        return limite - timedelta(seconds=secondi) if secondi else None
    try:
        return prev_run_before(testo, limite)
    except (ValueError, KeyError):
        logger.warning("FallBCK: orario «%s» non leggibile, il ritardo non si controlla", testo)
        return None


def job_fermo(job: dict, righe: List[dict], ultima_nota: Optional[str], adesso: datetime) -> Optional[dict]:
    """Il job doveva partire e non c'è una corsa? Torna {"slot", "ultima"} oppure None.
    Una corsa finita male conta come arrivata: ha già il suo avviso."""
    if not job.get("acceso") or not job.get("orario"):
        return None
    slot = slot_atteso(job["orario"], adesso)
    if slot is None:
        return None
    if any(d and d > slot for d in (_utc(job.get("creato")), _utc(job.get("aggiornato")))):
        return None                      # creato, riacceso o cambiato d'orario dopo: si aspetta il prossimo
    sue = [(str(r.get("stato") or "").lower(), _utc(r.get("inizio"))) for r in righe if r.get("job_id") == job.get("id")]
    if any(s in IN_CORSO and d and d > adesso - CORSA_APPESA for s, d in sue):
        return None
    finite = [d for s, d in sue if s not in IN_CORSO and d]
    nota = _utc(ultima_nota)
    ultima = max(finite + ([nota] if nota else []), default=None)
    if ultima and ultima >= slot:
        return None
    if ultima is None and len(righe) >= CORSE_LISTA:
        vecchia = min((d for d in (_utc(r.get("inizio")) for r in righe) if d), default=None)
        if vecchia and vecchia > slot:
            return None                  # l'elenco non arriva fin là: non si sa, non si grida
    return {"slot": slot, "ultima": ultima}


def _stato_fermi(db) -> dict:
    riga = _riga(db, _CHIAVE_FERMI)
    try:
        x = json.loads(riga.value) if riga and riga.value else {}
    except json.JSONDecodeError:
        x = {}
    return x if isinstance(x, dict) else {}


def _salva_fermi(db, st: dict) -> None:
    _scrivi(db, _CHIAVE_FERMI, json.dumps(st), "json", "Backup delle applicazioni fermi, già avvisati")


async def jobs_con_ritardo(db, adesso: datetime) -> List[dict]:
    """I job per la pagina, con «in ritardo» calcolato come per gli avvisi."""
    elenco, righe = await jobs(db), await corse(db, 200)
    ultime = _stato_fermi(db).get("ultime") or {}
    for j in elenco:
        j["in_ritardo"] = job_fermo(j, righe, ultime.get(j["id"]), adesso) is not None
    return elenco


async def _manda(titolo: str, dettagli: str) -> bool:
    from services.notification_service import avviso_partito, notification_service  # noqa: PLC0415
    esito = await notification_service.send_job_notification(
        job_name=titolo, status="failed", source="FallBCK", destination="PBS", details=dettagli,
        is_scheduled=True, notify_mode="always", job_type="backup", esito_registrato=True)
    return avviso_partito(esito, "Backup delle applicazioni fermi")


async def avvisa_server_muto(db, errore: str, adesso: datetime) -> int:
    """FallBCK non risponde: senza di lui non si sa se i backup girano. Un avviso per episodio."""
    st = _stato_fermi(db)
    da = _utc(st.get("muto_da"))
    if da is None:
        st["muto_da"] = adesso.isoformat()
        _salva_fermi(db, st)
        return 0
    if st.get("muto_avvisato") or adesso - da < SERVER_MUTO:
        return 0
    if not await _manda("FallBCK non risponde",
                        f"• {errore}\n• dal {_ora(da)}: non si sa se i backup delle applicazioni girano"):
        return 0
    st["muto_avvisato"] = True
    _salva_fermi(db, st)
    return 1


async def avvisa_fermi(db, righe: List[dict], elenco: List[dict], macchine: List[dict], adesso: datetime) -> int:
    """Job che non sono partiti e agenti spenti: un avviso per episodio, si riarma quando tornano."""
    st = _stato_fermi(db)
    prima = json.dumps(st, sort_keys=True)
    st.pop("muto_da", None)
    st.pop("muto_avvisato", None)
    vecchie = st.get("ultime") or {}
    ultime: Dict[str, str] = {}
    for j in elenco:
        date = [d for d in [_utc(vecchie.get(j["id"]))] + [
            _utc(r.get("inizio")) for r in righe
            if r.get("job_id") == j["id"] and str(r.get("stato") or "").lower() not in IN_CORSO] if d]
        if date:
            ultime[j["id"]] = max(date).isoformat()
    st["ultime"] = ultime

    nomi = {a["id"]: a.get("nome") or a["id"] for a in macchine}
    ora: Dict[str, str] = {}
    for j in elenco:
        f = job_fermo(j, righe, ultime.get(j["id"]), adesso)
        if f:
            quando = f"ultima corsa {_ora(f['ultima'])}" if f["ultima"] else "nessuna corsa conosciuta"
            ora[f"job:{j['id']}"] = (f"• {j['nome']} su {nomi.get(j['agente_id'], j['agente_id'])}: "
                                     f"atteso dal {_ora(f['slot'])}, non arrivato ({quando})")
    attesi = {j["agente_id"] for j in elenco if j.get("acceso") and j.get("orario")}
    for a in macchine:
        visto = _utc(a.get("ultimo_battito"))
        if a["id"] in attesi and visto and adesso - visto > AGENTE_MUTO:
            ora[f"agente:{a['id']}"] = f"• agente {nomi[a['id']]} spento o scollegato: ultimo contatto {_ora(visto)}"

    avvisati = {k: v for k, v in (st.get("avvisati") or {}).items() if k in ora}
    nuovi = [k for k in ora if k not in avvisati]
    mandati = 0
    if nuovi:
        titolo = ("FallBCK: un backup delle applicazioni è fermo" if len(nuovi) == 1
                  else f"FallBCK: {len(nuovi)} segnalazioni di backup fermi")
        if await _manda(titolo, "\n".join(ora[k] for k in nuovi[:20])):
            avvisati.update({k: adesso.isoformat() for k in nuovi})
            mandati = len(nuovi)
    st["avvisati"] = avvisati
    if json.dumps(st, sort_keys=True) != prima:
        _salva_fermi(db, st)
    return mandati


# ------------------------------------------------------------------ avvisi

def corse_da_avvisare(righe: List[dict], gia: Dict[str, str]) -> List[dict]:
    """Le corse finite male non ancora avvisate (una volta per corsa)."""
    return [r for r in righe if str(r.get("stato") or "").lower() in ESITI_ROTTI and r.get("id") not in gia]


async def controlla_e_avvisa(db, adesso: datetime) -> int:
    """Un giro: corse non riuscite, backup attesi e non arrivati, agenti spenti, server che non
    risponde. Torna quante segnalazioni sono partite."""
    try:
        righe, elenco, macchine = await corse(db, 200), await jobs(db), await agenti(db)
    except ErroreFallbck as e:
        logger.warning("Controllo di FallBCK: %s", e)
        return await avvisa_server_muto(db, str(e), adesso)
    return (await _avvisa_non_riuscite(db, righe, adesso)
            + await avvisa_fermi(db, righe, elenco, macchine, adesso))


async def _avvisa_non_riuscite(db, righe: List[dict], adesso: datetime) -> int:
    from services.notification_service import avviso_partito, notification_service  # noqa: PLC0415
    riga = _riga(db, _CHIAVE_VISTE)
    try:
        gia = json.loads(riga.value) if riga and riga.value else {}
    except json.JSONDecodeError:
        gia = {}
    if riga is None or not riga.value:
        # Primo giro: si segnano le vecchie senza avvisare, altrimenti l'accensione manda lo storico.
        # Quelle ancora in corso no: se poi falliscono vanno avvisate.
        gia = {r["id"]: adesso.isoformat() for r in righe
               if r.get("id") and str(r.get("stato") or "").lower() not in IN_CORSO}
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
