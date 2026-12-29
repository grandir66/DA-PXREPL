"""Resoconto leggibile di una corsa di replica dati.

Riccardo, 10/12/2026: «i resoconti sono illeggibili come sono fatti». Il
registro di una corsa era l'uscita grezza di rsync (righe di avanzamento
attaccate e troncate) e non diceva quanti file erano stati controllati,
copiati o saltati, né se la copia scendeva sotto il primo livello. Qui i
numeri vengono dalle statistiche di rsync (`--stats`), che sono la fonte:
il contatore ricavato dalle righe dei file ne perdeva (65.980 contro 69.048
sulla prima corsa di una cartella di un cliente).
"""

from __future__ import annotations

import re

from services.nas_sync.events import human_bytes

MAX_PROBLEMI = 200

_NUM = r"([\d.,]+)"
_RE_FILE = re.compile(rf"^Number of files: {_NUM}(?: \((.*)\))?")
_RE_REG = re.compile(rf"reg: {_NUM}")
_RE_DIR = re.compile(rf"dir: {_NUM}")
_RE_COPIATI = re.compile(rf"^Number of (?:regular )?files transferred: {_NUM}")
_RE_BYTE_TOT = re.compile(rf"^Total file size: {_NUM}")
_RE_BYTE_COPIATI = re.compile(rf"^Total transferred file size: {_NUM}")
_RE_PROBLEMA = re.compile(
    r"^(rsync: |rsync error|file has vanished|skipping |cannot |IO error|ERROR)", re.IGNORECASE
)
# Una cartella intera che rsync non riesce ad aprire: non è «un file non copiato».
# In un'installazione (11/12/2026) 14 cartelle di `/Reparto` erano «Permission denied» e la corsa
# chiudeva «riuscita, con 38 segnalazioni».
# `change_dir` è la cartella di partenza, `opendir` una sottocartella: chiuse tutte e due.
_RE_CAMBIO = re.compile(r'(?:change_dir|opendir) "(.+?)"(?: \(in [^)]*\))? failed: (.+?)(?: \(\d+\))?$')
_RE_RIEPILOGO = re.compile(r"^rsync error", re.IGNORECASE)


def cartelle_non_lette(passi: list[dict]) -> list[dict]:
    """Cartelle che rsync non ha potuto aprire: [{etichetta, percorso, motivo, assente}].

    `assente` è vero quando la cartella non esiste più sull'origine: non è un
    difetto della copia, è una voce vecchia del catalogo.
    """
    fuori = []
    for p in passi:
        for riga in p.get("problemi") or []:
            m = _RE_CAMBIO.search(riga)
            if m:
                motivo = m.group(2).strip()
                fuori.append({
                    "etichetta": p.get("etichetta") or "",
                    "percorso": m.group(1),
                    "motivo": motivo,
                    "assente": "no such file" in motivo.lower(),
                })
    return fuori


def file_non_copiati(passo: dict) -> list[str]:
    """Le righe che parlano di un file, senza le cartelle non aperte e senza la
    riga di riepilogo di rsync (che resta solo se è l'unica cosa detta)."""
    righe = [r for r in (passo.get("problemi") or []) if not _RE_CAMBIO.search(r)]
    veri = [r for r in righe if not _RE_RIEPILOGO.match(r)]
    if veri or any(_RE_CAMBIO.search(r) for r in (passo.get("problemi") or [])):
        return veri
    return righe


# File spariti fra l'elenco e la copia, e cose che non sono file (socket): non sono un difetto della copia.
_RE_INNOCUO = re.compile(r"^(file has vanished|skipping non-regular file)", re.IGNORECASE)


def file_in_errore(passo: dict) -> list[str]:
    """I file non copiati che contano: per questi la corsa è «con avvisi»."""
    return [r for r in file_non_copiati(passo) if not _RE_INNOCUO.match(r)]


def manca_la_cartella(problemi: list[str], percorsi: set[str]) -> bool:
    """Vero se una di `percorsi` (la cartella scelta nel job) non esiste sull'origine."""
    cercati = {p.rstrip("/") for p in percorsi}
    return any(c["assente"] and c["percorso"].rstrip("/") in cercati
               for c in cartelle_non_lette([{"problemi": problemi}]))


def _n(testo: str) -> int:
    return int(re.sub(r"[.,]", "", testo) or 0)


def leggi_statistiche(righe: list[str]) -> dict:
    """Numeri del blocco `--stats` di rsync. Dizionario vuoto se il blocco manca."""
    s: dict = {}
    for riga in righe:
        r = riga.strip()
        m = _RE_FILE.match(r)
        if m:
            dettaglio = m.group(2) or ""
            reg = _RE_REG.search(dettaglio)
            cart = _RE_DIR.search(dettaglio)
            # rsync vecchi scrivono solo il totale, cartelle comprese.
            s["controllati"] = _n(reg.group(1)) if reg else (0 if dettaglio else _n(m.group(1)))
            s["cartelle"] = _n(cart.group(1)) if cart else 0
            continue
        for chiave, modello in (
            ("copiati", _RE_COPIATI),
            ("byte_totali", _RE_BYTE_TOT),
            ("byte_copiati", _RE_BYTE_COPIATI),
        ):
            m = modello.match(r)
            if m:
                s[chiave] = _n(m.group(1))
    return s


def righe_problema(righe: list[str]) -> list[str]:
    """Le righe con cui rsync dice che un file non è stato copiato."""
    return [r.strip() for r in righe if _RE_PROBLEMA.match(r.strip())]


def _conta(n: int) -> str:
    return f"{int(n):,}".replace(",", ".")


def _durata(sec: int) -> str:
    sec = int(sec or 0)
    if sec < 60:
        return f"{sec} s"
    if sec < 3600:
        return f"{sec // 60} min {sec % 60} s"
    return f"{sec // 3600} h {(sec % 3600) // 60} min"


def totali(passi: list[dict]) -> dict:
    t = {"controllati": 0, "cartelle": 0, "copiati": 0, "byte_totali": 0, "byte_copiati": 0,
         "saltati": 0, "in_errore": 0, "non_lette": 0, "assenti": 0, "con_numeri": False}
    for p in passi:
        s = p.get("statistiche") or {}
        if s:
            t["con_numeri"] = True
        for k in ("controllati", "cartelle", "copiati", "byte_totali", "byte_copiati"):
            t[k] += int(s.get(k) or 0)
        t["saltati"] += len(file_non_copiati(p))
        t["in_errore"] += len(file_in_errore(p))
    for c in cartelle_non_lette(passi):
        t["assenti" if c["assente"] else "non_lette"] += 1
    return t


def frase_breve(passi: list[dict], copiati_visti: int = 0) -> str:
    """Una riga per l'elenco dei registri."""
    t = totali(passi)
    testa = f"ATTENZIONE: {_conta(t['non_lette'])} cartelle non lette, non copiate — " if t["non_lette"] else ""
    if not t["con_numeri"]:
        return f"{testa}File copiati: {_conta(copiati_visti)}"
    testo = testa + (
        f"{_conta(t['controllati'])} file controllati, "
        f"{_conta(t['copiati'])} copiati ({human_bytes(t['byte_copiati'])})"
    )
    if t["saltati"]:
        testo += f", {_conta(t['saltati'])} saltati"
    return testo


def componi(
    *,
    nome_job: str,
    origine: str,
    destinazione: str,
    percorsi: list[str],
    durata_sec: int,
    passi: list[dict],
    esclusioni: list[str],
    nuovi: int = 0,
    aggiornati: int = 0,
    cancellati: int = 0,
    note: list[str] | None = None,
    fallita: bool = False,
) -> str:
    """Il testo del resoconto. `passi`: [{etichetta, statistiche, problemi}]."""
    t = totali(passi)
    problemi = [(p["etichetta"], r) for p in passi for r in (p.get("problemi") or [])]
    chiuse = cartelle_non_lette(passi)
    non_lette = [c for c in chiuse if not c["assente"]]
    assenti = [c for c in chiuse if c["assente"]]
    righe = [f"RESOCONTO — {nome_job}"]
    if fallita:
        esito = "FALLITA"
    elif non_lette:
        esito = f"ATTENZIONE: {_conta(len(non_lette))} cartelle non lette sull'origine, NON copiate"
        if t["saltati"]:
            esito += f"; {_conta(t['saltati'])} file non copiati"
    elif t["in_errore"]:
        esito = f"con avvisi, {_conta(t['saltati'])} file non copiati"
    elif t["saltati"]:
        esito = f"riuscita, con {_conta(t['saltati'])} file non copiati"
    else:
        esito = "riuscita"
    righe.append(f"Esito: {esito} · durata {_durata(durata_sec)}")
    righe.extend(f"  {n}" for n in note or [])
    if non_lette:
        righe.append("")
        righe.append("Cartelle non lette (quello che contengono NON è nella copia):")
        for c in non_lette:
            righe.append(f"  {c['percorso']} — {c['motivo']}")
        righe.append("  Di solito all'utente della copia manca il permesso di lettura sul NAS di origine.")
        righe.append("")
    righe.append(f"Da: {origine}   A: {destinazione}")
    righe.append("Cartelle scelte: " + ", ".join(percorsi))
    righe.append("")
    if t["con_numeri"]:
        righe.append(
            f"Controllati:  {_conta(t['controllati'])} file in {_conta(t['cartelle'])} cartelle, "
            f"a tutti i livelli ({human_bytes(t['byte_totali'])})"
        )
        dettaglio = []
        if nuovi:
            dettaglio.append(f"{_conta(nuovi)} nuovi")
        if aggiornati:
            dettaglio.append(f"{_conta(aggiornati)} aggiornati")
        coda = f" — {', '.join(dettaglio)}" if dettaglio else ""
        righe.append(f"Copiati:      {_conta(t['copiati'])} file ({human_bytes(t['byte_copiati'])}){coda}")
        righe.append(f"Già uguali:   {_conta(max(t['controllati'] - t['copiati'], 0))} file, non ricopiati")
    else:
        righe.append(f"Copiati:      {_conta(nuovi + aggiornati)} file — {_conta(nuovi)} nuovi, {_conta(aggiornati)} aggiornati")
        righe.append("Controllati:  il motore usato non dà il totale dei file controllati")
    if cancellati:
        righe.append(f"Cancellati sulla destinazione: {_conta(cancellati)}")
    righe.append(f"Non copiati:  {_conta(t['saltati'])} file (elenco sotto)" if t["saltati"] else "Non copiati:  nessun file")
    if non_lette:
        righe.append(f"Non lette:    {_conta(len(non_lette))} cartelle intere (elenco in testa)")
    if assenti:
        righe.append("Non più presenti sull'origine: " + ", ".join(c["percorso"] for c in assenti))
    if esclusioni:
        righe.append("")
        righe.append("Esclusi per regola, non contati sopra:")
        righe.append("  " + ", ".join(esclusioni))

    mossi = [p for p in passi if (p.get("statistiche") or {}).get("copiati") or p.get("problemi")]
    fermi = len(passi) - len(mossi)
    if t["con_numeri"]:
        righe.append("")
        righe.append("Per cartella di primo livello (solo dove c'è stato qualcosa da copiare):")
        if not mossi:
            righe.append("  nessuna: tutto era già uguale")
        largo = max((len(p["etichetta"]) for p in mossi), default=0)
        for p in mossi:
            s = p.get("statistiche") or {}
            righe.append(
                f"  {p['etichetta'].ljust(largo)}  controllati {_conta(s.get('controllati', 0)).rjust(9)}"
                f"  copiati {_conta(s.get('copiati', 0)).rjust(7)} ({human_bytes(s.get('byte_copiati', 0))})"
                f"  non copiati {len(file_non_copiati(p))}"
                + ("  NON LETTA" if any(not c["assente"] for c in cartelle_non_lette([p])) else "")
            )
        if mossi and fermi:
            righe.append(f"  altre {_conta(fermi)} cartelle: già uguali")
    if problemi:
        righe.append("")
        righe.append(f"Segnalazioni di rsync, così come le scrive (prime {MAX_PROBLEMI}):")
        for etichetta, riga in problemi[:MAX_PROBLEMI]:
            righe.append(f"  [{etichetta}] {riga}")
        if len(problemi) > MAX_PROBLEMI:
            righe.append(f"  … e altri {_conta(len(problemi) - MAX_PROBLEMI)}")
    return "\n".join(righe) + "\n"
