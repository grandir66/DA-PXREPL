"""Lettura dal PBS di job, task e spazi dei datastore, tenuti in cache nel database.

Riccardo, 09/12/2026: «poter vedere i JOB, gli esiti dei job … tenere i dati in cache …
leggendo anche i log e instradandoli al nostro collettore centrale … vedere gli spazi degli
storage dei backup, info su spazi e deduplica, storici».

Si usa l'accesso che il prodotto ha già (ssh sul nodo PBS): sul PBS l'API risponde in locale
con `proxmox-backup-debug api get`, quindi non serve nessun gettone. Se il nodo è la macchina
stessa (`localhost`: installazioni di solo backup, col prodotto sul PBS) i comandi girano in
locale, senza ssh. Sola lettura: da qui non parte nessun job del PBS.

Nasce spenta (`pbs_raccolta_enabled`). I comandi sono stringhe fisse; le sole parti variabili
sono un intero, i nomi dei datastore (controllati e citati) e l'UPID di un task (citato).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shlex
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from services import argomenti_sicuri

logger = logging.getLogger(__name__)

LOCALI = {"localhost", "127.0.0.1", "::1"}
PRIMO_GIRO_GIORNI = 7        # al primo giro si prende una settimana di task, non tutto l'archivio
RILETTURA_S = 86400          # a ogni giro si rilegge un giorno indietro: i task in corso finiscono
MAX_TASK = 5000
TASK_GIORNI = 90             # quanto restano i task in cache
STORICO_GIORNI = 730         # quanto restano i campioni giornalieri
MAX_LOG_PER_GIRO = 10        # log di task non riusciti letti a ogni giro
RIGHE_LOG = 30
INTERVALLO_S = 900           # un giro ogni quarto d'ora
# Esiti riusciti che vanno al collettore: uno per lavoro, non uno per VM (prune e verify dei
# singoli gruppi sono centinaia al giorno e stanno già dentro il job che li lancia).
TIPI_RIUSCITI_AL_COLLETTORE = {"backup", "verificationjob", "prunejob", "garbage_collection", "syncjob"}

# «reader» è una sessione di lettura (ripristino, sfoglia): su PBS-DA il 09/12 ne finivano in
# «connection error» una cinquantina al giorno, perché il client chiude. In cache restano,
# al collettore non vanno e il loro log non si legge.
TIPI_MAI_AL_COLLETTORE = {"reader"}

_UPID = re.compile(r"^UPID:[\x21-\x7e]{10,480}$")

_G = 'g(){ o=$("$@" --output-format json 2>/dev/null) && [ -n "$o" ] && printf %s "$o" || printf null; }; '


def comando_stato(da_epoch: int) -> str:
    """Un comando solo per giro: restituisce un oggetto JSON con tutto."""
    da = int(da_epoch)
    pezzi = [
        ("usage", "proxmox-backup-debug api get /status/datastore-usage"),
        ("gc", "proxmox-backup-debug api get /admin/gc"),
        ("sync", "proxmox-backup-manager sync-job list"),
        ("verify", "proxmox-backup-manager verify-job list"),
        ("prune", "proxmox-backup-manager prune-job list"),
        ("tasks", f"proxmox-backup-debug api get /nodes/localhost/tasks --limit {MAX_TASK} --since {da}"),
    ]
    corpo = "; ".join(f"printf '%s' '{',' if i else ''}\"{k}\":'; g {c}" for i, (k, c) in enumerate(pezzi))
    return f"{_G}printf '{{'; {corpo}; printf '}}'"


def comando_conteggi(datastore: List[str]) -> str:
    nomi = [shlex.quote(argomenti_sicuri.id_storage(d)) for d in datastore]
    corpo = "; ".join(
        f"printf '%s' '{',' if i else ''}\"'{n}'\":'; g proxmox-backup-debug api get /admin/datastore/{n}/status --verbose 1"
        for i, n in enumerate(nomi))
    return f"{_G}printf '{{'; {corpo}; printf '}}'"


def comando_log(upid: str) -> str:
    if not _UPID.match(upid or ""):
        raise ValueError("UPID non valido")
    return f"proxmox-backup-manager task log {shlex.quote(upid)} 2>&1 | tail -n {RIGHE_LOG}"


def esito_task(task: Dict[str, Any]) -> str:
    if not task.get("endtime"):
        return "running"
    stato = str(task.get("status") or "")
    if stato == "OK":
        return "success"
    if stato.upper().startswith("WARNINGS"):
        return "warning"
    return "failed"


def datastore_del_task(task: Dict[str, Any]) -> Optional[str]:
    """`worker_id` comincia col datastore: «Synology:vm/422», «Synology::vm/423», «Synology»."""
    wid = str(task.get("worker_id") or "")
    testa = wid.split(":", 1)[0]
    return testa or None


def _data(epoch: Any) -> Optional[datetime]:
    try:
        return datetime.utcfromtimestamp(int(epoch)) if epoch else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def deduplica(gc: Optional[Dict[str, Any]]) -> Optional[str]:
    gc = gc or {}
    disco, dati = gc.get("disk-bytes") or 0, gc.get("index-data-bytes") or 0
    return f"{dati / disco:.2f}" if disco > 0 and dati > 0 else None


async def _esegui(node, comando: str, timeout: int = 90) -> Tuple[bool, str, str]:
    """(riuscito, stdout, errore). In locale se il nodo è questa macchina, altrimenti ssh."""
    if (node.hostname or "").strip().lower() in LOCALI:
        proc = await asyncio.create_subprocess_exec(
            "/bin/sh", "-c", comando, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            return False, "", "tempo scaduto"
        return proc.returncode == 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")[:300]
    from services.ssh_service import ssh_service  # noqa: PLC0415
    r = await ssh_service.execute(
        hostname=node.hostname, command=comando, port=node.ssh_port or 22,
        username=node.ssh_user or "root", key_path=node.ssh_key_path, timeout=timeout)
    return bool(r.success), r.stdout or "", (getattr(r, "stderr", "") or "")[:300]


def accesa(db) -> bool:
    from database import SystemConfig  # noqa: PLC0415
    riga = db.query(SystemConfig).filter(SystemConfig.key == "pbs_raccolta_enabled").first()
    return bool(riga and str(riga.value).lower() == "true")


def imposta(db, acceso: bool) -> None:
    from database import SystemConfig  # noqa: PLC0415
    riga = db.query(SystemConfig).filter(SystemConfig.key == "pbs_raccolta_enabled").first()
    if not riga:
        riga = SystemConfig(key="pbs_raccolta_enabled", value_type="bool", category="pbs",
                            description="Lettura periodica di job, task e spazi dai nodi PBS")
        db.add(riga)
    riga.value = "true" if acceso else "false"
    db.commit()


def salva_stato(db, node, dati: Dict[str, Any], conteggi: Dict[str, Any], adesso: datetime) -> int:
    """Scrive datastore, storico e job pianificati. Torna il numero di datastore."""
    from database import PBSDatastoreStato, PBSDatastoreStorico, PBSJobPianificato  # noqa: PLC0415

    gc_per_store = {g.get("store"): g for g in (dati.get("gc") or []) if isinstance(g, dict)}
    visti = 0
    for u in dati.get("usage") or []:
        nome = u.get("store")
        if not nome:
            continue
        visti += 1
        gc = gc_per_store.get(nome) or {}
        gcs = u.get("gc-status") or gc
        conta = ((conteggi.get(nome) or {}).get("counts")) or {}
        gruppi = sum((v or {}).get("groups", 0) for v in conta.values()) if conta else None
        snap = sum((v or {}).get("snapshots", 0) for v in conta.values()) if conta else None
        riga = db.query(PBSDatastoreStato).filter_by(node_id=node.id, datastore=nome).first()
        if not riga:
            riga = PBSDatastoreStato(node_id=node.id, datastore=nome)
            db.add(riga)
        riga.total, riga.used, riga.avail = u.get("total"), u.get("used"), u.get("avail")
        riga.dedup = deduplica(gcs)
        riga.disk_bytes, riga.index_data_bytes = gcs.get("disk-bytes"), gcs.get("index-data-bytes")
        riga.pending_bytes = gcs.get("pending-bytes")
        if gruppi is not None:
            riga.gruppi, riga.snapshot = gruppi, snap
        riga.stima_pieno = _data(u.get("estimated-full-date"))
        riga.gc_schedule = gc.get("schedule")
        riga.gc_ultima_fine = _data(gc.get("last-run-endtime"))
        riga.gc_ultimo_stato = (str(gc.get("last-run-state"))[:500] if gc.get("last-run-state") else None)
        riga.gc_durata_s = gc.get("duration")
        riga.gc_prossima = _data(gc.get("next-run"))
        riga.aggiornato = adesso

        giorno = adesso.strftime("%Y-%m-%d")
        st = db.query(PBSDatastoreStorico).filter_by(node_id=node.id, datastore=nome, giorno=giorno).first()
        if not st:
            st = PBSDatastoreStorico(node_id=node.id, datastore=nome, giorno=giorno)
            db.add(st)
        st.total, st.used, st.avail, st.dedup = riga.total, riga.used, riga.avail, riga.dedup
        st.snapshot = riga.snapshot

    # I job pianificati si riscrivono solo se il PBS ha risposto per quel tipo: una lista non
    # letta (None) non è una lista vuota, e non cancella quello che c'era.
    for tipo in ("sync", "verify", "prune"):
        lista = dati.get(tipo)
        if not isinstance(lista, list):
            continue
        db.query(PBSJobPianificato).filter_by(node_id=node.id, tipo=tipo).delete()
        for j in lista:
            db.add(PBSJobPianificato(
                node_id=node.id, tipo=tipo, job_id=str(j.get("id") or "")[:200],
                datastore=j.get("store"), schedule=j.get("schedule"), config=j, aggiornato=adesso))
    return visti


def salva_task(db, node, tasks: List[Dict[str, Any]], primo_giro: bool) -> Tuple[int, List[Any]]:
    """Inserisce o aggiorna per UPID. Torna (nuovi, task appena finiti da passare al collettore)."""
    from database import PBSTask  # noqa: PLC0415

    upid = [t.get("upid") for t in tasks if t.get("upid")]
    gia = {}
    for i in range(0, len(upid), 500):
        for r in db.query(PBSTask).filter(PBSTask.upid.in_(upid[i:i + 500])).all():
            gia[r.upid] = r
    nuovi, finiti = 0, []
    for t in tasks:
        u = t.get("upid")
        inizio = _data(t.get("starttime"))
        if not u or not inizio or len(u) > 500:
            continue
        esito = esito_task(t)
        riga = gia.get(u)
        if riga is None:
            riga = PBSTask(node_id=node.id, upid=u, worker_type=str(t.get("worker_type") or "")[:50],
                           worker_id=(str(t.get("worker_id"))[:500] if t.get("worker_id") else None),
                           datastore=datastore_del_task(t), utente=(str(t.get("user") or "")[:100] or None),
                           started_at=inizio, inviato=False)
            db.add(riga)
            gia[u] = riga
            nuovi += 1
        elif riga.esito != "running":
            continue  # già chiuso: non cambia più
        riga.ended_at = _data(t.get("endtime"))
        riga.status = (str(t.get("status"))[:500] if t.get("status") else None)
        riga.esito = esito
        if esito != "running":
            # Al primo giro l'archivio non si rovescia sul collettore: si segna come già passato.
            if primo_giro:
                riga.inviato = True
            else:
                finiti.append(riga)
    return nuovi, finiti


def _da_mandare(task) -> bool:
    if task.worker_type in TIPI_MAI_AL_COLLETTORE:
        return False
    return task.esito in ("warning", "failed") or task.worker_type in TIPI_RIUSCITI_AL_COLLETTORE


def manda_esiti(node, finiti: List[Any]) -> int:
    """Passa gli esiti al collettore dei backup (stesso canale e formato della 3.29.0)."""
    from services import esiti_syslog  # noqa: PLC0415

    mandati = 0
    for t in finiti:
        if t.inviato:
            continue
        if _da_mandare(t):
            durata = int((t.ended_at - t.started_at).total_seconds()) if t.ended_at else None
            errore = None
            if t.esito != "success":
                errore = (t.status or "") + (("\n" + t.log_coda) if t.log_coda else "")
            if esiti_syslog.registra(
                    job_name=f"PBS {node.name}: {t.worker_type} {t.worker_id or ''}".strip(),
                    status=t.esito, job_type=f"pbs-{t.worker_type}", job_id=t.id,
                    duration=durata, ended_at=t.ended_at, source=node.name,
                    destination=t.datastore, error=errore, is_scheduled=True):
                mandati += 1
        t.inviato = True
    return mandati


async def raccogli_nodo(db, node, adesso: Optional[datetime] = None) -> Dict[str, Any]:
    """Un giro su un nodo PBS. Solleva se il PBS non risponde o risponde male."""
    from database import PBSTask  # noqa: PLC0415
    from sqlalchemy import func  # noqa: PLC0415

    adesso = adesso or datetime.utcnow()
    ultimo = db.query(func.max(PBSTask.started_at)).filter(PBSTask.node_id == node.id).scalar()
    primo_giro = ultimo is None
    da = (adesso - timedelta(days=PRIMO_GIRO_GIORNI)) if primo_giro else (ultimo - timedelta(seconds=RILETTURA_S))
    da_epoch = int((da - datetime(1970, 1, 1)).total_seconds())

    ok, out, err = await _esegui(node, comando_stato(da_epoch))
    if not ok:
        raise RuntimeError(f"il PBS non ha risposto: {err or 'nessun dettaglio'}")
    try:
        dati = json.loads(out)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"risposta del PBS non leggibile: {e}") from e
    if not isinstance(dati.get("usage"), list):
        raise RuntimeError("il PBS non ha dato lo stato dei datastore")

    conteggi: Dict[str, Any] = {}
    nomi = []
    for u in dati["usage"]:
        try:
            nomi.append(argomenti_sicuri.id_storage(u.get("store")))
        except Exception:  # noqa: BLE001 - un nome strano resta senza conteggi, non ferma il giro
            logger.warning(f"PBS {node.name}: nome di datastore non ammesso, conteggi saltati")
    if nomi:
        ok2, out2, _ = await _esegui(node, comando_conteggi(nomi))
        if ok2:
            try:
                conteggi = json.loads(out2)
            except json.JSONDecodeError:
                logger.warning(f"PBS {node.name}: conteggi degli snapshot non leggibili")

    n_ds = salva_stato(db, node, dati, conteggi, adesso)
    tasks = dati.get("tasks") if isinstance(dati.get("tasks"), list) else []
    nuovi, finiti = salva_task(db, node, tasks, primo_giro)
    db.flush()

    letti = 0
    for t in finiti:
        if t.esito == "success" or letti >= MAX_LOG_PER_GIRO or not _da_mandare(t):
            continue
        try:
            okl, outl, _ = await _esegui(node, comando_log(t.upid), timeout=30)
            if okl and outl.strip():
                t.log_coda = outl.strip()[-4000:]
            letti += 1
        except Exception as e:  # noqa: BLE001 - il log è un di più
            logger.warning(f"PBS {node.name}: log del task non letto: {e}")
    mandati = manda_esiti(node, finiti)

    db.query(PBSTask).filter(PBSTask.node_id == node.id,
                             PBSTask.started_at < adesso - timedelta(days=TASK_GIORNI)).delete()
    from database import PBSDatastoreStorico  # noqa: PLC0415
    limite = (adesso - timedelta(days=STORICO_GIORNI)).strftime("%Y-%m-%d")
    db.query(PBSDatastoreStorico).filter(PBSDatastoreStorico.node_id == node.id,
                                         PBSDatastoreStorico.giorno < limite).delete()
    db.commit()
    return {"datastore": n_ds, "task_letti": len(tasks), "task_nuovi": nuovi,
            "task_finiti": len(finiti), "esiti_mandati": mandati, "primo_giro": primo_giro}


_ultimo_giro: Dict[str, Any] = {"quando": None, "nodi": {}}


async def raccogli_tutti(db) -> Dict[str, Any]:
    """Tutti i nodi PBS attivi e in linea. Un nodo che non risponde non ferma gli altri."""
    from database import Node  # noqa: PLC0415

    esiti: Dict[str, Any] = {}
    nodi = db.query(Node).filter(Node.node_type == "pbs", Node.is_active == True).all()  # noqa: E712
    for node in nodi:
        if not node.is_online and (node.hostname or "").strip().lower() not in LOCALI:
            esiti[node.name] = {"errore": "nodo non in linea"}
            continue
        try:
            esiti[node.name] = await raccogli_nodo(db, node)
        except Exception as e:  # noqa: BLE001
            db.rollback()
            logger.warning(f"Raccolta dal PBS {node.name} non riuscita: {e}")
            esiti[node.name] = {"errore": str(e)[:300]}
    _ultimo_giro["quando"] = datetime.utcnow().isoformat() + "Z"
    _ultimo_giro["nodi"] = esiti
    return esiti


def ultimo_giro() -> Dict[str, Any]:
    return dict(_ultimo_giro)
