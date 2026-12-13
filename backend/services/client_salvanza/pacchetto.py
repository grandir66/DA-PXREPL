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


def nome_chiave(codice: str) -> str:
    return f"chiave-{nomi.codice_cliente(codice)}.json"


def percorso_chiave_pc(codice: str) -> str:
    return f"{CARTELLA_CHIAVI}\\{nome_chiave(codice)}"


def impostazioni(*, codice: str, nome_cliente: str, host_pbs: str, impronta_cert: str,
                 tokenid: str, segreto: str, datastore: str, cartelle: Optional[List[str]] = None,
                 orario: Optional[str] = None, esclusioni: Optional[List[str]] = None) -> Dict[str, Any]:
    codice = nomi.codice_cliente(codice)
    id_server = f"domarc-{codice}"
    return {
        "_readme": f"Preparato da DA-PXREPL per il cliente {codice}. Contiene il gettone in chiaro: "
                   "installa.cmd lo cancella dopo l'installazione.",
        "bundleVersion": 1,
        "config": {
            "pbs_servers": {
                id_server: {
                    "id": id_server,
                    "name": f"Backup Domarc - {nome_cliente}"[:80],
                    "baseurl": f"https://{host_pbs}:8007",
                    "certfingerprint": impronta_cert,
                    "authid": tokenid,
                    "secret": segreto,
                    "datastore": nomi.datastore(datastore),
                    "namespace": nomi.namespace(codice),
                    "encryption_key_file": percorso_chiave_pc(codice),
                }
            },
            "default_pbs_id": id_server,
        },
        "scheduledJobs": [{
            "id": f"domarc-{codice}-file",
            "name": "Backup Domarc",
            "backupDirs": list(cartelle or CARTELLE_PREDEFINITE),
            "driveLetters": [],
            "backupId": "",
            "pbsServerId": id_server,
            "useVSS": True,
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
        f"Pacchetto Salvanza {versione} per il PC {pc} del cliente {codice}, preparato da DA-PXREPL.",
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
