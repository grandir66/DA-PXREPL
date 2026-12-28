"""Client Salvanza per PBS: installer, clienti, PC e pacchetti (3.51.0).

Tutto riservato agli amministratori: crea utenti e gettoni sul PBS e consegna segreti.
Ogni azione lascia una riga nel registro di audit, senza segreti.
Spec: 2026-12-13-client-salvanza-design.md, nel repository privato DA-PXREPL-note.
"""
import hashlib
import os
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import get_db, Node, User, SalvanzaCliente, SalvanzaPC, SalvanzaLink, PBSDatastoreStato
from routers.auth import require_admin, log_audit
from services.client_salvanza import installer, nomi, pacchetto, stato_backup
from services.client_salvanza import pbs as pbs_cs
from services.secrets import decrypt_secret, encrypt_secret, is_encrypted

router = APIRouter()


def _iso(d: Optional[datetime]) -> Optional[str]:
    return d.isoformat() + "Z" if d else None


def _audit(db, request: Request, user: User, azione: str, tipo: str, rid: Optional[int], dettagli: str,
           status: str = "success"):
    log_audit(db, user.id, azione, tipo, rid, dettagli,
              ip_address=request.client.host if request.client else None,
              status=status, username=user.username)


def _nodo(db: Session, node_id: int) -> Node:
    n = db.query(Node).filter(Node.id == node_id, Node.node_type == "pbs").first()
    if not n:
        raise HTTPException(status_code=404, detail="Nodo PBS non trovato")
    return n


def _cliente(db: Session, cid: int) -> SalvanzaCliente:
    c = db.query(SalvanzaCliente).filter(SalvanzaCliente.id == cid).first()
    if not c:
        raise HTTPException(status_code=404, detail="Cliente non trovato")
    return c


def _chiave(c: SalvanzaCliente) -> Dict[str, Any]:
    """La chiave del cliente decifrata. Mai una chiave sbagliata: se non si decifra, errore."""
    import json  # noqa: PLC0415
    testo = decrypt_secret(c.chiave_cifrata)
    if not testo or is_encrypted(testo):
        raise HTTPException(status_code=500, detail="La chiave di cifratura non si decifra: pacchetto non preparato")
    try:
        chiave = json.loads(testo)
    except ValueError as e:
        raise HTTPException(status_code=500, detail="La chiave di cifratura non si decifra: pacchetto non preparato") from e
    if not isinstance(chiave, dict) or not chiave.get("data"):
        raise HTTPException(status_code=500, detail="La chiave di cifratura non si decifra: pacchetto non preparato")
    return chiave


def _cliente_json(db: Session, c: SalvanzaCliente, nodo: Optional[Node], pcs: List[SalvanzaPC]) -> Dict[str, Any]:
    backup = stato_backup.stati_pc(db, c, nodo, pcs)
    return {
        "id": c.id, "codice": c.codice, "nome": c.nome, "node_id": c.node_id,
        "node_name": nodo.name if nodo else None, "datastore": c.datastore, "namespace": c.namespace,
        "utente_pbs": c.utente_pbs, "chiave_impronta": c.chiave_impronta,
        "cartelle": c.cartelle or pacchetto.CARTELLE_PREDEFINITE,
        "orario": c.orario or pacchetto.ORARIO_PREDEFINITO,
        "esclusioni": c.esclusioni if c.esclusioni is not None else pacchetto.ESCLUSIONI_PREDEFINITE,
        "giorni_fermo": c.giorni_fermo or stato_backup.GIORNI_FERMO,
        "conservazione": c.conservazione or {}, "prune_pbs": stato_backup.prune_sul_pbs(db, c),
        "lettura": backup["lettura"],
        "creato": _iso(c.creato), "creato_da": c.creato_da,
        "pc": [{
            "backup": backup["pc"][p.id],
            "id": p.id, "nome": p.nome, "sistema": p.sistema, "token_id": p.token_id, "stato": p.stato,
            "creato": _iso(p.creato), "creato_da": p.creato_da, "ultimo_pacchetto": _iso(p.ultimo_pacchetto),
        } for p in pcs],
    }


# ---------------------------------------------------------------- installer

@router.get("/installer")
async def stato_installer(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    scelta = installer.versione_scelta(db)
    return {
        "versione_scelta": scelta,
        "pronta": bool(scelta and installer.msi_pronto(scelta)),
        "sistemi_pronti": installer.sistemi_pronti(scelta) if scelta else [],
        "versioni": installer.versioni_presenti(),
        "fonte": installer.RILASCI,
    }


class VersioneIn(BaseModel):
    versione: str


@router.post("/installer/scarica")
async def scarica_installer(body: VersioneIn, request: Request, user: User = Depends(require_admin),
                            db: Session = Depends(get_db)):
    v = nomi.versione(body.versione)
    try:
        await installer.scarica(v)
    except installer.ErroreInstaller as e:
        _audit(db, request, user, "client_salvanza_installer", "salvanza", None, f"scarico {v} non riuscito: {e}", "failed")
        raise HTTPException(status_code=502, detail=f"Scarico non riuscito: {e}") from e
    except Exception as e:  # rete, GitHub
        _audit(db, request, user, "client_salvanza_installer", "salvanza", None, f"scarico {v} non riuscito", "failed")
        raise HTTPException(status_code=502, detail=f"Scarico non riuscito: {type(e).__name__}") from e
    if not installer.versione_scelta(db):
        installer.scegli_versione(db, v)
    _audit(db, request, user, "client_salvanza_installer", "salvanza", None, f"scaricato e controllato {installer.nome_msi(v)}")
    return {"ok": True, "versione": v}


@router.post("/installer/carica")
async def carica_installer(request: Request, versione: str = Form(...), msi: UploadFile = File(...),
                           sums: UploadFile = File(...), user: User = Depends(require_admin),
                           db: Session = Depends(get_db)):
    v = nomi.versione(versione)
    contenuto = await msi.read(installer.MAX_BYTE + 1)
    testo = (await sums.read(1024 * 1024)).decode("utf-8", "replace")
    try:
        installer.carica(v, contenuto, testo, os.path.basename(msi.filename or "") or None)
    except installer.ErroreInstaller as e:
        _audit(db, request, user, "client_salvanza_installer", "salvanza", None, f"caricamento {v} rifiutato: {e}", "failed")
        raise HTTPException(status_code=400, detail=f"File rifiutato: {e}") from e
    if not installer.versione_scelta(db):
        installer.scegli_versione(db, v)
    _audit(db, request, user, "client_salvanza_installer", "salvanza", None, f"caricato a mano e controllato {installer.nome_msi(v)}")
    return {"ok": True, "versione": v}


@router.put("/installer/versione")
async def scegli_versione(body: VersioneIn, request: Request, user: User = Depends(require_admin),
                          db: Session = Depends(get_db)):
    v = nomi.versione(body.versione)
    if not installer.msi_pronto(v):
        raise HTTPException(status_code=400, detail="Questa versione non è stata scaricata o il file non è integro")
    installer.scegli_versione(db, v)
    _audit(db, request, user, "client_salvanza_versione", "salvanza", None, f"versione dei pacchetti: {v}")
    return {"ok": True, "versione": v}


# ---------------------------------------------------------------- clienti

@router.get("/nodi")
async def nodi_pbs(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Nodi PBS e loro datastore (dall'ultima lettura dei PBS), per la finestra «Nuovo cliente»."""
    nodi = db.query(Node).filter(Node.node_type == "pbs", Node.is_active == True).all()  # noqa: E712
    ds: Dict[int, List[str]] = {}
    for r in db.query(PBSDatastoreStato).all():
        ds.setdefault(r.node_id, []).append(r.datastore)
    return [{"id": n.id, "name": n.name, "hostname": n.hostname, "datastores": sorted(ds.get(n.id, []))} for n in nodi]


@router.get("/clienti")
async def elenco_clienti(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    clienti = db.query(SalvanzaCliente).order_by(SalvanzaCliente.nome).all()
    nodi = {n.id: n for n in db.query(Node).all()}
    pcs: Dict[int, List[SalvanzaPC]] = {}
    for p in db.query(SalvanzaPC).order_by(SalvanzaPC.nome).all():
        pcs.setdefault(p.cliente_id, []).append(p)
    return [_cliente_json(db, c, nodi.get(c.node_id), pcs.get(c.id, [])) for c in clienti]


class ClienteIn(BaseModel):
    node_id: int
    datastore: str
    codice: str
    nome: Optional[str] = None
    cartelle: Optional[List[str]] = None
    orario: Optional[str] = None
    esclusioni: Optional[List[str]] = None


def _orario(v: Optional[str]) -> Optional[str]:
    import re  # noqa: PLC0415
    if v is None or v == "":
        return None
    if not re.match(r"^([01][0-9]|2[0-3]):[0-5][0-9]$", v):
        raise HTTPException(status_code=400, detail="Orario non valido: serve la forma 12:30")
    return v


def _elenco_testi(v: Optional[List[str]]) -> Optional[List[str]]:
    if v is None:
        return None
    out = [s.strip() for s in v if isinstance(s, str) and s.strip()]
    if len(out) > 50 or any(len(s) > 260 or '"' in s for s in out):
        raise HTTPException(status_code=400, detail="Elenco di cartelle o esclusioni non valido")
    return out


@router.post("/clienti")
async def crea_cliente(body: ClienteIn, request: Request, user: User = Depends(require_admin),
                       db: Session = Depends(get_db)):
    import json  # noqa: PLC0415
    nodo = _nodo(db, body.node_id)
    ds = nomi.datastore(body.datastore)
    codice = nomi.codice_cliente(body.codice)
    nome = (body.nome or "").strip()[:200] or "Backup Domarc"
    cartelle, esclusioni, orario = _elenco_testi(body.cartelle), _elenco_testi(body.esclusioni), _orario(body.orario)
    # Un'installazione è di un cliente solo, con un PBS (Riccardo, 13/12/2026): una configurazione.
    if db.query(SalvanzaCliente).first():
        raise HTTPException(status_code=409, detail="La configurazione dei client c'è già: un'installazione ne ha una sola")
    try:
        chiave, impronta_cert = await pbs_cs.crea_cliente(nodo, ds, codice, nome)
    except pbs_cs.ErrorePBS as e:
        _audit(db, request, user, "client_salvanza_cliente", "salvanza", None, f"cliente {codice} su {nodo.name}/{ds}: {e}", "failed")
        raise HTTPException(status_code=502, detail=str(e)) from e
    c = SalvanzaCliente(
        node_id=nodo.id, datastore=ds, codice=codice, nome=nome, namespace=nomi.namespace(codice),
        utente_pbs=nomi.utente_pbs(codice), chiave_cifrata=encrypt_secret(json.dumps(chiave)),
        chiave_impronta=chiave.get("fingerprint"), impronta_cert=impronta_cert,
        cartelle=cartelle, orario=orario, esclusioni=esclusioni, creato_da=user.username)
    db.add(c)
    db.commit()
    db.refresh(c)
    _audit(db, request, user, "client_salvanza_cliente", "salvanza", c.id,
           f"cliente {codice} su {nodo.name}/{ds}, namespace {c.namespace}, chiave {c.chiave_impronta}")
    return _cliente_json(db, c, nodo, [])


class ControlloIn(BaseModel):
    giorni_fermo: int
    conservazione: Optional[Dict[str, Any]] = None


@router.put("/clienti/{cid}/controllo")
async def imposta_controllo(cid: int, body: ControlloIn, request: Request, user: User = Depends(require_admin),
                            db: Session = Depends(get_db)):
    """Soglia «fermo» e conservazione voluta. Si scrivono solo qui: sul PBS non cambia niente."""
    c = _cliente(db, cid)
    if not 1 <= body.giorni_fermo <= 60:
        raise HTTPException(status_code=400, detail="Giorni non validi: da 1 a 60")
    c.conservazione = stato_backup.controlla_conservazione(body.conservazione)
    c.giorni_fermo = body.giorni_fermo
    db.commit()
    _audit(db, request, user, "client_salvanza_controllo", "salvanza", c.id,
           f"fermo dopo {c.giorni_fermo} giorni, conservazione voluta {c.conservazione or 'non decisa'}")
    return {"ok": True}


@router.get("/clienti/{cid}/chiave")
async def scarica_chiave(cid: int, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Il file della chiave, per la copia di sicurezza in domarc.kdbx."""
    import json  # noqa: PLC0415
    c = _cliente(db, cid)
    chiave = _chiave(c)
    _audit(db, request, user, "client_salvanza_chiave", "salvanza", c.id, f"scaricata la chiave del cliente {c.codice}")
    return Response(content=json.dumps(chiave, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{pacchetto.nome_chiave(c.codice)}"',
                             "Cache-Control": "no-store"})


# ---------------------------------------------------------------- PC

class PCIn(BaseModel):
    nome: str
    sistema: str = "windows"


async def _pacchetto(db: Session, c: SalvanzaCliente, pc_nome: str, sistema: str = "windows") -> Response:
    """Crea il gettone del PC sul PBS e compone il pacchetto. Se non si fa, il gettone si toglie."""
    versione = installer.versione_scelta(db)
    msi = installer.file_pronto(versione, sistema) if versione else None
    if not msi:
        raise HTTPException(status_code=400, detail="Manca l'installer di Salvanza: scaricalo prima nel riquadro Installer")
    chiave = _chiave(c)
    nodo = _nodo(db, c.node_id)
    tokenid, segreto, impronta_cert = await pbs_cs.crea_pc(nodo, c.datastore, c.codice, pc_nome)
    try:
        imp = pacchetto.impostazioni(
            codice=c.codice, nome_cliente=c.nome, host_pbs=nodo.hostname,
            impronta_cert=impronta_cert or c.impronta_cert or "", tokenid=tokenid, segreto=segreto,
            datastore=c.datastore, cartelle=c.cartelle, orario=c.orario, esclusioni=c.esclusioni,
            sistema=sistema)
        if sistema == "windows":
            dati = pacchetto.componi_zip(codice=c.codice, pc=pc_nome, versione=versione, percorso_msi=msi,
                                         imp=imp, chiave=chiave)
        else:
            dati = pacchetto.componi_tar(codice=c.codice, pc=pc_nome, versione=versione, sistema=sistema,
                                         percorso_archivio=msi, imp=imp, chiave=chiave)
    except Exception:
        await pbs_cs.revoca_pc(nodo, c.datastore, c.codice, pc_nome)
        raise
    finally:
        segreto = None  # noqa: F841 — il segreto non sopravvive alla richiesta
    tipo = "application/zip" if sistema == "windows" else "application/gzip"
    return Response(content=dati, media_type=tipo, headers={
        "Content-Disposition": f'attachment; filename="{pacchetto.nome_pacchetto(c.codice, pc_nome, versione, sistema)}"',
        "Cache-Control": "no-store"})


DURATA_LINK = timedelta(hours=24)


def _impronta_link(codice: str) -> str:
    return hashlib.sha256(codice.encode()).hexdigest()


def _nuovo_link(db: Session, request: Request, p: SalvanzaPC) -> Dict[str, Any]:
    """Toglie i link vecchi del PC e ne crea uno: vale una volta, per 24 ore."""
    db.query(SalvanzaLink).filter(SalvanzaLink.pc_id == p.id).delete()
    codice = secrets.token_urlsafe(12)
    scade = datetime.utcnow() + DURATA_LINK
    db.add(SalvanzaLink(pc_id=p.id, impronta=_impronta_link(codice), scade=scade))
    db.commit()
    base = str(request.base_url).rstrip("/")
    return {"link": f"{base}/api/client-salvanza/i/{codice}", "scade": scade.isoformat()}


@router.post("/clienti/{cid}/pc")
async def nuovo_pc(cid: int, body: PCIn, request: Request, user: User = Depends(require_admin),
                   db: Session = Depends(get_db)):
    """Registra il PC e dà il link di installazione. Il gettone nasce al download."""
    c = _cliente(db, cid)
    nome = nomi.nome_pc(body.nome)
    if body.sistema not in installer.SISTEMI:
        raise HTTPException(status_code=400, detail="Sistema non previsto")
    if db.query(SalvanzaPC).filter(SalvanzaPC.cliente_id == c.id, SalvanzaPC.nome == nome).first():
        raise HTTPException(status_code=409, detail="Questo PC c'è già: usa Rifai pacchetto")
    if not installer.file_pronto(installer.versione_scelta(db) or "", body.sistema):
        raise HTTPException(status_code=400, detail="Manca l'installer di Salvanza: scaricalo prima nel riquadro Installer")
    p = SalvanzaPC(cliente_id=c.id, nome=nome, sistema=body.sistema, token_id=nomi.gettone(c.codice, nome),
                   stato="in_attesa", creato_da=user.username)
    db.add(p)
    db.commit()
    db.refresh(p)
    _audit(db, request, user, "client_salvanza_pc", "salvanza", c.id, f"PC {nome}: link di installazione creato")
    return {"pc_id": p.id, **_nuovo_link(db, request, p)}


def _pc(db: Session, pid: int) -> SalvanzaPC:
    p = db.query(SalvanzaPC).filter(SalvanzaPC.id == pid).first()
    if not p:
        raise HTTPException(status_code=404, detail="PC non trovato")
    return p


@router.post("/pc/{pid}/rifai")
async def rifai_pacchetto(pid: int, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Link nuovo (pacchetto perso o link scaduto): il gettone vecchio si toglie subito."""
    p = _pc(db, pid)
    c = _cliente(db, p.cliente_id)
    # Anche «in attesa»: se il PBS ha creato il gettone ma la risposta si è persa, il gettone c'è
    # già e ogni nuovo download fallirebbe. Togliere un gettone che non c'è non è un errore.
    if p.stato != "revocato":
        try:
            await pbs_cs.revoca_pc(_nodo(db, c.node_id), c.datastore, c.codice, p.nome)
        except pbs_cs.ErrorePBS as e:
            _audit(db, request, user, "client_salvanza_pc", "salvanza", c.id, f"rifai PC {p.nome}: {e}", "failed")
            raise HTTPException(status_code=502, detail=str(e)) from e
    p.stato = "in_attesa"
    db.commit()
    _audit(db, request, user, "client_salvanza_pc", "salvanza", c.id, f"PC {p.nome}: gettone tolto, link nuovo")
    return _nuovo_link(db, request, p)


@router.get("/i/{codice}")
async def scarica_da_link(codice: str, request: Request, db: Session = Depends(get_db)):
    """Rotta PUBBLICA, senza accesso: il PC scarica il suo pacchetto col link monouso.

    Vale una volta e per 24 ore; un link sbagliato, scaduto o già usato dà 404, sempre uguale.
    Il link si segna usato prima di creare il gettone, e torna valido se il pacchetto non si fa.
    """
    ip = request.client.host if request.client else None
    rifiuto = HTTPException(status_code=404, detail="Link non valido, scaduto o già usato: chiedine uno nuovo")
    if not (8 <= len(codice) <= 40):
        raise rifiuto
    lk = db.query(SalvanzaLink).filter(SalvanzaLink.impronta == _impronta_link(codice)).first()
    if not lk or lk.usato or lk.scade < datetime.utcnow():
        log_audit(db, None, "client_salvanza_link", "salvanza", None, "link rifiutato", ip_address=ip, status="failed")
        raise rifiuto
    p = db.query(SalvanzaPC).filter(SalvanzaPC.id == lk.pc_id).first()
    if not p or p.stato != "in_attesa":
        raise rifiuto
    lk.usato = datetime.utcnow()
    db.commit()
    c = _cliente(db, p.cliente_id)
    try:
        risposta = await _pacchetto(db, c, p.nome, p.sistema or "windows")
    except Exception as e:
        lk.usato = None
        db.commit()
        log_audit(db, None, "client_salvanza_link", "salvanza", c.id, f"PC {p.nome}: pacchetto non fatto",
                  ip_address=ip, status="failed")
        if isinstance(e, pbs_cs.ErrorePBS):
            raise HTTPException(status_code=502, detail=str(e)) from e
        raise
    p.stato = "attivo"
    p.ultimo_pacchetto = datetime.utcnow()
    db.commit()
    log_audit(db, None, "client_salvanza_link", "salvanza", c.id, f"PC {p.nome}: pacchetto scaricato dal link",
              ip_address=ip, status="success")
    return risposta


@router.post("/pc/{pid}/revoca")
async def revoca(pid: int, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    p = _pc(db, pid)
    c = _cliente(db, p.cliente_id)
    nodo = _nodo(db, c.node_id)
    try:
        await pbs_cs.revoca_pc(nodo, c.datastore, c.codice, p.nome)
    except pbs_cs.ErrorePBS as e:
        _audit(db, request, user, "client_salvanza_revoca", "salvanza", c.id, f"PC {p.nome} del cliente {c.codice}: {e}", "failed")
        raise HTTPException(status_code=502, detail=str(e)) from e
    p.stato = "revocato"
    db.query(SalvanzaLink).filter(SalvanzaLink.pc_id == p.id).delete()
    db.commit()
    _audit(db, request, user, "client_salvanza_revoca", "salvanza", c.id, f"PC {p.nome} del cliente {c.codice}: gettone revocato")
    return {"ok": True}
