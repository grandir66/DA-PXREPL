"""Le cartelle che il catalogo segnala, caso per caso.

Riccardo, 28/12/2026, davanti a «2 cartelle illeggibili o molto più piccole»:
«continua ad essere oscuro cosa capita». Erano due fatti diversi in una frase
sola, senza l'effetto sulla copia. Qui ogni cartella ha un caso solo:

- chiusa:   l'utente non la apre, non se ne copia niente;
- parziale: si apre, ma dentro ci sono sottocartelle chiuse;
- errore:   non si è potuta leggere per un motivo che non è un diritto;
- ridotta:  si legge, ma pesa molto meno del catalogo prima.
"""

from __future__ import annotations

import fnmatch

MASSIMO_CHIUSE = 20
CHIUSA, PARZIALE, ERRORE, RIDOTTA = "chiusa", "parziale", "errore", "ridotta"


def leggi_errore(riga: str, cartella: str) -> tuple[str | None, str]:
    """(percorso come lo scrive il job, motivo) da una riga d'errore di du.

    `cartella` è il percorso del job («/Dati/Uffici»); nella riga c'è quello del NAS
    («/volume1/Dati/Uffici/…»), che lo contiene. None se la riga non la cita.
    """
    i = riga.find(cartella)
    if i < 0:
        return None, riga.rpartition(": ")[2].strip()
    percorso, _, motivo = riga[i:].rpartition(": ")
    return percorso.rstrip("'\u2019`\"").rstrip("/") or cartella, motivo.strip()


def da_ignorare(percorso: str, cartella: str, motivo: str, escludi: list[str]) -> bool:
    """Sparita durante il conto, o dentro una cartella che la copia esclude comunque."""
    if "no such file" in motivo.lower():
        return True
    sotto = percorso[len(cartella):].strip("/").split("/")
    nomi = [n for n in (cartella.rpartition("/")[2], *sotto) if n]
    return any(fnmatch.fnmatchcase(n, p) for n in nomi for p in escludi if "/" not in p)


def e_un_diritto(motivo: str) -> bool:
    m = motivo.lower()
    return "permission denied" in m or "not permitted" in m


def descrivi(f: dict) -> dict | None:
    """La voce del catalogo col suo caso; None se la cartella è a posto.

    Legge anche i cataloghi salvati prima del 28/12/2026, che tengono solo la
    prima riga d'errore: lì `chiuse_totale` è None, «almeno una».
    """
    riga = f.get("illeggibile")
    if not riga and not f.get("ridotta_da"):
        return None
    path = str(f.get("path") or "")
    voce = {
        "path": path, "bytes": f.get("bytes"), "illeggibile": riga, "ridotta_da": f.get("ridotta_da"),
        "caso": RIDOTTA, "motivo": None, "chiuse": [], "chiuse_totale": 0,
    }
    if not riga:
        return voce
    percorso, motivo = leggi_errore(str(riga), path)
    chiuse = f.get("chiuse")
    if chiuse is None:
        chiuse = [percorso] if percorso else []
    totale = f.get("chiuse_totale")
    voce["motivo"] = motivo
    if not e_un_diritto(motivo):
        voce["caso"] = ERRORE
    elif path in chiuse:
        voce["caso"] = CHIUSA
    else:
        voce["caso"] = PARZIALE
        voce["chiuse"], voce["chiuse_totale"] = list(chiuse), totale
    return voce


def frase(sospette: list[dict], utente: str | None, massimo: int = 10) -> str:
    """Una riga di testo per registro e avvisi, coi due casi separati."""
    chi = f"«{utente}»" if utente else "l'utente dell'origine"

    def _nomi(voci: list[str]) -> str:
        altre = f" e altre {len(voci) - massimo}" if len(voci) > massimo else ""
        return ", ".join(voci[:massimo]) + altre

    def _del_caso(caso: str) -> list[dict]:
        return [v for v in sospette if v.get("caso") == caso]

    pezzi = []
    if voci := _del_caso(CHIUSA):
        pezzi.append(f"{chi} non può aprire, quindi non si copiano: {_nomi([v['path'] for v in voci])}")
    if voci := _del_caso(PARZIALE):
        pezzi.append(
            "copiate solo in parte, dentro hanno sottocartelle chiuse per "
            f"{chi}: {_nomi([v['path'] for v in voci])}")
    if voci := _del_caso(ERRORE):
        pezzi.append("non lette per un errore: " + _nomi([f"{v['path']} ({v['motivo']})" for v in voci]))
    if voci := _del_caso(RIDOTTA):
        pezzi.append(
            "si leggono, ma pesano meno di un decimo del catalogo prima (svuotate o spostate?): "
            + _nomi([v["path"] for v in voci]))
    return "ATTENZIONE: " + "; ".join(pezzi)
