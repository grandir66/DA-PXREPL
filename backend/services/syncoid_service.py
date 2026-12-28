"""
Syncoid Service - Gestione replica ZFS tra nodi
"""

import asyncio
from datetime import datetime
from typing import Dict, List, Optional, Tuple
import logging
import re
import shlex

from services import argomenti_sicuri
from services.ssh_service import ssh_service, SSHResult

logger = logging.getLogger(__name__)

# Serializza ogni modifica agli authorized_keys dei nodi: su Proxmox il file è
# condiviso dal cluster, e due scritture insieme perdevano righe (06/11/2026).
_LOCK_CHIAVI = asyncio.Lock()


# Pattern di validazione conservativo per identificatori che andranno
# nella riga di comando syncoid. ZFS dataset accetta lettere, cifre,
# `-`, `_`, `.`, `:`, `/`. Storage Proxmox e hostnames sono piu' stretti.
# Rifiutare input fuori range previene shell-injection da DB.
_DATASET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./:\-]*$")
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]*$")
_USER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_\-]*$")
_COMPRESS_ALLOWED = {"none", "lz4", "gzip", "zstd", "xz", "lzo", "pigz"}
_MBUFFER_RE = re.compile(r"^\d+[KMG]?$", re.IGNORECASE)


def _assert_dataset(value: str, label: str = "dataset") -> str:
    if value is None or not _DATASET_RE.match(value):
        raise ValueError(f"{label} non valido: {value!r}")
    return value


def _assert_hostname(value: str, label: str = "host") -> str:
    if value is None or not _HOSTNAME_RE.match(value):
        raise ValueError(f"{label} non valido: {value!r}")
    return value


def _assert_user(value: str, label: str = "user") -> str:
    if value is None or not _USER_RE.match(value):
        raise ValueError(f"{label} non valido: {value!r}")
    return value


def _parole(riga: str) -> List[str]:
    """Gli argomenti di un processo: `sh -c` li porta ancora fra apici."""
    return [p.strip("'\"") for p in riga.split()]


def _c_e_syncoid(processi: Optional[str], sorgente: str, dest_host: Optional[str], destinazione: str) -> bool:
    """C'è un syncoid che copia proprio `sorgente` su `destinazione`? Tutte e due
    possono avere davanti `utente@host:`."""
    for riga in (processi or "").splitlines():
        parole = _parole(riga)
        if not any(p == sorgente or p.partition(":")[2] == sorgente for p in parole):
            continue
        for p in parole:
            if p == destinazione:                      # destinazione sul nodo stesso
                return True
            host, _, dataset = p.partition(":")
            if dataset == destinazione and (not dest_host or host.rpartition("@")[2] == dest_host):
                return True
    return False


def _c_e_receive(processi: Optional[str], destinazione: str) -> bool:
    """C'è un `zfs receive` su `destinazione` o su un suo figlio (corsa ricorsiva)?"""
    return any(
        p == destinazione or p.startswith(destinazione + "/")
        for riga in (processi or "").splitlines()
        for p in _parole(riga)
    )


class SyncoidService:
    """Servizio per replica ZFS con Syncoid"""
    
    def build_syncoid_command(
        self,
        source_host: Optional[str],
        source_dataset: str,
        dest_host: Optional[str],
        dest_dataset: str,
        source_user: str = "root",
        dest_user: str = "root",
        source_port: int = 22,
        dest_port: int = 22,
        source_key: str = "/root/.ssh/id_rsa",
        dest_key: str = "/root/.ssh/id_rsa",
        recursive: bool = False,
        compress: str = "lz4",
        mbuffer_size: str = "128M",
        no_sync_snap: bool = False,
        force_delete: bool = False,
        extra_args: str = ""
    ) -> str:
        """
        Costruisce il comando syncoid.
        Usa sintassi compatibile con tutte le versioni di syncoid.
        
        Sintassi syncoid:
        - syncoid source dest                      (locale -> locale)
        - syncoid source user@host:dest            (locale -> remoto, push)
        - syncoid user@host:source dest            (remoto -> locale, pull)
        - syncoid user@host:source user@host:dest  (remoto -> remoto)
        """
        
        # Validazione input — ogni stringa qui sotto finira' nella shell
        # del nodo executor, quindi non possiamo permettere caratteri di
        # controllo o metacaratteri shell.
        _assert_dataset(source_dataset, "source_dataset")
        _assert_dataset(dest_dataset, "dest_dataset")
        _assert_user(source_user or "root", "source_user")
        _assert_user(dest_user or "root", "dest_user")
        if source_host:
            _assert_hostname(source_host, "source_host")
        if dest_host:
            _assert_hostname(dest_host, "dest_host")
        if compress and compress != "none" and compress not in _COMPRESS_ALLOWED:
            raise ValueError(f"compress non valido: {compress!r}")
        if mbuffer_size and not _MBUFFER_RE.match(mbuffer_size):
            raise ValueError(f"mbuffer_size non valido: {mbuffer_size!r}")
        # extra_args: elenco chiuso di opzioni, non un elenco di caratteri vietati.
        opzioni_extra = argomenti_sicuri.opzioni_syncoid(extra_args)

        cmd_parts = ["syncoid"]

        # Opzioni base
        if recursive:
            cmd_parts.append("--recursive")

        if compress and compress != "none":
            cmd_parts.append(f"--compress={compress}")

        if mbuffer_size:
            cmd_parts.append(f"--mbuffer-size={mbuffer_size}")
        
        if no_sync_snap:
            cmd_parts.append("--no-sync-snap")
        
        if force_delete:
            cmd_parts.append("--force-delete")
        
        # SSH options (compatibile con tutte le versioni)
        # NOTA: syncoid viene eseguito sul nodo Proxmox, quindi la chiave SSH
        # per la connessione interna tra nodi è sempre /root/.ssh/id_rsa
        # (indipendentemente dal key path usato per connettersi al nodo esecutore)
        PROXMOX_SSH_KEY = "/root/.ssh/id_rsa"
        
        if dest_host:
            # Push a destinazione remota - usa opzioni SSH per la destinazione
            cmd_parts.append(f"--sshkey={PROXMOX_SSH_KEY}")
            if dest_port != 22:
                cmd_parts.append(f"--sshport={dest_port}")
        elif source_host:
            # Pull da sorgente remota - usa opzioni SSH per la sorgente
            cmd_parts.append(f"--sshkey={PROXMOX_SSH_KEY}")
            if source_port != 22:
                cmd_parts.append(f"--sshport={source_port}")
        
        cmd_parts.extend(shlex.quote(o) for o in opzioni_extra)
        
        # Costruisci sorgente
        if source_host:
            source = f"{source_user}@{source_host}:{source_dataset}"
        else:
            source = source_dataset
        
        # Costruisci destinazione
        if dest_host:
            dest = f"{dest_user}@{dest_host}:{dest_dataset}"
        else:
            dest = dest_dataset
        
        cmd_parts.append(source)
        cmd_parts.append(dest)
        
        return " ".join(cmd_parts)
    
    async def run_sync(
        self,
        executor_host: str,  # Nodo da cui eseguire syncoid
        source_host: Optional[str],  # None se locale all'executor
        source_dataset: str,
        dest_host: Optional[str],  # None se locale all'executor
        dest_dataset: str,
        source_user: str = "root",
        dest_user: str = "root",
        source_port: int = 22,
        dest_port: int = 22,
        executor_port: int = 22,
        executor_user: str = "root",
        executor_key: str = "/root/.ssh/id_rsa",
        source_key: str = "/root/.ssh/id_rsa",
        dest_key: str = "/root/.ssh/id_rsa",
        recursive: bool = False,
        compress: str = "lz4",
        mbuffer_size: str = "128M",
        no_sync_snap: bool = False,
        force_delete: bool = False,
        extra_args: str = "",
        timeout: int = 3600
    ) -> Dict:
        """
        Esegue una sincronizzazione Syncoid
        
        Returns dict con:
            - success: bool
            - output: str
            - error: str
            - duration: int (secondi)
            - transferred: str (es: "1.5G")
        """
        
        start_time = datetime.utcnow()
        
        # Costruisci comando
        cmd = self.build_syncoid_command(
            source_host=source_host,
            source_dataset=source_dataset,
            dest_host=dest_host,
            dest_dataset=dest_dataset,
            source_user=source_user,
            dest_user=dest_user,
            source_port=source_port,
            dest_port=dest_port,
            source_key=source_key,
            dest_key=dest_key,
            recursive=recursive,
            compress=compress,
            mbuffer_size=mbuffer_size,
            no_sync_snap=no_sync_snap,
            force_delete=force_delete,
            extra_args=extra_args
        )
        
        # Pre-fetch host keys of any remote endpoints into the executor's
        # ~/.ssh/known_hosts, otherwise syncoid's inner ssh fails with
        # "Host key verification failed" on first contact.
        remote_endpoints = []
        for host, port in ((source_host, source_port), (dest_host, dest_port)):
            if host and host != executor_host:
                remote_endpoints.append((host, port))
        if remote_endpoints:
            await self._ensure_known_hosts(
                executor_host=executor_host,
                executor_port=executor_port,
                executor_user=executor_user,
                executor_key=executor_key,
                endpoints=remote_endpoints,
            )
            await self._ensure_executor_authorized(
                executor_host=executor_host,
                executor_port=executor_port,
                executor_user=executor_user,
                executor_key=executor_key,
                endpoints=remote_endpoints,
            )

        # Pre-flight: verifica che il dataset sorgente esista realmente
        # sul nodo executor (o sul source remoto). Se manca, ritorna un
        # errore parlante invece di scaricare il problema su syncoid che
        # produce un messaggio criptico ("cannot open '<ds>': dataset
        # does not exist").
        precheck_host = source_host or executor_host
        precheck_port = source_port if source_host else executor_port
        precheck_user = source_user if source_host else executor_user
        precheck = await ssh_service.execute(
            hostname=precheck_host,
            command=f"zfs list -H -o name {shlex.quote(source_dataset)} 2>&1",
            port=precheck_port,
            username=precheck_user,
            key_path=executor_key,
            timeout=15,
        )
        if not precheck.success or source_dataset not in (precheck.stdout or ""):
            err_text = (precheck.stdout or precheck.stderr or "").strip()
            if precheck.exit_code == -1:
                # Trasporto SSH fallito: non è una risposta del nodo
                # (06-08/11/2026: due giorni di «dataset non trovato»
                # che erano chiavi SSH sparite).
                msg = (
                    f"Accesso SSH a {precheck_host} fallito: il dataset "
                    f"'{source_dataset}' non è stato verificato. "
                    f"Controlla la chiave dell'orchestratore in authorized_keys. "
                    f"Errore: {err_text[:200]}"
                )
            else:
                msg = (
                    f"Dataset sorgente '{source_dataset}' non trovato su "
                    f"{precheck_host}. Verifica che lo storage Proxmox punti "
                    f"al pool ZFS corretto. Output: {err_text[:200]}"
                )
            logger.warning(msg)
            return {
                "success": False,
                "output": "",
                "error": msg,
                "duration": 0,
                "transferred": None,
                "command": cmd,
            }

        logger.info(f"Esecuzione syncoid: {cmd}")

        # Rimuovi eventuale dataset placeholder vuoto creato manualmente
        # (syncoid rifiuta di sovrascriverlo senza --force-delete).
        if dest_host:
            await self._remove_empty_dest_placeholder(
                dest_host=dest_host,
                dest_port=dest_port,
                dest_user=dest_user,
                dest_key=executor_key,
                dest_dataset=dest_dataset,
            )

        # Esegui comando
        result = await ssh_service.execute(
            hostname=executor_host,
            command=cmd,
            port=executor_port,
            username=executor_user,
            key_path=executor_key,
            timeout=timeout
        )

        combined_out = (result.stderr or "") + (result.stdout or "")

        # Auto-recovery: il dataset destinazione può rimanere "locked" da un
        # processo `zfs receive` orfano (parent SSH morto) o da un receive
        # parziale interrotto. Sintomo tipico:
        #   "cannot receive: <ds> is already target of a zfs receive process"
        # Se rileviamo questo errore proviamo a sbloccare il dataset e a
        # rieseguire syncoid una sola volta.
        if (
            not result.success
            and dest_host
            and self._is_stuck_receive_error(combined_out)
        ):
            logger.warning(
                f"Rilevato lock di receive su {dest_host}:{dest_dataset}, "
                f"tento auto-unstick e retry"
            )
            unstuck = await self._unstick_dest(
                dest_host=dest_host,
                dest_port=dest_port,
                dest_user=dest_user,
                dest_key=executor_key,  # il server dapx ha SSH a tutti i nodi
                dest_dataset=dest_dataset,
            )
            if unstuck:
                result = await ssh_service.execute(
                    hostname=executor_host,
                    command=cmd,
                    port=executor_port,
                    username=executor_user,
                    key_path=executor_key,
                    timeout=timeout,
                )
                combined_out = (result.stderr or "") + (result.stdout or "")

        # Placeholder vuoto rimasto: syncoid "Cowardly refusing to destroy"
        if (
            not result.success
            and dest_host
            and self._is_empty_dest_placeholder_error(combined_out)
        ):
            logger.warning(
                f"Placeholder vuoto su {dest_host}:{dest_dataset}, "
                f"rimuovo e retry syncoid"
            )
            removed = await self._remove_empty_dest_placeholder(
                dest_host=dest_host,
                dest_port=dest_port,
                dest_user=dest_user,
                dest_key=executor_key,
                dest_dataset=dest_dataset,
            )
            if removed:
                result = await ssh_service.execute(
                    hostname=executor_host,
                    command=cmd,
                    port=executor_port,
                    username=executor_user,
                    key_path=executor_key,
                    timeout=timeout,
                )

        end_time = datetime.utcnow()
        duration = int((end_time - start_time).total_seconds())

        still_running = False
        if not result.success and dest_host:
            stato = await self.stato_replica(
                executor_host=executor_host,
                executor_port=executor_port,
                executor_user=executor_user,
                executor_key=executor_key,
                source_dataset=source_dataset,
                dest_host=dest_host,
                dest_port=dest_port,
                dest_user=dest_user,
                dest_key=dest_key,
                dest_dataset=dest_dataset,
            )
            # Se syncoid è uscito con un suo codice la corsa è finita, anche se la
            # destinazione è muta. Se invece si è perso l'ssh (-1) non se ne sa
            # niente, nemmeno se è finita bene: decide il controllo in sottofondo,
            # che guarda se lo snapshot è arrivato e riprova finché i nodi rispondono.
            still_running = stato is True or result.exit_code == -1
            if still_running:
                logger.info(
                    f"Syncoid fallito lato SSH, replica {'ancora attiva' if stato else 'dall’esito da accertare'} su "
                    f"{executor_host} -> {dest_host}:{dest_dataset}; "
                    f"non segnalare come failed"
                )
        
        # Parse output per trasferimento
        transferred = self._parse_transferred(result.stdout + result.stderr)
        
        return {
            "success": result.success,
            "still_running": still_running,
            "output": result.stdout,
            "error": result.stderr,
            "duration": duration,
            "transferred": transferred,
            "command": cmd
        }
    
    async def _ensure_known_hosts(
        self,
        executor_host: str,
        executor_port: int,
        executor_user: str,
        executor_key: str,
        endpoints: list,  # list[tuple[host, port]]
    ) -> None:
        """
        Su `executor_host`, aggiunge le host key di `endpoints` a
        ~/.ssh/known_hosts (idempotente). Best-effort: log e prosegue.
        """
        # Build a single shell command that:
        #  - skips already-known hosts (ssh-keygen -F)
        #  - keyscan'a quelli mancanti e appende
        #  - dedup finale
        parts = ["mkdir -p ~/.ssh && chmod 700 ~/.ssh && touch ~/.ssh/known_hosts"]
        for host, port in endpoints:
            # Quoting difensivo: gli host arrivano dal DB (hostname/IP), non da input utente diretto.
            host_q = host.replace('"', '').replace("'", "").replace(" ", "")
            port_i = int(port)
            parts.append(
                f'if ! ssh-keygen -F "[{host_q}]:{port_i}" >/dev/null 2>&1 && '
                f'! ssh-keygen -F "{host_q}" >/dev/null 2>&1; then '
                f'ssh-keyscan -H -p {port_i} -T 5 "{host_q}" >> ~/.ssh/known_hosts 2>/dev/null || true; '
                f'fi'
            )
        parts.append("sort -u ~/.ssh/known_hosts -o ~/.ssh/known_hosts || true")
        cmd = " && ".join(parts)

        try:
            result = await ssh_service.execute(
                hostname=executor_host,
                command=cmd,
                port=executor_port,
                username=executor_user,
                key_path=executor_key,
                timeout=30,
            )
            if not result.success:
                logger.warning(
                    f"ssh-keyscan pre-step ha restituito errore su {executor_host}: "
                    f"{result.stderr or result.stdout}"
                )
        except Exception as e:
            logger.warning(f"ssh-keyscan pre-step fallito su {executor_host}: {e}")

    async def _ensure_executor_authorized(
        self,
        executor_host: str,
        executor_port: int,
        executor_user: str,
        executor_key: str,
        endpoints: list,  # list[tuple[host, port]]
    ) -> None:
        """
        Garantisce che la chiave pubblica dell'executor sia presente in
        ~/.ssh/authorized_keys di ogni endpoint remoto. Senza questo,
        syncoid (eseguito sull'executor) fallisce con
        "Permission denied (publickey,password)" alla connessione interna.

        Funziona perché il server dapx ha SSH verso *tutti* i nodi (chiave
        propria distribuita all'add-node), quindi può leggere la pub key
        dell'executor e appenderla sul remote senza richiedere password.
        Best-effort: log e prosegue.
        """
        # 1) Leggi la pub key dell'executor
        try:
            r = await ssh_service.execute(
                hostname=executor_host,
                command="cat ~/.ssh/id_rsa.pub 2>/dev/null || cat ~/.ssh/id_ed25519.pub 2>/dev/null",
                port=executor_port,
                username=executor_user,
                key_path=executor_key,
                timeout=10,
            )
            pubkey = (r.stdout or "").strip()
            if not r.success or not pubkey:
                logger.warning(
                    f"Impossibile leggere la chiave pubblica su {executor_host}: "
                    f"{r.stderr or 'output vuoto'}"
                )
                return
        except Exception as e:
            logger.warning(f"Lettura pub key fallita su {executor_host}: {e}")
            return

        # Sanitize: prendi solo la prima riga, niente caratteri di controllo
        pubkey_line = pubkey.splitlines()[0].strip()
        if not pubkey_line:
            return

        # Marker per le chiavi gestite da dapx: ci permette di rimuovere
        # le voci vecchie quando l'executor ha rigenerato la sua keypair
        # (es. dopo --reset/reinstallazione).
        marker = f"# dapx-executor:{executor_host}"
        managed_line = f"{pubkey_line} {marker}"

        # Encoding base64 della managed line per neutralizzare ogni
        # problema di quoting (la pubkey può contenere `, ', $, ecc.).
        # Marker contiene solo l'hostname dell'executor — assumibilmente
        # safe, ma lo trattiamo nello stesso payload.
        import base64 as _b64
        managed_b64 = _b64.b64encode(managed_line.encode("utf-8")).decode("ascii")
        marker_b64 = _b64.b64encode(marker.encode("utf-8")).decode("ascii")

        # 2) Per ogni endpoint: se la riga c'è già non si tocca niente; se
        #    manca, si aggiunge in coda; il file si riscrive solo per togliere
        #    una voce vecchia con lo stesso marker, e solo se il conteggio
        #    torna (righe di prima − righe col marker = righe di dopo).
        #
        #    Su Proxmox ~/.ssh/authorized_keys è un link al file del cluster
        #    (/etc/pve/priv/authorized_keys): `cat >` scrive ATTRAVERSO il link
        #    (un `mv` lo sostituiva, 2026-09-13). Prima del 2026-11-08 il
        #    file si riscriveva a ogni corsa con un tmp dal nome fisso e senza
        #    serializzazione: con più job insieme verso lo stesso cluster una
        #    corsa leggeva il file mentre un'altra lo troncava, e il 06/11 in un'installazione
        #    sono sparite le chiavi dell'orchestratore e della destinazione (repliche e
        #    backup config fermi per due giorni). Tutte le modifiche passano ora
        #    dal lock di processo `_LOCK_CHIAVI`: l'orchestratore è uno solo.
        cmd = (
            "mkdir -p ~/.ssh && chmod 700 ~/.ssh && "
            # niente `touch`: cambierebbe la data del file del cluster a ogni corsa
            "{ [ -e ~/.ssh/authorized_keys ] || : > ~/.ssh/authorized_keys; } && "
            "chmod 600 ~/.ssh/authorized_keys || exit 2; "
            f'MARKER="$(echo {marker_b64} | base64 -d)"; '
            f'LINE="$(echo {managed_b64} | base64 -d)"; '
            '[ -n "$MARKER" ] && [ -n "$LINE" ] || exit 3; '
            'F=~/.ssh/authorized_keys; '
            'grep -qxF "$LINE" "$F" && exit 0; '
            'if ! grep -qF "$MARKER" "$F"; then printf "%s\\n" "$LINE" >> "$F"; exit $?; fi; '
            'T="$(mktemp ~/.ssh/authorized_keys.dapx.XXXXXX)" || exit 4; '
            'awk -v m="$MARKER" \'index($0, m)==0\' "$F" > "$T" || { rm -f "$T"; exit 5; }; '
            'PRIMA=$(grep -c "" "$F"); TOLTE=$(grep -cF "$MARKER" "$F"); DOPO=$(grep -c "" "$T"); '
            'if [ "$DOPO" -ne $((PRIMA - TOLTE)) ]; then rm -f "$T"; '
            'echo "conteggio incoerente: $PRIMA - $TOLTE != $DOPO, file non toccato" >&2; exit 6; fi; '
            'printf "%s\\n" "$LINE" >> "$T" && cat "$T" > "$F"; R=$?; rm -f "$T"; exit $R'
        )
        async with _LOCK_CHIAVI:
            for host, port in endpoints:
                try:
                    r = await ssh_service.execute(
                        hostname=host,
                        command=cmd,
                        port=int(port),
                        username=executor_user,
                        key_path=executor_key,
                        timeout=15,
                    )
                    if not r.success:
                        logger.warning(
                            f"Append pub key su {host} fallito: "
                            f"{r.stderr or r.stdout}"
                        )
                except Exception as e:
                    logger.warning(f"Append pub key su {host} ha sollevato: {e}")

    def _is_stuck_receive_error(self, output: str) -> bool:
        """True se l'output contiene il marker di lock di un receive in corso."""
        if not output:
            return False
        return "already target of a zfs receive process" in output.lower()

    def _is_empty_dest_placeholder_error(self, output: str) -> bool:
        """True se syncoid rifiuta un dataset dest vuoto pre-esistente."""
        if not output:
            return False
        low = output.lower()
        return (
            "cowardly refusing" in low
            or "has no snapshots matching" in low
            or "must be to a non existent dataset" in low
        )

    async def _remove_empty_dest_placeholder(
        self,
        dest_host: str,
        dest_port: int,
        dest_user: str,
        dest_key: str,
        dest_dataset: str,
    ) -> bool:
        """
        Elimina dataset destinazione vuoto (senza snapshot, <64MB) che blocca
        la replica iniziale syncoid. Ritorna True se rimosso.
        """
        ds_q = dest_dataset.replace("'", "").replace('"', "")
        script = (
            f"if ! zfs list -H -o name {ds_q} >/dev/null 2>&1; then "
            f"echo removed=0; exit 0; fi; "
            f"used=$(zfs list -Hp -o used {ds_q} 2>/dev/null | head -1); "
            f"snaps=$(zfs list -t snapshot -H -o name {ds_q} 2>/dev/null | wc -l); "
            f"if [ \"${{snaps}}\" -eq 0 ] && [ \"${{used:-999999999}}\" -lt 67108864 ]; then "
            f"  zfs destroy -r {ds_q} && echo removed=1; "
            f"else echo removed=0; fi"
        )
        try:
            r = await ssh_service.execute(
                hostname=dest_host,
                command=script,
                port=dest_port,
                username=dest_user,
                key_path=dest_key,
                timeout=30,
            )
        except Exception as e:
            logger.warning(f"_remove_empty_dest_placeholder fallito: {e}")
            return False
        out = (r.stdout or "") + (r.stderr or "")
        if "removed=1" in out:
            logger.info(f"Rimosso placeholder vuoto {dest_host}:{dest_dataset}")
            return True
        return False

    async def is_replication_active(self, **nodi) -> bool:
        """Per le pagine: True solo se la replica si vede. Chi deve decidere
        se una corsa è finita usa `stato_replica`, che sa dire «non so»."""
        return bool(await self.stato_replica(**nodi))

    async def stato_replica(
        self,
        executor_host: str,
        executor_port: int,
        executor_user: str,
        executor_key: str,
        source_dataset: str,
        dest_host: str,
        dest_port: int,
        dest_user: str,
        dest_key: str,
        dest_dataset: str,
    ) -> Optional[bool]:
        """
        True se syncoid/zfs send/receive per questo job e' ancora in esecuzione
        sui nodi (es. timeout SSH lato dapx mentre il transfer prosegue).
        None se un nodo non ha risposto: non è «finita» (26/12/2026).
        """
        try:
            # Si leggono i processi e si confrontano i nomi interi qui (27/12/2026):
            # con `grep -F` il disco 1 prendeva anche il 10, e il solo `zfs send`,
            # che non dice dove spedisce, faceva sembrare viva una corsa fallita
            # mentre un altro job copiava la stessa sorgente altrove. Un `zfs send`
            # rimasto orfano si vede dal suo `zfs receive` a destinazione.
            on_executor = await ssh_service.execute(
                hostname=executor_host,
                command="ps -eo args= 2>/dev/null | grep '[s]yncoid' | head -500",
                port=executor_port,
                username=executor_user,
                key_path=executor_key,
                timeout=15,
            )
            if _c_e_syncoid(on_executor.stdout, source_dataset, dest_host, dest_dataset):
                return True

            on_dest = await ssh_service.execute(
                hostname=dest_host,
                command="ps -eo args= 2>/dev/null | grep '[z]fs receive' | head -500",
                port=dest_port,
                username=dest_user,
                key_path=dest_key,
                timeout=15,
            )
            if _c_e_receive(on_dest.stdout, dest_dataset):
                return True
            # La pipeline finisce con `head`, che dà 0 anche senza righe: ogni
            # altro codice è il trasporto o la shell che non ha risposto.
            return False if on_executor.exit_code == 0 and on_dest.exit_code == 0 else None
        except Exception as e:
            logger.warning(f"stato_replica fallito: {e}")
            return None

    async def _unstick_dest(
        self,
        dest_host: str,
        dest_port: int,
        dest_user: str,
        dest_key: str,
        dest_dataset: str,
    ) -> bool:
        """
        Rimuove un lock di `zfs receive` rimasto sul dataset di destinazione.

        Strategia (tutto in un'unica shell pipeline sul nodo remoto):
          1) elenca i PID di `zfs receive` che riguardano `dest_dataset`
             e degli `mbuffer` figli;
          2) uccide *solo* i processi orfani (PPID=1) — un receive con
             parent SSH ancora vivo è un job legittimo in corso e va
             lasciato stare;
          3) attende un istante perché ZFS rilasci il dataset;
          4) tenta `zfs receive -A` per scartare un eventuale resume
             token rimasto (no-op se non presente).

        Ritorna True se ha effettivamente terminato qualche processo o
        abortito un resume — solo in quel caso ha senso fare retry.
        """
        # Quoting difensivo: dataset proviene dal DB.
        ds_q = dest_dataset.replace("'", "").replace('"', "")
        script = (
            "set -e; killed=0; "
            # PIDs di zfs receive che toccano il dataset
            f"pids=$(pgrep -af 'zfs *receive' 2>/dev/null | "
            f"awk -v ds='{ds_q}' '$0 ~ ds {{print $1}}' || true); "
            "for p in $pids; do "
            "  ppid=$(ps -o ppid= -p \"$p\" 2>/dev/null | tr -d ' '); "
            "  if [ \"$ppid\" = \"1\" ]; then "
            "    kill -9 \"$p\" 2>/dev/null && killed=1; "
            # mbuffer figli orfani correlati
            "    for m in $(pgrep -P 1 mbuffer 2>/dev/null); do "
            "      kill -9 \"$m\" 2>/dev/null || true; "
            "    done; "
            "  fi; "
            "done; "
            "sleep 1; "
            # tenta abort di un eventuale resume parziale
            f"if zfs receive -A '{ds_q}' 2>/dev/null; then killed=1; fi; "
            "echo \"unstuck=$killed\""
        )

        try:
            r = await ssh_service.execute(
                hostname=dest_host,
                command=script,
                port=dest_port,
                username=dest_user,
                key_path=dest_key,
                timeout=30,
            )
        except Exception as e:
            logger.warning(f"_unstick_dest fallito su {dest_host}: {e}")
            return False

        out = (r.stdout or "") + (r.stderr or "")
        if "unstuck=1" in out:
            logger.info(f"Auto-unstick riuscito su {dest_host}:{dest_dataset}")
            return True
        logger.warning(
            f"Nessun processo orfano trovato su {dest_host}:{dest_dataset} — "
            f"il lock potrebbe essere di un job ancora attivo. Output: {out.strip()}"
        )
        return False

    def _parse_transferred(self, output: str) -> Optional[str]:
        """Estrae la quantità di dati trasferiti dall'output di syncoid"""
        # Pattern comuni nell'output di syncoid
        patterns = [
            r"(\d+(?:\.\d+)?[KMGT]i?B?)\s+transferred",
            r"sent\s+(\d+(?:\.\d+)?[KMGT]i?B?)",
            r"(\d+(?:\.\d+)?[KMGT]i?B?)\s+total",
        ]
        
        for pattern in patterns:
            match = re.search(pattern, output, re.IGNORECASE)
            if match:
                return match.group(1)
        
        return None
    
    async def verify_datasets_exist(
        self,
        hostname: str,
        datasets: list,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> Dict[str, bool]:
        """Verifica che i dataset esistano su un nodo"""
        results = {}
        
        for ds in datasets:
            result = await ssh_service.execute(
                hostname=hostname,
                command=f"zfs list -H -o name {ds} 2>/dev/null",
                port=port,
                username=username,
                key_path=key_path
            )
            results[ds] = result.success and ds in result.stdout
        
        return results
    
    async def create_dataset(
        self,
        hostname: str,
        dataset: str,
        parent_must_exist: bool = True,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa"
    ) -> SSHResult:
        """Crea un dataset ZFS"""
        flags = "-p" if not parent_must_exist else ""
        cmd = f"zfs create {flags} {dataset}"
        
        return await ssh_service.execute(
            hostname=hostname,
            command=cmd,
            port=port,
            username=username,
            key_path=key_path
        )
    
    async def get_last_common_snapshot(
        self,
        source_host: str,
        source_dataset: str,
        dest_host: str,
        dest_dataset: str,
        source_port: int = 22,
        dest_port: int = 22,
        source_user: str = "root",
        dest_user: str = "root",
        source_key: str = "/root/.ssh/id_rsa",
        dest_key: str = "/root/.ssh/id_rsa"
    ) -> Optional[str]:
        """Trova l'ultimo snapshot comune tra sorgente e destinazione"""
        
        # Ottieni snapshot sorgente
        source_result = await ssh_service.execute(
            hostname=source_host,
            command=f"zfs list -H -t snapshot -o name -s creation {shlex.quote(source_dataset)}",
            port=source_port,
            username=source_user,
            key_path=source_key
        )
        
        if not source_result.success:
            return None
        
        source_snaps = set()
        for line in source_result.stdout.strip().split('\n'):
            if '@' in line:
                snap_name = line.split('@')[1]
                source_snaps.add(snap_name)
        
        # Ottieni snapshot destinazione
        dest_result = await ssh_service.execute(
            hostname=dest_host,
            command=f"zfs list -H -t snapshot -o name -s creation {shlex.quote(dest_dataset)}",
            port=dest_port,
            username=dest_user,
            key_path=dest_key
        )
        
        if not dest_result.success:
            return None
        
        dest_snaps = []
        for line in dest_result.stdout.strip().split('\n'):
            if '@' in line:
                snap_name = line.split('@')[1]
                if snap_name in source_snaps:
                    dest_snaps.append(snap_name)
        
        # Ritorna l'ultimo comune (il più recente per creation time)
        return dest_snaps[-1] if dest_snaps else None

    @staticmethod
    def format_bytes(num: Optional[int]) -> str:
        if num is None or num < 0:
            return "—"
        units = ["B", "KB", "MB", "GB", "TB", "PB"]
        size = float(num)
        for unit in units:
            if size < 1024.0 or unit == units[-1]:
                if unit == "B":
                    return f"{int(size)} {unit}"
                return f"{size:.2f} {unit}"
            size /= 1024.0
        return f"{num} B"

    async def _dataset_prop_bytes(
        self,
        hostname: str,
        dataset: str,
        prop: str,
        port: int = 22,
        username: str = "root",
        key_path: str = "/root/.ssh/id_rsa",
    ) -> Optional[int]:
        ds = dataset.replace("'", "").replace('"', "")
        if prop not in ("used", "refer"):
            return None
        result = await ssh_service.execute(
            hostname=hostname,
            command=f"zfs list -Hp -o {prop} {ds} 2>/dev/null | head -1",
            port=port,
            username=username,
            key_path=key_path,
            timeout=15,
        )
        if not result.success:
            return None
        line = (result.stdout or "").strip().split()
        if not line:
            return None
        try:
            return int(line[0])
        except ValueError:
            return None

    async def get_replication_progress(
        self,
        executor_host: str,
        executor_port: int,
        executor_user: str,
        executor_key: str,
        source_dataset: str,
        dest_host: str,
        dest_port: int,
        dest_user: str,
        dest_key: str,
        dest_dataset: str,
    ) -> Optional[Dict]:
        """
        Stima avanzamento replica ZFS: dest.used / source.refer.
        Ritorna percent, byte e label human-readable.
        """
        source_refer, dest_used = await asyncio.gather(
            self._dataset_prop_bytes(
                executor_host, source_dataset, "refer",
                executor_port, executor_user, executor_key,
            ),
            self._dataset_prop_bytes(
                dest_host, dest_dataset, "used",
                dest_port, dest_user, dest_key,
            ),
        )
        if source_refer is None or dest_used is None or source_refer <= 0:
            return None
        percent = min(100.0, round((dest_used / source_refer) * 100.0, 1))
        source_human = self.format_bytes(source_refer)
        dest_human = self.format_bytes(dest_used)
        return {
            "percent": percent,
            "source_bytes": source_refer,
            "dest_bytes": dest_used,
            "source_human": source_human,
            "dest_human": dest_human,
            "label": f"{dest_human} / {source_human} ({percent}%)",
        }


# Singleton
syncoid_service = SyncoidService()
