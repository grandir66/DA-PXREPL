"""Client Salvanza per PBS: installer, clienti, PC e pacchetti (3.51.0).

Tutto riservato agli amministratori: crea utenti e gettoni sul PBS e consegna segreti.
Ogni azione lascia una riga nel registro di audit, senza segreti.
Spec: docs/superpowers/specs/2026-12-13-client-salvanza-design.md.
"""
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import get_db, Node, User, SalvanzaCliente, SalvanzaPC, PBSDatastoreStato
from routers.auth import require_admin, log_audit
from services.client_salvanza import installer, nomi, pacchetto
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
        raise HTTPException(status_code=500, detail="La chiave del cliente non si decifra: pacchetto non preparato")
    try:
        chiave = json.loads(testo)
    except ValueError as e:
        raise HTTPException(status_code=500, detail="La chiave del cliente non si decifra: pacchetto non preparato") from e
    if not isinstance(chiave, dict) or not chiave.get("data"):
        raise HTTPException(status_code=500, detail="La chiave del cliente non si decifra: pacchetto non preparato")
    return chiave


def _cliente_json(c: SalvanzaCliente, nodo: Optional[Node], pcs: List[SalvanzaPC]) -> Dict[str, Any]:
    return {
        "id": c.id, "codice": c.codice, "nome": c.nome, "node_id": c.node_id,
        "node_name": nodo.name if nodo else None, "datastore": c.datastore, "namespace": c.namespace,
        "utente_pbs": c.utente_pbs, "chiave_impronta": c.chiave_impronta,
        "cartelle": c.cartelle or pacchetto.CARTELLE_PREDEFINITE,
        "orario": c.orario or pacchetto.ORARIO_PREDEFINITO,
        "esclusioni": c.esclusioni if c.esclusioni is not None else pacchetto.ESCLUSIONI_PREDEFINITE,
        "creato": _iso(c.creato), "creato_da": c.creato_da,
        "pc": [{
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
        installer.carica(v, contenuto, testo)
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
    return [_cliente_json(c, nodi.get(c.node_id), pcs.get(c.id, [])) for c in clienti]


class ClienteIn(BaseModel):
    node_id: int
    datastore: str
    codice: str
    nome: str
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
    nome = (body.nome or "").strip()[:200]
    if not nome:
        raise HTTPException(status_code=400, detail="Serve il nome del cliente")
    cartelle, esclusioni, orario = _elenco_testi(body.cartelle), _elenco_testi(body.esclusioni), _orario(body.orario)
    if db.query(SalvanzaCliente).filter(SalvanzaCliente.node_id == nodo.id, SalvanzaCliente.datastore == ds,
                                        SalvanzaCliente.codice == codice).first():
        raise HTTPException(status_code=409, detail="Questo cliente c'è già su questo datastore")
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
    return _cliente_json(c, nodo, [])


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


async def _pacchetto(db: Session, c: SalvanzaCliente, pc_nome: str) -> Response:
    """Crea il gettone del PC sul PBS e compone lo zip. Se lo zip non si fa, il gettone si toglie."""
    versione = installer.versione_scelta(db)
    msi = installer.msi_pronto(versione) if versione else None
    if not msi:
        raise HTTPException(status_code=400, detail="Manca l'installer di Salvanza: scaricalo prima nel riquadro Installer")
    chiave = _chiave(c)
    nodo = _nodo(db, c.node_id)
    tokenid, segreto, impronta_cert = await pbs_cs.crea_pc(nodo, c.datastore, c.codice, pc_nome)
    try:
        imp = pacchetto.impostazioni(
            codice=c.codice, nome_cliente=c.nome, host_pbs=nodo.hostname,
            impronta_cert=impronta_cert or c.impronta_cert or "", tokenid=tokenid, segreto=segreto,
            datastore=c.datastore, cartelle=c.cartelle, orario=c.orario, esclusioni=c.esclusioni)
        dati = pacchetto.componi_zip(codice=c.codice, pc=pc_nome, versione=versione, percorso_msi=msi,
                                     imp=imp, chiave=chiave)
    except Exception:
        await pbs_cs.revoca_pc(nodo, c.datastore, c.codice, pc_nome)
        raise
    finally:
        segreto = None  # noqa: F841 — il segreto non sopravvive alla richiesta
    return Response(content=dati, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{pacchetto.nome_zip(c.codice, pc_nome, versione)}"',
        "Cache-Control": "no-store"})


@router.post("/clienti/{cid}/pc")
async def nuovo_pc(cid: int, body: PCIn, request: Request, user: User = Depends(require_admin),
                   db: Session = Depends(get_db)):
    c = _cliente(db, cid)
    nome = nomi.nome_pc(body.nome)
    if body.sistema != "windows":
        raise HTTPException(status_code=400, detail="Per ora si preparano solo PC Windows")
    if db.query(SalvanzaPC).filter(SalvanzaPC.cliente_id == c.id, SalvanzaPC.nome == nome).first():
        raise HTTPException(status_code=409, detail="Questo PC c'è già: usa Rifai pacchetto")
    try:
        risposta = await _pacchetto(db, c, nome)
    except pbs_cs.ErrorePBS as e:
        _audit(db, request, user, "client_salvanza_pc", "salvanza", c.id, f"PC {nome} del cliente {c.codice}: {e}", "failed")
        raise HTTPException(status_code=502, detail=str(e)) from e
    p = SalvanzaPC(cliente_id=c.id, nome=nome, sistema="windows", token_id=nomi.gettone(c.codice, nome),
                   stato="attivo", creato_da=user.username, ultimo_pacchetto=datetime.utcnow())
    db.add(p)
    db.commit()
    _audit(db, request, user, "client_salvanza_pc", "salvanza", c.id, f"PC {nome} del cliente {c.codice}: gettone e pacchetto")
    return risposta


def _pc(db: Session, pid: int) -> SalvanzaPC:
    p = db.query(SalvanzaPC).filter(SalvanzaPC.id == pid).first()
    if not p:
        raise HTTPException(status_code=404, detail="PC non trovato")
    return p


@router.post("/pc/{pid}/rifai")
async def rifai_pacchetto(pid: int, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Gettone nuovo e pacchetto nuovo (per un pacchetto perso): il gettone vecchio si toglie."""
    p = _pc(db, pid)
    c = _cliente(db, p.cliente_id)
    nodo = _nodo(db, c.node_id)
    try:
        await pbs_cs.revoca_pc(nodo, c.datastore, c.codice, p.nome)
        risposta = await _pacchetto(db, c, p.nome)
    except pbs_cs.ErrorePBS as e:
        _audit(db, request, user, "client_salvanza_pc", "salvanza", c.id, f"rifai PC {p.nome} del cliente {c.codice}: {e}", "failed")
        raise HTTPException(status_code=502, detail=str(e)) from e
    p.stato = "attivo"
    p.ultimo_pacchetto = datetime.utcnow()
    db.commit()
    _audit(db, request, user, "client_salvanza_pc", "salvanza", c.id, f"PC {p.nome} del cliente {c.codice}: gettone rifatto")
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
    db.commit()
    _audit(db, request, user, "client_salvanza_revoca", "salvanza", c.id, f"PC {p.nome} del cliente {c.codice}: gettone revocato")
    return {"ok": True}
