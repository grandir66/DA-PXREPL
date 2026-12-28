"""Ultimo backup di ogni PC e conservazione voluta, letti dalla cache dei PBS (sola lettura).

I task arrivano da `pbs_raccolta` (tabella `pbs_tasks`). Il PC si riconosce dal suo gettone
(`pc@pbs!NOME`), non dal nome del gruppo `host/…`, che è scelto dal computer.

Due cose diverse da non confondere mai: «non è arrivato nessun backup» e «non riesco a leggere
il PBS». Se la lettura è spenta, vecchia, mai fatta o senza l'elenco dei task lo stato è
`non_letto`, non «fermo».
Qui non si cancella niente: la conservazione è un valore scritto, la applica il prune del PBS.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import HTTPException

GIORNI_FERMO = 4             # di serie: un fine settimana a PC spento non è un guasto
LETTURA_VECCHIA_S = 3600     # la raccolta gira ogni quarto d'ora: dopo un'ora non ci si fida più
IN_CORSO_MAX_S = 86400       # un task «in corso» da più di un giorno è rimasto appeso
RIUSCITI = ("success", "warning")
CAMPI = ("keep-last", "keep-daily", "keep-weekly", "keep-monthly", "keep-yearly")


def _iso(d: Optional[datetime]) -> Optional[str]:
    return d.isoformat() + "Z" if d else None


def lettura(db, cliente, nodo, adesso: datetime) -> Dict[str, Any]:
    """Si può credere alla cache? `motivo` è None se sì, altrimenti dice perché no."""
    from database import PBSDatastoreStato  # noqa: PLC0415
    from services import pbs_raccolta  # noqa: PLC0415

    riga = db.query(PBSDatastoreStato).filter_by(node_id=cliente.node_id, datastore=cliente.datastore).first()
    quando = _iso(riga.aggiornato) if riga else None
    segno = pbs_raccolta.lettura_task(db, cliente.node_id)
    if nodo is None or not nodo.is_active:
        motivo = "nodo_assente"
    elif not pbs_raccolta.accesa(db):
        motivo = "spenta"
    elif quando is None:
        motivo = "mai_letto"
    elif (adesso - riga.aggiornato).total_seconds() > LETTURA_VECCHIA_S:
        motivo = "vecchia"
    elif segno.get("errore"):
        # Gli spazi sono freschi ma i task no: la data che conta qui è quella dei task.
        motivo = "task_non_letti"
        quando = segno["ok"] + "Z" if segno.get("ok") else None
    else:
        motivo = None
    return {"motivo": motivo, "quando": quando}


def valuta(pc, tasks: List[Any], letto: bool, copertura: Optional[datetime], giorni_fermo: int,
           adesso: datetime) -> Dict[str, Any]:
    """Stato del backup di un PC. `tasks`: i suoi task di backup, dal più recente."""
    riuscito = next((t for t in tasks if t.esito in RIUSCITI), None)
    ultimo = tasks[0] if tasks else None
    fallito = ultimo if ultimo is not None and ultimo.esito == "failed" else None
    in_corso = bool(ultimo is not None and ultimo.esito == "running"
                    and (adesso - ultimo.started_at).total_seconds() < IN_CORSO_MAX_S)
    arrivato = (riuscito.ended_at or riuscito.started_at) if riuscito else None

    if pc.stato == "revocato":
        stato = "revocato"
    elif not letto:
        stato = "non_letto"
    elif riuscito is None:
        if pc.stato == "in_attesa":
            stato = "in_attesa"
        # «Mai» si dice solo se i task letti coprono tutta la vita del PC: la cache ne tiene 90
        # giorni e al primo giro ne prende 7. Altrimenti si dice da quando non se ne vedono.
        elif copertura is not None and pc.creato is not None and pc.creato < copertura:
            stato = "nessuno_visto"
        else:
            stato = "mai"
    elif adesso - arrivato > timedelta(days=giorni_fermo):
        stato = "fermo"
    elif fallito is not None:
        stato = "fallito"
    else:
        stato = "ok"
    return {
        "stato": stato, "ultimo": _iso(arrivato),
        "giorni": (adesso - arrivato).days if arrivato else None,
        "con_avvisi": bool(riuscito and riuscito.esito == "warning"), "in_corso": in_corso,
        "ultimo_errore": {"quando": _iso(fallito.started_at), "testo": fallito.status} if fallito else None,
        "visto_dal": _iso(copertura) if stato == "nessuno_visto" else None,
    }


def stati_pc(db, cliente, nodo, pcs: List[Any], adesso: Optional[datetime] = None) -> Dict[str, Any]:
    """{'lettura': …, 'pc': {id: stato}} per tutti i PC di una configurazione."""
    from database import PBSTask  # noqa: PLC0415
    from sqlalchemy import func  # noqa: PLC0415

    adesso = adesso or datetime.utcnow()
    let = lettura(db, cliente, nodo, adesso)
    copertura = db.query(func.min(PBSTask.started_at)).filter(PBSTask.node_id == cliente.node_id).scalar()
    per_gettone: Dict[str, List[Any]] = {p.token_id: [] for p in pcs}
    if per_gettone:
        for t in db.query(PBSTask).filter(
                PBSTask.node_id == cliente.node_id, PBSTask.worker_type == "backup",
                PBSTask.datastore == cliente.datastore,
                PBSTask.utente.in_(list(per_gettone))).order_by(PBSTask.started_at.desc(), PBSTask.id.desc()):
            per_gettone[t.utente].append(t)
    giorni = cliente.giorni_fermo or GIORNI_FERMO
    return {"lettura": let, "pc": {
        p.id: valuta(p, per_gettone[p.token_id], let["motivo"] is None, copertura, giorni, adesso) for p in pcs}}


# ---------------------------------------------------------------- conservazione

def controlla_conservazione(valore: Optional[Dict[str, Any]]) -> Optional[Dict[str, int]]:
    """Solo campi noti e interi 0-1000; gli zeri si tolgono. Vuota = «non decisa» (None)."""
    if valore is None:
        return None
    pulita: Dict[str, int] = {}
    for campo, n in valore.items():
        if campo not in CAMPI or isinstance(n, bool) or not isinstance(n, int) or not 0 <= n <= 1000:
            raise HTTPException(status_code=400, detail="Conservazione non valida: numeri interi da 0 a 1000")
        if n:
            pulita[campo] = n
    return pulita or None


def _copre(config: Dict[str, Any], namespace: str) -> bool:
    """Un job di prune senza `ns` parte dalla radice; senza `max-depth` scende ovunque."""
    if config.get("disable") in (True, 1, "1", "true"):
        return False
    ns = str(config.get("ns") or "").strip("/")
    if ns == namespace:
        return True
    profondita = config.get("max-depth")
    return ns == "" and (profondita is None or int(profondita) >= 1)


def prune_sul_pbs(db, cliente) -> List[Dict[str, Any]]:
    """I job di prune del PBS che toccano il namespace dei PC, coi loro valori."""
    from database import PBSJobPianificato  # noqa: PLC0415

    voluta = cliente.conservazione or None
    fuori = []
    for j in db.query(PBSJobPianificato).filter_by(
            node_id=cliente.node_id, tipo="prune", datastore=cliente.datastore).order_by(PBSJobPianificato.job_id):
        config = j.config or {}
        if not _copre(config, cliente.namespace):
            continue
        tiene = {c: int(config[c]) for c in CAMPI if config.get(c)}
        if config.get("keep-hourly"):
            tiene["keep-hourly"] = int(config["keep-hourly"])
        fuori.append({"job_id": j.job_id, "schedule": j.schedule, "tiene": tiene,
                      "uguale": (tiene == voluta) if voluta else None})
    return fuori
