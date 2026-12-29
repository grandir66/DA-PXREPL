#!/usr/bin/env python3
"""Applicatore della replica via PBS: gira sul NODO DI DESTINAZIONE, solo libreria standard.

DA-PXREPL lo copia sul nodo a ogni giro e lo lancia con una specifica JSON in base64:

    python3 applicatore.py indici <spec>   scarica gli indici .fidx dello snapshot come base
                                           (dopo il primo giro, che è un qmrestore completo)
    python3 applicatore.py giro <spec>     confronta lo snapshot nuovo con la base e scrive sul
                                           disco della replica solo i blocchi cambiati

spec: {"storage": "dapx-rpbs-3", "snapshot": "vm/422/2026-12-13T16:30:39Z", "vmid": 9422,
       "job_id": 7, "stato_dir": "/var/lib/dapx-replica-pbs/job-7", "applica": true}

Le credenziali del PBS NON passano dal comando: si leggono dallo storage PBS che DA-PXREPL ha
registrato sul cluster (`/etc/pve/storage.cfg` e `/etc/pve/priv/storage/<id>.pw`).

Freni: scrive solo su una VM ferma, col tag `dapx-replica-pbs` e `job=<id>` nella description;
non scrive se dopo l'ultimo giro la replica è stata accesa o riportata a uno snapshot: il disco non è
più quello degli indici, e i soli blocchi cambiati lo renderebbero un misto di due macchine;
durante la scrittura la VM è bloccata (`lock: backup`), così non si avvia a metà; su ZFS prende uno
snapshot del volume prima di scrivere e, se il giro fallisce, ci torna. Lo snapshot di un giro morto
resta finché un giro non riesce: è l'ultimo stato buono. Su storage non ZFS un giro
fallito lascia la VM bloccata: si sblocca da sola al primo giro riuscito.
Prima di scrivere l'elenco dei blocchi va in `<indice>.pendenti`: se il giro muore a metà, quello
dopo li riscrive tutti, anche quelli che nel frattempo sono tornati uguali alla base. Un solo giro
per volta scrive (`flock` su `blocco`).
L'ultima riga dell'output è sempre `RISULTATO {json}`.
"""
from __future__ import annotations

import base64
import fcntl
import hashlib
import http.client
import json
import os
import re
import ssl
import struct
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timezone

MAGIC = bytes([47, 127, 65, 237, 145, 253, 15, 205])
INTESTAZIONE = 4096
IMPRONTA = 32
TAG = "dapx-replica-pbs"
SNAP_ZFS = "dapx-rpbs-prima"


class Errore(Exception):
    pass


# ---------------------------------------------------------------- indici .fidx

class Indice:
    def __init__(self, dati: bytes, nome: str = "") -> None:
        if len(dati) < INTESTAZIONE or dati[:8] != MAGIC:
            raise Errore(f"{nome}: non è un indice .fidx (magic diverso)")
        self.size, self.chunk = struct.unpack_from("<QQ", dati, 8 + 16 + 8 + 32)
        if self.chunk <= 0:
            raise Errore(f"{nome}: chunk_size nullo")
        self.n = (self.size + self.chunk - 1) // self.chunk
        if len(dati) != INTESTAZIONE + self.n * IMPRONTA:
            raise Errore(f"{nome}: lunghezza {len(dati)} diversa da {INTESTAZIONE + self.n * IMPRONTA}")
        self.impronte = [dati[INTESTAZIONE + i * IMPRONTA: INTESTAZIONE + (i + 1) * IMPRONTA]
                         for i in range(self.n)]

    @classmethod
    def da_file(cls, percorso: str) -> "Indice":
        with open(percorso, "rb") as f:
            return cls(f.read(), percorso)


def blocchi_cambiati(vecchio: Indice, nuovo: Indice) -> list[int]:
    """Blocchi da scrivere. Il disco può essere cresciuto: i blocchi oltre la base sono tutti nuovi."""
    if vecchio.chunk != nuovo.chunk:
        raise Errore("dimensione dei blocchi diversa fra i due indici")
    if nuovo.size < vecchio.size:
        raise Errore("il disco sorgente è diventato più piccolo: serve rifare il primo giro")
    comuni = min(vecchio.n, nuovo.n)
    out = [i for i in range(comuni) if vecchio.impronte[i] != nuovo.impronte[i]]
    # l'ultimo blocco della base era parziale: se il disco è cresciuto va riscritto
    if nuovo.size != vecchio.size and comuni and comuni - 1 not in out:
        out.append(comuni - 1)
    out.extend(range(comuni, nuovo.n))
    return sorted(out)


# ---------------------------------------------------------------- storage PBS dal cluster

def leggi_storage(storage: str, cfg: str = "/etc/pve/storage.cfg", priv: str = "/etc/pve/priv/storage") -> dict:
    voce, corrente = None, None
    with open(cfg) as f:
        for riga in f:
            if not riga.strip() or riga.lstrip().startswith("#"):
                continue
            if not riga[0].isspace():
                tipo, _, nome = riga.strip().partition(":")
                corrente = {"tipo": tipo.strip(), "nome": nome.strip()}
                if corrente["nome"] == storage:
                    voce = corrente
                continue
            if corrente is voce and voce is not None:
                k, _, v = riga.strip().partition(" ")
                voce[k] = v.strip()
    if not voce or voce["tipo"] != "pbs":
        raise Errore(f"storage PBS {storage} non trovato in {cfg}")
    with open(os.path.join(priv, f"{storage}.pw")) as f:
        voce["password"] = f.read().strip()
    return voce


class PBS:
    def __init__(self, st: dict) -> None:
        self.server = st["server"]
        self.porta = int(st.get("port") or 8007)
        self.store = st["datastore"]
        self.ns = st.get("namespace") or ""
        self.utente = st["username"]
        self.password = st["password"]
        self.impronta = (st.get("fingerprint") or "").lower().replace(":", "")
        self._auth: dict = {}

    def env(self) -> dict:
        e = dict(os.environ)
        server = f"[{self.server}]" if ":" in self.server else self.server
        porta = f":{self.porta}" if self.porta != 8007 else ""
        e["PBS_REPOSITORY"] = f"{self.utente}@{server}{porta}:{self.store}"
        e["PBS_PASSWORD"] = self.password
        if self.impronta:
            e["PBS_FINGERPRINT"] = st_impronta(self.impronta)
        return e

    def _conn(self) -> http.client.HTTPSConnection:
        ctx = ssl.create_default_context()
        if self.impronta:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        c = http.client.HTTPSConnection(self.server, self.porta, context=ctx, timeout=120)
        c.connect()
        if self.impronta:
            vista = hashlib.sha256(c.sock.getpeercert(binary_form=True)).hexdigest()
            if vista != self.impronta:
                c.close()
                raise Errore("l'impronta del certificato del PBS non è quella registrata")
        return c

    def _intestazioni(self) -> dict:
        if "!" in self.utente:
            return {"Authorization": f"PBSAPIToken={self.utente}:{self.password}"}
        if not self._auth:
            c = self._conn()
            corpo = urllib.parse.urlencode({"username": self.utente, "password": self.password})
            c.request("POST", "/api2/json/access/ticket", corpo,
                      {"Content-Type": "application/x-www-form-urlencoded"})
            r = c.getresponse()
            d = r.read()
            c.close()
            if r.status != 200:
                raise Errore(f"accesso al PBS rifiutato ({r.status})")
            dati = json.loads(d)["data"]
            self._auth = {"Cookie": f"PBSAuthCookie={urllib.parse.quote(dati['ticket'])}"}
        return self._auth

    def get(self, percorso: str, param: dict) -> bytes:
        if self.ns:
            param = {**param, "ns": self.ns}
        c = self._conn()
        c.request("GET", f"/api2/json{percorso}?{urllib.parse.urlencode(param)}", headers=self._intestazioni())
        r = c.getresponse()
        d = r.read()
        c.close()
        if r.status != 200:
            raise Errore(f"PBS {percorso}: risposta {r.status} {d[:200]!r}")
        return d

    def file_snapshot(self, tipo: str, vid: str, tempo: int) -> list[str]:
        d = json.loads(self.get(f"/admin/datastore/{self.store}/files",
                                {"backup-type": tipo, "backup-id": vid, "backup-time": tempo}))
        return [x["filename"] for x in d.get("data", [])]

    def scarica(self, tipo: str, vid: str, tempo: int, nome: str) -> bytes:
        return self.get(f"/admin/datastore/{self.store}/download",
                        {"backup-type": tipo, "backup-id": vid, "backup-time": tempo, "file-name": nome})


def st_impronta(esadecimale: str) -> str:
    return ":".join(esadecimale[i:i + 2] for i in range(0, len(esadecimale), 2))


def epoch(iso: str) -> int:
    return int(datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())


def dividi_snapshot(snap: str) -> tuple[str, str, str]:
    m = re.fullmatch(r"(vm)/(\d+)/(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)", snap)
    if not m:
        raise Errore(f"snapshot non valido: {snap}")
    return m.group(1), m.group(2), m.group(3)


# ---------------------------------------------------------------- VM e dischi

def esegui(cmd: list[str], env: dict | None = None, timeout: int = 600) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    if r.returncode != 0:
        raise Errore(f"`{' '.join(cmd[:4])}` uscito {r.returncode}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout


def config_vm(vmid: int) -> dict:
    out = {}
    for riga in esegui(["qm", "config", str(vmid)]).splitlines():
        k, _, v = riga.partition(": ")
        out[k.strip()] = v.strip()
    return out


def controlla_replica(vmid: int, job_id: int) -> dict:
    cfg = config_vm(vmid)
    tag = cfg.get("tags", "").replace(",", ";").split(";")
    descr = urllib.parse.unquote(cfg.get("description", ""))
    if TAG not in tag or not re.search(rf"\bjob={int(job_id)}\b", descr):
        raise Errore(f"la VM {vmid} non è la replica del job {job_id} (manca il tag o la description): non scrivo")
    stato = esegui(["qm", "status", str(vmid)]).strip()
    if stato != "status: stopped":
        raise Errore(f"la VM {vmid} non è ferma ({stato}): non scrivo")
    return cfg


def controlla_mai_accesa(vmid: int, nome: str, sd: str) -> None:
    """Il segno è l'ora del file `snapshot`, scritto alla fine di ogni giro con la VM ancora bloccata;
    gli avvii li racconta il registro dei task di Proxmox. Registro non letto: non si scrive.

    29/12/2026: una replica accesa per una prova e poi spenta riceveva i soli blocchi cambiati
    all'origine, teneva i suoi, e il giro risultava riuscito."""
    try:
        segno = int(os.path.getmtime(os.path.join(sd, "snapshot")))
    except FileNotFoundError:
        raise Errore("non si sa a quando risale il disco della replica: serve rifare il primo giro") from None
    task = json.loads(esegui(["pvesh", "get", "/nodes/localhost/tasks", "--vmid", str(vmid), "--since", str(segno),
                              "--source", "all", "--limit", "1000", "--output-format", "json"]))
    toccata = [t for t in task if t["type"] in ("qmstart", "qmrollback") and int(t["starttime"]) >= segno]
    if toccata:
        t = max(toccata, key=lambda x: int(x["starttime"]))
        cosa = "accesa" if t["type"] == "qmstart" else "riportata a uno snapshot"
        quando = time.strftime("%d/%m/%Y %H:%M", time.localtime(int(t["starttime"])))
        raise Errore(f"la replica {vmid} {nome} è stata {cosa} il {quando}, dopo l'ultimo giro: il suo disco non è "
                     f"più uguale all'originale e non ci scrivo. Se quello che contiene non serve, usare «Rifai»")


def volume_del_disco(cfg: dict, chiave: str) -> str:
    v = cfg.get(chiave)
    if not v:
        raise Errore(f"la replica non ha il disco {chiave}: è stato aggiunto alla sorgente, serve rifare il primo giro")
    return v.split(",")[0]


def percorso_volume(volid: str) -> str:
    p = esegui(["pvesm", "path", volid]).strip()
    if p.endswith(".qcow2") or p.endswith(".vmdk"):
        raise Errore(f"{volid} è in formato {p.rsplit('.', 1)[1]}: la replica vuole dischi raw")
    if not p.startswith("/"):
        raise Errore(f"{volid}: storage non scrivibile a blocchi ({p[:60]})")
    if p.startswith("/dev/") and not os.path.exists(p):
        # LVM: il volume va attivato
        subprocess.run(["lvchange", "-ay", p], capture_output=True, timeout=60)
        for _ in range(20):
            if os.path.exists(p):
                break
            time.sleep(0.5)
    if not os.path.exists(p):
        raise Errore(f"{volid}: il percorso {p} non esiste")
    return p


def dataset_zfs(percorso: str) -> str | None:
    if percorso.startswith("/dev/zvol/"):
        return percorso[len("/dev/zvol/"):]
    return None


def snapshot_buono(ds: str, base: str) -> bool:
    """Lo snapshot lasciato da un giro morto è lo stato della base, se è nato dopo di lei. Uno più
    vecchio è l'avanzo di un giro concluso."""
    r = subprocess.run(["zfs", "get", "-Hp", "-o", "value", "creation", f"{ds}@{SNAP_ZFS}"],
                       capture_output=True, text=True, timeout=120)
    nato = (r.stdout or "").strip()
    return r.returncode == 0 and nato.isdigit() and int(nato) > int(os.path.getmtime(base))


def dimensione(percorso: str) -> int:
    fd = os.open(percorso, os.O_RDONLY)
    try:
        return os.lseek(fd, 0, os.SEEK_END)
    finally:
        os.close(fd)


# ---------------------------------------------------------------- giri interrotti

def _pendenti(sd: str, nome: str) -> str:
    return os.path.join(sd, nome + ".pendenti")


def leggi_pendenti(sd: str, nome: str) -> list[int] | None:
    """Blocchi che un giro mai concluso può aver scritto, o None se non ce n'è uno."""
    try:
        with open(_pendenti(sd, nome)) as f:
            return [int(i) for i in json.load(f)]
    except FileNotFoundError:
        return None
    except (ValueError, TypeError):
        raise Errore(f"l'elenco dei blocchi in sospeso di {nome} non si legge: serve rifare il primo giro") from None


def scrivi_pendenti(sd: str, nome: str, blocchi: list[int]) -> None:
    tmp = _pendenti(sd, nome) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(blocchi, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, _pendenti(sd, nome))


def togli_pendenti(sd: str, nomi: list[str]) -> None:
    for nome in nomi:
        try:
            os.unlink(_pendenti(sd, nome))
        except FileNotFoundError:
            pass


def prendi_blocco(sd: str):
    """Un giro per volta: se DA-PXREPL si riavvia, quello di prima può essere ancora vivo sul nodo."""
    f = open(os.path.join(sd, "blocco"), "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise Errore("un giro precedente sta ancora scrivendo su questa replica: riprovare quando finisce") from None
    return f


# ---------------------------------------------------------------- comandi

def comando_indici(spec: dict) -> dict:
    pbs = PBS(leggi_storage(spec["storage"]))
    tipo, vid, iso = dividi_snapshot(spec["snapshot"])
    os.makedirs(spec["stato_dir"], mode=0o700, exist_ok=True)
    nomi = [n for n in pbs.file_snapshot(tipo, vid, epoch(iso)) if n.endswith(".img.fidx")]
    if not nomi:
        raise Errore("lo snapshot non contiene dischi (.img.fidx)")
    dischi = []
    for n in nomi:
        dati = pbs.scarica(tipo, vid, epoch(iso), n)
        Indice(dati, n)
        with open(os.path.join(spec["stato_dir"], n), "wb") as f:
            f.write(dati)
        dischi.append(n)
    togli_pendenti(spec["stato_dir"], [x[:-len(".pendenti")] for x in os.listdir(spec["stato_dir"])
                                       if x.endswith(".pendenti")])
    with open(os.path.join(spec["stato_dir"], "snapshot"), "w") as f:
        f.write(spec["snapshot"])
    return {"ok": True, "dischi": dischi}


def comando_giro(spec: dict) -> dict:
    if not spec.get("applica"):
        return _giro(spec)
    with prendi_blocco(spec["stato_dir"]):
        return _giro(spec)


def _giro(spec: dict) -> dict:
    vmid, job_id, applica = int(spec["vmid"]), int(spec["job_id"]), bool(spec.get("applica"))
    sd = spec["stato_dir"]
    pbs = PBS(leggi_storage(spec["storage"]))
    tipo, vid, iso = dividi_snapshot(spec["snapshot"])
    t = epoch(iso)
    cfg = controlla_replica(vmid, job_id)
    controlla_mai_accesa(vmid, cfg.get("name", ""), sd)

    # 1. indici nuovi e piano di scrittura, senza toccare niente
    piano, ereditati = [], False
    for nome in sorted(n for n in pbs.file_snapshot(tipo, vid, t) if n.endswith(".img.fidx")):
        base = os.path.join(sd, nome)
        if not os.path.exists(base):
            raise Errore(f"manca l'indice di partenza di {nome}: serve rifare il primo giro")
        dati = pbs.scarica(tipo, vid, t, nome)
        nuovo, vecchio = Indice(dati, nome), Indice.da_file(base)
        chiave = nome[len("drive-"):-len(".img.fidx")]
        volid = volume_del_disco(cfg, chiave)
        percorso = percorso_volume(volid)
        sospesi = leggi_pendenti(sd, nome)
        ereditati = ereditati or sospesi is not None
        blocchi = sorted(set(blocchi_cambiati(vecchio, nuovo)) | {i for i in sospesi or [] if i < nuovo.n})
        piano.append({"nome": nome, "chiave": chiave, "volid": volid, "percorso": percorso,
                      "nuovo": nuovo, "dati": dati, "blocchi": blocchi, "a_meta": bool(sospesi)})

    riepilogo = [{"disco": p["chiave"], "blocchi": len(p["blocchi"]), "totale": p["nuovo"].n,
                  "byte": sum(min(p["nuovo"].chunk, p["nuovo"].size - i * p["nuovo"].chunk) for i in p["blocchi"]),
                  "zfs": bool(dataset_zfs(p["percorso"]))} for p in piano]
    if not applica:
        return {"ok": True, "a_vuoto": True, "dischi": riepilogo}

    # 2. scrittura: VM bloccata, snapshot ZFS, map dello snapshot, blocchi, verifica
    lock = cfg.get("lock")
    if lock and lock != "backup":
        raise Errore(f"la VM {vmid} ha un'altra operazione in corso (lock: {lock}): non scrivo")
    if lock and not ereditati:
        raise Errore(f"la replica {vmid} è bloccata (lock: backup) e non si sa da chi: se non c'è un backup in "
                     f"corso su quella VM, serve rifare il primo giro")
    nomi = [p["nome"] for p in piano]
    for p in piano:
        scrivi_pendenti(sd, p["nome"], p["blocchi"])
    if not lock:
        try:
            esegui(["qm", "set", str(vmid), "--lock", "backup"])
        except Exception:
            if not ereditati:
                togli_pendenti(sd, nomi)
            raise
    # `senza_ritorno`: un disco già scritto a metà di cui non c'è lo stato buono. Fotografarlo ora
    # farebbe passare per buona la metà.
    zfs_presi, ereditati_zfs, senza_ritorno, inizio = [], set(), False, time.monotonic()
    try:
        for p in piano:
            ds = dataset_zfs(p["percorso"])
            if not ds:
                senza_ritorno = senza_ritorno or p["a_meta"]
            elif p["a_meta"]:
                if snapshot_buono(ds, os.path.join(sd, p["nome"])):
                    zfs_presi.append(ds)
                    ereditati_zfs.add(ds)
                else:
                    senza_ritorno = True
            elif p["blocchi"]:
                subprocess.run(["zfs", "destroy", f"{ds}@{SNAP_ZFS}"], capture_output=True, timeout=120)
                esegui(["zfs", "snapshot", f"{ds}@{SNAP_ZFS}"])
                zfs_presi.append(ds)
        for p in piano:
            if not p["blocchi"]:
                continue
            nuovo = p["nuovo"]
            if dimensione(p["percorso"]) < nuovo.size:
                esegui(["qm", "resize", str(vmid), p["chiave"], str(nuovo.size), "--skiplock", "1"])
                if dimensione(p["percorso"]) < nuovo.size:
                    raise Errore(f"{p['chiave']}: il disco della replica resta più piccolo della sorgente")
            if not dataset_zfs(p["percorso"]):
                senza_ritorno = True
            scrivi_blocchi(pbs, spec["snapshot"], p, sd)
    except Exception:
        tornati = []
        for ds in zfs_presi:
            # -r toglie gli snapshot più nuovi: solo se il nostro è di adesso, mai su uno di giorni fa
            r = subprocess.run(["zfs", "rollback", *([] if ds in ereditati_zfs else ["-r"]), f"{ds}@{SNAP_ZFS}"],
                               capture_output=True, timeout=300)
            if r.returncode == 0:
                tornati.append(ds)
        if not senza_ritorno and len(tornati) == len(zfs_presi):
            for ds in tornati:
                subprocess.run(["zfs", "destroy", f"{ds}@{SNAP_ZFS}"], capture_output=True, timeout=120)
            togli_pendenti(sd, nomi)
            subprocess.run(["qm", "unlock", str(vmid)], capture_output=True, timeout=60)
            raise
        raise Errore("giro interrotto a metà: la replica resta bloccata finché un giro non riesce") from None

    # 3. riuscito: la base diventa il nuovo indice, via gli snapshot ZFS, VM sbloccata
    for p in piano:
        with open(os.path.join(sd, p["nome"] + ".tmp"), "wb") as f:
            f.write(p["dati"])
        os.replace(os.path.join(sd, p["nome"] + ".tmp"), os.path.join(sd, p["nome"]))
    with open(os.path.join(sd, "snapshot"), "w") as f:
        f.write(spec["snapshot"])
    for ds in {dataset_zfs(p["percorso"]) for p in piano if p["blocchi"]} - {None}:
        subprocess.run(["zfs", "destroy", f"{ds}@{SNAP_ZFS}"], capture_output=True, timeout=120)
    esegui(["qm", "unlock", str(vmid)])
    togli_pendenti(sd, nomi)
    return {"ok": True, "dischi": riepilogo, "secondi": round(time.monotonic() - inizio, 1)}


def scrivi_blocchi(pbs: PBS, snapshot: str, p: dict, sd: str) -> None:
    """Monta lo snapshot del disco con `map`, scrive i blocchi cambiati e ne verifica l'impronta."""
    archivio = p["nome"][:-len(".fidx")]
    env = pbs.env()
    cmd = ["proxmox-backup-client", "map", snapshot, archivio]
    if pbs.ns:
        cmd += ["--ns", pbs.ns]
    # «mapped on /dev/loopN» arriva su stderr: si cerca in tutte e due le uscite
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=env)
    out = (r.stdout or "") + (r.stderr or "")
    m = re.search(r"(/dev/loop\d+)", out)
    if r.returncode != 0 or not m:
        if m:
            subprocess.run(["proxmox-backup-client", "unmap", m.group(1)], capture_output=True, timeout=120, env=env)
        raise Errore(f"map di {archivio} uscito {r.returncode}: {out.strip()[:300]}")
    loop = m.group(1)
    nuovo = p["nuovo"]
    try:
        src = os.open(loop, os.O_RDONLY)
        dst = os.open(p["percorso"], os.O_RDWR)
        try:
            for i in p["blocchi"]:
                off = i * nuovo.chunk
                lung = min(nuovo.chunk, nuovo.size - off)
                blocco = os.pread(src, lung, off)
                if len(blocco) != lung:
                    raise Errore(f"{p['chiave']} blocco {i}: letti {len(blocco)} byte su {lung}")
                if hashlib.sha256(blocco).digest() != nuovo.impronte[i]:
                    raise Errore(f"{p['chiave']} blocco {i}: l'impronta non torna (backup cifrato?)")
                if os.pwrite(dst, blocco, off) != lung:
                    raise Errore(f"{p['chiave']} blocco {i}: scrittura incompleta")
            os.fsync(dst)
        finally:
            os.close(src)
            os.close(dst)
    finally:
        subprocess.run(["proxmox-backup-client", "unmap", loop], capture_output=True, timeout=120, env=env)


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in ("indici", "giro"):
        print("uso: applicatore.py indici|giro <spec-base64>", file=sys.stderr)
        return 2
    try:
        spec = json.loads(base64.b64decode(sys.argv[2]))
        esito = comando_indici(spec) if sys.argv[1] == "indici" else comando_giro(spec)
    except Errore as e:
        esito = {"ok": False, "errore": str(e)}
    except Exception as e:  # noqa: BLE001 - l'errore va al backend, non perso
        esito = {"ok": False, "errore": f"{type(e).__name__}: {e}"}
    print("RISULTATO " + json.dumps(esito))
    return 0 if esito.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
