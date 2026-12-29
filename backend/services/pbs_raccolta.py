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

# «reader» è una sessione di lettura (ripristino, sfoglia): su pbs-1 il 09/12 ne finivano in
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


_VM = re.compile(r"(?:^|:)(vm|ct)/(\d+)")


def vm_del_task(worker_id: Optional[str]) -> Optional[int]:
    """L'id della VM (o del container) di cui parla il task: «Synology:vm/422/…» → 422."""
    m = _VM.search(worker_id or "")
    return int(m.group(2)) if m else None


def nomi_vm(db) -> Dict[int, str]:
    """id → nome, dalla cache delle VM dei nodi (Riccardo, 09/12: mai il solo id)."""
    from database import VirtualMachine  # noqa: PLC0415
    return {vmid: nome for vmid, nome in db.query(VirtualMachine.vmid, VirtualMachine.name).all() if nome}


def oggetto_con_nome(worker_id: Optional[str], nomi: Optional[Dict[int, str]]) -> str:
    """«vm/422 (app-1)»: l'oggetto del task col nome della VM accanto, se lo si conosce."""
    testo = worker_id or ""
    vmid = vm_del_task(testo)
    nome = (nomi or {}).get(vmid) if vmid is not None else None
    return f"{testo} ({nome})" if nome else testo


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


MOTIVO_TASK_NON_LETTI = "il PBS non ha dato l'elenco dei task"


def lettura_task(db, node_id: int) -> Dict[str, Any]:
    """{'ok': ora dell'ultimo elenco dei task letto, 'errore': perché l'ultimo giro non l'ha avuto}.

    Vuoto se non è mai stato segnato (installazioni aggiornate, prima del loro primo giro). Sta nel
    database e non in `_ultimo_giro`, perché dopo un riavvio la risposta deve restare la stessa.
    """
    from database import SystemConfig  # noqa: PLC0415
    riga = db.query(SystemConfig).filter(SystemConfig.key == f"pbs_task_letti_{node_id}").first()
    try:
        return json.loads(riga.value) if riga and riga.value else {}
    except json.JSONDecodeError:
        return {}


def _segna_lettura_task(db, node_id: int, letti: bool, adesso: datetime) -> None:
    from database import SystemConfig  # noqa: PLC0415
    prima = lettura_task(db, node_id)
    chiave = f"pbs_task_letti_{node_id}"
    riga = db.query(SystemConfig).filter(SystemConfig.key == chiave).first()
    if riga is None:
        riga = SystemConfig(key=chiave, category="pbs", value_type="json",
                            description="Ultima lettura dell'elenco dei task di un nodo PBS")
        db.add(riga)
    riga.value = json.dumps({"ok": adesso.isoformat() if letti else prima.get("ok"),
                             "errore": None if letti else MOTIVO_TASK_NON_LETTI})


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


def manda_esiti(node, finiti: List[Any], nomi: Optional[Dict[int, str]] = None) -> int:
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
                    job_name=f"PBS {node.name}: {t.worker_type} {oggetto_con_nome(t.worker_id, nomi)}".strip(),
                    vm_id=vm_del_task(t.worker_id), vm_name=(nomi or {}).get(vm_del_task(t.worker_id)),
                    status=t.esito, job_type=f"pbs-{t.worker_type}", job_id=t.id,
                    duration=durata, ended_at=t.ended_at, source=node.name,
                    destination=t.datastore, error=errore, is_scheduled=True):
                mandati += 1
        t.inviato = True
    return mandati


SOGLIA_SPAZIO_PERC = 85      # datastore «quasi pieno»
GIORNI_AL_PIENO = 60         # riempimento stimato entro questi giorni
GC_FERMA_GIORNI = 3          # garbage collection non finita da più di questi giorni
MUTO_DOPO = timedelta(hours=1)  # una lettura saltata è un singhiozzo: si avvisa dopo un'ora senza dati
RIPETI_AVVISO_S = {"spazio": 7 * 86400, "pieno": 7 * 86400, "gc": 86400, "muto": 86400}
_CHIAVE_AVVISI = "pbs_avvisi_inviati"


def scrivi_nel_registro(node, finiti: List[Any], nomi: Optional[Dict[int, str]] = None) -> None:
    """Una riga per task finito nel registro dell'app: col syslog remoto acceso arriva a Wazuh.

    Riusciti a INFO, avvisi a WARNING, falliti a ERROR con le ultime righe del log del PBS.
    """
    for t in finiti:
        if not _da_mandare(t):
            continue
        durata = int((t.ended_at - t.started_at).total_seconds()) if t.ended_at else 0
        testa = f"PBS {node.name}: task {t.worker_type} {oggetto_con_nome(t.worker_id, nomi)} — {t.status} ({durata} s)"
        if t.esito == "success":
            logger.info(testa)
        else:
            coda = " | ".join((t.log_coda or "").splitlines()[-8:])[:1200]
            (logger.error if t.esito == "failed" else logger.warning)(f"{testa}{' — log: ' + coda if coda else ''}")


def avvisi_di_stato(db, node, adesso: datetime) -> List[Tuple[str, str, str, str]]:
    """(chiave, tipo, datastore, frase) per spazio, riempimento stimato e garbage collection."""
    from database import PBSDatastoreStato  # noqa: PLC0415

    out = []
    for d in db.query(PBSDatastoreStato).filter_by(node_id=node.id).all():
        if d.total and d.used is not None and d.used * 100 / d.total >= SOGLIA_SPAZIO_PERC:
            out.append((f"spazio:{node.id}:{d.datastore}", "spazio", d.datastore,
                        f"datastore {d.datastore} pieno al {d.used * 100 / d.total:.0f}% "
                        f"(liberi {d.avail / 1024 ** 4:.1f} TiB)"))
        if d.stima_pieno and adesso <= d.stima_pieno <= adesso + timedelta(days=GIORNI_AL_PIENO):
            out.append((f"pieno:{node.id}:{d.datastore}", "pieno", d.datastore,
                        f"datastore {d.datastore}: riempimento stimato il {d.stima_pieno:%d/%m/%Y}"))
        if d.gc_schedule and d.gc_ultima_fine and d.gc_ultima_fine < adesso - timedelta(days=GC_FERMA_GIORNI):
            out.append((f"gc:{node.id}:{d.datastore}", "gc", d.datastore,
                        f"datastore {d.datastore}: l'ultima garbage collection è finita il "
                        f"{d.gc_ultima_fine:%d/%m/%Y} (pianificata: {d.gc_schedule})"))
    return out


async def manda_avvisi(db, node, finiti: List[Any], adesso: datetime,
                       nomi: Optional[Dict[int, str]] = None) -> int:
    """Avvisi sui canali di notifica del prodotto. Torna quanti ne sono partiti.

    I task non riusciti di un giro vanno in un messaggio solo; gli avvisi di stato si ripetono
    non prima di `RIPETI_AVVISO_S`. L'esito al collettore è già partito: qui non si rimanda.
    """
    from database import SystemConfig  # noqa: PLC0415
    from services.notification_service import avviso_partito, notification_service  # noqa: PLC0415

    partiti = 0
    rotti = [t for t in finiti if t.esito in ("warning", "failed") and _da_mandare(t)]
    if rotti:
        falliti = sum(1 for t in rotti if t.esito == "failed")
        righe = []
        for t in rotti[:20]:
            righe.append(f"• {t.worker_type} {oggetto_con_nome(t.worker_id, nomi)} — {t.status}")
            if t.log_coda:
                righe.extend("    " + r for r in t.log_coda.splitlines()[-5:])
        if len(rotti) > 20:
            righe.append(f"… e altri {len(rotti) - 20}")
        r = await notification_service.send_job_notification(
            job_name=f"PBS {node.name}: {len(rotti)} task non riusciti" if len(rotti) > 1
            else f"PBS {node.name}: {rotti[0].worker_type} {oggetto_con_nome(rotti[0].worker_id, nomi)} non riuscito",
            status="failed" if falliti else "warning", source=node.name,
            destination=", ".join(sorted({t.datastore for t in rotti if t.datastore})) or "—",
            details="\n".join(righe), is_scheduled=True, notify_mode="always", job_type="backup",
            esito_registrato=True)
        partiti += 1 if avviso_partito(r, "Task PBS non riusciti") else 0

    stato = avvisi_di_stato(db, node, adesso)
    riga = db.query(SystemConfig).filter(SystemConfig.key == _CHIAVE_AVVISI).first()
    try:
        inviati = json.loads(riga.value) if riga and riga.value else {}
    except json.JSONDecodeError:
        inviati = {}
    nuovi = []
    for chiave, tipo, _ds, frase in stato:
        try:
            ultimo = datetime.fromisoformat(inviati[chiave]) if chiave in inviati else None
        except ValueError:
            ultimo = None
        if ultimo is None or (adesso - ultimo).total_seconds() >= RIPETI_AVVISO_S[tipo]:
            nuovi.append((chiave, frase))
    if nuovi:
        r = await notification_service.send_job_notification(
            job_name=f"PBS {node.name}: {nuovi[0][1]}" if len(nuovi) == 1 else f"PBS {node.name}: {len(nuovi)} avvisi sui datastore",
            status="warning", source=node.name, destination="—",
            details="\n".join("• " + f for _, f in nuovi), is_scheduled=True, notify_mode="always",
            job_type="backup", esito_registrato=True)
        if avviso_partito(r, "Avvisi sui datastore PBS"):
            partiti += 1
            for chiave, _ in nuovi:
                inviati[chiave] = adesso.isoformat()
    # Un avviso rientrato si dimentica: se torna, riparte subito.
    vive = {c for c, *_ in stato}
    inviati = {c: v for c, v in inviati.items() if c in vive or not c.split(":")[1:2] == [str(node.id)]}
    if riga is None:
        riga = SystemConfig(key=_CHIAVE_AVVISI, category="pbs", value_type="json",
                            description="Avvisi di stato dei PBS già mandati (chiave → quando)")
        db.add(riga)
    riga.value = json.dumps(inviati)
    return partiti


async def avvisa_muto(db, node, motivo: str, adesso: datetime) -> bool:
    """Avviso per un PBS che non si riesce a leggere, al massimo uno al giorno. Torna se è partito.

    Il segno sta con gli altri avvisi di stato (`_CHIAVE_AVVISI`): alla prima lettura riuscita lo
    toglie `manda_avvisi`, così un nuovo guasto avvisa subito.
    """
    from database import PBSDatastoreStato, SystemConfig  # noqa: PLC0415
    from services.notification_service import avviso_partito, notification_service  # noqa: PLC0415
    from sqlalchemy import func  # noqa: PLC0415

    ultima = db.query(func.max(PBSDatastoreStato.aggiornato)).filter(PBSDatastoreStato.node_id == node.id).scalar()
    # «Non in linea» arriva già dopo più giri muti; per una lettura fallita si aspetta.
    if node.is_online and ultima and adesso - ultima < MUTO_DOPO:
        return False
    chiave = f"muto:{node.id}"
    riga = db.query(SystemConfig).filter(SystemConfig.key == _CHIAVE_AVVISI).first()
    try:
        inviati = json.loads(riga.value) if riga and riga.value else {}
        prima = datetime.fromisoformat(inviati[chiave]) if chiave in inviati else None
    except ValueError:
        inviati, prima = {}, None
    if prima and (adesso - prima).total_seconds() < RIPETI_AVVISO_S["muto"]:
        return False
    da = f"ultima lettura riuscita il {ultima:%d/%m/%Y alle %H:%M} UTC" if ultima else "non è mai stato letto"
    r = await notification_service.send_job_notification(
        job_name=f"PBS {node.name} non raggiungibile", status="failed", source=node.name, destination="—",
        details=f"{motivo}; {da}. Spazi, verifiche e sincronizzazioni di questo PBS non si conoscono.",
        is_scheduled=True, notify_mode="always", job_type="backup", esito_registrato=True)
    if not avviso_partito(r, "PBS non raggiungibile"):
        return False
    inviati[chiave] = adesso.isoformat()
    if riga is None:
        riga = SystemConfig(key=_CHIAVE_AVVISI, category="pbs", value_type="json",
                            description="Avvisi di stato dei PBS già mandati (chiave → quando)")
        db.add(riga)
    riga.value = json.dumps(inviati)
    db.commit()
    return True


async def raccogli_nodo(db, node, adesso: Optional[datetime] = None) -> Dict[str, Any]:
    """Un giro su un nodo PBS. Solleva se il PBS non risponde o risponde male.

    Se manca solo l'elenco dei task il giro salva gli spazi e torna `incompleto` col motivo.
    """
    from database import PBSTask  # noqa: PLC0415
    from sqlalchemy import func  # noqa: PLC0415

    adesso = adesso or datetime.utcnow()
    ultimo = db.query(func.max(PBSTask.started_at)).filter(PBSTask.node_id == node.id).scalar()
    # «Primo giro» = nodo mai letto. Un PBS nuovo, senza task, al secondo giro non lo è più:
    # i suoi primi backup devono arrivare al collettore.
    from database import PBSDatastoreStato  # noqa: PLC0415
    mai_letto = db.query(PBSDatastoreStato).filter_by(node_id=node.id).count() == 0
    # Se finora i task non si sono mai potuti leggere, il primo elenco che arriva è l'archivio.
    segno = lettura_task(db, node.id)
    primo_giro = ultimo is None and (mai_letto or bool(segno and not segno.get("ok")))
    da = (adesso - timedelta(days=PRIMO_GIRO_GIORNI)) if ultimo is None else (ultimo - timedelta(seconds=RILETTURA_S))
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

    # Prima si legge tutto dal PBS, poi si scrive: `salva_stato` apre la scrittura su SQLite
    # (le DELETE partono subito) e un `await` prima del commit teneva fermo il database per
    # tutti. In un'installazione il 26/12/2026 una copia di file è fallita così («database is locked»).
    # `salva_task` mette solo oggetti in sessione (autoflush spento): non apre scritture.
    # `null` = il PBS non ha risposto per i task: non è una lista vuota.
    task_letti = isinstance(dati.get("tasks"), list)
    tasks = dati["tasks"] if task_letti else []
    if not task_letti:
        logger.warning(f"PBS {node.name}: giro incompleto, {MOTIVO_TASK_NON_LETTI}")
    with db.no_autoflush:
        nuovi, finiti = salva_task(db, node, tasks, primo_giro)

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
    n_ds = salva_stato(db, node, dati, conteggi, adesso)
    _segna_lettura_task(db, node.id, task_letti, adesso)
    db.flush()  # gli esiti portano l'id del task
    nomi = nomi_vm(db) if finiti else {}
    mandati = manda_esiti(node, finiti, nomi)
    scrivi_nel_registro(node, finiti, nomi)
    db.commit()  # prima degli avvisi: mandare la posta può durare
    avvisi = 0
    try:
        avvisi = await manda_avvisi(db, node, finiti, adesso, nomi)
    except Exception as e:  # noqa: BLE001 - un avviso non partito non butta via il giro
        logger.warning(f"PBS {node.name}: avvisi non mandati: {e}")

    db.query(PBSTask).filter(PBSTask.node_id == node.id,
                             PBSTask.started_at < adesso - timedelta(days=TASK_GIORNI)).delete()
    from database import PBSDatastoreStorico  # noqa: PLC0415
    limite = (adesso - timedelta(days=STORICO_GIORNI)).strftime("%Y-%m-%d")
    db.query(PBSDatastoreStorico).filter(PBSDatastoreStorico.node_id == node.id,
                                         PBSDatastoreStorico.giorno < limite).delete()
    db.commit()
    return {"datastore": n_ds, "incompleto": None if task_letti else MOTIVO_TASK_NON_LETTI,
            "task_letti": len(tasks) if task_letti else None, "task_nuovi": nuovi,
            "task_finiti": len(finiti), "esiti_mandati": mandati, "avvisi": avvisi, "primo_giro": primo_giro}


async def _prova_avviso_muto(db, node, motivo: str) -> None:
    """Un avviso non partito non ferma la raccolta dagli altri PBS."""
    try:
        await avvisa_muto(db, node, motivo, datetime.utcnow())
    except Exception as e:  # noqa: BLE001
        db.rollback()
        logger.warning(f"PBS {node.name}: avviso di PBS non raggiungibile non mandato: {e}")


_ultimo_giro: Dict[str, Any] = {"quando": None, "nodi": {}}


async def raccogli_tutti(db) -> Dict[str, Any]:
    """Tutti i nodi PBS attivi e in linea. Un nodo che non risponde non ferma gli altri."""
    from database import Node  # noqa: PLC0415

    esiti: Dict[str, Any] = {}
    nodi = db.query(Node).filter(Node.node_type == "pbs", Node.is_active == True).all()  # noqa: E712
    for node in nodi:
        if not node.is_online and (node.hostname or "").strip().lower() not in LOCALI:
            esiti[node.name] = {"errore": "nodo non in linea"}
            await _prova_avviso_muto(db, node, "il nodo non è in linea")
            continue
        try:
            esiti[node.name] = await raccogli_nodo(db, node)
        except Exception as e:  # noqa: BLE001
            db.rollback()
            logger.warning(f"Raccolta dal PBS {node.name} non riuscita: {e}")
            esiti[node.name] = {"errore": str(e)[:300]}
            await _prova_avviso_muto(db, node, str(e)[:300])
    _ultimo_giro["quando"] = datetime.utcnow().isoformat() + "Z"
    _ultimo_giro["nodi"] = esiti
    return esiti


def ultimo_giro() -> Dict[str, Any]:
    return dict(_ultimo_giro)
