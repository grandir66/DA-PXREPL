"""Esecuzione job sync (syncoid/BTRFS/PVE native) e monitoraggio."""

from __future__ import annotations

import asyncio
import re
import shlex
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from database import SyncJob
from services.btrfs_service import btrfs_service
from services.scheduler import scheduler_service
from services.syncoid_service import syncoid_service
from services.vm_group_sync_service import (
    continue_vm_group_chain as _continue_vm_group_chain,
    vm_group_sync_complete as _vm_group_sync_complete,
)

logger = logging.getLogger(__name__)

_vm_register_inflight: set[str] = set()

# Una corsa di cui non si riesce a leggere l'esito (nodo muto) resta aperta e si
# riprova; dopo questo tempo dalla partenza si chiude come fallita.
ATTESA_ESITO_IGNOTO = timedelta(hours=12)
_chiusure_in_corso: set[int] = set()


async def send_job_notification_helper(
    job_id: int,
    job_name: str,
    status: str,
    source: str,
    destination: str,
    duration: int = None,
    error: str = None,
    details: str = None,
    is_scheduled: bool = False,
    notify_mode: str = "daily",
    source_node_name: str = None,
    dest_node_name: str = None,
    job_type: str = "sync",
    vm_name: str = None,
    vm_id: int = None,
    transferred: str = None,
    notify_subject: str = None,
):
    """
    Invia notifica per un job di replica usando il notification_service centralizzato.
    
    notify_mode controlla quando inviare:
    - 'always': sempre
    - 'daily': max 1 al giorno per successi
    - 'failure': solo errori
    - 'never': mai
    """
    from services.notification_service import notification_service
    
    await notification_service.send_job_notification(
        job_name=job_name,
        status=status,
        source=source,
        destination=destination,
        duration=duration,
        error=error,
        details=details[:1000] if details else None,
        job_id=job_id,
        is_scheduled=is_scheduled,
        notify_mode=notify_mode,
        job_type=job_type,
        source_node_name=source_node_name,
        dest_node_name=dest_node_name,
        vm_name=vm_name,
        vm_id=vm_id,
        transferred=transferred,
        notify_subject=notify_subject,
    )


# ============== Helper Function per esecuzione job ==============

async def _persist_sync_progress(
    job_id: int,
    log_entry_id: int,
    progress: Dict[str, Any],
) -> None:
    """Salva avanzamento replica nel log e nel job (best-effort)."""
    from database import SessionLocal, SyncJob, JobLog

    ts = datetime.utcnow().strftime("%H:%M:%S")
    line = (
        f"[{ts}] Avanzamento: {progress['percent']}% "
        f"({progress['dest_human']} scritti su {progress['source_human']} sorgente)"
    )
    db = SessionLocal()
    try:
        job = db.query(SyncJob).filter(SyncJob.id == job_id).first()
        log = db.query(JobLog).filter(JobLog.id == log_entry_id).first()
        if job:
            job.last_transferred = progress["label"]
        if log:
            prev = log.output or ""
            if line not in prev:
                log.output = prev + ("\n" if prev else "") + line
        db.commit()
    except Exception as e:
        logger.debug(f"persist progress job {job_id}: {e}")
        try:
            db.rollback()
        except Exception:
            pass
    finally:
        db.close()


async def _poll_sync_progress(
    stop_event: asyncio.Event,
    job_id: int,
    log_entry_id: int,
    source_node,
    dest_node,
    source_dataset: str,
    dest_dataset: str,
    interval: int = 30,
) -> None:
    """Polling ogni `interval` secondi del rapporto used/refer ZFS."""
    while not stop_event.is_set():
        try:
            progress = await syncoid_service.get_replication_progress(
                executor_host=source_node.hostname,
                executor_port=source_node.ssh_port,
                executor_user=source_node.ssh_user,
                executor_key=source_node.ssh_key_path,
                source_dataset=source_dataset,
                dest_host=dest_node.hostname,
                dest_port=dest_node.ssh_port,
                dest_user=dest_node.ssh_user,
                dest_key=dest_node.ssh_key_path,
                dest_dataset=dest_dataset,
            )
            if progress:
                await _persist_sync_progress(job_id, log_entry_id, progress)
        except Exception as e:
            logger.debug(f"poll progress job {job_id}: {e}")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            break
        except asyncio.TimeoutError:
            continue


def _dest_zfs_pool_for_job(job: SyncJob) -> str:
    """Pool/dataset Proxmox per i volumi replicati (es. ZFS-LARGE/replica)."""
    parts = (job.dest_dataset or "").split("/")
    if len(parts) >= 2:
        return "/".join(parts[:-1])
    return parts[0] if parts else ""


def dischi_del_gruppo(db, job) -> list:
    """(volume, storage di destinazione, dataset di destinazione) per ogni disco
    replicato della VM: alla registrazione ognuno va sul SUO storage, anche se
    all'origine l'EFI sta su uno storage diverso dagli altri."""
    gemelli = [job]
    if job.vm_group_id:
        gemelli = db.query(SyncJob).filter(SyncJob.vm_group_id == job.vm_group_id).order_by(SyncJob.id).all() or [job]
    return [
        (
            (g.source_dataset or "").rpartition("/")[2],
            g.dest_storage or job.dest_storage,
            _dest_zfs_pool_for_job(g),
        )
        for g in gemelli if g.dest_node_id == job.dest_node_id and g.source_dataset
    ]


def nota_registrazione_vm(
    msg: str, target_vmid, config_esistente: str | None,
    dest_dataset: str | None, dest_node_name: str,
) -> str:
    """La nota da accodare al log quando la registrazione non è andata.

    «VMID già in uso» non è un fallimento se la VM che c'è è proprio la
    replica, cioè se nella sua config c'è già il disco di questo job: in un'installazione
    l'8/11/2026 la 9114 era a posto e il riepilogo diceva «Registrazione VM
    fallita». Se il disco non c'è, il VMID è di un'altra VM e resta errore."""
    if "già in uso" in (msg or "") and config_esistente is not None:
        disco = (dest_dataset or "").rstrip("/").rsplit("/", 1)[-1]
        if disco and re.search(rf":{re.escape(disco)}(,|\s|$)", config_esistente, re.M):
            return f" | VM {target_vmid} già registrata su {dest_node_name}"
        return (
            f" | Registrazione VM fallita: VMID {target_vmid} occupato da "
            f"un'altra VM su {dest_node_name} (il disco {disco} non c'è)"
        )
    return f" | Registrazione VM fallita: {msg}"


async def _try_register_vm_after_sync(job_id: int, log_entry_id: int) -> None:
    """Registra la VM su Proxmox quando la sync (e tutti i dischi gemelli) sono OK."""
    from database import SessionLocal, SyncJob, Node, JobLog, SyncMethod
    from services.proxmox_service import proxmox_service
    from services.ssh_service import ssh_service

    db = SessionLocal()
    reg_key = None
    try:
        job = db.query(SyncJob).filter(SyncJob.id == job_id).first()
        log = db.query(JobLog).filter(JobLog.id == log_entry_id).first()
        if not job or not log:
            return
        if not job.register_vm or not job.vm_id:
            return
        sync_method = job.sync_method or SyncMethod.SYNCOID.value
        if sync_method in (SyncMethod.BTRFS_SEND.value, SyncMethod.PVE_NATIVE.value):
            return
        if (job.last_status or "").lower() != "success":
            return
        if not _vm_group_sync_complete(db, job):
            note = " | Registrazione VM in attesa: sync di tutti i dischi del gruppo non completata"
            if note not in (log.message or ""):
                log.message = (log.message or "") + note
                db.commit()
            return

        target_vmid = job.dest_vm_id or job.vm_id
        reg_key = f"{job.dest_node_id}:{target_vmid}"
        if reg_key in _vm_register_inflight:
            return
        _vm_register_inflight.add(reg_key)

        source_node = db.query(Node).filter(Node.id == job.source_node_id).first()
        dest_node = db.query(Node).filter(Node.id == job.dest_node_id).first()
        if not source_node or not dest_node:
            return

        # La config si legge da dove la VM sta ADESSO (il job segue la VM,
        # 3.23.0): la riconciliazione può arrivare qui senza una sync in mezzo.
        from services.vm_locator import risolvi_nodo_sorgente, persisti_spostamento

        posizione = await risolvi_nodo_sorgente(db, job, source_node, dest_node, ssh_service=ssh_service)
        if posizione.esito == "rifiutata":
            nota = f" | Registrazione VM non possibile: {posizione.messaggio}"
            if nota not in (log.message or ""):
                log.message = (log.message or "") + nota
                db.commit()
            return
        if posizione.spostata:
            persisti_spostamento(db, job, posizione.nodo)
            db.commit()
            source_node = posizione.nodo

        vm_type = job.vm_type or "qemu"
        config_path = (
            f"/etc/pve/qemu-server/{job.vm_id}.conf"
            if vm_type == "qemu"
            else f"/etc/pve/lxc/{job.vm_id}.conf"
        )
        config_result = await ssh_service.execute(
            hostname=source_node.hostname,
            command=f"cat {config_path} 2>/dev/null",
            port=source_node.ssh_port,
            username=source_node.ssh_user,
            key_path=source_node.ssh_key_path,
            timeout=30,
        )
        if not config_result.success or not config_result.stdout.strip():
            log.message = (log.message or "") + " | Config VM non trovata su sorgente"
            db.commit()
            return

        salva_fotografia_originale(db, job, config_result.stdout)

        dest_zfs_pool = _dest_zfs_pool_for_job(job)
        try:
            dest_bridges = await proxmox_service.get_node_bridges(
                hostname=dest_node.hostname,
                port=dest_node.ssh_port,
                username=dest_node.ssh_user,
                key_path=dest_node.ssh_key_path,
            )
        except Exception:
            dest_bridges = None

        success, msg, warnings = await proxmox_service.register_vm(
            hostname=dest_node.hostname,
            vmid=target_vmid,
            vm_type=vm_type,
            config_content=config_result.stdout,
            source_storage=job.source_storage,
            dest_storage=job.dest_storage,
            dest_zfs_pool=dest_zfs_pool,
            vm_name_suffix=job.dest_vm_name_suffix,
            new_name=getattr(job, "dest_vm_name", None),
            force_cpu_host=bool(getattr(job, "force_cpu_host", True)),
            dest_node_bridges=dest_bridges,
            dest_bridge=getattr(job, "dest_bridge", None),
            dest_vlan=getattr(job, "dest_vlan", None),
            dischi_replicati=dischi_del_gruppo(db, job),
            source_hostname=source_node.hostname,
            source_vmid=job.vm_id,
            port=dest_node.ssh_port,
            username=dest_node.ssh_user,
            key_path=dest_node.ssh_key_path,
        )

        if success:
            salva_identita_replica(db, job, config_result.stdout, source_node.hostname, target_vmid)
            vm_info = f"VM {target_vmid}" + (
                f" (da {job.vm_id})" if target_vmid != job.vm_id else ""
            )
            log.message = (log.message or "") + f" | {vm_info} registrata su {dest_node.name}"
            if warnings:
                log.message += f" [Avvisi: {'; '.join(warnings)}]"
        else:
            # La riconciliazione ci riprova ogni due minuti: la stessa nota
            # accodata a ogni giro faceva crescere il messaggio senza limite.
            config_esistente = None
            if "già in uso" in (msg or ""):
                letto = await ssh_service.execute(
                    hostname=dest_node.hostname,
                    command=f"qm config {int(target_vmid)} 2>/dev/null",
                    port=dest_node.ssh_port,
                    username=dest_node.ssh_user,
                    key_path=dest_node.ssh_key_path,
                    timeout=15,
                )
                config_esistente = letto.stdout if letto.success else None
            nota = nota_registrazione_vm(
                msg, target_vmid, config_esistente, job.dest_dataset, dest_node.name
            )
            if nota not in (log.message or ""):
                log.message = (log.message or "") + nota
        db.commit()
    except Exception as e:
        logger.warning(f"Registrazione VM post-sync job {job_id}: {e}")
        try:
            db.rollback()
        except Exception:
            pass
    finally:
        if reg_key:
            _vm_register_inflight.discard(reg_key)
        db.close()


def salva_identita_replica(db, job, config_sorgente: str, source_hostname: str, vmid_replica) -> None:
    """Scrive su TUTTI i job del gruppo VM gli uuid della sorgente e della replica.

    La registrazione avviene una volta per gruppo (un job per disco): il dato
    va su ogni riga, o «Attiva DR» lo troverebbe solo dal disco che ha
    registrato. Non alza mai: l'identita' e' anche nella description della
    replica, che resta la prima fonte.
    """
    try:
        from database import SyncJob
        from services.replica_identity import identita_replica

        ident = identita_replica(
            config_sorgente, source_hostname=source_hostname,
            source_vmid=job.vm_id, vmid_replica=vmid_replica,
        )
        gemelli = [job]
        if job.vm_group_id:
            gemelli = db.query(SyncJob).filter(SyncJob.vm_group_id == job.vm_group_id).all() or [job]
        for g in gemelli:
            g.source_smbios_uuid = ident.get("source_smbios_uuid")
            g.source_vmgenid = ident.get("source_vmgenid")
            g.replica_smbios_uuid = ident.get("replica_smbios_uuid")
    except Exception as e:  # pragma: no cover - difensivo
        logger.warning(f"Identita' replica non salvata per job {getattr(job, 'id', '?')}: {e}")


# Stati in cui un ritorno all'originale e' aperto: la replica sta (o puo'
# stare) al posto dell'originale, e una corsa normale originale -> replica
# le riporterebbe il disco indietro (`zfs receive -F`).
RITORNO_APERTO = ("preparazione", "pronto", "scambio", "fallito")


def salva_fotografia_originale(db, job, config_sorgente: str) -> bool:
    """Salva la conf dell'originale su tutti i job del gruppo. True se scritta.

    Non scrive se la conf porta il segno `dapx-replica` (e' una replica
    promossa: coprirebbe la fotografia buona) ne' mentre un ritorno e' aperto.
    Non alza mai: e' un di piu' rispetto alla corsa.
    """
    try:
        from database import SyncJob
        from services.replica_identity import SALE_REPLICA, rimuovi_sezioni_snapshot

        if (job.vm_type or "qemu") != "qemu":
            return False
        if (getattr(job, "ritorno_stato", None) or "") in RITORNO_APERTO:
            return False
        principale = rimuovi_sezioni_snapshot(config_sorgente or "")
        if not principale.strip() or SALE_REPLICA in principale:
            return False
        gemelli = [job]
        if job.vm_group_id:
            gemelli = db.query(SyncJob).filter(SyncJob.vm_group_id == job.vm_group_id).all() or [job]
        adesso = datetime.utcnow()
        for g in gemelli:
            g.source_config_snapshot = principale
            g.source_config_at = adesso
        return True
    except Exception as e:  # pragma: no cover - difensivo
        logger.warning(f"Fotografia della conf non salvata per job {getattr(job, 'id', '?')}: {e}")
        return False


async def fotografa_originale(db, job, source_node) -> bool:
    """Legge la conf dell'originale dal suo nodo e la salva sul gruppo.

    Passo a se', dopo una corsa riuscita: agganciata alla registrazione della
    VM non girava mai per le VM gia' registrate (prova a Domarc del
    24/11/2026: fotografia ferma alla prima corsa). Non alza mai.
    """
    try:
        from services.ssh_service import ssh_service

        if not job.vm_id or (job.vm_type or "qemu") != "qemu":
            return False
        esito = await ssh_service.execute(
            hostname=source_node.hostname,
            command=f"cat /etc/pve/qemu-server/{int(job.vm_id)}.conf 2>/dev/null",
            port=source_node.ssh_port, username=source_node.ssh_user,
            key_path=source_node.ssh_key_path, timeout=20,
        )
        if not esito.success or not (esito.stdout or "").strip():
            return False
        return salva_fotografia_originale(db, job, esito.stdout)
    except Exception as e:  # pragma: no cover - difensivo
        logger.warning(f"Fotografia della conf non letta per job {getattr(job, 'id', '?')}: {e}")
        return False


def repair_terminal_job_log(log, job) -> bool:
    """Allinea status del log se completed_at è valorizzato ma lo status è ancora aperto."""
    status = (log.status or "").lower()
    if status in ("success", "failed"):
        return False
    if not log.completed_at:
        return False
    job_status = (job.last_status or "").lower() if job else ""
    if job_status in ("success", "failed"):
        log.status = job_status
    elif log.error:
        log.status = "failed"
    else:
        log.status = "success"
    note = " [status corretto automaticamente]"
    if note not in (log.message or ""):
        log.message = (log.message or "") + note
    return True


async def _apply_sync_monitor_timeout(
    job_id: int,
    log_entry_id: int,
    still_active: bool,
) -> None:
    """Segna failed un job syncoid il cui monitor ha esaurito il budget (~6h)."""
    from database import SessionLocal, SyncJob, JobLog

    db = SessionLocal()
    try:
        job = db.query(SyncJob).filter(SyncJob.id == job_id).first()
        log = db.query(JobLog).filter(JobLog.id == log_entry_id).first()
        if not job or not log or log.completed_at:
            return
        log.status = "failed"
        log.completed_at = datetime.utcnow()
        suffix = (
            " | Monitor timeout (~6h) — replica ancora attiva sui nodi"
            if still_active
            else " | Monitor timeout (~6h) — replica non più rilevata"
        )
        log.message = (log.message or "") + suffix
        log.error = (log.error or "") + "Monitor timeout (~6h)"
        job.last_status = "failed"
        if hasattr(job, "current_status"):
            try:
                job.current_status = "idle"
            except Exception:
                pass
        job.error_count = (job.error_count or 0) + 1
        job.consecutive_failures = (job.consecutive_failures or 0) + 1
        job.last_run = datetime.utcnow()
        db.commit()
    except Exception as e:
        logger.warning(f"Timeout monitor job {job_id} fallito: {e}")
        try:
            db.rollback()
        except Exception:
            pass
    finally:
        db.close()


async def _finalize_sync_job(
    job_id: int,
    log_entry_id: int,
    dest_node,
    dest_dataset: str,
    job_key: str,
) -> Optional[bool]:
    """Chiude job/log quando la replica non è più attiva sui nodi.

    True riuscita, False fallita, None non si sa (un nodo non risponde): in
    quel caso la corsa resta aperta e chi chiama riprova. «Riuscita» si prova
    con lo snapshot arrivato, non con il dataset che esiste."""
    from database import SessionLocal, SyncJob, JobLog, Node
    from services.prova_replica import Prova, prova_replica

    # Due controlli sulla stessa corsa (quello rimasto e quello riavviato dalla
    # riconciliazione) non la chiudono due volte.
    if log_entry_id in _chiusure_in_corso:
        return None
    _chiusure_in_corso.add(log_entry_id)
    db = SessionLocal()
    try:
        job = db.query(SyncJob).filter(SyncJob.id == job_id).first()
        log = db.query(JobLog).filter(JobLog.id == log_entry_id).first()
        if not job or not log:
            return False
        if log.completed_at:
            repair_terminal_job_log(log, job)
            if hasattr(job, "current_status"):
                try:
                    job.current_status = "idle"
                except Exception:
                    pass
            if (job.last_status or "").lower() == "running":
                ls = (log.status or "").lower()
                job.last_status = ls if ls in ("success", "failed") else "failed"
            db.commit()
            return (log.status or "").lower() == "success"

        source_node = db.query(Node).filter(Node.id == job.source_node_id).first()
        prova = await prova_replica(
            source_node, dest_node, job.source_dataset, dest_dataset,
            avviata=log.started_at, ricorsivo=bool(job.recursive), senza_snapshot_suo=bool(job.no_sync_snap),
        ) if source_node else Prova(False, "il nodo sorgente non è più censito")
        if prova.riuscita is None:
            eta = datetime.utcnow() - (log.started_at or datetime.utcnow())
            if eta < ATTESA_ESITO_IGNOTO:
                logger.info("Job %s: esito non ancora noto, %s", job_id, prova.motivo)
                return None
        ok = prova.riuscita is True
        job.last_status = "success" if ok else "failed"
        if hasattr(job, "current_status"):
            try:
                job.current_status = "idle"
            except Exception:
                pass
        if not ok:
            job.error_count += 1
            job.consecutive_failures += 1
        else:
            job.consecutive_failures = 0
            job.run_count += 1
            # Come a fine corsa normale: senza, la replica completa ripartirebbe
            # da capo ogni volta che dura più del tempo massimo dell'ssh.
            job.richiede_replica_completa = False
            job.da_riallineare = False
        job.last_run = datetime.utcnow()
        log.status = "success" if ok else "failed"
        log.completed_at = datetime.utcnow()
        log.message = (
            (log.message or "")
            + (" | Replica completata" if ok else " | Replica interrotta: la copia di questa corsa non è arrivata in fondo")
        )
        if not ok:
            log.error = (log.error or "") + (
                prova.motivo if prova.riuscita is False
                else f"Esito mai accertato: {prova.motivo}"
            )
        if job.dest_vecchia and prova.riuscita is not None:
            _, nota = await _chiudi_vecchia(job, dest_node, riuscita=ok)
            log.message += f" | Replica completa: {nota}"
        db.commit()
        manca = ""
        if source_node and (job.sync_method or "syncoid") == "syncoid":
            # Le copie da tenere, come a fine corsa normale: fino alla 3.71.0
            # una corsa chiusa qui non ne lasciava nessuna.
            from services import conservazione_copie as _cc
            gia_detto = _cc.NON_CREATA in log.message
            copie = await _cc.chiudi_corsa(
                job, source_node, dest_node, riuscita=ok, non_creata=_cc.NON_CREATA if gia_detto else "",
            )
            if ok:
                log.message += _cc.frase(job, copie)
                manca = copie.problema
                if not job.recursive:
                    from services.potatura_destinazione import pota_replicate_orfani
                    from services.ssh_service import ssh_service
                    potati = await pota_replicate_orfani(
                        ssh_service, source_node, dest_node, job.source_dataset, job.dest_dataset
                    )
                    if potati:
                        log.message += f" | Tolti {potati} snapshot __replicate_ non più alla sorgente"
            db.commit()
        if not ok:
            await _avvisa_interrotta(job, source_node, dest_node, log.error)
        elif manca:
            await _avvisa_interrotta(
                job, source_node, dest_node, f"Replica riuscita, ma la copia da tenere manca: {manca}", stato="warning"
            )
        if ok:
            await _try_register_vm_after_sync(job_id, log_entry_id)
            db2 = SessionLocal()
            try:
                job2 = db2.query(SyncJob).filter(SyncJob.id == job_id).first()
                if job2 and job2.vm_group_id:
                    asyncio.create_task(_continue_vm_group_chain(job2.vm_group_id))
            finally:
                db2.close()
        return ok
    except Exception as e:
        logger.warning(f"Finalize job {job_id} fallito: {e}", exc_info=True)
        try:
            db.rollback()
        except Exception:
            pass
        return None
    finally:
        _chiusure_in_corso.discard(log_entry_id)
        db.close()


async def _chiudi_vecchia(job, dest_node, *, riuscita: bool) -> tuple[bool, str]:
    """Chiude la replica messa da parte e aggiorna il job: (non c'è più niente in sospeso, nota).

    Se la copia nuova è fallita e la vecchia non è tornata al suo posto, il job
    continua a ricordarla: dimenticarla la lascerebbe orfana sul nodo."""
    from services import replica_completa as _rc
    from services.ssh_service import ssh_service

    ok, nota = await _rc.chiudi(ssh_service, dest_node, job.dest_dataset, job.dest_vecchia, riuscita=riuscita)
    logger.info("Job %s: %s", job.id, nota)
    if ok or riuscita or await _rc._esiste(ssh_service, dest_node, job.dest_vecchia) is False:
        job.dest_vecchia = None
    return job.dest_vecchia is None, nota


async def _avvisa_interrotta(job, source_node, dest_node, motivo: str, stato: str = "failed") -> None:
    """La corsa chiusa in sottofondo come fallita, o senza la copia, avvisa come le altre."""
    try:
        await send_job_notification_helper(
            job_id=job.id, job_name=job.name, status=stato,
            source=f"{source_node.name}:{job.source_dataset}",
            destination=f"{dest_node.name}:{job.dest_dataset}",
            duration=None, error=motivo, details=None, is_scheduled=False,
            notify_mode=job.notify_mode or "daily",
            source_node_name=source_node.name, dest_node_name=dest_node.name,
            vm_name=getattr(job, "vm_name", None), vm_id=getattr(job, "vm_id", None),
        )
    except Exception as e:
        logger.warning("Notifica «replica interrotta» job %s: %s", job.id, e)


async def _monitor_sync_job_completion(
    job_id: int,
    job_key: str,
    log_entry_id: int,
    source_node,
    dest_node,
    source_dataset: str,
    dest_dataset: str,
):
    """Attende fine syncoid/receive remoto e aggiorna stato job."""
    import asyncio as _asyncio
    from database import SessionLocal, SyncJob, Node

    # Nodi possono arrivare da sessioni DB già chiuse (reconcile startup).
    db_boot = SessionLocal()
    try:
        job_boot = db_boot.query(SyncJob).filter(SyncJob.id == job_id).first()
        if job_boot:
            source_node = (
                db_boot.query(Node).filter(Node.id == job_boot.source_node_id).first()
                or source_node
            )
            dest_node = (
                db_boot.query(Node).filter(Node.id == job_boot.dest_node_id).first()
                or dest_node
            )
            source_dataset = job_boot.source_dataset
            dest_dataset = job_boot.dest_dataset
    finally:
        db_boot.close()

    if not source_node or not dest_node:
        scheduler_service.mark_done(job_key)
        return

    try:
        for _ in range(720):  # max ~6h @ 30s
            active = await syncoid_service.stato_replica(
                executor_host=source_node.hostname,
                executor_port=source_node.ssh_port,
                executor_user=source_node.ssh_user,
                executor_key=source_node.ssh_key_path,
                source_dataset=source_dataset,
                dest_host=dest_node.hostname,
                dest_port=dest_node.ssh_port,
                dest_user=dest_node.ssh_user,
                dest_key=dest_node.ssh_key_path,
                dest_dataset=dest_dataset,
            )
            if active is None:
                await _asyncio.sleep(30)
                continue
            if active:
                progress = await syncoid_service.get_replication_progress(
                    executor_host=source_node.hostname,
                    executor_port=source_node.ssh_port,
                    executor_user=source_node.ssh_user,
                    executor_key=source_node.ssh_key_path,
                    source_dataset=source_dataset,
                    dest_host=dest_node.hostname,
                    dest_port=dest_node.ssh_port,
                    dest_user=dest_node.ssh_user,
                    dest_key=dest_node.ssh_key_path,
                    dest_dataset=dest_dataset,
                )
                if progress:
                    await _persist_sync_progress(job_id, log_entry_id, progress)
                await _asyncio.sleep(30)
                continue

            esito = await _finalize_sync_job(
                job_id, log_entry_id, dest_node, dest_dataset, job_key
            )
            if esito is None:
                await _asyncio.sleep(30)
                continue
            return

        still_active = await syncoid_service.is_replication_active(
            executor_host=source_node.hostname,
            executor_port=source_node.ssh_port,
            executor_user=source_node.ssh_user,
            executor_key=source_node.ssh_key_path,
            source_dataset=source_dataset,
            dest_host=dest_node.hostname,
            dest_port=dest_node.ssh_port,
            dest_user=dest_node.ssh_user,
            dest_key=dest_node.ssh_key_path,
            dest_dataset=dest_dataset,
        )
        if still_active or await _finalize_sync_job(
            job_id, log_entry_id, dest_node, dest_dataset, job_key
        ) is None:
            await _apply_sync_monitor_timeout(job_id, log_entry_id, still_active=bool(still_active))
    except Exception as e:
        logger.warning(f"Monitor job {job_id} interrotto: {e}")
    finally:
        scheduler_service.mark_done(job_key)
# Tetto alle repliche contemporanee. Ogni replica tiene una sessione
# SQLAlchemy per tutto il trasferimento: l'8/11/2026 in un'installazione dodici gruppi
# lanciati insieme hanno esaurito il pool (5 + 10), cinque sono morti senza
# una riga nel registro e le altre pagine rispondevano 500. Chi supera il
# tetto aspetta qui, PRIMA di aprire la sessione. DAPX_MAX_REPLICHE lo cambia.
import functools
import os as _os

try:
    MAX_REPLICHE_CONTEMPORANEE = max(1, int(_os.environ.get("DAPX_MAX_REPLICHE", "4")))
except ValueError:
    MAX_REPLICHE_CONTEMPORANEE = 4
_SEMAFORO_REPLICHE = asyncio.Semaphore(MAX_REPLICHE_CONTEMPORANEE)


def _con_tetto_repliche(fn):
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        async with _SEMAFORO_REPLICHE:
            return await wrapper.__wrapped__(*args, **kwargs)
    return wrapper


@_con_tetto_repliche
async def execute_sync_job_task(
    job_id: int, triggered_by_user_id: int = None, tentativo: int = 1,
    replica_completa: bool = False,
    nome_copia: Optional[str] = None,
) -> bool:
    """
    Esegue un job di sync. Ritorna True se il lock scheduler va tenuto
    (replica ancora attiva sui nodi, monitor in background).

    `nome_copia` (3.35.0): la prima parte del nome della copia tenuta sulla
    destinazione (`conservazione_copie` ci aggiunge il segno del job), decisa
    da chi fa correre tutti i dischi di una VM perché sia la stessa su ogni disco. A vuoto il job se lo dà da solo, come prima.

    `replica_completa` vale per QUESTA corsa: syncoid con --force-delete,
    cioè ricrea la destinazione se non ha snapshot in comune (dopo una
    migrazione live). Non si salva sul job: è una decisione di chi preme.

    `tentativo` finisce in `JobLog.attempt_number` (la colonna c'era da
    sempre e nessuno la valorizzava): è così che il riepilogo distingue una
    replica riuscita al primo colpo da una rimessa a posto dalla riprova
    automatica, senza inventarsi un secondo posto dove tenere quello stato.
    """
    from database import SessionLocal, SyncJob, Node, JobLog, SyncMethod
    from services.syncoid_service import syncoid_service
    from services.btrfs_service import btrfs_service
    from services.ssh_service import ssh_service
    import traceback
    
    db_session = SessionLocal()
    log_entry = None
    job_record = None
    
    try:
        # Recupera job e nodi dal database
        job = db_session.query(SyncJob).filter(SyncJob.id == job_id).first()
        if not job:
            return False
        
        source_node = db_session.query(Node).filter(Node.id == job.source_node_id).first()
        dest_node = db_session.query(Node).filter(Node.id == job.dest_node_id).first()
        
        if not source_node or not dest_node:
            return False
        
        # Determina il tipo di job
        sync_method = job.sync_method or SyncMethod.SYNCOID.value
        if sync_method == SyncMethod.BTRFS_SEND.value:
            job_type = "sync_btrfs"
        elif sync_method == SyncMethod.PVE_NATIVE.value:
            job_type = "sync_pve_native"
        else:
            job_type = "sync"

        if (getattr(job, "ritorno_stato", None) or "") in RITORNO_APERTO:
            await _fallisci_prima_di_partire(
                db_session, job, source_node, dest_node, job_type,
                f"Ritorno all'originale aperto (stato: {job.ritorno_stato}): la replica "
                "sta al posto dell'originale, una corsa normale le riporterebbe il disco indietro. "
                "Completare o annullare il ritorno dalla pagina della VM replica.",
                tentativo, triggered_by_user_id,
            )
            return False

        # Il job segue la VM (3.23.0): dove sta ADESSO nel cluster? Se è
        # migrata su un nodo censito col dataset, si parte da lì e il job
        # lo ricorda; se sta dove non si può replicare, si fallisce PRIMA
        # di partire con un motivo leggibile, non con un errore ZFS.
        from services.vm_locator import risolvi_nodo_sorgente, persisti_spostamento

        posizione = await risolvi_nodo_sorgente(
            db_session, job, source_node, dest_node, ssh_service=ssh_service
        )
        if posizione.esito == "rifiutata":
            await _fallisci_prima_di_partire(
                db_session, job, source_node, dest_node, job_type,
                posizione.messaggio, tentativo, triggered_by_user_id,
            )
            return False
        if posizione.spostata:
            persisti_spostamento(
                db_session, job, posizione.nodo,
                dataset_vm=getattr(posizione, "dataset_vm", None),
                nodo_di_prima=source_node.name,
            )
            db_session.commit()
            source_node = posizione.nodo
            logger.info("Job %s: %s", job_id, posizione.messaggio)

        # Replica accesa, o stato non letto: non si scrive.
        from services.replica_in_uso import disco_di_altri, id_replica, motivo_non_scrivere
        _fermo_replica = await motivo_non_scrivere(job, dest_node)
        if _fermo_replica:
            await _fallisci_prima_di_partire(
                db_session, job, source_node, dest_node, job_type,
                _fermo_replica, tentativo, triggered_by_user_id,
            )
            return False

        # Job per id VM (3.36.0). Una replica completa rimasta a metà (servizio
        # riavviato, trasferimento finito in sottofondo) ha lasciato da parte
        # la destinazione di prima: la si chiude adesso, sull'esito scritto.
        from services import replica_completa as _rc
        from services import conservazione_copie as _cc
        if (
            sync_method == SyncMethod.SYNCOID.value
            and getattr(job, "dest_vecchia", None)
            and (job.last_status or "") in ("success", "failed")
        ):
            # La vecchia si toglie solo se la nuova è arrivata davvero, letto
            # adesso sui nodi: lo stato scritto può essere stato dedotto.
            from services import prova_replica as _pr
            _sospesa = job.dest_vecchia
            _attiva = await syncoid_service.stato_replica(
                executor_host=source_node.hostname, executor_port=source_node.ssh_port,
                executor_user=source_node.ssh_user, executor_key=source_node.ssh_key_path,
                source_dataset=job.source_dataset,
                dest_host=dest_node.hostname, dest_port=dest_node.ssh_port,
                dest_user=dest_node.ssh_user, dest_key=dest_node.ssh_key_path,
                dest_dataset=job.dest_dataset,
            )
            _prova = await _pr.prova_replica(
                source_node, dest_node, job.source_dataset, job.dest_dataset,
                avviata=_rc.quando_vecchia(_sospesa), senza_snapshot_suo=bool(job.no_sync_snap),
            ) if _attiva is False else _pr.Prova(
                None, "la copia è ancora in corso" if _attiva else "un nodo non risponde"
            )
            _fermo = None
            if _prova.riuscita is None:
                _fermo = f"non si sa se quella nuova è completa ({_prova.motivo}). Nessuna delle due è stata toccata"
            else:
                _chiusa, _nota = await _chiudi_vecchia(job, dest_node, riuscita=_prova.riuscita)
                db_session.commit()
                if not _chiusa:
                    _fermo = _nota
            if _fermo:
                await _fallisci_prima_di_partire(
                    db_session, job, source_node, dest_node, job_type,
                    f"C'è ancora la replica messa da parte {_sospesa}: {_fermo}.",
                    tentativo, triggered_by_user_id,
                )
                return False

        # Dopo uno spostamento senza snapshot in comune la replica completa
        # parte da sola (decisione di Riccardo del 09/12/2026): alla corsa
        # successiva a quella che l'ha scoperto, di norma la riprova di un'ora dopo.
        completa_automatica = bool(
            not replica_completa
            and _rc.automatica_accesa()
            and getattr(job, "da_riallineare", False)
            and getattr(job, "richiede_replica_completa", False)
        )
        if completa_automatica:
            replica_completa = True
        
        # Crea log entry. Inizializziamo `output` con un header
        # informativo cosi' il viewer di /progress vede subito qualcosa
        # invece di "Nessun log" durante il run lungo (vzdump/syncoid
        # scrivono solo a fine, e il polling incrementale appende
        # progress messages via log_cb).
        from datetime import datetime as _dt
        _t0 = _dt.utcnow().strftime("%H:%M:%S")
        _initial_output = (
            f"[{_t0}] Job avviato — metodo={sync_method}\n"
            f"[{_t0}] Source: {source_node.name} ({source_node.hostname})\n"
            f"[{_t0}] Dest:   {dest_node.name} ({dest_node.hostname})\n"
        )
        if posizione.messaggio:
            _initial_output += f"[{_t0}] Posizione VM: {posizione.messaggio}\n"
        if completa_automatica:
            _initial_output += f"[{_t0}] VM spostata senza snapshot in comune: parte da sola la replica completa\n"
        if replica_completa:
            _initial_output += f"[{_t0}] Replica COMPLETA richiesta: la destinazione viene ricreata se non ha snapshot in comune\n"
        log_entry = JobLog(
            job_type=job_type,
            job_id=job_id,
            node_name=f"{source_node.name} -> {dest_node.name}",
            dataset=f"{job.source_dataset} -> {job.dest_dataset}",
            status="started",
            output=_initial_output,
            attempt_number=tentativo,
            triggered_by=triggered_by_user_id
        )
        db_session.add(log_entry)
        db_session.commit()
        db_session.refresh(log_entry)

        # Aggiorna stato
        job_record = db_session.query(SyncJob).filter(SyncJob.id == job_id).first()
        job_record.last_status = "running"
        if hasattr(job_record, "current_status"):
            try:
                job_record.current_status = "running"
            except Exception:
                pass
        db_session.commit()
        
        # Esegui sync in base al metodo
        if sync_method == SyncMethod.PVE_NATIVE.value:
            # ============== PVE NATIVE (vzdump+scp+qmrestore) ==============
            # Replica VM senza dipendenza da ZFS/BTRFS/PBS. Funziona su
            # qualunque storage che supporta snapshot (qcow2-su-dir,
            # LVM-thin, RBD/Ceph, ZFS, btrfs). NON e' incrementale: ogni
            # run trasferisce l'archivio completo.
            from services.pve_native_replicate_service import pve_native_replicate_service

            # Callback live: ogni progress message viene appeso a
            # JobLog.output con un commit, cosi' il viewer di /progress
            # vede l'avanzamento in tempo reale (polling 1.5s).
            # NB: usa una sessione DB dedicata per evitare race con la
            # transazione principale del task in background.
            _log_id = log_entry.id
            async def _live_log_cb(msg: str):
                from datetime import datetime as _dt
                from database import SessionLocal as _SL
                ts = _dt.utcnow().strftime("%H:%M:%S")
                line = f"[{ts}] {msg}"
                _s = _SL()
                try:
                    le = _s.query(JobLog).filter(JobLog.id == _log_id).first()
                    if le is not None:
                        prev = le.output or ""
                        le.output = (prev + ("\n" if prev else "") + line)
                        _s.commit()
                except Exception:
                    try:
                        _s.rollback()
                    except Exception:
                        pass
                finally:
                    try:
                        _s.close()
                    except Exception:
                        pass

            result = await pve_native_replicate_service.run(
                source_host=source_node.hostname,
                source_port=source_node.ssh_port,
                source_user=source_node.ssh_user,
                source_key=source_node.ssh_key_path,
                dest_host=dest_node.hostname,
                dest_port=dest_node.ssh_port,
                dest_user=dest_node.ssh_user,
                dest_key=dest_node.ssh_key_path,
                vm_id=job.vm_id or 0,
                vm_type=job.vm_type or "qemu",
                dest_vm_id=job.dest_vm_id,
                dest_storage=job.dest_storage,
                dump_dir=job.dump_dir or "/var/lib/vz/dump",
                compress=job.pve_compress or "zstd",
                bandwidth_limit_kb=job.bandwidth_limit_kb,
                cleanup_after=bool(job.cleanup_after) if job.cleanup_after is not None else True,
                replace_existing=bool(job.replace_existing),
                dest_vm_name=job.dest_vm_name,
                dest_vm_name_suffix=job.dest_vm_name_suffix,
                dest_bridge=job.dest_bridge,
                dest_vlan=job.dest_vlan,
                force_cpu_host=bool(job.force_cpu_host) if job.force_cpu_host is not None else True,
                log_cb=_live_log_cb,
            )
            # transferred mappato per coerenza con altri metodi
            if result.get("warnings"):
                log_entry.message = (log_entry.message or "") + (
                    f" | Avvisi: {'; '.join(result['warnings'])[:200]}"
                )

        elif sync_method == SyncMethod.BTRFS_SEND.value:
            # ============== BTRFS SYNC ==============
            # Determina directory snapshot
            snapshot_dir = job.btrfs_snapshot_dir or source_node.btrfs_snapshot_dir or f"{source_node.btrfs_mount}/.snapshots"
            dest_snapshot_dir = job.btrfs_dest_snapshot_dir or dest_node.btrfs_snapshot_dir or f"{dest_node.btrfs_mount}/.snapshots"
            
            result = await btrfs_service.run_sync(
                executor_host=source_node.hostname,
                disk_path=job.source_dataset,  # Per BTRFS è il path del disco
                vmid=job.vm_id or 0,
                disk_name=job.disk_name or "disk",
                snapshot_dir=snapshot_dir,
                dest_host=dest_node.hostname,
                dest_snapshot_dir=dest_snapshot_dir,
                full_sync=job.btrfs_full_sync,
                executor_port=source_node.ssh_port,
                executor_user=source_node.ssh_user,
                executor_key=source_node.ssh_key_path,
                dest_port=dest_node.ssh_port,
                dest_user=dest_node.ssh_user,
                dest_key=dest_node.ssh_key_path,
                max_snapshots=job.btrfs_max_snapshots or 5,
                timeout=3600
            )
            
            # Aggiorna sync type per BTRFS
            job_record.last_sync_type = result.get("sync_type")
            
        else:
            # ============== ZFS/SYNCOID SYNC ==============
            # Crea dataset parent sulla destinazione se non esiste
            dest_parent = "/".join(job.dest_dataset.split("/")[:-1])
            if dest_parent:
                check_result = await ssh_service.execute(
                    hostname=dest_node.hostname,
                    command=f"zfs list -H -o name {shlex.quote(dest_parent)} 2>/dev/null || echo 'NOT_EXISTS'",
                    port=dest_node.ssh_port,
                    username=dest_node.ssh_user,
                    key_path=dest_node.ssh_key_path,
                    timeout=30
                )
                
                if "NOT_EXISTS" in check_result.stdout or not check_result.success:
                    create_result = await ssh_service.execute(
                        hostname=dest_node.hostname,
                        command=f"zfs create -p {shlex.quote(dest_parent)}",
                        port=dest_node.ssh_port,
                        username=dest_node.ssh_user,
                        key_path=dest_node.ssh_key_path,
                        timeout=30
                    )
                    if create_result.success:
                        log_entry.message = f"Creato dataset parent: {dest_parent}"
                    else:
                        log_entry.message = f"Attenzione: impossibile creare {dest_parent}: {create_result.stderr}"
            
            # Replica completa (3.36.0): una alla volta, e con la destinazione
            # di prima messa da parte finché la nuova non è finita.
            _resync = bool(posizione.spostata and getattr(job, "resync_dopo_migrazione", False))
            _forza = bool(job.force_delete or replica_completa or _resync)
            _completa_ora = bool((replica_completa or _resync) and not job.recursive)
            _da_parte = None
            _blocco = None
            _preso = False
            _copia_non_creata = ""
            try:
                if _completa_ora or _forza:
                    # Da qui la destinazione può essere rinominata o distrutta.
                    _blocco = await disco_di_altri(
                        dest_node, job.dest_dataset, vmid_replica=id_replica(job), vmid_origine=job.vm_id,
                    )
                if _completa_ora and not _blocco:
                    await _rc.SEMAFORO_COMPLETE.acquire()
                    _preso = True
                    _prima = await _rc.metti_da_parte(
                        ssh_service, dest_node, source_node, job.source_dataset, job.dest_dataset
                    )
                    if _prima["motivo"]:
                        log_entry.output = (log_entry.output or "") + f"[replica completa] {_prima['motivo']}\n"
                    if _prima["esito"] == "da_parte":
                        _da_parte = _prima["vecchia"]
                        job_record.dest_vecchia = _da_parte
                        _forza = bool(job.force_delete)
                    elif _prima["esito"] == "non_so":
                        _blocco = _prima["motivo"]
                    db_session.commit()
                if _blocco:
                    result = {"success": False, "error": _blocco, "output": "", "duration": 0, "command": "replica completa non avviata"}
                else:
                    if job.keep_snapshots:
                        # Sull'origine e prima della corsa: vedi conservazione_copie.
                        _copia_non_creata = await _cc.crea_sull_origine(
                            job, source_node, _cc.nome_copia(job, nome_copia)
                        )
                        if _copia_non_creata:
                            log_entry.message = (log_entry.message or "") + f" | {_cc.NON_CREATA}: {_copia_non_creata}"
                            db_session.commit()
                    # Esegui sync ZFS (con polling avanzamento ogni 30s)
                    stop_progress = asyncio.Event()
                    progress_task = asyncio.create_task(
                        _poll_sync_progress(
                            stop_progress,
                            job_id,
                            log_entry.id,
                            source_node,
                            dest_node,
                            job.source_dataset,
                            job.dest_dataset,
                        )
                    )
                    try:
                        result = await syncoid_service.run_sync(
                            executor_host=source_node.hostname,
                            source_host=None,
                            source_dataset=job.source_dataset,
                            dest_host=dest_node.hostname,
                            dest_dataset=job.dest_dataset,
                            dest_user=dest_node.ssh_user,
                            dest_port=dest_node.ssh_port,
                            dest_key=dest_node.ssh_key_path,
                            executor_port=source_node.ssh_port,
                            executor_user=source_node.ssh_user,
                            executor_key=source_node.ssh_key_path,
                            recursive=job.recursive,
                            compress=job.compress or "lz4",
                            mbuffer_size=job.mbuffer_size or "128M",
                            no_sync_snap=job.no_sync_snap,
                            force_delete=_forza,
                            extra_args=job.extra_args or ""
                        )
                    finally:
                        stop_progress.set()
                        try:
                            await asyncio.wait_for(progress_task, timeout=5)
                        except Exception:
                            progress_task.cancel()
            
            finally:
                if _preso:
                    _rc.SEMAFORO_COMPLETE.release()
            if _da_parte and not result.get("still_running"):
                _, result["nota_completa"] = await _chiudi_vecchia(
                    job_record, dest_node, riuscita=bool(result.get("success"))
                )

            # Copie tenute sulla destinazione: stessa chiusura delle corse finite
            # in sottofondo (`_finalize_sync_job`). Con il trasferimento ancora
            # in corso ci pensa lei.
            if not result.get("still_running"):
                result["copie"] = await _cc.chiudi_corsa(
                    job, source_node, dest_node, riuscita=bool(result.get("success")), non_creata=_copia_non_creata,
                )

            # Snapshot di pvesr arrivati con la replica e spariti dalla sorgente
            # (25/11/2026: 4,4 T trattenuti sulla destinazione).
            if result["success"] and not job.recursive:
                from services.potatura_destinazione import pota_replicate_orfani
                result["replicate_potati"] = await pota_replicate_orfani(
                    ssh_service, source_node, dest_node, job.source_dataset, job.dest_dataset
                )
        
        # Aggiorna job e log
        if result.get("still_running"):
            # Transfer ancora in corso sui nodi: non marcare failed.
            job_record.last_status = "running"
            if hasattr(job_record, "current_status"):
                try:
                    job_record.current_status = "running"
                except Exception:
                    pass
            log_entry.status = "started"
            note = (
                "Replica ancora in esecuzione sui nodi sorgente/destinazione "
                "(syncoid o zfs receive attivo). "
                "Il monitoraggio continuerà fino al completamento."
            )
            err_hint = (result.get("error") or "").strip()
            if err_hint:
                note += f"\nNota syncoid: {err_hint[:500]}"
            log_entry.message = (log_entry.message or "") + (" | " if log_entry.message else "") + note
            if result.get("output"):
                prev = log_entry.output or ""
                sep = "\n--- output ---\n" if prev else ""
                log_entry.output = prev + sep + result["output"]
            db_session.commit()
            job_key = f"sync_{job_id}"
            asyncio.create_task(
                _monitor_sync_job_completion(
                    job_id=job_id,
                    job_key=job_key,
                    log_entry_id=log_entry.id,
                    source_node=source_node,
                    dest_node=dest_node,
                    source_dataset=job.source_dataset,
                    dest_dataset=job.dest_dataset,
                )
            )
            return True

        job_record.last_run = datetime.utcnow()
        job_record.last_duration = result["duration"]
        job_record.last_transferred = result.get("transferred")
        job_record.run_count += 1
        
        if result["success"]:
            job_record.last_status = "success"
            if hasattr(job_record, "current_status"):
                try:
                    job_record.current_status = "idle"
                except Exception:
                    pass
            job_record.consecutive_failures = 0
            if getattr(job_record, "richiede_replica_completa", False):
                job_record.richiede_replica_completa = False
            if getattr(job_record, "da_riallineare", False):
                job_record.da_riallineare = False
            log_entry.status = "success"
            log_entry.message = (log_entry.message or "") + " Sincronizzazione completata"
            if result.get("nota_completa"):
                log_entry.message += f" | Replica completa: {result['nota_completa']}"
            if posizione.spostata:
                log_entry.message += f" | {posizione.messaggio}"
            if sync_method == SyncMethod.SYNCOID.value:
                await fotografa_originale(db_session, job_record, source_node)
            await _try_register_vm_after_sync(job_id, log_entry.id)
            
            if result.get("copie"):
                log_entry.message += _cc.frase(job, result["copie"])
            if result.get("replicate_potati"):
                log_entry.message += f" | Tolti {result['replicate_potati']} snapshot __replicate_ non più alla sorgente"
        else:
            job_record.last_status = "failed"
            if hasattr(job_record, "current_status"):
                try:
                    job_record.current_status = "idle"
                except Exception:
                    pass
            job_record.error_count += 1
            job_record.consecutive_failures += 1
            log_entry.status = "failed"
            error_msg = result.get("error", "")
            if result.get("output") and "error" in result.get("output", "").lower():
                error_msg = f"{error_msg}\n\nOutput:\n{result.get('output')}" if error_msg else result.get("output")
            error_msg = f"Comando: {result.get('command', 'N/A')}\n\n{error_msg}" if error_msg else f"Comando: {result.get('command', 'N/A')}\nErrore sconosciuto"
            from services.vm_locator import senza_snapshot_in_comune, motivo_replica_completa
            if senza_snapshot_in_comune((result.get("error") or "") + "\n" + (result.get("output") or "")):
                # Dopo una migrazione live la destinazione non ha snapshot in
                # comune: syncoid si rifiuta (giustamente). Lo si dice in
                # chiaro e si segna sul job, così la UI propone «Esegui con
                # replica completa» invece di lasciare un errore criptico.
                error_msg = motivo_replica_completa(posizione.nodo_pve if posizione.spostata else None) + "\n\n" + error_msg
                if hasattr(job_record, "richiede_replica_completa"):
                    job_record.richiede_replica_completa = True
            log_entry.error = error_msg
        
        # Append dell'output finale al log progressivo (prodotto da
        # log_cb durante la run). Senza append, perderemmo i progress
        # message scritti incrementalmente.
        _final_out = result.get("output") or ""
        if _final_out:
            # Refresha per leggere progress eventualmente scritti dal callback.
            # PRIMA si flusha: con autoflush=False `refresh()` scarterebbe lo
            # status/message/error appena scritti e il log resterebbe
            # `started` (corretto poi «automaticamente» dalla riconciliazione,
            # con l'errore leggibile perso). Visto il 2026-09-22.
            db_session.flush()
            db_session.refresh(log_entry)
            prev = log_entry.output or ""
            sep = "\n--- output ---\n" if prev and not prev.endswith("\n--- output ---\n") else ""
            log_entry.output = prev + sep + _final_out
        log_entry.duration = result["duration"]
        log_entry.transferred = result.get("transferred")
        log_entry.completed_at = datetime.utcnow()
        
        db_session.commit()
        
        # Invia notifica se configurata. La replica è riuscita ma la copia da
        # tenere manca: «con avvisi».
        _manca_la_copia = (
            f"Replica riuscita, ma la copia da tenere manca: {result['copie'].problema}"
            if result["success"] and result.get("copie") and result["copie"].problema else ""
        )
        try:
            await send_job_notification_helper(
                job_id=job_id,
                job_name=job.name,
                status=("warning" if _manca_la_copia else "success") if result["success"] else "failed",
                source=f"{source_node.name}:{job.source_dataset}",
                destination=f"{dest_node.name}:{job.dest_dataset}",
                duration=result["duration"],
                error=result.get("error") if not result["success"] else (_manca_la_copia or None),
                details=result.get("output"),
                is_scheduled=False,
                notify_mode=job.notify_mode or "daily",
                source_node_name=source_node.name,
                dest_node_name=dest_node.name,
                job_type="sync",
                vm_name=getattr(job, "vm_name", None),
                vm_id=getattr(job, "vm_id", None),
                transferred=result.get("transferred"),
                notify_subject=getattr(job, "notify_subject", None),
            )
        except Exception as notify_err:
            # Non bloccare se la notifica fallisce
            logging.getLogger(__name__).warning(f"Errore invio notifica: {notify_err}")
        
        return False
        
    except Exception as e:
        # Se la replica e' ancora attiva sui nodi, non segnare failed.
        still_active = False
        try:
            if (
                job_record
                and source_node
                and dest_node
                and (job_record.sync_method or SyncMethod.SYNCOID.value) not in (
                    SyncMethod.BTRFS_SEND.value,
                    SyncMethod.PVE_NATIVE.value,
                )
            ):
                still_active = await syncoid_service.is_replication_active(
                    executor_host=source_node.hostname,
                    executor_port=source_node.ssh_port,
                    executor_user=source_node.ssh_user,
                    executor_key=source_node.ssh_key_path,
                    source_dataset=job_record.source_dataset,
                    dest_host=dest_node.hostname,
                    dest_port=dest_node.ssh_port,
                    dest_user=dest_node.ssh_user,
                    dest_key=dest_node.ssh_key_path,
                    dest_dataset=job_record.dest_dataset,
                )
        except Exception:
            still_active = False

        if still_active and log_entry and job_record:
            job_record.last_status = "running"
            if hasattr(job_record, "current_status"):
                try:
                    job_record.current_status = "running"
                except Exception:
                    pass
            log_entry.message = (
                (log_entry.message or "")
                + " | Eccezione lato manager ma replica ancora attiva sui nodi"
            )
            db_session.commit()
            job_key = f"sync_{job_id}"
            asyncio.create_task(
                _monitor_sync_job_completion(
                    job_id=job_id,
                    job_key=job_key,
                    log_entry_id=log_entry.id,
                    source_node=source_node,
                    dest_node=dest_node,
                    source_dataset=job_record.source_dataset,
                    dest_dataset=job_record.dest_dataset,
                )
            )
            return True

        if log_entry:
            log_entry.status = "failed"
            log_entry.error = f"Eccezione Python: {str(e)}\n\nTraceback:\n{traceback.format_exc()}"
            log_entry.completed_at = datetime.utcnow()
        
        if job_record:
            try:
                job_record.last_status = "failed"
                if hasattr(job_record, "current_status"):
                    try:
                        job_record.current_status = "idle"
                    except Exception:
                        pass
                job_record.error_count += 1
                job_record.consecutive_failures += 1
            except:
                pass
        
        try:
            db_session.commit()
        except:
            pass
        return False
    finally:
        db_session.close()


async def _fallisci_prima_di_partire(
    db_session, job, source_node, dest_node, job_type: str, motivo: str,
    tentativo: int, triggered_by_user_id,
) -> None:
    """La corsa non parte: JobLog `failed` col motivo, contatori, notifica."""
    from database import JobLog

    adesso = datetime.utcnow()
    log_entry = JobLog(
        job_type=job_type, job_id=job.id,
        node_name=f"{source_node.name} -> {dest_node.name}",
        dataset=f"{job.source_dataset} -> {job.dest_dataset}",
        status="failed", message="Non avviato", error=motivo,
        output=f"[{adesso.strftime('%H:%M:%S')}] {motivo}\n",
        attempt_number=tentativo, triggered_by=triggered_by_user_id,
        started_at=adesso, completed_at=adesso, duration=0,
    )
    db_session.add(log_entry)
    job.last_run = adesso
    job.last_status = "failed"
    if hasattr(job, "current_status"):
        job.current_status = "idle"
    job.run_count = (job.run_count or 0) + 1
    job.error_count = (job.error_count or 0) + 1
    job.consecutive_failures = (job.consecutive_failures or 0) + 1
    db_session.commit()
    logger.warning("Job %s non avviato: %s", job.id, motivo)
    try:
        await send_job_notification_helper(
            job_id=job.id, job_name=job.name, status="failed",
            source=f"{source_node.name}:{job.source_dataset}",
            destination=f"{dest_node.name}:{job.dest_dataset}",
            duration=0, error=motivo, details=None, is_scheduled=False,
            notify_mode=job.notify_mode or "daily",
            source_node_name=source_node.name,
        )
    except Exception as e:  # pragma: no cover - la notifica non blocca
        logger.debug("Notifica «non avviato» job %s: %s", job.id, e)


async def _run_sync_job_background(
    job_id: int, job_key: str, triggered_by_user_id: int = None, replica_completa: bool = False
):
    """Avvia execute_sync_job_task in background; rilascia lock se il job termina qui."""
    keep_lock = False
    try:
        keep_lock = await execute_sync_job_task(
            job_id, triggered_by_user_id, replica_completa=replica_completa
        )
    finally:
        if not keep_lock:
            scheduler_service.mark_done(job_key)
