"""
Regole di Sanoid (`/etc/sanoid/sanoid.conf`) dei dischi delle VM, nodo per nodo.

Il file è di tutto il nodo: dentro ci sono le regole delle altre VM e quelle
scritte a mano. Quindi (28/12/2026): si riscrive solo se lo si è letto davvero,
in un colpo solo con copia di prima, e di una sezione si cambiano le sole voci
che la finestra della VM conosce.
"""

import asyncio
import logging
import re
import shlex
from typing import Dict, List, Optional, Tuple

from services.ssh_service import ssh_service

logger = logging.getLogger(__name__)

SANOID_CONF_PATH = "/etc/sanoid/sanoid.conf"
_ASSENTE = "__DAPX_ASSENTE__"
_SEZIONE = re.compile(r"^\s*\[\s*([^\]]+?)\s*\]")
_VOCE = re.compile(r"^\s*([A-Za-z_]+)\s*=\s*(.*?)\s*$")

PERIODI = ("hourly", "daily", "weekly", "monthly", "yearly")
_NOSTRE = ("use_template", "autosnap", "autoprune", *PERIODI)
# `template_default` di sanoid.defaults.conf: vale per ogni voce non scritta.
_DI_SANOID = {
    "autosnap": "yes", "autoprune": "yes",
    "hourly": "48", "daily": "90", "weekly": "0", "monthly": "6", "yearly": "0",
}


class SanoidNonLeggibile(RuntimeError):
    """Il file del nodo non si è letto: non si sa cosa c'è dentro."""


# --------------------------------------------------------------- testo del file

def _voci(righe: List[str]) -> Dict[str, str]:
    voci: Dict[str, str] = {}
    for riga in righe:
        m = _VOCE.match(riga)
        if m:
            voci.setdefault(m.group(1), m.group(2))
    return voci


def sezioni(testo: str) -> Dict[str, Dict[str, str]]:
    corpo: Dict[str, List[str]] = {}
    attuale: Optional[str] = None
    for riga in (testo or "").splitlines():
        m = _SEZIONE.match(riga)
        if m:
            attuale = m.group(1)
            corpo.setdefault(attuale, [])
        elif attuale is not None:
            corpo[attuale].append(riga)
    return {nome: _voci(righe) for nome, righe in corpo.items()}


def _vero(valore: Optional[str]) -> bool:
    return (valore or "").strip().lower() in ("1", "true", "yes", "on")


def _numero(valore: Optional[str]) -> int:
    m = re.match(r"\s*(\d+)", valore or "")
    return int(m.group(1)) if m else 0


def valori_effettivi(testo: str, dataset: str) -> Optional[dict]:
    """Quello che Sanoid applica a questa sezione, o None se la sezione non c'è.

    Stesso ordine di Sanoid: suoi predefiniti, `template_default`, i modelli di
    `use_template`, la sezione. Leggere «0» dove la voce manca faceva salvare
    zero, cioè «non tenere niente»."""
    tutte = sezioni(testo)
    if dataset not in tutte:
        return None
    sezione = tutte[dataset]
    voci = {**_DI_SANOID, **tutte.get("template_default", {})}
    for modello in re.split(r"\s*,\s*", sezione.get("use_template", "")):
        voci.update(tutte.get(f"template_{modello.strip()}", {}))
    voci.update(sezione)
    return {
        "template": sezione.get("use_template") or "production",
        "autosnap": _vero(voci["autosnap"]),
        "autoprune": _vero(voci["autoprune"]),
        **{p: _numero(voci[p]) for p in PERIODI},
    }


def regola_superiore(testo: str, dataset: str) -> Optional[str]:
    """Il dataset padre la cui regola ricorsiva vale anche per questo disco."""
    tutte = sezioni(testo)
    pezzi = dataset.split("/")
    for n in range(len(pezzi) - 1, 0, -1):
        padre = "/".join(pezzi[:n])
        ricorsiva = tutte.get(padre, {}).get("recursive", "")
        if _vero(ricorsiva) or ricorsiva.strip().lower() == "zfs":
            return padre
    return None


def togli_regola(testo: str, dataset: str) -> str:
    tenute: List[str] = []
    dentro = False
    for riga in testo.splitlines():
        m = _SEZIONE.match(riga)
        if m:
            dentro = m.group(1) == dataset
        if not dentro:
            tenute.append(riga)
    return "\n".join(tenute).rstrip() + "\n"


def metti_regola(testo: str, dataset: str, valori: dict) -> str:
    """Le voci che non sono nostre (`recursive`, `frequently`, …) restano."""
    altre = {k: v for k, v in sezioni(testo).get(dataset, {}).items() if k not in _NOSTRE}
    modello = re.sub(r"[^\w,-]", "", valori.get("template") or "") or "production"
    righe = [
        f"[{dataset}]",
        f"    use_template = {modello}",
        f"    autosnap = {'yes' if valori.get('autosnap', True) else 'no'}",
        f"    autoprune = {'yes' if valori.get('autoprune', True) else 'no'}",
        *[f"    {p} = {int(valori.get(p) or 0)}" for p in PERIODI],
        *[f"    {k} = {v}" for k, v in altre.items()],
    ]
    return togli_regola(testo, dataset).rstrip() + "\n\n" + "\n".join(righe) + "\n"


def tiene_qualcosa(valori: dict) -> bool:
    return any(int(valori.get(p) or 0) > 0 for p in PERIODI)


def esigi_conservazione(valori: dict) -> None:
    """Con tutti i periodi a zero Sanoid non fa snapshot e, se pulisce, toglie
    tutti quelli che ha fatto: la regola sembra accesa e non protegge niente."""
    if (valori.get("autosnap") or valori.get("autoprune")) and not tiene_qualcosa(valori):
        raise ValueError("Conservazione a zero: Sanoid non terrebbe nessuno snapshot. Indica almeno un periodo")


def comando_scrittura(contenuto: str) -> str:
    """Copia di prima, file nuovo accanto, scambio: a metà non resta mai."""
    return (
        "set -e; mkdir -p /etc/sanoid; "
        f"F=$(readlink -f {SANOID_CONF_PATH}); T=$(mktemp \"$F.XXXXXX\"); "
        "trap 'rm -f \"$T\"' EXIT; "
        f"printf %s {shlex.quote(contenuto)} > \"$T\"; chmod 644 \"$T\"; "
        "if [ -e \"$F\" ]; then cp -p \"$F\" \"$F.dapx-prima\"; fi; "
        "mv -f \"$T\" \"$F\""
    )


# ----------------------------------------------------------------------- nodo

class SanoidConfigService:
    """Gestisce la configurazione di Sanoid sui nodi remoti"""

    def __init__(self):
        self._turni: Dict[str, asyncio.Lock] = {}

    async def get_config(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> str:
        """Il file del nodo; vuoto se non esiste. Se non si legge solleva
        `SanoidNonLeggibile`: preso per vuoto, faceva riscrivere il file con
        una regola sola e perdere tutte le altre."""
        result = await ssh_service.execute(
            hostname=hostname,
            command=f"test ! -e {SANOID_CONF_PATH} && echo {_ASSENTE} || cat {SANOID_CONF_PATH}",
            port=port,
            username=username,
            key_path=key_path,
            timeout=30
        )
        if not result.success:
            motivo = (result.stderr or "nessuna risposta").strip()[:200]
            raise SanoidNonLeggibile(f"Configurazione di Sanoid non leggibile su {hostname}: {motivo}")
        testo = result.stdout or ""
        return "" if testo.strip() == _ASSENTE else testo

    async def applica(
        self,
        hostname: str,
        metti: Optional[Dict[str, dict]] = None,
        togli: Optional[List[str]] = None,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa",
    ) -> Tuple[bool, str]:
        """Tutte le modifiche in una lettura e una scrittura sola."""
        for valori in (metti or {}).values():
            esigi_conservazione(valori)
        accesso = dict(port=port, username=username, key_path=key_path)
        async with self._turni.setdefault(hostname, asyncio.Lock()):
            try:
                prima = await self.get_config(hostname, **accesso)
            except SanoidNonLeggibile as exc:
                return False, f"{exc}. Niente è stato modificato"
            testo = prima
            for dataset in togli or []:
                if dataset in sezioni(testo):
                    testo = togli_regola(testo, dataset)
            for dataset, valori in (metti or {}).items():
                testo = metti_regola(testo, dataset, valori)
            if testo == prima:
                return True, "Nessuna modifica"
            result = await ssh_service.execute(
                hostname=hostname, command=comando_scrittura(testo), timeout=30, **accesso
            )
        if not result.success:
            return False, f"Errore scrittura config: {(result.stderr or result.stdout or '').strip()[:300]}"
        logger.info("Configurazione sanoid aggiornata su %s: %s", hostname, sorted([*(metti or {}), *(togli or [])]))
        return True, "Configurazione aggiornata"

    async def run_sanoid(
        self,
        hostname: str,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> tuple[bool, str]:
        """Esegue sanoid manualmente per creare uno snapshot immediato"""
        # Use --take-snapshots to trigger immediate snapshot creation
        # Adding --force-update to bypass time-based checks if recent snapshot exists
        cmd = "sanoid --take-snapshots --force-update --verbose"
        result = await ssh_service.execute(
            hostname=hostname,
            command=cmd,
            port=port,
            username=username,
            key_path=key_path,
            timeout=300
        )
        return result.success, result.stdout if result.success else result.stderr


sanoid_config_service = SanoidConfigService()
