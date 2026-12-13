#!/usr/bin/env python3
"""Prova della replica via PBS (docs/replica-senza-zfs.md, strada 1). Prototipo, non è nel prodotto.

Confronta due indici PBS (.fidx) dello stesso disco e scrive sul disco della replica solo i blocchi
cambiati, leggendoli dallo snapshot nuovo montato con `proxmox-backup-client map`.

    confronta VECCHIO.fidx NUOVO.fidx
        dice quanti blocchi sono cambiati. Non legge né scrive dischi.
    applica VECCHIO.fidx NUOVO.fidx --sorgente /dev/loopN --destinazione /dev/pve/vm-9100-disk-0 --vmid 9100
        di serie A VUOTO: elenca cosa scriverebbe. Scrive solo con --applica, e solo se `qm status`
        dice che la VM di replica è ferma. --verifica controlla che lo SHA-256 di ogni blocco letto
        sia l'impronta dell'indice (vale per i backup NON cifrati) e si ferma al primo che non torna.
    verifica-disco NUOVO.fidx --disco /dev/... 
        rilegge TUTTO il disco della replica e confronta lo SHA-256 di ogni blocco con l'indice: se torna,
        la replica è identica allo snapshot (backup non cifrati). Sola lettura.

Formato del .fidx (dalla documentazione del sorgente di PBS, da confermare col primo file vero):
intestazione di 4096 byte (magic 8, uuid 16, ctime 8, csum 32, size u64 LE, chunk_size u64 LE, riservati),
poi un'impronta di 32 byte per blocco. Se magic o lunghezza non tornano lo script si ferma.

13/12/2026, Riccardo: «Sì, salva e prepara».
"""
from __future__ import annotations

import argparse
import hashlib
import os
import struct
import subprocess
import sys
import time

MAGIC = bytes([47, 127, 65, 237, 145, 253, 15, 205])
INTESTAZIONE = 4096
IMPRONTA = 32


class Indice:
    def __init__(self, percorso: str) -> None:
        with open(percorso, "rb") as f:
            dati = f.read()
        if len(dati) < INTESTAZIONE or dati[:8] != MAGIC:
            raise SystemExit(f"{percorso}: non è un indice .fidx (magic diverso)")
        self.size, self.chunk = struct.unpack_from("<QQ", dati, 8 + 16 + 8 + 32)
        if self.chunk <= 0:
            raise SystemExit(f"{percorso}: chunk_size nullo")
        self.n = (self.size + self.chunk - 1) // self.chunk
        if len(dati) != INTESTAZIONE + self.n * IMPRONTA:
            raise SystemExit(
                f"{percorso}: lunghezza {len(dati)} ≠ attesa {INTESTAZIONE + self.n * IMPRONTA} "
                f"(size {self.size}, chunk {self.chunk}): formato diverso da quello supposto"
            )
        self.impronte = [dati[INTESTAZIONE + i * IMPRONTA: INTESTAZIONE + (i + 1) * IMPRONTA] for i in range(self.n)]
        self.percorso = percorso


def cambiati(vecchio: Indice, nuovo: Indice) -> list[int]:
    if (vecchio.size, vecchio.chunk) != (nuovo.size, nuovo.chunk):
        raise SystemExit(
            f"dimensioni diverse (vecchio {vecchio.size}/{vecchio.chunk}, nuovo {nuovo.size}/{nuovo.chunk}): "
            "disco ridimensionato, serve un ripristino completo"
        )
    return [i for i in range(nuovo.n) if vecchio.impronte[i] != nuovo.impronte[i]]


def vm_ferma(vmid: str) -> bool:
    try:
        r = subprocess.run(["qm", "status", vmid], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"non so se la VM {vmid} è ferma ({e}): non scrivo", file=sys.stderr)
        return False
    if r.returncode != 0:
        print(f"`qm status {vmid}` è uscito {r.returncode}: non scrivo", file=sys.stderr)
        return False
    return r.stdout.strip() == "status: stopped"


def dimensione(fd: int) -> int:
    return os.lseek(fd, 0, os.SEEK_END)


def verifica_disco(indice: Indice, disco: str) -> int:
    fd = os.open(disco, os.O_RDONLY)
    try:
        if dimensione(fd) < indice.size:
            print(f"disco più piccolo dell'indice ({dimensione(fd)} < {indice.size})", file=sys.stderr)
            return 2
        inizio, diversi = time.monotonic(), []
        for i in range(indice.n):
            off = i * indice.chunk
            blocco = os.pread(fd, min(indice.chunk, indice.size - off), off)
            if hashlib.sha256(blocco).digest() != indice.impronte[i]:
                diversi.append(i)
        durata = time.monotonic() - inizio
    finally:
        os.close(fd)
    print(f"verifica del disco: {indice.n} blocchi letti in {durata:.1f} s, diversi dall'indice: {len(diversi)}"
          + (f" (primi: {diversi[:10]})" if diversi else ""))
    return 0 if not diversi else 3


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("confronta")
    c.add_argument("vecchio")
    c.add_argument("nuovo")
    a = sub.add_parser("applica")
    a.add_argument("vecchio")
    a.add_argument("nuovo")
    a.add_argument("--sorgente", required=True, help="snapshot nuovo montato (proxmox-backup-client map)")
    a.add_argument("--destinazione", required=True, help="disco RAW della replica (LV, file raw, rbd mappato)")
    a.add_argument("--vmid", required=True, help="VM di replica: deve essere ferma")
    a.add_argument("--applica", action="store_true", help="scrive davvero (senza: a vuoto)")
    a.add_argument("--verifica", action="store_true", help="SHA-256 del blocco = impronta (backup non cifrati)")
    v = sub.add_parser("verifica-disco")
    v.add_argument("nuovo")
    v.add_argument("--disco", required=True)
    arg = p.parse_args()

    if arg.cmd == "verifica-disco":
        return verifica_disco(Indice(arg.nuovo), arg.disco)

    vecchio, nuovo = Indice(arg.vecchio), Indice(arg.nuovo)
    elenco = cambiati(vecchio, nuovo)
    mib = sum(min(nuovo.chunk, nuovo.size - i * nuovo.chunk) for i in elenco) / 2**20
    print(f"blocchi: {nuovo.n} da {nuovo.chunk / 2**20:g} MiB · cambiati: {len(elenco)} ({mib:.1f} MiB)")
    if arg.cmd == "confronta":
        return 0

    if arg.applica and not vm_ferma(arg.vmid):
        print(f"la VM {arg.vmid} non risulta ferma: non scrivo", file=sys.stderr)
        return 2

    src = os.open(arg.sorgente, os.O_RDONLY)
    dst = os.open(arg.destinazione, os.O_RDWR if arg.applica else os.O_RDONLY)
    try:
        if dimensione(src) < nuovo.size:
            print(f"sorgente più piccola dell'indice ({dimensione(src)} < {nuovo.size})", file=sys.stderr)
            return 2
        if dimensione(dst) < nuovo.size:
            print(f"destinazione più piccola del disco ({dimensione(dst)} < {nuovo.size})", file=sys.stderr)
            return 2
        inizio = time.monotonic()
        for k, i in enumerate(elenco, 1):
            off = i * nuovo.chunk
            lung = min(nuovo.chunk, nuovo.size - off)
            blocco = os.pread(src, lung, off)
            if len(blocco) != lung:
                print(f"blocco {i}: letti {len(blocco)} byte su {lung}", file=sys.stderr)
                return 2
            if arg.verifica and hashlib.sha256(blocco).digest() != nuovo.impronte[i]:
                print(f"blocco {i}: lo SHA-256 non è l'impronta dell'indice (backup cifrato o formato "
                      "diverso): mi fermo", file=sys.stderr)
                return 3
            if arg.applica:
                if os.pwrite(dst, blocco, off) != lung:
                    print(f"blocco {i}: scrittura incompleta", file=sys.stderr)
                    return 2
            elif k <= 20:
                print(f"  scriverei il blocco {i} (offset {off}, {lung} byte)")
        if arg.applica:
            os.fsync(dst)
        durata = time.monotonic() - inizio
        stato = "scritti" if arg.applica else "a vuoto, nessuna scrittura"
        print(f"{len(elenco)} blocchi {stato} in {durata:.1f} s"
              + (f" ({mib / durata:.0f} MiB/s)" if durata > 0 and elenco else ""))
    finally:
        os.close(src)
        os.close(dst)
    return 0


if __name__ == "__main__":
    sys.exit(main())
