"""Copie della replica tenute sulla destinazione (`keep_snapshots`).

Fino alla 3.71.0 la copia `backup_*` si creava sulla destinazione DOPO la
corsa. Syncoid riceve con `zfs receive -F`, che distrugge ogni snapshot più
recente dell'ultimo in comune: la corsa seguente cancellava la copia di quella
prima e ne restava sempre una sola, qualunque numero fosse chiesto (29/12/2026).

Adesso la copia si crea sull'ORIGINE, prima della corsa: syncoid la porta di là
insieme al suo snapshot, che è più recente e fa da base alla corsa dopo. La
copia resta così prima dell'ultimo snapshot in comune e nessuno la distrugge.
A corsa finita sull'origine non serve più e si toglie: lo spazio sul nodo di
produzione torna quello di prima. Fa eccezione l'ultima, quando è lei la base
(job senza snapshot di syncoid) o quando non è ancora arrivata.

Si tolgono solo le copie di QUESTO job: il nome porta il suo segno. Sulla
destinazione contano anche quelle col nome vecchio, senza segno, che lì le
creava il programma. Snapshot di Sanoid, di pvesr, di syncoid e manuali non si
toccano mai. Se un elenco non si legge non si toglie niente.
"""

from __future__ import annotations

import logging
import re
import shlex
from typing import List, NamedTuple, Optional

from services import argomenti_sicuri
from services.copie_replica import PREFISSO_COPIA, nome_copia_adesso
from services.prova_replica import leggi_snapshot
from services.ssh_service import ssh_service

logger = logging.getLogger("dapx.conservazione_copie")

_DATA = r"\d{4}-\d{2}-\d{2}_\d{2}:\d{2}:\d{2}"
_NOME_VECCHIO = re.compile(rf"^{PREFISSO_COPIA}{_DATA}$")


# Scritto nel registro della corsa: chi la chiude più tardi lo ritrova.
NON_CREATA = "Copia da tenere non creata"


class Esito(NamedTuple):
    tenute: Optional[int]  # copie sulla destinazione, il minimo fra i dataset; None = non lette
    tolte: int
    problema: str  # vuoto = la copia di questa corsa c'è


def segno(job) -> str:
    """Il segno delle copie di un job: lo stesso per tutti i dischi di una VM."""
    gruppo = re.sub(r"[^A-Za-z0-9]", "", job.vm_group_id or "")
    return f"g{gruppo}" if gruppo else f"j{job.id}"


def nome_copia(job, nome: Optional[str] = None) -> str:
    """`backup_<data>_<ora>_<segno>`. `nome` è quello comune ai dischi della corsa."""
    return argomenti_sicuri.nome_snapshot(f"{nome or nome_copia_adesso()}_{segno(job)}")


def e_del_job(nome: str, segno_job: str) -> bool:
    return re.fullmatch(rf"{PREFISSO_COPIA}{_DATA}_{re.escape(segno_job)}", nome) is not None


def da_togliere_all_origine(origine: list, destinazione: list, segno_job: str) -> List[str]:
    """Elenchi in ordine di creazione. Restano la base in comune più recente e
    l'ultima copia non ancora arrivata (una ricezione interrotta può riprendere da lì)."""
    di_la = {s.guid for s in destinazione}
    base = max((i for i, s in enumerate(origine) if s.guid in di_la), default=-1)
    mie = [i for i, s in enumerate(origine) if e_del_job(s.nome, segno_job)]
    tieni = {base} | {i for i in mie[-1:] if i > base}
    return [origine[i].nome for i in mie if i not in tieni]


def da_togliere_alla_destinazione(origine: list, destinazione: list, segno_job: str, quante: int) -> List[str]:
    """Le più vecchie oltre `quante`. Mai la base in comune. Con 0 si tolgono
    solo quelle col segno: è chi ha scelto di non tenerne più."""
    di_qua = {s.guid for s in origine}
    base = next((s.nome for s in reversed(destinazione) if s.guid in di_qua), None)
    mie = [s.nome for s in destinazione
           if e_del_job(s.nome, segno_job) or (quante > 0 and _NOME_VECCHIO.match(s.nome))]
    vecchie = mie[:-quante] if quante > 0 else mie
    return [n for n in vecchie if n != base]


async def _zfs(nodo, comando: str, timeout: int = 120):
    return await ssh_service.execute(
        hostname=nodo.hostname, command=comando, port=nodo.ssh_port or 22,
        username=nodo.ssh_user or "root", key_path=nodo.ssh_key_path or "/root/.ssh/id_rsa", timeout=timeout,
    )


async def crea_sull_origine(job, source_node, nome: str) -> str:
    """Crea la copia sull'origine. Ritorna il motivo se non riesce, vuoto se c'è."""
    completo = argomenti_sicuri.snapshot_completo(f"{job.source_dataset}@{nome}")
    esito = await _zfs(source_node, f"zfs snapshot {'-r ' if job.recursive else ''}{shlex.quote(completo)}")
    if esito.success:
        return ""
    return f"non creata su {source_node.name}: {(esito.stderr or esito.stdout or 'nessuna risposta').strip()[:200]}"


async def _togli(nodo, dataset: str, nomi: List[str]) -> int:
    """Uno alla volta e senza `-r` né `-R`: quella con un clone (una VM di prova) resta."""
    tolte = 0
    for nome in nomi:
        completo = argomenti_sicuri.snapshot_completo(f"{dataset}@{nome}")
        esito = await _zfs(nodo, f"zfs destroy {shlex.quote(completo)}")
        if esito.success:
            tolte += 1
        else:
            logger.warning("Copia %s non tolta su %s: %s", completo, nodo.name, (esito.stderr or "").strip()[:200])
    return tolte


async def chiudi_corsa(job, source_node, dest_node, *, riuscita: bool, non_creata: str = "") -> Esito:
    """Dopo la corsa, da qualunque strada si chiuda: controlla che la copia sia
    arrivata, toglie quella sull'origine e pota la destinazione. Non solleva:
    la replica ha già il suo esito."""
    quante = job.keep_snapshots or 0
    try:
        ricorsivo = bool(job.recursive)
        prima = await leggi_snapshot(source_node, job.source_dataset, ricorsivo)
        dopo = await leggi_snapshot(dest_node, job.dest_dataset, ricorsivo)
        if prima is None or dopo is None:
            muto = source_node.name if prima is None else dest_node.name
            return Esito(None, 0, f"{muto} non risponde: copie non controllate e non potate" if quante else "")
        di_qua, di_la = prima[1], dopo[1]
        mio = segno(job)
        tolte, tenute, mancano = 0, [], []
        for dataset, origine in sorted(di_qua.items()):
            di_dest = job.dest_dataset + dataset[len(job.source_dataset):]
            destinazione = di_la.get(di_dest, [])
            if riuscita and quante and not non_creata:
                ultima = next((s for s in reversed(origine) if e_del_job(s.nome, mio)), None)
                if ultima is None or ultima.guid not in {s.guid for s in destinazione}:
                    mancano.append(di_dest)
            await _togli(source_node, dataset, da_togliere_all_origine(origine, destinazione, mio))
            if riuscita:
                via = da_togliere_alla_destinazione(origine, destinazione, mio, quante)
                n = await _togli(dest_node, di_dest, via)
                tolte += n
                copie = sum(1 for s in destinazione if e_del_job(s.nome, mio) or _NOME_VECCHIO.match(s.nome))
                tenute.append(copie - n)
        problema = non_creata
        if mancano:
            problema = f"non arrivata su {dest_node.name} per {', '.join(mancano[:3])}"
        return Esito(min(tenute) if tenute else None, tolte, problema if riuscita and quante else "")
    except Exception as e:  # noqa: BLE001 - la replica è riuscita: la conservazione non la fa fallire, ma si vede
        logger.warning("Copie del job %s non gestite: %s", job.id, e)
        return Esito(None, 0, f"conservazione interrotta: {e}" if quante else "")


def frase(job, esito: Esito) -> str:
    """La coda del messaggio di una corsa riuscita."""
    if not job.keep_snapshots:
        return ""
    if esito.problema:
        return f" | ATTENZIONE: la copia di questa corsa manca ({esito.problema})"
    testo = f" | Copie tenute: {esito.tenute} su {job.keep_snapshots}"
    return testo + (f" (tolte {esito.tolte})" if esito.tolte else "")
