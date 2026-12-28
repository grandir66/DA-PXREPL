"""Origine letta solo dalla condivisa di rete, con un utente senza SSH.

Riccardo, 28/12/2026: «vorrei poter usare un utente dedicato con diritti minimi
solo per fare la sync e copia dei dati». In SSH il Synology fa entrare solo gli
amministratori: con questa scelta l'endpoint usa solo SMB, dove basta un utente
normale in sola lettura. Albero, diritti, mappa e copia passano da rclone.

Trappola: molte condivise nascondono le cartelle a chi non le legge (DSM,
«Nascondi sottocartelle e file agli utenti senza autorizzazione»). Via SMB una
cartella nascosta non dà errore, non c'è e basta: per questo la copia confronta
l'origine con la destinazione (`cartelle_sparite`) e non cancella mai intere cartelle.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Optional

from database import FileEndpoint, FileEndpointType
from services.file_replication.exclude_presets import browse_exclude_patterns, build_rclone_filter_lines
from services.file_replication.path_utils import (
    is_excluded_name, parse_synology_share_path, qnap_rclone_dest_path, sanitize_path,
)
from services.file_replication_schemas import BrowseEntryOut, ConnectionTestResult

CHIAVE = "senza_ssh"
MOTIVO = "L'utente dell'endpoint non entra in SSH: si legge dalla condivisa di rete (SMB)."
_TIPI = (FileEndpointType.SYNOLOGY, FileEndpointType.QNAP)
_NASCOSTI = ["nas_snapshots", "system_files", "windows_vss"]
ATTESA = 150


def senza_ssh(ep: FileEndpoint) -> bool:
    return ep.endpoint_type in _TIPI and bool((ep.extra_config or {}).get(CHIAVE))


def remoto_origine(percorso: str) -> str:
    share, sotto = parse_synology_share_path(percorso)
    return f"{share}/{sotto}" if sotto else share


def remoto_destinazione(dest: FileEndpoint, base: str, rel: str) -> str:
    """«condivisa/sottopercorso». Sul QNAP la base è /share/DATI, ma la condivisa si chiama DATI."""
    if dest.endpoint_type == FileEndpointType.QNAP:
        radice = qnap_rclone_dest_path(base)
    else:
        radice = remoto_origine("/" + base.strip("/"))
    return "/".join(p for p in (radice, rel.strip("/")) if p)


def glob_letterale(nome: str) -> str:
    return re.sub(r"([\\*?\[\]{}])", r"\\\1", nome)


# ── elenco con rclone ───────────────────────────────────────────────────────

class ErroreSmb(RuntimeError):
    pass


def _spiega(testo: str, ep: FileEndpoint) -> str:
    t = testo.lower()
    if "attempted logon is invalid" in t or "logon failure" in t:
        return f"{ep.host} rifiuta l'utente «{ep.username}» o la sua password (SMB)."
    if "connection refused" in t or "i/o timeout" in t or "no route to host" in t:
        return f"{ep.host} non risponde sulla porta SMB (445)."
    return testo.strip()[-300:] or "elenco SMB non riuscito"


def leggi_errori(testo: str) -> list[tuple[str, str]]:
    """(cartella, motivo) dalle righe JSON di rclone. La cartella vuota è quella chiesta."""
    fuori = []
    for riga in testo.splitlines():
        try:
            o = json.loads(riga)
        except ValueError:
            continue
        if isinstance(o, dict) and o.get("level") == "error" and "error listing" in str(o.get("msg")):
            fuori.append((str(o.get("object") or ""), str(o["msg"]).partition("error listing:")[2].strip()))
    return fuori


async def elenca(
    ep: FileEndpoint, remoto: str, *, profondita: int = 1, solo_cartelle: bool = True,
    escludi: list[str] | None = None, attesa: int = ATTESA,
) -> tuple[list[str], list[tuple[str, str]]]:
    """Voci sotto `remoto` (le cartelle finiscono con «/») ed errori per cartella."""
    from services.nas_sync.engine_rclone import scrivi_config

    try:
        cfg = scrivi_config({"nas": ep})
    except FileNotFoundError as exc:
        raise ErroreSmb("rclone non è installato su questo server") from exc
    cmd = ["rclone", "lsf", f"nas:{remoto}", "--max-depth", str(profondita), "--use-json-log",
           "--retries", "1", "--low-level-retries", "2", "--contimeout", "10s", "--ignore-case"]
    if profondita > 1:
        cmd.append("-R")
    if solo_cartelle:
        cmd.append("--dirs-only")
    for riga in escludi or []:
        cmd += ["--exclude", riga]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, env={**os.environ, "RCLONE_CONFIG": cfg},
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=attesa)
        except asyncio.TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise ErroreSmb(f"{ep.host} non ha finito l'elenco in {attesa} secondi.") from exc
    except FileNotFoundError as exc:
        raise ErroreSmb("rclone non è installato su questo server") from exc
    finally:
        os.unlink(cfg)
    testo = err.decode(errors="replace")
    errori = leggi_errori(testo)
    if proc.returncode and not errori:
        raise ErroreSmb(_spiega(testo, ep))
    for cartella, motivo in errori:
        if not _e_chiusa(motivo) and not _e_assente(motivo):
            raise ErroreSmb(_spiega(motivo, ep))
    return [r for r in out.decode(errors="replace").splitlines() if r], errori


def _e_chiusa(motivo: str) -> bool:
    return "permission denied" in motivo.lower() or "access is denied" in motivo.lower()


def _e_assente(motivo: str) -> bool:
    m = motivo.lower()
    return "directory not found" in m or "network name" in m


def _esclusioni(presets: list[str] | None, patterns: list[str] | None) -> list[str]:
    return [r[2:] for r in build_rclone_filter_lines(presets or [], patterns or [])]


# ── albero ──────────────────────────────────────────────────────────────────

class SfogliaSmb:
    """Stessa forma degli altri browser, con i soli diritti della condivisa."""

    def __init__(self, endpoint: FileEndpoint):
        self.ep = endpoint

    async def test_connection(self) -> ConnectionTestResult:
        try:
            voci, _ = await elenca(self.ep, "", attesa=30)
        except ErroreSmb as exc:
            return ConnectionTestResult(success=False, message=str(exc))
        return ConnectionTestResult(
            success=True, message=f"Connessione SMB OK — {len(voci)} condivise", details={"share_count": len(voci)})

    async def list_children(self, path: str, exclude_presets: Optional[list[str]] = None) -> list[BrowseEntryOut]:
        path = sanitize_path(path)
        remoto = "" if path == "/" else remoto_origine(path)
        voci, errori = await elenca(self.ep, remoto, solo_cartelle=False, attesa=60)
        if errori:
            chiusa = _e_chiusa(errori[0][1])
            raise ErroreSmb(f"«{self.ep.username}» non può leggere {path}" if chiusa else f"{path} non c'è su {self.ep.host}")
        out = []
        for voce in voci:
            nome, cartella = voce.rstrip("/"), voce.endswith("/")
            if path == "/" and nome.endswith("$"):
                continue
            esclusa = is_excluded_name(nome, exclude_presets or _NASCOSTI)
            out.append(BrowseEntryOut(
                name=nome, path=f"{path.rstrip('/')}/{nome}", is_dir=cartella,
                is_excluded=esclusa, selectable=not esclusa))
        return sorted(out, key=lambda e: (not e.is_dir, e.name.lower()))


# ── diritti e mappa: stessa forma delle versioni via SSH (diritti.py) ───────

async def diritti_smb(source, percorsi, *, profondita, presets, patterns, massimo) -> tuple[list[dict], str | None]:
    """`percorsi`: (percorso del job, percorso sul NAS). Torna le voci e l'eventuale errore."""
    async def _uno(p: str, fs: str) -> dict:
        # Un livello in più: una cartella chiusa si scopre solo provando ad aprirla.
        _, errori = await elenca(
            source, remoto_origine(p), profondita=profondita + 1, escludi=_esclusioni(presets, patterns))
        voce = {"percorso": p, "esiste": True, "chiuse": [], "totale_chiuse": 0}
        for cartella, motivo in errori:
            if not cartella and _e_assente(motivo):
                voce["esiste"] = False
            elif _e_chiusa(motivo):
                voce["totale_chiuse"] += 1
                if len(voce["chiuse"]) < massimo:
                    coda = f"/{cartella}" if cartella else ""
                    voce["chiuse"].append({
                        "percorso": p.rstrip("/") + coda, "percorso_nas": fs.rstrip("/") + coda,
                        "proprietario": "", "gruppo": "", "modo": "", "ammessi": None})
        return voce

    voci = []
    try:
        for p, fs in percorsi:
            voci.append(await _uno(p, fs))
    except ErroreSmb as exc:
        return voci, str(exc)
    return voci, None


async def mappa_smb(source: FileEndpoint) -> tuple[list[dict], str | None]:
    escludi = _esclusioni(None, browse_exclude_patterns(None))
    try:
        voci, errori = await elenca(source, "", profondita=3, escludi=escludi)
    except ErroreSmb as exc:
        return [], str(exc)
    chiuse = [c for c, m in errori if _e_chiusa(m)]
    return [
        {
            "share": nome, "leggibile": nome not in chiuse,
            "sottocartelle_chiuse": [c.partition("/")[2] for c in chiuse if c.startswith(nome + "/") and c.count("/") == 1],
        }
        for nome in (v.rstrip("/") for v in voci if v.count("/") == 1) if not nome.endswith("$")
    ], None


# ── protezione della copia ──────────────────────────────────────────────────

async def cartelle_sparite(
    source: FileEndpoint, dest: FileEndpoint, remoto_da: str, remoto_a: str, escludi: list[str],
) -> tuple[list[str], bool]:
    """Cartelle dei primi due livelli che la copia ha e l'origine non mostra più.

    Tolte da qualcuno o nascoste a questo utente: da qui non si distingue.
    Il secondo valore è vero se l'origine non mostra niente.
    """
    da, err_da = await elenca(source, remoto_da, profondita=2, solo_cartelle=False, escludi=escludi)
    if any(not c for c, _ in err_da):
        return [], True  # chiusa o assente lei stessa: lo dice la copia
    a, _ = await elenca(dest, remoto_a, profondita=2, escludi=escludi)
    # Il confronto non distingue maiuscole: su questi NAS sono la stessa cartella.
    viste = {v.rstrip("/").lower() for v in da} | {c.lower() for c, _ in err_da}
    chiuse = tuple(c.lower() + "/" for c, _ in err_da if c)
    sparite: list[str] = []
    for v in sorted(x.rstrip("/") for x in a):
        b = v.lower()
        if b in viste or (chiuse and b.startswith(chiuse)) or any(v.startswith(s + "/") for s in sparite):
            continue
        sparite.append(v)
    return sparite, not da
