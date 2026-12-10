"""Client S3 minimo (firma SigV4, indirizzi «path-style») per gli endpoint di tipo S3.

Serve a tre cose che rclone 1.60 (quello dei pacchetti Debian) non sa fare o non
dice: provare il bucket, leggere se ha versioni e blocco degli oggetti (Object
Lock), impostare il blocco predefinito. La copia dei file resta a rclone.
Funziona con qualunque servizio compatibile S3 (Wasabi, IDrive e2, MinIO, RustFS…).
"""

from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import hmac
import logging
import re
from typing import Optional
from urllib.parse import quote
from xml.etree import ElementTree

import httpx

from services.file_replication.path_utils import sanitize_path
from services.file_replication_schemas import BrowseEntryOut, ConnectionTestResult

logger = logging.getLogger(__name__)

MODI_BLOCCO = ("GOVERNANCE", "COMPLIANCE")
REGOLA_SCADENZA = "dapx-versioni-vecchie"
_BUCKET_OK = re.compile(r"^[a-z0-9][a-z0-9.\-]{1,61}[a-z0-9]$")


def bucket_valido(nome: str) -> bool:
    return bool(_BUCKET_OK.match(nome or ""))


def _senza_spazio_nomi(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _testi(xml: str) -> dict[str, str]:
    """Tutti gli elementi foglia dell'XML, per nome (senza spazio dei nomi)."""
    out: dict[str, str] = {}
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return out
    for el in root.iter():
        if len(el) == 0 and el.text:
            out.setdefault(_senza_spazio_nomi(el.tag), el.text.strip())
    return out


def firma_v4(
    metodo: str,
    host: str,
    percorso: str,
    query: dict[str, str],
    corpo: bytes,
    *,
    chiave: str,
    segreto: str,
    regione: str,
    adesso: Optional[_dt.datetime] = None,
    intestazioni_extra: Optional[dict[str, str]] = None,
) -> dict[str, str]:
    """Intestazioni firmate SigV4 per una richiesta S3."""
    adesso = adesso or _dt.datetime.now(_dt.timezone.utc)
    data_lunga = adesso.strftime("%Y%m%dT%H%M%SZ")
    data_corta = adesso.strftime("%Y%m%d")
    impronta = hashlib.sha256(corpo).hexdigest()
    intest = {"host": host, "x-amz-content-sha256": impronta, "x-amz-date": data_lunga}
    for k, v in (intestazioni_extra or {}).items():
        intest[k.lower()] = v
    nomi = sorted(intest)
    canon_intest = "".join(f"{k}:{intest[k].strip()}\n" for k in nomi)
    firmate = ";".join(nomi)
    canon_query = "&".join(
        f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted(query.items())
    )
    canonica = "\n".join(
        [metodo, quote(percorso, safe="/-_.~"), canon_query, canon_intest, firmate, impronta]
    )
    ambito = f"{data_corta}/{regione}/s3/aws4_request"
    da_firmare = "\n".join(
        ["AWS4-HMAC-SHA256", data_lunga, ambito, hashlib.sha256(canonica.encode()).hexdigest()]
    )

    def _h(k: bytes, m: str) -> bytes:
        return hmac.new(k, m.encode(), hashlib.sha256).digest()

    k = _h(_h(_h(_h(("AWS4" + segreto).encode(), data_corta), regione), "s3"), "aws4_request")
    firma = hmac.new(k, da_firmare.encode(), hashlib.sha256).hexdigest()
    intest["authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={chiave}/{ambito}, SignedHeaders={firmate}, Signature={firma}"
    )
    del intest["host"]
    return intest


class S3Browser:
    def __init__(
        self,
        host: str,
        port: int,
        access_key: str,
        secret_key: str,
        bucket: str,
        *,
        region: str = "us-east-1",
        use_https: bool = True,
        verify_ssl: bool = True,
    ):
        self.host = host.strip().removeprefix("https://").removeprefix("http://").strip("/")
        self.port = int(port or (443 if use_https else 80))
        self.access_key = access_key
        self.secret_key = secret_key
        self.bucket = (bucket or "").strip().strip("/")
        self.region = region or "us-east-1"
        self.use_https = use_https
        self.verify_ssl = verify_ssl

    @property
    def _host_firmato(self) -> str:
        predefinita = 443 if self.use_https else 80
        return self.host if self.port == predefinita else f"{self.host}:{self.port}"

    @property
    def endpoint_url(self) -> str:
        return f"{'https' if self.use_https else 'http'}://{self._host_firmato}"

    async def _chiama(
        self, metodo: str, query: dict[str, str], corpo: bytes = b"",
        intestazioni_extra: Optional[dict[str, str]] = None,
    ) -> httpx.Response:
        if not bucket_valido(self.bucket):
            raise ValueError("Nome del bucket mancante o non valido")
        percorso = f"/{self.bucket}"
        intest = firma_v4(
            metodo, self._host_firmato, percorso, query, corpo,
            chiave=self.access_key, segreto=self.secret_key, regione=self.region,
            intestazioni_extra=intestazioni_extra,
        )
        async with httpx.AsyncClient(verify=self.verify_ssl, timeout=20) as client:
            return await client.request(
                metodo, self.endpoint_url + percorso, params=query, content=corpo, headers=intest
            )

    @staticmethod
    def _errore(resp: httpx.Response) -> str:
        t = _testi(resp.text)
        return f"{resp.status_code} {t.get('Code', '')} {t.get('Message', '')}".strip()

    async def stato_bucket(self) -> dict:
        """Versioni e blocco degli oggetti del bucket, letti dal servizio."""
        stato = {
            "versioni": "off", "blocco": False, "modo": None, "giorni": None,
            "scadenza_giorni": None, "regole_altrui": [],
        }
        r = await self._chiama("GET", {"versioning": ""})
        if r.status_code != 200:
            raise RuntimeError(f"Lettura delle versioni non riuscita: {self._errore(r)}")
        stato["versioni"] = {"Enabled": "attive", "Suspended": "sospese"}.get(
            _testi(r.text).get("Status", ""), "off"
        )
        r = await self._chiama("GET", {"object-lock": ""})
        if r.status_code == 200:
            t = _testi(r.text)
            stato["blocco"] = t.get("ObjectLockEnabled") == "Enabled"
            stato["modo"] = t.get("Mode")
            if t.get("Days"):
                stato["giorni"] = int(t["Days"])
            elif t.get("Years"):
                stato["giorni"] = int(t["Years"]) * 365
        stato["scadenza_giorni"], stato["regole_altrui"] = await self._regole_scadenza()
        return stato

    async def _regole_scadenza(self) -> tuple[Optional[int], list[str]]:
        """Giorni della nostra regola di scadenza e nomi delle regole messe da altri."""
        r = await self._chiama("GET", {"lifecycle": ""})
        if r.status_code != 200:
            return None, []  # nessuna regola (404) o servizio che non le ha
        giorni: Optional[int] = None
        altrui: list[str] = []
        try:
            root = ElementTree.fromstring(r.text)
        except ElementTree.ParseError:
            return None, []
        for regola in root:
            if _senza_spazio_nomi(regola.tag) != "Rule":
                continue
            campi = {_senza_spazio_nomi(el.tag): (el.text or "").strip() for el in regola.iter()}
            if campi.get("ID") == REGOLA_SCADENZA:
                if campi.get("NoncurrentDays", "").isdigit():
                    giorni = int(campi["NoncurrentDays"])
            else:
                altrui.append(campi.get("ID") or "senza nome")
        return giorni, altrui

    async def imposta_scadenza(self, giorni: int) -> None:
        """Scadenza delle versioni vecchie: dopo N giorni da quando una versione è stata
        sostituita o cancellata, il servizio la toglie. 0 toglie la regola.

        La regola occupa tutta la configurazione del bucket: se ce ne sono di altrui
        non si tocca niente, perché scrivere la nostra le cancellerebbe.
        """
        giorni = int(giorni)
        if not 0 <= giorni <= 36500:
            raise ValueError("Giorni della scadenza fuori misura")
        _, altrui = await self._regole_scadenza()
        if altrui:
            raise ValueError(
                "Il bucket ha già regole di scadenza non nostre (" + ", ".join(altrui) + "): si gestiscono dal servizio"
            )
        if giorni == 0:
            r = await self._chiama("DELETE", {"lifecycle": ""})
            if r.status_code not in (200, 204, 404):
                raise RuntimeError(f"Il servizio non ha tolto la scadenza: {self._errore(r)}")
            return
        corpo = (
            '<LifecycleConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Rule>'
            f"<ID>{REGOLA_SCADENZA}</ID><Status>Enabled</Status><Filter><Prefix></Prefix></Filter>"
            f"<NoncurrentVersionExpiration><NoncurrentDays>{giorni}</NoncurrentDays></NoncurrentVersionExpiration>"
            "<Expiration><ExpiredObjectDeleteMarker>true</ExpiredObjectDeleteMarker></Expiration>"
            "<AbortIncompleteMultipartUpload><DaysAfterInitiation>7</DaysAfterInitiation></AbortIncompleteMultipartUpload>"
            "</Rule></LifecycleConfiguration>"
        ).encode()
        md5 = base64.b64encode(hashlib.md5(corpo).digest()).decode()  # noqa: S324 (lo chiede S3)
        r = await self._chiama("PUT", {"lifecycle": ""}, corpo, {"content-md5": md5})
        if r.status_code not in (200, 204):
            raise RuntimeError(f"Il servizio ha rifiutato la scadenza: {self._errore(r)}")

    async def imposta_blocco(self, modo: str, giorni: int) -> None:
        """Blocco predefinito del bucket: vale per gli oggetti caricati da ora in poi."""
        if modo not in MODI_BLOCCO:
            raise ValueError("Modo del blocco non valido")
        if not 1 <= int(giorni) <= 36500:
            raise ValueError("Giorni del blocco fuori misura")
        corpo = (
            '<ObjectLockConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            "<ObjectLockEnabled>Enabled</ObjectLockEnabled><Rule><DefaultRetention>"
            f"<Mode>{modo}</Mode><Days>{int(giorni)}</Days>"
            "</DefaultRetention></Rule></ObjectLockConfiguration>"
        ).encode()
        md5 = base64.b64encode(hashlib.md5(corpo).digest()).decode()  # noqa: S324 (lo chiede S3)
        r = await self._chiama("PUT", {"object-lock": ""}, corpo, {"content-md5": md5})
        if r.status_code not in (200, 204):
            raise RuntimeError(f"Il servizio ha rifiutato il blocco: {self._errore(r)}")

    @staticmethod
    def descrivi(stato: dict) -> str:
        if stato["blocco"] and stato["modo"]:
            blocco = f"blocco {stato['modo']} di {stato['giorni']} giorni"
        elif stato["blocco"]:
            blocco = "blocco acceso ma senza durata predefinita"
        else:
            blocco = "nessun blocco degli oggetti"
        if stato.get("scadenza_giorni"):
            scadenza = f"versioni vecchie tolte dopo {stato['scadenza_giorni']} giorni"
        elif stato.get("regole_altrui"):
            scadenza = "scadenza gestita da regole del servizio"
        else:
            scadenza = "versioni vecchie tenute per sempre"
        return f"versioni {stato['versioni']}, {blocco}, {scadenza}"

    async def test_connection(self) -> ConnectionTestResult:
        try:
            stato = await self.stato_bucket()
        except Exception as exc:  # il motivo va a schermo, non si perde
            logger.warning("prova S3 non riuscita: %s", exc)
            return ConnectionTestResult(success=False, message=str(exc))
        return ConnectionTestResult(
            success=True,
            message=f"Bucket «{self.bucket}» raggiungibile: {self.descrivi(stato)}",
            details=stato,
        )

    async def list_children(
        self, path: str, exclude_presets: Optional[list[str]] = None
    ) -> list[BrowseEntryOut]:
        prefisso = sanitize_path(path).strip("/")
        prefisso = f"{prefisso}/" if prefisso else ""
        r = await self._chiama(
            "GET", {"list-type": "2", "delimiter": "/", "prefix": prefisso, "max-keys": "1000"}
        )
        if r.status_code != 200:
            raise RuntimeError(f"Elenco del bucket non riuscito: {self._errore(r)}")
        voci: list[BrowseEntryOut] = []
        for el in ElementTree.fromstring(r.text).iter():
            if _senza_spazio_nomi(el.tag) != "CommonPrefixes":
                continue
            for sub in el:
                if _senza_spazio_nomi(sub.tag) == "Prefix" and sub.text:
                    nome = sub.text[len(prefisso):].strip("/")
                    voci.append(BrowseEntryOut(
                        name=nome, path="/" + sub.text.strip("/"), is_dir=True,
                        is_excluded=False, selectable=True,
                    ))
        return sorted(voci, key=lambda e: e.name.lower())

    async def elenca(self, prefisso: str, continua: Optional[str] = None) -> dict:
        """Cartelle e file subito sotto un prefisso (sola lettura), a pagine di 1000."""
        prefisso = prefisso.strip("/")
        prefisso = f"{prefisso}/" if prefisso else ""
        query = {"list-type": "2", "delimiter": "/", "prefix": prefisso, "max-keys": "1000"}
        if continua:
            query["continuation-token"] = continua
        r = await self._chiama("GET", query)
        if r.status_code != 200:
            raise RuntimeError(f"Elenco del bucket non riuscito: {self._errore(r)}")
        cartelle: list[str] = []
        file: list[dict] = []
        prossima: Optional[str] = None
        for el in ElementTree.fromstring(r.text):
            nome = _senza_spazio_nomi(el.tag)
            campi = {_senza_spazio_nomi(sub.tag): (sub.text or "") for sub in el}
            if nome == "CommonPrefixes" and campi.get("Prefix"):
                cartelle.append(campi["Prefix"][len(prefisso):].strip("/"))
            elif nome == "Contents" and campi.get("Key"):
                breve = campi["Key"][len(prefisso):]
                if breve and not breve.endswith("/"):
                    file.append({
                        "nome": breve,
                        "byte": int(campi.get("Size") or 0),
                        "modificato": campi.get("LastModified") or None,
                    })
            elif nome == "NextContinuationToken" and el.text:
                prossima = el.text
        cartelle.sort(key=str.lower)
        file.sort(key=lambda f: f["nome"].lower())
        return {"cartelle": cartelle, "file": file, "continua": prossima}

    async def versioni_file(self, chiave: str) -> list[dict]:
        """Le versioni di un file tenute dal bucket, dalla più recente."""
        chiave = chiave.strip("/")
        r = await self._chiama("GET", {"versions": "", "prefix": chiave, "max-keys": "1000"})
        if r.status_code != 200:
            raise RuntimeError(f"Lettura delle versioni non riuscita: {self._errore(r)}")
        voci: list[dict] = []
        for el in ElementTree.fromstring(r.text):
            nome = _senza_spazio_nomi(el.tag)
            if nome not in ("Version", "DeleteMarker"):
                continue
            campi = {_senza_spazio_nomi(sub.tag): (sub.text or "") for sub in el}
            if campi.get("Key") != chiave:
                continue  # il prefisso prende anche «file.txt.bak»
            voci.append({
                "id": campi.get("VersionId") or "",
                "attuale": campi.get("IsLatest") == "true",
                "cancellato": nome == "DeleteMarker",
                "byte": int(campi.get("Size") or 0),
                "modificato": campi.get("LastModified") or None,
            })
        voci.sort(key=lambda v: v["modificato"] or "", reverse=True)
        return voci
