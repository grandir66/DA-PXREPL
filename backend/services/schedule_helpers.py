"""Helper condivisi per allineamento schedule cron / schedule_config."""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from services.schedule_translator import from_cron, to_cron


def resolve_schedule_pair(
    schedule: Optional[str],
    schedule_config: Optional[Dict[str, Any]],
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Allinea cron e schedule_config prima di salvare un job."""
    if schedule_config is not None:
        cron = to_cron(schedule_config)
        return cron, schedule_config
    if schedule is not None:
        cron = schedule.strip() or None
        cfg = from_cron(cron) if cron else {"kind": "manual"}
        return cron, cfg
    return None, None


def schedule_config_coerente(
    schedule: Optional[str],
    schedule_config: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """La pianificazione da mostrare e da modificare, coerente col cron.

    Lo scheduler legge solo il cron: se `schedule_config` manca o dice altro
    (un cron cambiato a mano), vale quella ricavata dal cron. Prima la pagina
    mostrava l'orario vecchio della config e, salvando, lo rimetteva nel cron
    (DTS, 28/12/2026: Rsync1 spostato alle 02:00 è tornato alle 23:00).
    """
    cron = (schedule or "").strip() or None
    if isinstance(schedule_config, dict) and schedule_config.get("kind"):
        try:
            if to_cron(schedule_config) == cron:
                return schedule_config
        except (ValueError, TypeError):
            pass
    return from_cron(cron) if cron else {"kind": "manual"}
