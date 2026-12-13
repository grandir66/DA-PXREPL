"""Pacchetto di installazione di un PC: uno zip con installer, impostazioni, chiave e script.

Il file delle impostazioni è un'esportazione di Salvanza (formato di
`installer/deploy-settings.example.json` del progetto, 2.1.0): l'MSI lo applica con
`CONFIGFILE` prima che parta il servizio e cifra il gettone per il computer. La chiave di
cifratura non viaggia nelle impostazioni: il server la indica con `encryption_key_file`, e
`installa.cmd` la mette in quel percorso prima di installare.

Lo zip contiene il segreto del gettone in chiaro: si compone al volo, non si salva.
"""
from __future__ import annotations

import io
import json
import os
import zipfile
from typing import Any, Dict, List, Optional

from services.client_salvanza import nomi

CARTELLA_CHIAVI = r"C:\ProgramData\Salvanza\chiavi"
CARTELLE_PREDEFINITE = ["C:\\Users"]
ESCLUSIONI_PREDEFINITE = ["*\\Downloads", "*\\AppData\\Local\\Temp", "*.iso"]
ORARIO_PREDEFINITO = "12:30"

# Linux e macOS (Riccardo, 13/12/2026): archivio del servizio di Salvanza, impostazioni applicate
# con `salvanza-svc -apply-settings` (gui/settings_deploy.go, uguale su tutti i sistemi), poi il
# servizio si riavvia. Le cartelle del cliente sono percorsi Windows: qui valgono quelle di serie.
UNIX = {
    "linux": {"svc": "/usr/libexec/salvanza/salvanza-svc", "conf": "/var/lib/salvanza",
              "cartelle": ["/home", "/root"], "esclusioni": ["*/.cache", "*/.local/share/Trash", "*.iso"]},
    "macos": {"svc": "/usr/local/libexec/salvanza/salvanza-svc", "conf": "/Library/Application Support/Salvanza",
              "cartelle": ["/Users"], "esclusioni": ["*/Library/Caches", "*/.Trash", "*.iso"]},
}


def famiglia(sistema: str) -> str:
    return "windows" if sistema == "windows" else sistema.split("-")[0]


def nome_chiave(codice: str) -> str:
    return f"chiave-{nomi.codice_cliente(codice)}.json"


def percorso_chiave_pc(codice: str, sistema: str = "windows") -> str:
    if famiglia(sistema) == "windows":
        return f"{CARTELLA_CHIAVI}\\{nome_chiave(codice)}"
    return f"{UNIX[famiglia(sistema)]['conf']}/chiavi/{nome_chiave(codice)}"


def impostazioni(*, codice: str, nome_cliente: str, host_pbs: str, impronta_cert: str,
                 tokenid: str, segreto: str, datastore: str, cartelle: Optional[List[str]] = None,
                 orario: Optional[str] = None, esclusioni: Optional[List[str]] = None,
                 sistema: str = "windows") -> Dict[str, Any]:
    codice = nomi.codice_cliente(codice)
    fam = famiglia(sistema)
    if fam != "windows":
        cartelle, esclusioni = UNIX[fam]["cartelle"], UNIX[fam]["esclusioni"]
    id_server = "domarc"
    return {
        "_readme": "Preparato da DA-PXREPL. Contiene il gettone in chiaro: "
                   "lo script di installazione lo cancella dopo l'installazione.",
        "bundleVersion": 1,
        "config": {
            "pbs_servers": {
                id_server: {
                    "id": id_server,
                    "name": (nome_cliente or "Backup Domarc")[:80],
                    "baseurl": f"https://{host_pbs}:8007",
                    "certfingerprint": impronta_cert,
                    "authid": tokenid,
                    "secret": segreto,
                    "datastore": nomi.datastore(datastore),
                    "namespace": nomi.namespace(codice),
                    "encryption_key_file": percorso_chiave_pc(codice, sistema),
                }
            },
            "default_pbs_id": id_server,
        },
        "scheduledJobs": [{
            "id": "domarc-file",
            "name": "Backup Domarc",
            "backupDirs": list(cartelle or CARTELLE_PREDEFINITE),
            "driveLetters": [],
            "backupId": "",
            "pbsServerId": id_server,
            "useVSS": fam == "windows",
            "backupType": "directory",
            "changeDetectionMode": "metadata",
            "excludeList": list(esclusioni if esclusioni is not None else ESCLUSIONI_PREDEFINITE),
            "compression": "",
            "enabled": True,
            "runAtStartup": False,
            "triggerMode": "daily",
            "scheduleTime": orario or ORARIO_PREDEFINITO,
        }],
    }


def installa_cmd(codice: str, msi: str) -> str:
    """Script per Windows, righe CRLF. Va lanciato come amministratore dalla cartella estratta."""
    chiave = nome_chiave(codice)
    righe = [
        "@echo off",
        "setlocal",
        "rem Preparato da DA-PXREPL: installa Salvanza e lo collega al backup Domarc.",
        "net session >nul 2>&1",
        "if errorlevel 1 (",
        "  echo Va eseguito come amministratore: tasto destro su installa.cmd, Esegui come amministratore.",
        "  pause",
        "  exit /b 1",
        ")",
        "set \"DIR=%~dp0\"",
        f"set \"CHIAVI={CARTELLA_CHIAVI}\"",
        "if not exist \"%CHIAVI%\" mkdir \"%CHIAVI%\"",
        f"copy /y \"%DIR%{chiave}\" \"%CHIAVI%\\{chiave}\" >nul",
        "if errorlevel 1 (",
        "  echo Non riesco a copiare la chiave in %CHIAVI%.",
        "  pause",
        "  exit /b 1",
        ")",
        "icacls \"%CHIAVI%\" /inheritance:r /grant:r \"*S-1-5-32-544:(OI)(CI)F\" \"*S-1-5-18:(OI)(CI)F\" >nul",
        f"msiexec /i \"%DIR%{msi}\" /qn CONFIGFILE=\"%DIR%impostazioni.json\" /l*v \"%TEMP%\\salvanza-install.log\"",
        "set \"ESITO=%ERRORLEVEL%\"",
        "del /f /q \"%DIR%impostazioni.json\"",
        "if \"%ESITO%\"==\"0\" (",
        "  echo Installazione riuscita. Il primo backup parte all'orario previsto.",
        ") else if \"%ESITO%\"==\"3010\" (",
        "  echo Installazione riuscita: serve un riavvio.",
        ") else (",
        "  echo Installazione NON riuscita, codice %ESITO%. Registro: %TEMP%\\salvanza-install.log",
        ")",
        "echo Ora cancella la cartella di questo pacchetto.",
        "pause",
        "exit /b %ESITO%",
    ]
    return "\r\n".join(righe) + "\r\n"


def leggimi(codice: str, pc: str, versione: str) -> str:
    return "\r\n".join([
        f"Pacchetto Salvanza {versione} per il PC {pc}, preparato da DA-PXREPL.",
        "",
        "1. Estrai tutto lo zip in una cartella del PC.",
        "2. Tasto destro su installa.cmd, poi Esegui come amministratore.",
        "3. A installazione finita cancella la cartella e lo zip: contengono il gettone di accesso.",
        "",
        "Il file della chiave va custodito solo nel suo posto: senza chiave i backup non si leggono.",
        "",
    ])


def componi_zip(*, codice: str, pc: str, versione: str, percorso_msi: str,
                imp: Dict[str, Any], chiave: Dict[str, Any]) -> bytes:
    msi = os.path.basename(percorso_msi)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.write(percorso_msi, msi, compress_type=zipfile.ZIP_STORED)
        z.writestr("impostazioni.json", json.dumps(imp, indent=2, ensure_ascii=False), zipfile.ZIP_DEFLATED)
        z.writestr(nome_chiave(codice), json.dumps(chiave, indent=2), zipfile.ZIP_DEFLATED)
        z.writestr("installa.cmd", installa_cmd(codice, msi), zipfile.ZIP_DEFLATED)
        z.writestr("LEGGIMI.txt", leggimi(codice, pc, versione), zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def nome_zip(codice: str, pc: str, versione: str) -> str:
    return f"salvanza-{versione}-{nomi.codice_cliente(codice)}-{nomi.nome_pc(pc)}.zip"


def installa_sh(codice: str, sistema: str, archivio: str) -> str:
    """Script per Linux e macOS, da lanciare con sudo dalla cartella estratta."""
    fam = famiglia(sistema)
    u = UNIX[fam]
    chiave = nome_chiave(codice)
    cartella_arch = archivio[:-len(".tar.gz")]
    riavvio = ("launchctl kickstart -k system/net.salvanza.service" if fam == "macos"
               else '"$SVC" -service restart')
    return "\n".join([
        "#!/bin/sh",
        "# Preparato da DA-PXREPL: installa Salvanza (servizio) e lo collega al backup Domarc.",
        "set -e",
        'if [ "$(id -u)" != "0" ]; then echo "Va eseguito come amministratore: sudo sh installa.sh"; exit 1; fi',
        'DIR=$(cd "$(dirname "$0")" && pwd)',
        f'SVC="{u["svc"]}"',
        f'CONF="{u["conf"]}"',
        'cd "$DIR"',
        f'tar xzf "{archivio}"',
        f'(cd "{cartella_arch}" && sh install.sh)',
        'mkdir -p "$CONF/chiavi"',
        'chmod 700 "$CONF" "$CONF/chiavi"',
        f'cp "{chiave}" "$CONF/chiavi/{chiave}"',
        f'chmod 600 "$CONF/chiavi/{chiave}"',
        "ESITO=0",
        '"$SVC" -apply-settings "$DIR/impostazioni.json" || ESITO=$?',
        'rm -f "$DIR/impostazioni.json"',
        'if [ "$ESITO" != "0" ]; then echo "Impostazioni NON applicate (codice $ESITO)."; exit "$ESITO"; fi',
        f"{riavvio} || true",
        'echo "Installazione riuscita. Il primo backup parte all\'orario previsto."',
        'echo "Ora cancella la cartella di questo pacchetto: contiene il gettone di accesso."',
        "",
    ])


def leggimi_unix(pc: str, versione: str, sistema: str) -> str:
    return "\n".join([
        f"Pacchetto Salvanza {versione} ({sistema}) per il PC {pc}, preparato da DA-PXREPL.",
        "",
        "1. Estrai l'archivio:  tar xzf <nome del pacchetto>.tar.gz",
        "2. Entra nella cartella ed esegui:  sudo sh installa.sh",
        "3. A installazione finita cancella la cartella e l'archivio: contengono il gettone di accesso.",
        "",
        "Il file della chiave va custodito solo nel suo posto: senza chiave i backup non si leggono.",
        "",
    ])


def componi_tar(*, codice: str, pc: str, versione: str, sistema: str, percorso_archivio: str,
                imp: Dict[str, Any], chiave: Dict[str, Any]) -> bytes:
    import tarfile  # noqa: PLC0415
    import time  # noqa: PLC0415
    archivio = os.path.basename(percorso_archivio)
    radice = nome_pacchetto(codice, pc, versione, sistema)[:-len(".tar.gz")]
    buf = io.BytesIO()

    def aggiungi(t, nome: str, dati: bytes, modo: int = 0o600):
        info = tarfile.TarInfo(f"{radice}/{nome}")
        info.size, info.mode, info.mtime = len(dati), modo, int(time.time())
        t.addfile(info, io.BytesIO(dati))

    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        t.add(percorso_archivio, f"{radice}/{archivio}")
        aggiungi(t, "impostazioni.json", json.dumps(imp, indent=2, ensure_ascii=False).encode())
        aggiungi(t, nome_chiave(codice), json.dumps(chiave, indent=2).encode())
        aggiungi(t, "installa.sh", installa_sh(codice, sistema, archivio).encode(), 0o700)
        aggiungi(t, "LEGGIMI.txt", leggimi_unix(pc, versione, sistema).encode(), 0o644)
    return buf.getvalue()


def nome_pacchetto(codice: str, pc: str, versione: str, sistema: str) -> str:
    if sistema == "windows":
        return nome_zip(codice, pc, versione)
    return f"salvanza-{versione}-{nomi.codice_cliente(codice)}-{nomi.nome_pc(pc)}-{sistema}.tar.gz"
