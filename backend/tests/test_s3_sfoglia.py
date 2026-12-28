"""Vista del bucket e ripristino di un file solo (10/12/2026)."""

import asyncio
from types import SimpleNamespace

import pytest

from services.file_replication.s3_client import S3Browser
from services.nas_sync import ripristino

ELENCO = """<?xml version="1.0"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
<Name>b</Name><Prefix>ufficio/Disegni/</Prefix><IsTruncated>true</IsTruncated>
<NextContinuationToken>abc</NextContinuationToken>
<Contents><Key>ufficio/Disegni/zeta.xls</Key><LastModified>2026-12-09T16:40:00.000Z</LastModified><Size>2048</Size></Contents>
<Contents><Key>ufficio/Disegni/Alfa.doc</Key><LastModified>2026-12-01T08:00:00.000Z</LastModified><Size>10</Size></Contents>
<CommonPrefixes><Prefix>ufficio/Disegni/GV/</Prefix></CommonPrefixes>
<CommonPrefixes><Prefix>ufficio/Disegni/ELENA/</Prefix></CommonPrefixes>
</ListBucketResult>"""

VERSIONI = """<?xml version="1.0"?><ListVersionsResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
<Version><Key>ufficio/Disegni/a.xls</Key><VersionId>v1</VersionId><IsLatest>false</IsLatest><LastModified>2026-12-01T08:00:00.000Z</LastModified><Size>5</Size></Version>
<DeleteMarker><Key>ufficio/Disegni/a.xls</Key><VersionId>v3</VersionId><IsLatest>true</IsLatest><LastModified>2026-12-09T08:00:00.000Z</LastModified></DeleteMarker>
<Version><Key>ufficio/Disegni/a.xls</Key><VersionId>v2</VersionId><IsLatest>false</IsLatest><LastModified>2026-12-05T08:00:00.000Z</LastModified><Size>7</Size></Version>
<Version><Key>ufficio/Disegni/a.xls.bak</Key><VersionId>x</VersionId><IsLatest>true</IsLatest><LastModified>2026-12-05T08:00:00.000Z</LastModified><Size>7</Size></Version>
</ListVersionsResult>"""


def _browser(xml, viste):
    b = S3Browser("s3.example.net", 443, "AK", "SK", "copie-nas")

    async def finta(metodo, query, corpo=b"", intestazioni_extra=None):
        viste.append(query)
        return SimpleNamespace(status_code=200, text=xml)

    b._chiama = finta
    return b


def test_elenca_cartelle_file_e_pagina_successiva():
    viste = []
    esito = asyncio.run(_browser(ELENCO, viste).elenca("/ufficio/Disegni/", "tok"))
    assert viste[0]["prefix"] == "ufficio/Disegni/" and viste[0]["continuation-token"] == "tok"
    assert esito["cartelle"] == ["ELENA", "GV"]
    assert [f["nome"] for f in esito["file"]] == ["Alfa.doc", "zeta.xls"]
    assert esito["file"][1]["byte"] == 2048 and esito["continua"] == "abc"


def test_versioni_solo_di_quel_file_dalla_piu_recente():
    v = asyncio.run(_browser(VERSIONI, []).versioni_file("ufficio/Disegni/a.xls"))
    assert [x["id"] for x in v] == ["v3", "v2", "v1"]
    assert v[0]["cancellato"] and v[0]["attuale"] and v[1]["byte"] == 7


def test_percorso_nel_bucket_non_esce_dal_job():
    job = SimpleNamespace(source_paths=["/Disegni"], dest_base_path="ufficio")
    assert ripristino.percorso_nel_bucket(job, "/Disegni", "GV/2026/") == "ufficio/Disegni/GV/2026"
    with pytest.raises(ValueError):
        ripristino.percorso_nel_bucket(job, "/Disegni", "GV/../../altro")
    with pytest.raises(ValueError):
        ripristino.percorso_nel_bucket(job, "/Altro", "")


def test_un_file_solo_si_prende_col_filtro(monkeypatch):
    """Con rclone 1.60 `copyto` di un file a una data non copia niente e dà 0:
    il file solo passa da `copy` della sua cartella con `--include`."""
    from datetime import datetime, timezone

    from database import FileEndpoint, FileEndpointRole, FileEndpointType
    from services.file_replication.endpoint_crypto import encrypt_password

    nas = FileEndpoint(name="nas", endpoint_type=FileEndpointType.QNAP, role=FileEndpointRole.SOURCE,
                       host="10.0.0.1", port=8080, protocol="api", username="u", password_enc=encrypt_password("pw"))
    s3 = FileEndpoint(name="b", endpoint_type=FileEndpointType.S3, role=FileEndpointRole.DESTINATION,
                      host="s3.example.net", port=443, protocol="s3", username="AK",
                      password_enc=encrypt_password("SK"), base_path="copie-nas", extra_config={})
    job = SimpleNamespace(source_paths=["/Dati"], dest_base_path="/ufficio")
    monkeypatch.setattr(ripristino, "rclone_sa_la_data", lambda: True)
    # La prova non deve dipendere da un rclone installato sulla macchina.
    monkeypatch.setattr(ripristino, "build_rclone_config", lambda a, b: ("cfg", "nas2_source", "nas2_dest"))
    cmd, cfg, _ = ripristino.prepara(
        job, s3, nas, cartella="/Dati", sottocartella="Contratti", dest_path="/Public/rip",
        alla_data=datetime(2026, 12, 10, 15, 0, 14, tzinfo=timezone.utc), prova_a_vuoto=False,
        file="bozza [v2]*.txt",
    )
    assert cmd[1] == "copy" and cmd[2].endswith(":copie-nas/ufficio/Dati/Contratti")
    assert cmd[cmd.index("--include") + 1] == "/bozza \\[v2\\]\\*.txt"
    assert cmd[cmd.index("--s3-version-at") + 1] == "2026-12-10T15:00:14Z"
    with pytest.raises(ValueError):
        ripristino.prepara(job, s3, nas, cartella="/Dati", sottocartella="", dest_path="/Public/rip",
                           alla_data=None, prova_a_vuoto=True, file="../x")
