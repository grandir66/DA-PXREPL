"""Diritti di lettura dell'utente dell'origine e mappa di ciò che il NAS contiene.

Riccardo, 28/12/2026: «vedere cosa esiste e poterlo copiare, vedere che diritti
bloccano la copia file». In un'installazione il diritto dato sulla share non arrivava alle
sottocartelle con permessi propri, e il programma non lo diceva.

Tutto in sola lettura, via SSH con l'utente dell'endpoint: si vede quello che
vede la copia. Chi può entrare in una cartella chiusa lo legge solo un
amministratore: serve `con_sudo`, che parte a richiesta esplicita.
"""

from __future__ import annotations

import re
import shlex

from sqlalchemy.orm import Session

from database import FileEndpoint, FileEndpointType, FileReplicationJob
from services.file_replication.endpoint_crypto import decrypt_password
from services.file_replication.exclude_presets import browse_exclude_patterns
from services.nas_sync.capabilities import resolve_capabilities
from services.nas_sync.engine_direct_rsync import build_source_fs_path, build_ssh_argv
from services.nas_sync.models import NasSyncJob
from services.nas_sync.smb_origine import diritti_smb, mappa_smb, senza_ssh
from services.nas_sync.sudo_origine import con_sudo as con_sudo_origine, usa_sudo

PROFONDITA = 3
MASSIMO_CHIUSE = 500      # oltre, si dà il totale e si elencano le prime
MASSIMO_REGOLE = 200
ATTESA = 150

# «r» e «x» come li vede l'utente: `[ -r ]` tiene conto anche delle ACL del NAS.
# VISTA prova che la ricerca è partita: senza, «nessuna cartella chiusa» sarebbe falso.
_PROVA_CARTELLE = (
    'i=$1; shift; printf "VISTA\\t%s\\n" "$i"; for d in "$@"; do if [ -r "$d" ] && [ -x "$d" ]; then :; else '
    'printf "CHIUSA\\t%s\\t%s\\t%s\\n" "$i" "$(stat -c "%U|%G|%A" "$d" 2>/dev/null)" "$d"; fi; done'
)


def _esclusioni(presets: list[str] | None, patterns: list[str] | None) -> str:
    nomi = [p for p in [*browse_exclude_patterns(presets), *(patterns or [])] if p and "/" not in p]
    return " -o ".join(f"-name {shlex.quote(n)}" for n in dict.fromkeys(nomi))


def _trova_chiuse(radice: str, indice: str, profondita: int, esclusioni: str) -> str:
    """`radice` e `indice` sono già espressioni di shell quotate."""
    return (
        f"find {radice} -maxdepth {int(profondita)} \\( {esclusioni} \\) -prune -o "
        f"-type d -exec sh -c {shlex.quote(_PROVA_CARTELLE)} sh {indice} {{}} + 2>/dev/null"
    )


def script_diritti(
    percorsi: list[str], *, profondita: int = PROFONDITA,
    presets: list[str] | None = None, patterns: list[str] | None = None,
) -> str:
    escl = _esclusioni(presets, patterns)
    pezzi = []
    for i, fs in enumerate(percorsi):
        q = shlex.quote(fs.rstrip("/") or "/")
        pezzi.append(
            f"if [ ! -e {q} ]; then printf 'ASSENTE\\t{i}\\n'; "
            f"elif [ ! -r {q} ] || [ ! -x {q} ]; then sh -c {shlex.quote(_PROVA_CARTELLE)} sh {i} {q}; else "
            # La barra finale fa seguire i collegamenti (le share del QNAP lo sono).
            f"{_trova_chiuse(shlex.quote(fs.rstrip('/') + '/'), str(i), profondita, escl)}; fi"
        )
    return "; ".join(["cd /", *pezzi, "echo FINE"])


def leggi_diritti(testo: str, percorsi: list[tuple[str, str]]) -> dict:
    """`percorsi`: coppie (percorso del job, percorso sul filesystem)."""
    voci = [{"percorso": p, "esiste": True, "chiuse": [], "totale_chiuse": 0} for p, _ in percorsi]
    completo = False
    viste: set[int] = set()
    for riga in testo.splitlines():
        if riga.strip() == "FINE":
            completo = True
            continue
        parti = riga.split("\t", 3)
        if len(parti) < 2 or not parti[1].isdigit() or int(parti[1]) >= len(voci):
            continue
        i = int(parti[1])
        if parti[0] == "ASSENTE":
            voci[i]["esiste"] = False
            viste.add(i)
        elif parti[0] == "VISTA":
            viste.add(i)
        elif parti[0] == "CHIUSA" and len(parti) == 4:
            voci[i]["totale_chiuse"] += 1
            if len(voci[i]["chiuse"]) >= MASSIMO_CHIUSE:
                continue
            logico, fs = percorsi[i]
            resto = re.sub(r"/{2,}", "/", parti[3])[len(fs.rstrip("/")):].strip("/")
            prop, gruppo, modo = (parti[2].split("|") + ["", "", ""])[:3]
            voci[i]["chiuse"].append({
                "percorso": f"{logico.rstrip('/')}/{resto}".rstrip("/") or "/",
                "percorso_nas": re.sub(r"/{2,}", "/", parti[3]).rstrip("/"),
                "proprietario": prop, "gruppo": gruppo, "modo": modo, "ammessi": None,
            })
    return {"completo": completo and len(viste) == len(voci), "percorsi": voci}


def _motivo(testo: str) -> str:
    """L'errore del NAS, senza le righe che servono solo a noi."""
    nostre = ("VISTA\t", "CHIUSA\t", "ASSENTE\t", "SHARE\t", "FINE")
    return "\n".join(r for r in testo.splitlines() if not r.startswith(nostre)).strip()[-300:] or (
        "la ricerca nelle cartelle non è partita sul NAS")


def _base(source: FileEndpoint) -> dict:
    return {
        "utente": source.username, "host": source.host, "e_root": source.username == "root",
        "con_sudo": usa_sudo(source) and not senza_ssh(source), "dalla_share": senza_ssh(source),
        "disponibile": True, "errore": None,
    }


def _runner(ssh_runner):
    if ssh_runner:
        return ssh_runner
    from services.nas_sync.preflight import _default_ssh_runner
    return _default_ssh_runner


async def _esegui(runner, source: FileEndpoint, argv, env, script: str, *, via_smb: bool = False) -> tuple[int, str]:
    script, dati = (script, None) if via_smb else con_sudo_origine(source, script)
    if dati is None:
        return await runner(argv, env, script, ATTESA)
    return await runner(argv, env, script, ATTESA, dati)


async def controlla_diritti(
    source: FileEndpoint, source_paths: list[str], *, profondita: int = PROFONDITA,
    presets: list[str] | None = None, patterns: list[str] | None = None,
    con_sudo: bool = False, via_smb: bool = False, ssh_runner=None,
) -> dict:
    """Le cartelle che l'utente dell'origine non può leggere, per ogni percorso.

    `via_smb`: la copia legge dalla share (S3, rclone), quindi si prova da lì: in SSH i diritti
    possono essere altri, e sudo dalla share non arriva.
    """
    esito = {**_base(source), "profondita": profondita, "completo": False, "percorsi": [], "regole_lette": False}
    if via_smb:
        esito["con_sudo"] = False
    if senza_ssh(source) or (via_smb and source.endpoint_type in (FileEndpointType.SYNOLOGY, FileEndpointType.QNAP)):
        esito["dalla_share"] = True
        voci, errore = await diritti_smb(
            source, [(p, build_source_fs_path(source, p)) for p in source_paths],
            profondita=profondita, presets=presets, patterns=patterns, massimo=MASSIMO_CHIUSE)
        esito.update(percorsi=voci, completo=errore is None, errore=errore)
        return esito
    caps = resolve_capabilities(source)
    if not caps["rsync_source"]:
        esito.update(disponibile=False, errore=caps["reasons"].get("rsync_source"))
        return esito
    percorsi = [(p, build_source_fs_path(source, p)) for p in source_paths]
    argv, env = build_ssh_argv(source)
    runner = _runner(ssh_runner)
    codice, testo = await _esegui(
        runner, source, argv, env,
        script_diritti([fs for _, fs in percorsi], profondita=profondita, presets=presets, patterns=patterns),
        via_smb=via_smb,
    )
    esito.update(leggi_diritti(testo, percorsi))
    if codice == 124:
        esito["errore"] = f"Controllo non finito in {ATTESA} secondi: prova con meno livelli o meno cartelle."
    elif not esito["completo"]:
        esito["errore"] = f"Controllo non riuscito: {_motivo(testo)}"
    chiuse = [c for v in esito["percorsi"] for c in v["chiuse"]][:MASSIMO_REGOLE]
    if con_sudo and chiuse and esito["completo"]:
        errore = await _leggi_regole(source, chiuse, argv, env, runner)
        esito["regole_lette"] = errore is None
        esito["errore"] = errore
    return esito


# ── chi può entrare ─────────────────────────────────────────────────────────

_RE_SYNO = re.compile(r"\[\d+\]\s+(user|group|everyone|owner|authenticated_user|system)[^:]*:(.*):allow:([^:]+)")


def script_regole(cartelle: list[str]) -> str:
    """Legge le regole d'accesso, da amministratore. Nessuna scrittura."""
    dentro = (
        'for d in "$@"; do printf "@@\\t%s\\n" "$d"; '
        'if [ -x /usr/syno/bin/synoacltool ]; then /usr/syno/bin/synoacltool -get "$d" 2>&1; '
        'else getfacl -p "$d" 2>/dev/null || ls -ld "$d"; fi; done; echo FINE'
    )
    elenco = " ".join(shlex.quote(c) for c in cartelle)
    return f"sudo -S -p '' sh -c {shlex.quote(dentro)} sh {elenco}"


def leggi_regole(testo: str) -> dict[str, list[str]]:
    """cartella → chi può leggerla. Un nome vuoto è un utente che questo NAS non conosce."""
    out: dict[str, list[str]] = {}
    corrente: list[str] | None = None
    for riga in testo.splitlines():
        if riga.startswith("@@\t"):
            corrente = out.setdefault(riga[3:], [])
            continue
        if corrente is None:
            continue
        m = _RE_SYNO.search(riga)
        if m:
            tipo, nome, permessi = m.groups()
            if "r" not in permessi.split(":")[0][:1]:
                continue
            if tipo in ("user", "group"):
                chi = ("utente " if tipo == "user" else "gruppo ") + (nome or "sconosciuto a questo NAS")
            else:
                chi = {"everyone": "tutti", "owner": "proprietario"}.get(tipo, tipo)
        else:
            f = re.match(r"^(user|group|other):([^:]*):r", riga)
            if not f:
                continue
            chi = "tutti" if f[1] == "other" else (
                ("utente " if f[1] == "user" else "gruppo ") + (f[2] or "proprietario"))
        if chi not in corrente:
            corrente.append(chi)
    return out


async def _leggi_regole(source, chiuse, argv, env, runner) -> str | None:
    password = "" if source.username == "root" else decrypt_password(source.password_enc or "")
    codice, testo = await runner(
        argv, env, script_regole([c["percorso_nas"] for c in chiuse]), 60, (password or "") + "\n",
    )
    if "FINE" not in testo.splitlines():
        return (
            f"«{source.username}» non può usare sudo su {source.host}: chi può entrare nelle cartelle "
            "si legge solo dal pannello del NAS."
        )
    regole = leggi_regole(testo)
    for c in chiuse:
        c["ammessi"] = regole.get(c["percorso_nas"], [])
    return None


# ── mappa del NAS ───────────────────────────────────────────────────────────

def script_mappa(source: FileEndpoint) -> str:
    radice = build_source_fs_path(source, "/").rstrip("/")
    solo_collegamenti = ""
    if source.endpoint_type == FileEndpointType.SYNOLOGY or re.fullmatch(r"/volume\d+", radice):
        # Tutti i volumi: una share su un altro volume esiste anche se da qui non si copia.
        globo = "/volume[0-9]*/*/"
    else:
        globo = f"{shlex.quote(radice)}/*/" if radice else "/*/"
        if source.endpoint_type == FileEndpointType.QNAP:
            solo_collegamenti = '[ -L "$d" ] || continue; '
    chiuse = _trova_chiuse('"$d/"', '"$n"', 1, _esclusioni(None, None))
    return (
        f"cd /; n=0; for d in {globo}; do d=${{d%/}}; "
        '[ -d "$d" ] || continue; case "${d##*/}" in @*|\\#*|.*|lost+found) continue;; esac; '
        f"{solo_collegamenti}"
        'if [ -r "$d" ] && [ -x "$d" ]; then s=si; else s=no; fi; '
        'printf "SHARE\\t%s\\t%s\\t%s\\n" "$n" "$s" "$d"; '
        'if [ "$s" = no ]; then printf "VISTA\\t%s\\n" "$n"; else '
        f"{chiuse}; fi; n=$((n+1)); done; echo FINE"
    )


def leggi_mappa(testo: str) -> tuple[list[dict], bool]:
    cartelle: dict[str, dict] = {}
    viste: set[str] = set()
    completo = False
    for riga in testo.splitlines():
        if riga.strip() == "FINE":
            completo = True
            continue
        parti = riga.split("\t", 3)
        if parti[0] == "VISTA":
            viste.add(parti[1])
        if len(parti) != 4:
            continue
        if parti[0] == "SHARE":
            cartelle[parti[1]] = {
                "percorso_nas": parti[3], "leggibile": parti[2] == "si", "sottocartelle_chiuse": [],
            }
        elif parti[0] == "CHIUSA" and parti[1] in cartelle:
            chiusa = parti[3].rstrip("/")
            if chiusa != cartelle[parti[1]]["percorso_nas"]:
                cartelle[parti[1]]["sottocartelle_chiuse"].append(chiusa.rpartition("/")[2])
    return list(cartelle.values()), completo and viste >= set(cartelle)


def _job_dell_host(db: Session, host: str) -> list[dict]:
    """I job che leggono da questo NAS, con qualunque endpoint e utente."""
    endpoint = {e.id: e for e in db.query(FileEndpoint).all()}
    out = []
    for modello, tipo in ((NasSyncJob, "nas"), (FileReplicationJob, "worm")):
        for job in db.query(modello).all():
            src, dst = endpoint.get(job.source_endpoint_id), endpoint.get(job.dest_endpoint_id)
            if not src or src.host != host:
                continue
            out.append({
                "id": job.id, "nome": job.name, "tipo": tipo, "attivo": bool(job.is_active and job.schedule),
                "utente": src.username, "destinazione": (dst.name or dst.host) if dst else None,
                "ultimo_esito": job.last_run_status,
                "_percorsi": [build_source_fs_path(src, p).rstrip("/") for p in job.source_paths or []],
            })
    return out


def _sotto(figlio: str, padre: str) -> bool:
    return figlio == padre or figlio.startswith(padre.rstrip("/") + "/")


def copertura(percorso_nas: str, job: list[dict]) -> tuple[str, list[dict]]:
    """copiata · parziale (solo qualche sottocartella) · ferma (job senza orario o spenti) · no"""
    intera, parte = [], []
    for j in job:
        if any(_sotto(percorso_nas, p) for p in j["_percorsi"]):
            intera.append(j)
        elif any(_sotto(p, percorso_nas) for p in j["_percorsi"]):
            parte.append(j)
    if any(j["attivo"] for j in intera):
        stato = "copiata"
    elif any(j["attivo"] for j in parte):
        stato = "parziale"
    else:
        stato = "ferma" if intera or parte else "no"
    return stato, [{k: v for k, v in j.items() if k != "_percorsi"} for j in [*intera, *parte]]


async def mappa_origine(db: Session, source: FileEndpoint, *, ssh_runner=None) -> dict:
    esito = {**_base(source), "completo": False, "cartelle": []}
    if senza_ssh(source):
        trovate, esito["errore"] = await mappa_smb(source)
        esito["completo"] = esito["errore"] is None
        cartelle = [
            {**{k: v for k, v in c.items() if k != "share"},
             "percorso_nas": build_source_fs_path(source, f"/{c['share']}").rstrip("/")}
            for c in trovate
        ]
    else:
        caps = resolve_capabilities(source)
        if not caps["rsync_source"]:
            esito.update(disponibile=False, errore=caps["reasons"].get("rsync_source"))
            return esito
        argv, env = build_ssh_argv(source)
        codice, testo = await _esegui(_runner(ssh_runner), source, argv, env, script_mappa(source))
        cartelle, esito["completo"] = leggi_mappa(testo)
        if codice == 124:
            esito["errore"] = f"Il NAS non ha risposto in {ATTESA} secondi."
        elif not esito["completo"]:
            esito["errore"] = f"Mappa non riuscita: {_motivo(testo)}"
    job = _job_dell_host(db, source.host)
    radice = build_source_fs_path(source, "/").rstrip("/")
    for c in cartelle:
        fs = c["percorso_nas"]
        c["percorso"] = fs[len(radice):] if _sotto(fs, radice) else None
        c["nome"] = fs.rpartition("/")[2]
        c["stato"], c["job"] = copertura(fs, job)
    esito["cartelle"] = sorted(cartelle, key=lambda c: (c["percorso"] is None, c["nome"].lower()))
    return esito
