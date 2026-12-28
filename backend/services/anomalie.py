"""Anomalie delle destinazioni (datastore PBS, pool, storage, NAS, bucket) e degli host collegati.

Riccardo, 29/12/2026: «funzioni che indicano le anomalie dei repository di destinazione e degli
host proxmox collegati». Quasi tutto viene da dati che il prodotto ha già: stato dei nodi, storage
in cache, raccolta dai PBS, ultime copie dei file. Solo pool ZFS, servizi e orologio si leggono
dall'host, con un comando solo (`lettura_host.py`). Sola lettura: da qui non si ripara niente.

Ogni controllo dà una voce con uno di quattro esiti: `critico`, `avviso`, `non_letto`, `ok`.
Un dato che manca o è vecchio è `non_letto`: non finisce mai fra quelli a posto. Le frasi le
compone il frontend dal `codice` e dai `dati`, nelle due lingue.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from database import (FileReplicationJob, Node, PBSDatastoreStato, PBSJobPianificato, PBSTask)
from services import lettura_host, pbs_raccolta
from services.nas_sync.models import NasSyncJob
from services.replication_health_service import check_job_overdue

# --- Soglie, tutte qui. «Quasi pieno» è la stessa degli avvisi sui PBS già mandati per posta.
PIENO_AVVISO = pbs_raccolta.SOGLIA_SPAZIO_PERC
PIENO_CRITICO = 95
OROLOGIO_AVVISO_S = 60
OROLOGIO_CRITICO_S = 300        # oltre cinque minuti Proxmox rifiuta i biglietti di accesso
DATI_VECCHI = timedelta(hours=2)  # nodi, storage e PBS si rileggono ogni 5-15 minuti
TASK_FINESTRA = timedelta(days=35)  # copre anche una verifica mensile

GRAVITA = {"critico": 0, "avviso": 1, "non_letto": 2, "ok": 3}
# Task del PBS che dicono se un datastore è affidabile, col tipo di job pianificato da cui nascono.
TASK_DEL_PBS = {"verificationjob": "verify", "syncjob": "sync", "prunejob": "prune", "garbage_collection": None}


def _iso(d: Optional[datetime]) -> Optional[str]:
    return d.isoformat() + "Z" if d else None


def _voce(codice: str, esito: str, tipo: str, oggetto: str, nodo: Optional[str] = None, *,
          dati: Optional[Dict[str, Any]] = None, da: Optional[datetime] = None,
          letto: Optional[datetime] = None) -> Dict[str, Any]:
    return {"codice": codice, "esito": esito, "tipo": tipo, "oggetto": oggetto, "nodo": nodo,
            "dati": dati or {}, "da": _iso(da), "letto": _iso(letto)}


def _gravita_pieno(perc: float) -> str:
    return "critico" if perc >= PIENO_CRITICO else "avviso" if perc >= PIENO_AVVISO else "ok"


# --- Host

def _host(node, adesso: datetime) -> Dict[str, Any]:
    if not node.is_online:
        # Mai risposto: può essere un nodo appena aggiunto, non un guasto.
        if node.last_check is None:
            return _voce("host_mai_letto", "non_letto", "host", node.name, node.name)
        return _voce("host_muto", "critico", "host", node.name, node.name, da=node.last_check, letto=node.last_check)
    if node.last_check is None or adesso - node.last_check > DATI_VECCHI:
        return _voce("host_vecchio", "non_letto", "host", node.name, node.name, letto=node.last_check)
    return _voce("host_ok", "ok", "host", node.name, node.name, letto=node.last_check)


def _pool(node, pool: Optional[List[Dict[str, Any]]], letto: datetime) -> List[Dict[str, Any]]:
    if pool is None:
        return [_voce("pool_non_letti", "non_letto", "pool", "ZFS", node.name)]
    voci = []
    for p in pool:
        def v(codice: str, esito: str, **dati) -> Dict[str, Any]:
            return _voce(codice, esito, "pool", p["nome"], node.name, dati=dati, letto=letto)  # noqa: B023
        if p["salute"] != "ONLINE":
            voci.append(v("pool_salute", "critico", stato=p["salute"]))
        if p["dati_rovinati"]:
            voci.append(v("pool_dati_rovinati", "critico"))
        if p["dispositivi_con_errori"]:
            voci.append(v("pool_errori", "avviso", dischi=", ".join(p["dispositivi_con_errori"])))
        if p["dati_rovinati"] is None:
            voci.append(v("pool_errori_non_letti", "non_letto"))
        if not any(x["oggetto"] == p["nome"] for x in voci):
            voci.append(v("pool_ok", "ok"))
        if p["pieno"] is None:
            voci.append(v("spazio_non_letto", "non_letto"))
        else:
            voci.append(v("spazio", _gravita_pieno(p["pieno"]), perc=p["pieno"]))
    return voci


def _servizi(node, servizi: Optional[Dict[str, str]], letto: datetime) -> List[Dict[str, Any]]:
    if servizi is None:
        return [_voce("servizi_non_letti", "non_letto", "host", node.name, node.name)]
    fermi = [s for s, stato in servizi.items() if stato in ("inactive", "failed", "deactivating")]
    noti = {"active", "reloading", "activating", "inactive", "failed", "deactivating"}
    attesi = lettura_host.SERVIZI["pbs" if node.node_type == "pbs" else "pve"]
    ignoti = [s for s in attesi if servizi.get(s) not in noti]
    voci = []
    if fermi:
        voci.append(_voce("servizi_fermi", "critico", "host", node.name, node.name,
                          dati={"servizi": ", ".join(fermi)}, letto=letto))
    if ignoti:
        voci.append(_voce("servizi_ignoti", "non_letto", "host", node.name, node.name,
                          dati={"servizi": ", ".join(ignoti)}, letto=letto))
    return voci or [_voce("servizi_ok", "ok", "host", node.name, node.name, letto=letto)]


def _orologio(node, scarto: Optional[int], ntp: Optional[bool], letto: datetime) -> Dict[str, Any]:
    def v(codice: str, esito: str, **dati) -> Dict[str, Any]:
        return _voce(codice, esito, "host", node.name, node.name, dati=dati, letto=letto)
    if scarto is None:
        return v("orologio_non_letto", "non_letto")
    if abs(scarto) >= OROLOGIO_AVVISO_S:
        return v("orologio_sfasato", "critico" if abs(scarto) >= OROLOGIO_CRITICO_S else "avviso", secondi=scarto)
    if ntp is False:
        return v("orologio_non_sincronizzato", "avviso")
    return v("orologio_ok", "ok")


def _storage(node, risponde: bool, pool_letti: bool, datastore_gb: List[float], adesso: datetime) -> List[Dict[str, Any]]:
    """Gli storage di un nodo PVE dalla cache. Spento a mano non è un'anomalia: si salta."""
    elenco = (node.host_info or {}).get("storage") or []
    letto = node.host_info_updated_at
    if not risponde or not elenco or letto is None or adesso - letto > DATI_VECCHI:
        return [_voce("storage_non_letti", "non_letto", "storage", node.name, node.name, letto=letto)]
    voci = []
    for s in elenco:
        stato = str(s.get("status") or "").lower()
        if stato == "disabled":
            continue

        def v(codice: str, esito: str, **dati) -> Dict[str, Any]:
            voce = _voce(codice, esito, "storage", str(s.get("name")), node.name, dati=dati, letto=letto)  # noqa: B023
            voce["condiviso"] = bool(s.get("shared"))  # noqa: B023
            return voce
        if stato != "active":
            voci.append(v("storage_non_attivo", "critico" if stato == "inactive" else "non_letto", stato=stato or "?"))
            continue
        # Lo spazio di un pool o di un datastore già letto alla fonte non si dice due volte.
        totale = s.get("total_gb") or 0
        gia_detto = (s.get("type") == "zfspool" and pool_letti) or (
            s.get("type") == "pbs" and any(abs(totale - g) <= g * 0.01 for g in datastore_gb))
        if gia_detto:
            voci.append(v("storage_ok", "ok"))
        elif s.get("used_percent") is None:
            voci.append(v("spazio_non_letto", "non_letto"))
        else:
            perc = round(float(s["used_percent"]), 1)
            voci.append(v("spazio", _gravita_pieno(perc), perc=perc))
    return voci


def _unisci_condivisi(voci: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Uno storage condiviso visto uguale da più nodi è una riga sola, coi nomi dei nodi."""
    fuori: List[Dict[str, Any]] = []
    visti: Dict[tuple, Dict[str, Any]] = {}
    for v in voci:
        if v.pop("condiviso", False):
            chiave = (v["codice"], v["esito"], v["oggetto"], str(v["dati"]))
            if chiave in visti:
                visti[chiave]["nodo"] += f", {v['nodo']}"
                continue
            visti[chiave] = v
        fuori.append(v)
    return fuori


# --- PBS, dalla raccolta

def _datastore(db: Session, node, risponde: bool, righe: List[PBSDatastoreStato], adesso: datetime) -> List[Dict[str, Any]]:
    # Le regole su spazio, riempimento e garbage collection sono quelle degli avvisi per posta:
    # la pagina e la posta non devono dire cose diverse.
    trovati = {(ds, tipo) for _c, tipo, ds, _f in pbs_raccolta.avvisi_di_stato(db, node, adesso)}
    voci = []
    for d in righe:
        def v(codice: str, esito: str, da: Optional[datetime] = None, **dati) -> Dict[str, Any]:
            return _voce(codice, esito, "datastore", d.datastore, node.name, dati=dati, da=da, letto=d.aggiornato)  # noqa: B023
        if not risponde or d.aggiornato is None or adesso - d.aggiornato > DATI_VECCHI:
            voci.append(v("datastore_vecchio", "non_letto"))
            continue
        if not d.total or d.used is None:
            voci.append(v("spazio_non_letto", "non_letto"))
        else:
            perc = round(d.used * 100 / d.total, 1)
            voci.append(v("spazio", _gravita_pieno(perc), perc=perc))
        if (d.datastore, "pieno") in trovati:
            voci.append(v("datastore_si_riempie", "avviso", giorno=_iso(d.stima_pieno)))
        if (d.datastore, "gc") in trovati:
            voci.append(v("gc_ferma", "avviso", da=d.gc_ultima_fine))
        elif not d.gc_schedule:
            voci.append(v("gc_senza_orario", "avviso", da=d.gc_ultima_fine))
    return voci


def _task(db: Session, node, risponde: bool, adesso: datetime) -> List[Dict[str, Any]]:
    """Ultimo esito di ogni verifica, sincronizzazione, pulizia e garbage collection."""
    lettura = pbs_raccolta.lettura_task(db, node.id)
    try:
        letto = datetime.fromisoformat(lettura["ok"]) if lettura.get("ok") else None
    except ValueError:
        letto = None
    if not risponde or letto is None or adesso - letto > DATI_VECCHI:
        return [_voce("task_non_letti", "non_letto", "task", "PBS", node.name, letto=letto)]
    definiti: Dict[str, List[str]] = {}
    for tipo, job_id in db.query(PBSJobPianificato.tipo, PBSJobPianificato.job_id).filter_by(node_id=node.id).all():
        definiti.setdefault(tipo, []).append(job_id)
    per_job: Dict[tuple, List[PBSTask]] = {}
    for t in (db.query(PBSTask)
              .filter(PBSTask.node_id == node.id, PBSTask.worker_type.in_(list(TASK_DEL_PBS)),
                      PBSTask.esito != "running", PBSTask.started_at >= adesso - TASK_FINESTRA)
              .order_by(PBSTask.started_at.desc(), PBSTask.id.desc()).all()):
        per_job.setdefault((t.worker_type, t.worker_id or ""), []).append(t)
    voci = []
    for (tipo, worker_id), corse in per_job.items():
        # Un job tolto dal PBS lascia in archivio i suoi errori: non sono più un'anomalia.
        noti = definiti.get(TASK_DEL_PBS[tipo] or "")
        if noti and ":" in worker_id and not any(j and j in worker_id.replace("\\x2d", "-") for j in noti):
            continue
        ultima = corse[0]
        if ultima.esito == "success":
            voci.append(_voce("task_ok", "ok", "task", worker_id, node.name,
                              dati={"lavoro": tipo}, letto=letto))
            continue
        da, n = ultima, 0
        for t in corse:
            if t.esito == "success":
                break
            da, n = t, n + 1
        voci.append(_voce("task_non_riuscito", "critico" if ultima.esito == "failed" else "avviso", "task",
                          worker_id, node.name, da=da.started_at, letto=letto,
                          dati={"lavoro": tipo, "stato": (ultima.status or "")[:200], "volte": n}))
    return voci


def _pbs(db: Session, node, risponde: bool, adesso: datetime, accesa: bool,
         righe: List[PBSDatastoreStato]) -> List[Dict[str, Any]]:
    if not accesa:
        return [_voce("pbs_lettura_spenta", "non_letto", "datastore", "PBS", node.name)]
    if not righe:
        return [_voce("pbs_mai_letto", "non_letto", "datastore", "PBS", node.name)]
    return _datastore(db, node, risponde, righe, adesso) + _task(db, node, risponde, adesso)


# --- NAS e bucket: parla l'ultima copia, qui non si apre nessuna connessione

def _copie(db: Session, adesso: datetime) -> List[Dict[str, Any]]:
    voci = []
    for modello in (NasSyncJob, FileReplicationJob):
        for j in db.query(modello).filter(modello.is_active == True).all():  # noqa: E712
            dest = j.dest_endpoint
            nome = (dest.name if dest else None) or "?"

            def v(codice: str, esito: str, da: Optional[datetime] = None) -> Dict[str, Any]:
                return _voce(codice, esito, "copia", nome, None, dati={"job": j.name}, da=da, letto=j.last_run_at)  # noqa: B023
            ritardo = check_job_overdue(j.schedule, j.last_run_at, now=adesso, last_status=j.current_status)
            stato = (j.last_run_status or "").lower()
            if stato == "failed":
                voci.append(v("copia_fallita", "critico", j.last_run_at))
            elif stato == "waiting_s3":
                voci.append(v("copia_in_attesa", "avviso", j.last_run_at))
            elif j.last_run_at is None:
                voci.append(v("copia_mai", "non_letto"))
            elif ritardo["overdue"]:
                voci.append(v("copia_in_ritardo", "avviso", j.last_run_at))
            elif stato == "warning":
                voci.append(v("copia_con_avvisi", "avviso", j.last_run_at))
            elif stato == "success":
                voci.append(v("copia_ok", "ok"))
            else:
                voci.append(v("copia_senza_esito", "non_letto"))
    return voci


# --- Tutto insieme

async def raccogli(db: Session, nodi: List[Node], *, rileggi: bool = False,
                   adesso: Optional[datetime] = None) -> Dict[str, Any]:
    """Le voci dei nodi passati (già filtrati per utente) e delle destinazioni di file."""
    ora = adesso or datetime.utcnow()
    # Un nodo già segnato non in linea non si interroga: si aspetterebbe il tetto per niente.
    vivi = [n for n in nodi if n.is_online]
    letture = dict(zip([n.id for n in vivi],
                       await asyncio.gather(*(lettura_host.leggi(n, rileggi) for n in vivi))))
    accesa = pbs_raccolta.accesa(db)
    datastore: Dict[int, List[PBSDatastoreStato]] = {}
    for r in db.query(PBSDatastoreStato).filter(PBSDatastoreStato.node_id.in_([n.id for n in nodi] or [-1])).all():
        datastore.setdefault(r.node_id, []).append(r)
    freschi_gb = [r.total / 1024 ** 3 for righe in datastore.values() for r in righe
                  if accesa and r.total and r.aggiornato and ora - r.aggiornato <= DATI_VECCHI]

    voci: List[Dict[str, Any]] = []
    storage: List[Dict[str, Any]] = []
    for n in nodi:
        voci.append(_host(n, ora))
        lettura = letture.get(n.id)
        dati = lettura["dati"] if lettura else None
        if dati is None:
            voci.append(_voce("host_controlli_non_letti", "non_letto", "host", n.name, n.name))
        else:
            letto = datetime.utcfromtimestamp(lettura["letto"])
            voci += _pool(n, dati["pool"], letto)
            voci += _servizi(n, dati["servizi"], letto)
            voci.append(_orologio(n, dati["scarto_s"], dati["ntp"], letto))
        if n.node_type == "pbs":
            voci += _pbs(db, n, dati is not None, ora, accesa, datastore.get(n.id, []))
        else:
            storage += _storage(n, dati is not None, bool(dati and dati["pool"]), freschi_gb, ora)
    voci += _unisci_condivisi(storage) + _copie(db, ora)
    voci.sort(key=lambda v: (GRAVITA[v["esito"]], v["nodo"] or "~", v["tipo"], v["oggetto"]))
    conteggi = {e: sum(1 for v in voci if v["esito"] == e) for e in GRAVITA}
    return {"letto": _iso(ora), "conteggi": conteggi, "voci": voci}
