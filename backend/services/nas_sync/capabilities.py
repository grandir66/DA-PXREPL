"""Capacità per endpoint e selezione engine (auto | direct_rsync | rclone_smb)."""

from __future__ import annotations

from database import FileEndpoint, FileEndpointType
from services.nas_sync.smb_origine import MOTIVO, senza_ssh

ENGINE_DIRECT = "direct_rsync"
ENGINE_RCLONE = "rclone_smb"
ENGINE_RCLONE_S3 = "rclone_s3"

_SSH_CAPABLE = (FileEndpointType.SYNOLOGY, FileEndpointType.QNAP, FileEndpointType.LINUX)
_SMB_CAPABLE = (FileEndpointType.SYNOLOGY, FileEndpointType.QNAP, FileEndpointType.WINDOWS)


def _has_ssh_credentials(ep: FileEndpoint) -> bool:
    return bool(ep.ssh_key_path) or bool(ep.password_enc)


def resolve_capabilities(ep: FileEndpoint) -> dict:
    """Capacità derivate da tipo + config. reasons spiega ogni capacità mancante."""
    reasons: dict[str, str] = {}

    rsync_source = ep.endpoint_type in _SSH_CAPABLE and _has_ssh_credentials(ep)
    if ep.endpoint_type not in _SSH_CAPABLE:
        reasons["rsync_source"] = "Il tipo endpoint non supporta rsync via SSH (solo SMB)."
    elif senza_ssh(ep):
        rsync_source = False
        reasons["rsync_source"] = MOTIVO
    elif not _has_ssh_credentials(ep):
        reasons["rsync_source"] = "Mancano credenziali SSH (chiave o password)."

    extra = ep.extra_config or {}
    has_module = bool(extra.get("rsync_module"))
    rsync_dest = ep.endpoint_type in _SSH_CAPABLE and has_module
    if ep.endpoint_type not in _SSH_CAPABLE:
        reasons["rsync_dest"] = "Il tipo endpoint non può fare da destinazione rsync."
    elif not has_module:
        reasons["rsync_dest"] = (
            "Modulo rsync non configurato: attiva il servizio rsync sul NAS "
            "e imposta modulo/utente/password nell'endpoint."
        )

    smb = ep.endpoint_type in _SMB_CAPABLE
    if not smb:
        reasons["smb"] = "Endpoint senza share SMB."

    s3 = ep.endpoint_type == FileEndpointType.S3
    if s3:
        reasons = {
            "rsync_source": "Un bucket S3 fa solo da destinazione.",
            "rsync_dest": "Su un bucket S3 si scrive con rclone, non con rsync.",
            "smb": "Un bucket S3 non ha share SMB.",
        }

    return {
        "rsync_source": rsync_source,
        "rsync_dest": rsync_dest,
        "smb": smb,
        "s3": s3,
        "reasons": reasons,
    }


def resolve_engine(sync_method: str, source: FileEndpoint, dest: FileEndpoint) -> tuple[str, str]:
    """Risolve l'engine effettivo. Solleva ValueError se un metodo forzato non è supportato."""
    src_caps = resolve_capabilities(source)
    dst_caps = resolve_capabilities(dest)
    direct_ok = src_caps["rsync_source"] and dst_caps["rsync_dest"]
    rclone_ok = src_caps["smb"] and dst_caps["smb"]

    if src_caps["s3"]:
        raise ValueError("Un bucket S3 non può fare da origine.")
    if dst_caps["s3"]:
        # Verso un bucket c'è un solo motore, qualunque metodo sia scelto.
        if not src_caps["smb"]:
            raise ValueError("La copia verso S3 legge l'origine via SMB: questo endpoint non ha share SMB.")
        return ENGINE_RCLONE_S3, (
            "rclone verso S3: i dati passano dall'appliance; versioni e blocco li tiene il bucket."
        )

    if sync_method == ENGINE_DIRECT:
        if not direct_ok:
            missing = []
            if not src_caps["rsync_source"]:
                missing.append(f"sorgente: {src_caps['reasons'].get('rsync_source', 'non idonea')}")
            if not dst_caps["rsync_dest"]:
                missing.append(f"destinazione: {dst_caps['reasons'].get('rsync_dest', 'non idonea')}")
            raise ValueError("Motore diretto rsync non disponibile — " + "; ".join(missing))
        return ENGINE_DIRECT, "Motore diretto rsync forzato dall'utente."

    if sync_method == ENGINE_RCLONE:
        if not rclone_ok:
            raise ValueError("Motore rclone SMB non disponibile: sorgente o destinazione senza SMB.")
        return ENGINE_RCLONE, "Motore rclone SMB forzato dall'utente."

    # auto
    if direct_ok:
        return ENGINE_DIRECT, (
            "Diretto rsync: i dati viaggiano dalla sorgente alla destinazione senza passare da dapx."
        )
    if rclone_ok:
        why = (
            src_caps["reasons"].get("rsync_source")
            or dst_caps["reasons"].get("rsync_dest")
            or "prerequisiti rsync mancanti"
        )
        return ENGINE_RCLONE, f"rclone SMB (fallback): {why}"
    raise ValueError(
        "Nessun motore disponibile per questa coppia di endpoint: configurare SSH/rsync o SMB."
    )
