"""Un giro della replica via PBS (3.53.0, Riccardo 13/12/2026).

Sequenza:
1. namespace `dapx-replica` sul PBS e storage PBS `dapx-rpbs-<id>` sul cluster sorgente;
2. `vzdump` della VM in quel namespace;
3. se si legge dal PBS di destinazione: `proxmox-backup-manager pull` dal remote configurato là;
4. primo giro: `qmrestore` completo con la mappatura (id, nome, storage per disco, reti, snippet),
   poi gli indici dello snapshot diventano la base; giri dopo: l'applicatore sul nodo di destinazione
   scrive solo i blocchi cambiati (`applicatore.py`, freni descritti là);
5. potatura del namespace (restano gli ultimi `TIENI` backup della VM);
6. esito sulla strada standard: `send_job_notification` (mail, riepilogo, riga DAREPL_JOB_RESULT
   verso Graylog e Radar) con tipo `recovery`, la famiglia del recupero da PBS.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import shlex
from datetime import datetime
from pathlib import Path
from typing import Optional

from sqlalchemy import or_

from database import JobLog, Node, ReplicaPBSJob, SessionLocal
from services.argomenti_sicuri import id_storage
from services.ssh_service import ssh_service

logger = logging.getLogger(__name__)

NAMESPACE = "dapx-replica"
TAG = "dapx-replica-pbs"
TIENI = 3
CARTELLA_NODO = "/var/lib/dapx-replica-pbs"
_APPLICATORE = Path(__file__).with_name("applicatore.py")
_SNAP_RE = re.compile(r"(vm/\d+/\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)")
_BRIDGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.\-]{0,15}$")
_REMOTE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$")


class ErroreGiro(Exception):
    pass


# ------------------------------------------------------------------ funzioni pure (provate)

def con_nome(vmid: int, nome: Optional[str]) -> str:
    """«334 DA-SMTP»: mai il solo id di una VM nei messaggi."""
    return f"{vmid} {nome}" if nome else str(vmid)


def copie_da_tenere(valori) -> int:
    """Quanti backup restano sul PBS. Due job sulla stessa VM hanno lo stesso gruppo di backup:
    vale il numero più alto, così nessuno dei due toglie le copie dell'altro."""
    return max([int(v or TIENI) for v in valori] or [TIENI])


def nome_storage(pbs_node_id: int) -> str:
    return f"dapx-rpbs-{int(pbs_node_id)}"


def snapshot_da_output(testo: str, vmid: int) -> Optional[str]:
    """L'ultimo `vm/<id>/<tempo>` della VM che compare nell'output di vzdump o di pvesm list."""
    trovati = [s for s in _SNAP_RE.findall(testo or "") if s.split("/")[1] == str(vmid)]
    return max(trovati) if trovati else None


def snapshot_del_backup(testo: str, vmid: int) -> Optional[str]:
    """Lo snapshot creato da QUESTO vzdump, o None se vzdump non ha fatto il backup della VM.

    20/12/2026: lanciato su un nodo dove la VM non c'è più, vzdump non stampa niente ed esce 0;
    il vecchio ripiego sull'ultimo backup del PBS faceva risultare «riuscito, 0 blocchi» un giro
    che non aveva copiato niente (VM 334, 533, 110 di Domarc ferme per un giorno senza avvisi).
    """
    if not re.search(rf"Finished Backup of VM {int(vmid)}\b", testo or ""):
        return None
    return snapshot_da_output(testo, vmid)


def nodo_della_vm(vm_del_cluster: Optional[dict], vmid: int, registrato: str,
                  censiti: dict, nome: Optional[str] = None) -> tuple[Optional[str], Optional[str]]:
    """(nome del nodo da cui fare il backup, errore). Funzione pura.

    `vm_del_cluster`: vmid → nodo PVE, None se il cluster non ha risposto (si resta sul registrato:
    se la VM non c'è, il controllo sull'output di vzdump ferma il giro). `censiti`: nome → Node.
    """
    if vm_del_cluster is None:
        return registrato, None
    nodo = vm_del_cluster.get(int(vmid))
    vm = con_nome(vmid, nome)
    if nodo is None:
        return None, (f"la VM {vm} non è più nel cluster di {registrato} (spostata fuori o cancellata): "
                      f"rivedere o spegnere il job")
    if nodo == registrato:
        return registrato, None
    if nodo not in censiti:
        return None, (f"la VM {vm} ora è su {nodo}, che non è censito in DA-PXREPL: "
                      f"censire il nodo col suo nome Proxmox o riportare la VM")
    return nodo, None


def rimappa_rete(valore: str, bridge: Optional[str], vlan: Optional[int], staccata: bool) -> str:
    """Riscrive `netN` della replica: bridge, VLAN e link_down; il resto resta com'è."""
    pezzi = [p for p in valore.split(",") if p]
    fuori = {"link_down"} | ({"bridge"} if bridge else set()) | ({"tag"} if vlan is not None else set())
    tenuti = [p for p in pezzi if p.split("=", 1)[0] not in fuori]
    if bridge:
        if not _BRIDGE_RE.match(bridge):
            raise ErroreGiro(f"bridge non valido: {bridge!r}")
        tenuti.append(f"bridge={bridge}")
    if vlan is not None and int(vlan) > 0:
        if not 1 <= int(vlan) <= 4094:
            raise ErroreGiro(f"VLAN non valida: {vlan!r}")
        tenuti.append(f"tag={int(vlan)}")
    if staccata:
        tenuti.append("link_down=1")
    return ",".join(tenuti)


def descrizione(job: ReplicaPBSJob) -> str:
    return f"{TAG} job={job.id} sorgente=vm/{job.vm_id} — replica via PBS di DA-PXREPL, non modificare i dischi"


def replica_del_job(config: str, job: ReplicaPBSJob) -> bool:
    """La VM porta il segno di questo job: tag, `job=<id>` esatto e la stessa VM di origine."""
    tag = re.search(r"^tags:\s*(.*)$", config, re.M)
    return bool(tag and TAG in re.split(r"[;,\s]+", tag.group(1))
                and re.search(rf"\bjob={int(job.id)}\b", config)
                and re.search(rf"sorgente=vm/{int(job.vm_id)}\b", config))


def ripristino_interrotto(config: str, segno: str, vmid: int) -> bool:
    """Una VM con solo `lock: create` (qmrestore morto) che il segno sul nodo dice nostra."""
    righe = [r for r in config.splitlines() if r.strip()]
    return (segno or "").strip() == str(vmid) and any(r.strip() == "lock: create" for r in righe) and not any(
        r.startswith("tags:") for r in righe)


def comando_applicatore(azione: str, spec: dict) -> str:
    codice = base64.b64encode(_APPLICATORE.read_bytes()).decode()
    arg = base64.b64encode(json.dumps(spec).encode()).decode()
    return (f"mkdir -p {CARTELLA_NODO} && chmod 700 {CARTELLA_NODO} && "
            f"echo {codice} | base64 -d > {CARTELLA_NODO}/applicatore.py && "
            f"python3 {CARTELLA_NODO}/applicatore.py {azione} {arg}")


def esito_applicatore(stdout: str) -> dict:
    for riga in reversed((stdout or "").splitlines()):
        if riga.startswith("RISULTATO "):
            return json.loads(riga[len("RISULTATO "):])
    return {"ok": False, "errore": "l'applicatore non ha dato un esito (output: " + (stdout or "")[-300:] + ")"}


# ------------------------------------------------------------------ ssh

async def _ssh(node: Node, cmd: str, timeout: int = 600):
    return await ssh_service.execute(hostname=node.hostname, command=cmd, port=node.ssh_port,
                                     username=node.ssh_user, key_path=node.ssh_key_path, timeout=timeout)


async def _ssh_ok(node: Node, cmd: str, cosa: str, timeout: int = 600) -> str:
    r = await _ssh(node, cmd, timeout)
    if not r.success:
        raise ErroreGiro(f"{cosa} su {node.name}: {(r.stderr or r.stdout or '').strip()[-400:]}")
    return r.stdout


async def assicura_namespace(pbs: Node, datastore: str) -> None:
    ds = id_storage(datastore)
    r = await _ssh(pbs, f"proxmox-backup-debug api create /admin/datastore/{ds}/namespace --name {NAMESPACE} --output-format json 2>&1", 120)
    if not r.success and "already exists" not in (r.stdout + r.stderr):
        raise ErroreGiro(f"namespace {NAMESPACE} su {pbs.name}: {(r.stdout or r.stderr).strip()[-300:]}")


async def assicura_storage(pve: Node, pbs: Node, datastore: str) -> str:
    """Storage PBS del cluster di `pve` che punta al namespace della replica. Nome fisso per PBS."""
    nome = nome_storage(pbs.id)
    if (await _ssh(pve, f"pvesm status --storage {nome} >/dev/null 2>&1", 60)).success:
        return nome
    parti = ["pvesm", "add", "pbs", nome, "--server", shlex.quote(pbs.hostname),
             "--datastore", id_storage(datastore), "--namespace", NAMESPACE, "--content", "backup",
             "--username", shlex.quote(pbs.pbs_username or f"{pbs.ssh_user}@pam")]
    if pbs.pbs_fingerprint:
        parti += ["--fingerprint", shlex.quote(pbs.pbs_fingerprint)]
    if pbs.pbs_password:
        parti += ["--password", shlex.quote(pbs.pbs_password)]
    r = await _ssh(pve, " ".join(parti) + " 2>&1", 120)  # comando con password: mai nel log
    if not r.success and "already defined" not in (r.stdout or ""):
        uscita = (r.stdout or r.stderr or "").replace(pbs.pbs_password or "\0", "***")
        raise ErroreGiro(f"storage {nome} su {pve.name}: {uscita.strip()[-300:]}")
    return nome


async def ultimo_snapshot(pve: Node, storage: str, vmid: int) -> Optional[str]:
    out = await _ssh_ok(pve, f"pvesm list {storage} --vmid {int(vmid)} --content backup 2>&1", "elenco backup", 300)
    return snapshot_da_output(out, vmid)


async def pota(pbs: Node, datastore: str, vmid: int, tieni: int = TIENI) -> None:
    ds = id_storage(datastore)
    r = await _ssh(pbs, f"proxmox-backup-debug api create /admin/datastore/{ds}/prune --backup-type vm "
                    f"--backup-id {int(vmid)} --ns {NAMESPACE} --keep-last {max(1, int(tieni))} --output-format json 2>&1", 300)
    if not r.success:  # la replica è riuscita: le copie in più non la rendono fallita, ma si deve sapere
        logger.warning(f"[replica PBS] potatura dei backup della VM {vmid} su {pbs.name} non riuscita: "
                       f"{(r.stdout or r.stderr or '').strip()[-300:]}")


# ------------------------------------------------------------------ fasi

async def fase_backup(job: ReplicaPBSJob, src: Node, storage: str) -> str:
    modo = job.backup_mode if job.backup_mode in ("snapshot", "suspend", "stop") else "snapshot"
    out = await _ssh_ok(src, f"vzdump {int(job.vm_id)} --storage {storage} --mode {modo} 2>&1",
                        f"backup della VM {con_nome(job.vm_id, job.vm_name)}", 6 * 3600)
    snap = snapshot_del_backup(out, job.vm_id)
    if not snap:
        coda = " | ".join(r for r in (out or "").strip().splitlines()[-4:]) or "nessun output"
        raise ErroreGiro(f"vzdump su {src.name} non ha fatto il backup della VM {con_nome(job.vm_id, job.vm_name)} ({coda[:300]})")
    return snap


async def segui_la_vm(db, job: ReplicaPBSJob, src: Node) -> tuple[Node, Optional[str]]:
    """Il job è della VM, non dell'host: se la VM è su un altro nodo censito il backup parte da lì
    e il job si aggiorna; se è fuori dal cluster o su un nodo non censito il giro si ferma."""
    from services.vm_locator import _mappa_del_cluster_di

    mappa = await _mappa_del_cluster_di(ssh_service, db, src)
    censiti = {n.name: n for n in db.query(Node).filter(Node.is_active == True,  # noqa: E712
                                                        Node.node_type == "pve").all()}
    nome, errore = nodo_della_vm(mappa.vm if mappa is not None else None, job.vm_id, src.name, censiti,
                                job.vm_name)
    if errore:
        raise ErroreGiro(errore)
    if nome == src.name:
        return src, None
    nuovo = censiti[nome]
    job.source_node_id = nuovo.id
    return nuovo, f"la VM {con_nome(job.vm_id, job.vm_name)} è passata da {src.name} a {nuovo.name}: il job ora parte da lì"


async def fase_pull(job: ReplicaPBSJob, pbs_l: Node, snap: str) -> None:
    store = id_storage(job.pbs_lettura_datastore or pbs_l.pbs_datastore or "")
    remote = job.pbs_lettura_remote or ""
    rstore = id_storage(job.pbs_lettura_remote_store or job.pbs_datastore or "")
    if not _REMOTE_RE.match(remote):
        raise ErroreGiro(f"remote non valido: {remote!r}")
    await assicura_namespace(pbs_l, store)
    await _ssh_ok(pbs_l, f"proxmox-backup-manager pull {remote} {rstore} {store} --ns {NAMESPACE} "
                         f"--remote-ns {NAMESPACE} --group-filter group:vm/{int(job.vm_id)} --transfer-last 1 "
                         f"--remove-vanished false 2>&1", "copia verso il PBS di destinazione", 6 * 3600)


async def _esigi_replica_ferma(job: ReplicaPBSJob, dest: Node) -> None:
    """Prima di togliere la replica: dev'essere spenta, e nessun giro deve starci scrivendo.

    Una replica accesa può essere la macchina che lavora al posto dell'originale: prima il primo giro
    la spegneva e la cancellava. Uno stato non letto vale come accesa.
    """
    vm = con_nome(job.dest_vm_id, job.dest_vm_name)
    stato = await _ssh(dest, f"qm status {int(job.dest_vm_id)} 2>&1", 60)
    letto = (stato.stdout or "").strip()
    if not stato.success or letto != "status: stopped":
        raise ErroreGiro(f"la replica {vm} su {dest.name} non risulta spenta ({letto[:80] or 'stato non letto'}): "
                         f"per rifare il primo giro va spenta a mano, il suo disco verrà sostituito")
    blocco = f"{CARTELLA_NODO}/job-{int(job.id)}/blocco"
    if not (await _ssh(dest, f"[ ! -e {blocco} ] || flock -n {blocco} true", 30)).success:
        raise ErroreGiro(f"un giro precedente sta ancora scrivendo sulla replica {vm}: riprovare quando finisce")


async def fase_primo_giro(job: ReplicaPBSJob, dest: Node, storage: str, snap: str) -> dict:
    vmid = int(job.dest_vm_id)
    segno = f"{CARTELLA_NODO}/job-{int(job.id)}/ripristino"
    stato = await _ssh(dest, f"qm config {vmid} 2>/dev/null", 60)
    if stato.success and stato.stdout.strip():
        if replica_del_job(stato.stdout, job):
            await _esigi_replica_ferma(job, dest)
            await _ssh_ok(dest, f"qm unlock {vmid} >/dev/null 2>&1; "
                                f"qm destroy {vmid} --purge 2>&1", "rimozione della replica da rifare", 900)
        elif ripristino_interrotto(stato.stdout, (await _ssh(dest, f"cat {segno} 2>/dev/null", 30)).stdout, vmid):
            # un nostro qmrestore morto a metà (es. servizio riavviato): resta solo `lock: create`
            logger.warning(f"[replica PBS {job.id}] ripristino interrotto della VM {vmid}: la tolgo e lo rifaccio")
            await _ssh_ok(dest, f"qm unlock {vmid} 2>&1; qm destroy {vmid} --purge 2>&1",
                          "rimozione del ripristino interrotto", 900)
        else:
            raise ErroreGiro(f"su {dest.name} la VM {con_nome(vmid, _config(stato.stdout).get('name'))} esiste già e non è di questo job")
    await _ssh_ok(dest, f"mkdir -p {CARTELLA_NODO}/job-{int(job.id)} && echo {vmid} > {segno}",
                  "segno del ripristino", 30)
    await _ssh_ok(dest, f"qmrestore {storage}:backup/{snap} {vmid} --storage {id_storage(job.dest_storage)} "
                        f"--unique 1 2>&1", "ripristino completo", 24 * 3600)
    # il segno subito: se un passo dopo fallisce, il prossimo giro riconosce la VM come sua e la rifà
    await _ssh_ok(dest, f"qm set {vmid} --onboot 0 --tags {TAG} --description {shlex.quote(descrizione(job))} 2>&1",
                  "segno della replica", 120)
    cfg = _config(await _ssh_ok(dest, f"qm config {vmid}", "lettura della replica", 60))

    # storage per disco e formato raw
    for chiave, valore in cfg.items():
        if not re.fullmatch(r"(scsi|virtio|sata|ide|efidisk|tpmstate)\d+", chiave) or "media=cdrom" in valore:
            continue
        volid = valore.split(",")[0]
        voluto = (job.dischi_storage or {}).get(chiave) or job.dest_storage
        percorso = (await _ssh_ok(dest, f"pvesm path {shlex.quote(volid)}", "percorso del disco", 60)).strip()
        if volid.split(":")[0] != voluto or not (percorso.startswith("/dev/") or percorso.endswith(".raw")):
            await _ssh_ok(dest, f"qm disk move {vmid} {chiave} {id_storage(voluto)} --format raw --delete 1 2>&1",
                          f"spostamento del disco {chiave}", 12 * 3600)

    # identità e mappatura
    nome = re.sub(r"[^A-Za-z0-9.\-]", "-", job.dest_vm_name or f"{job.vm_name or job.vm_id}-replica")[:60]
    parti = [f"qm set {vmid}", f"--name {shlex.quote(nome)}", "--onboot 0", f"--tags {TAG}",
             f"--description {shlex.quote(descrizione(job))}"]
    for chiave, valore in cfg.items():
        if re.fullmatch(r"net\d+", chiave):
            m = (job.reti or {}).get(chiave) or {}
            parti.append(f"--{chiave} {shlex.quote(rimappa_rete(valore, m.get('bridge'), m.get('vlan'), bool(job.rete_staccata)))}")
    da_togliere = [k for k, f in (("cicustom", job.togli_cicustom), ("hookscript", job.togli_hookscript)) if f and k in cfg]
    if da_togliere:
        parti.append(f"--delete {','.join(da_togliere)}")
    await _ssh_ok(dest, " ".join(parti) + " 2>&1", "mappatura della replica", 120)
    await _ssh(dest, f"rm -f {segno}", 30)

    spec = {"storage": storage, "snapshot": snap, "vmid": vmid, "job_id": job.id,
            "stato_dir": f"{CARTELLA_NODO}/job-{job.id}"}
    esito = esito_applicatore((await _ssh(dest, comando_applicatore("indici", spec), 600)).stdout)
    if not esito.get("ok"):
        raise ErroreGiro(f"indici di partenza: {esito.get('errore')}")
    return {"primo_giro": True, "dischi": esito.get("dischi", [])}


async def fase_giro(job: ReplicaPBSJob, dest: Node, storage: str, snap: str, applica: bool = True) -> dict:
    spec = {"storage": storage, "snapshot": snap, "vmid": int(job.dest_vm_id), "job_id": job.id,
            "stato_dir": f"{CARTELLA_NODO}/job-{job.id}", "applica": applica}
    r = await _ssh(dest, comando_applicatore("giro", spec), 12 * 3600)
    esito = esito_applicatore(r.stdout)
    if not esito.get("ok"):
        raise ErroreGiro(esito.get("errore") or "giro non riuscito")
    return esito


def _config(testo: str) -> dict:
    out = {}
    for riga in testo.splitlines():
        if riga.startswith("#") or ": " not in riga:
            continue
        k, _, v = riga.partition(": ")
        out[k.strip()] = v.strip()
    return out


def _mib(byte: int) -> str:
    return f"{byte / 2**30:.2f} GiB" if byte >= 2**30 else f"{byte / 2**20:.0f} MiB"


# ------------------------------------------------------------------ giro completo

def chiudi_giri_appesi() -> int:
    """All'avvio nessun giro è in corso: le righe rimaste «started» (servizio riavviato o
    aggiornato a metà giro) diventano «failed» e il job torna fermo. Prima restavano
    aperte per sempre e la dashboard le mostrava come corse mai concluse (Riccardo, 14/12)."""
    db = SessionLocal()
    try:
        n = 0
        for log in db.query(JobLog).filter(JobLog.job_type == "replica_pbs", JobLog.status == "started").all():
            log.status, log.completed_at = "failed", log.completed_at or datetime.utcnow()
            log.error = "giro interrotto da un riavvio del servizio"
            n += 1
        for job in db.query(ReplicaPBSJob).filter(ReplicaPBSJob.current_status == "running").all():
            job.current_status, job.fase = "idle", None
            job.last_status, job.last_error = "failed", "giro interrotto da un riavvio del servizio"
        db.commit()
        return n
    finally:
        db.close()


def prenota_giro(db, job_id: int) -> bool:
    """Segna il job «in corso» in un colpo solo. False se lo era già: due avvii ravvicinati
    (doppio clic, o a mano mentre scatta l'orario) facevano partire due giri sulla stessa replica."""
    n = db.query(ReplicaPBSJob).filter(
        ReplicaPBSJob.id == job_id,
        or_(ReplicaPBSJob.current_status.is_(None), ReplicaPBSJob.current_status != "running"),
    ).update({"current_status": "running"}, synchronize_session=False)
    db.commit()
    return bool(n)


async def esegui_giro(job_id: int, triggered_by: Optional[int] = None, manuale: bool = False) -> None:
    from services.notification_service import notification_service

    db = SessionLocal()
    log = None
    inizio = datetime.utcnow()
    try:
        prenotato = prenota_giro(db, job_id)
    except Exception:
        db.close()
        raise
    if not prenotato:
        logger.info(f"[replica PBS {job_id}] giro già in corso (o job tolto): non ne parte un altro")
        db.close()
        return
    try:
        job = db.query(ReplicaPBSJob).filter(ReplicaPBSJob.id == job_id).first()
        if not job:
            return
        src = db.get(Node, job.source_node_id)
        pbs = db.get(Node, job.pbs_node_id)
        dest = db.get(Node, job.dest_node_id)
        pbs_l = db.get(Node, job.pbs_lettura_node_id) if job.pbs_lettura_node_id else None
        if not (src and pbs and dest) or (job.pbs_lettura_node_id and not pbs_l):
            raise ErroreGiro("nodo sorgente, PBS o destinazione non trovato")
        log = JobLog(job_type="replica_pbs", job_id=job.id, node_name=f"{src.name} -> {dest.name}",
                     dataset=f"vm/{job.vm_id}", status="started", triggered_by=triggered_by,
                     trigger_source="manual" if manuale else "scheduled",
                     message=f"Replica via PBS della VM {con_nome(job.vm_id, job.vm_name)} verso {dest.name} "
                             f"(VM {con_nome(job.dest_vm_id, job.dest_vm_name)})")
        db.add(log)
        job.current_status, job.last_run, job.fase = "running", inizio, "backup"
        db.commit()

        src, spostata = await segui_la_vm(db, job, src)
        if spostata:
            logger.info(f"[replica PBS {job.id}] {spostata}")
            log.node_name, log.message = f"{src.name} -> {dest.name}", f"{log.message}. {spostata}"
            db.commit()

        ds = job.pbs_datastore or pbs.pbs_datastore or ""
        await assicura_namespace(pbs, ds)
        st_src = await assicura_storage(src, pbs, ds)
        snap = await fase_backup(job, src, st_src)
        job.ultimo_backup_at = datetime.utcnow()
        lettura = pbs
        if pbs_l:
            job.fase = "copia sul PBS di destinazione"
            db.commit()
            await fase_pull(job, pbs_l, snap)
            lettura = pbs_l
        ds_l = (job.pbs_lettura_datastore or pbs_l.pbs_datastore) if pbs_l else ds
        st_dest = await assicura_storage(dest, lettura, ds_l)

        if not job.primo_giro_fatto:
            job.fase = "primo giro: ripristino completo"
            db.commit()
            esito = await fase_primo_giro(job, dest, st_dest, snap)
            job.primo_giro_fatto, job.replica_coerente = True, True
            blocchi, byte = None, None
            dettaglio = f"Primo giro: ripristino completo di {snap}, dischi {', '.join(esito['dischi'])}"
        else:
            job.fase = "scrittura dei blocchi cambiati"
            db.commit()
            try:
                esito = await fase_giro(job, dest, st_dest, snap)
            except ErroreGiro as e:
                if "bloccata" in str(e):
                    job.replica_coerente = False
                raise
            job.replica_coerente = True
            blocchi = sum(d["blocchi"] for d in esito["dischi"])
            byte = sum(d["byte"] for d in esito["dischi"])
            dettaglio = "; ".join(f"{d['disco']}: {d['blocchi']}/{d['totale']} blocchi" for d in esito["dischi"])
            dettaglio = f"{snap} — {dettaglio} in {esito.get('secondi')} s"

        job.fase = "potatura"
        db.commit()
        tieni = copie_da_tenere(r.tieni for r in db.query(ReplicaPBSJob).filter(
            ReplicaPBSJob.vm_id == job.vm_id).all())
        await pota(pbs, ds, job.vm_id, tieni)
        if pbs_l:
            await pota(pbs_l, ds_l, job.vm_id, tieni)

        durata = int((datetime.utcnow() - inizio).total_seconds())
        job.ultimo_snapshot = snap.rsplit("/", 1)[1]
        job.last_status, job.last_error, job.last_duration = "success", None, durata
        job.last_blocchi, job.last_byte = blocchi, byte
        job.run_count = (job.run_count or 0) + 1
        job.consecutive_failures = 0
        log.status, log.message, log.duration = "success", dettaglio, durata
        log.backup_id, log.completed_at = snap, datetime.utcnow()
        log.transferred = _mib(byte) if byte is not None else None
        db.commit()
        await _notifica(notification_service, job, src, dest, "success", durata, None, dettaglio, log.transferred)
    except Exception as e:  # noqa: BLE001 - ogni guasto diventa un esito «failed» visibile
        msg = str(e) if isinstance(e, ErroreGiro) else f"{type(e).__name__}: {e}"
        logger.error(f"[replica PBS {job_id}] {msg}")
        try:
            job = db.query(ReplicaPBSJob).filter(ReplicaPBSJob.id == job_id).first()
            durata = int((datetime.utcnow() - inizio).total_seconds())
            if job:
                job.last_status, job.last_error, job.last_duration = "failed", msg[:2000], durata
                job.error_count = (job.error_count or 0) + 1
                job.consecutive_failures = (job.consecutive_failures or 0) + 1
            if log:
                log.status, log.error, log.duration = "failed", msg[:2000], durata
                log.message = f"Replica via PBS non riuscita (fase: {job.fase if job else '?'})"
                log.completed_at = datetime.utcnow()
            db.commit()
            if job:
                src, dest = db.get(Node, job.source_node_id), db.get(Node, job.dest_node_id)
                await _notifica(notification_service, job, src, dest, "failed", durata, msg, None, None)
        except Exception as e2:  # noqa: BLE001
            logger.error(f"[replica PBS {job_id}] esito non registrato: {e2}")
    finally:
        try:
            job = db.query(ReplicaPBSJob).filter(ReplicaPBSJob.id == job_id).first()
            if job:
                job.current_status, job.fase = "idle", None
                db.commit()
        finally:
            db.close()


async def _notifica(ns, job, src, dest, stato, durata, errore, dettaglio, trasferiti) -> None:
    await ns.send_job_notification(
        job_name=job.name, status=stato,
        source=f"{src.name if src else '?'}:vm/{job.vm_id}",
        destination=f"{dest.name if dest else '?'}:vm/{job.dest_vm_id}",
        duration=durata, error=errore, details=dettaglio, job_id=job.id,
        is_scheduled=bool(job.schedule), notify_mode=job.notify_mode or "daily",
        transferred=trasferiti, job_type="recovery",
        source_node_name=src.name if src else None, dest_node_name=dest.name if dest else None,
        vm_name=job.vm_name, vm_id=job.vm_id,
    )


# ------------------------------------------------------------------ prova a vuoto

async def prova(job: ReplicaPBSJob, db) -> list[dict]:
    """Controlli senza scrivere niente. Ogni voce: {controllo, ok, dettaglio}."""
    out: list[dict] = []

    def voce(c, ok, d=""):
        out.append({"controllo": c, "ok": bool(ok), "dettaglio": d})

    vm, vm_dest = con_nome(job.vm_id, job.vm_name), con_nome(job.dest_vm_id, job.dest_vm_name)

    src, pbs, dest = db.get(Node, job.source_node_id), db.get(Node, job.pbs_node_id), db.get(Node, job.dest_node_id)
    for nome, n in (("nodo sorgente", src), ("PBS", pbs), ("nodo di destinazione", dest)):
        if not n:
            voce(nome, False, "non trovato")
            return out
        r = await _ssh(n, "echo ok", 30)
        voce(f"{nome} {n.name} raggiungibile", r.success, "" if r.success else (r.stderr or "")[:200])
    try:
        dove, nota = await segui_la_vm(db, job, src)
        db.rollback()  # la prova non scrive: il job si aggiorna al giro vero
        voce(f"VM {vm} nel cluster", True, nota or f"su {dove.name}")
        src = dove
    except ErroreGiro as e:
        voce(f"VM {vm} nel cluster", False, str(e))
    r = await _ssh(src, f"qm config {int(job.vm_id)} >/dev/null 2>&1", 60)
    voce(f"VM {vm} sul nodo {src.name}", r.success)
    r = await _ssh(dest, f"pvesm status --storage {id_storage(job.dest_storage)} 2>&1 | tail -1", 60)
    voce(f"storage {job.dest_storage} sulla destinazione", r.success and "active" in r.stdout, r.stdout.strip()[:200])
    for chiave, st in (job.dischi_storage or {}).items():
        r = await _ssh(dest, f"pvesm status --storage {id_storage(st)} 2>&1 | tail -1", 60)
        voce(f"storage {st} per {chiave}", r.success and "active" in r.stdout, r.stdout.strip()[:200])
    r = await _ssh(dest, f"qm config {int(job.dest_vm_id)} 2>/dev/null", 60)
    if r.success and r.stdout.strip():
        nostra = replica_del_job(r.stdout, job)
        rotta = not nostra and ripristino_interrotto(
            r.stdout, (await _ssh(dest, f"cat {CARTELLA_NODO}/job-{int(job.id)}/ripristino 2>/dev/null", 30)).stdout,
            int(job.dest_vm_id))
        voce(f"VM {vm_dest} sulla destinazione", nostra or rotta,
             "è la replica di questo job" if nostra else
             "ripristino interrotto di questo job: il prossimo giro lo rifà" if rotta else "esiste già e NON è di questo job")
        if nostra:
            r = await _ssh(dest, f"qm status {int(job.dest_vm_id)} 2>&1", 60)
            voce(f"replica {vm_dest} spenta", r.success and r.stdout.strip() == "status: stopped",
                 "" if r.stdout.strip() == "status: stopped" else "finché non è spenta nessun giro ci scrive")
    else:
        voce(f"id {vm_dest} libero sulla destinazione", not job.primo_giro_fatto,
             "" if not job.primo_giro_fatto else "la replica non c'è più: rifare il primo giro")
    r = await _ssh(dest, "command -v proxmox-backup-client python3 >/dev/null && echo ok", 30)
    voce("proxmox-backup-client e python3 sulla destinazione", r.success)
    if job.primo_giro_fatto:
        try:
            lettura = db.get(Node, job.pbs_lettura_node_id) if job.pbs_lettura_node_id else pbs
            ds_l = job.pbs_lettura_datastore or lettura.pbs_datastore if job.pbs_lettura_node_id else (job.pbs_datastore or pbs.pbs_datastore)
            st = await assicura_storage(dest, lettura, ds_l or "")
            snap = await ultimo_snapshot(dest, st, job.vm_id)
            if snap:
                e = await fase_giro(job, dest, st, snap, applica=False)
                voce("giro a vuoto sull'ultimo backup", True,
                     "; ".join(f"{d['disco']}: {d['blocchi']} blocchi da scrivere" for d in e["dischi"]))
        except ErroreGiro as e:
            voce("giro a vuoto sull'ultimo backup", False, str(e)[:300])
    return out
