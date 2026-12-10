"""Vista del bucket e ripristino di un file solo (10/12/2026)."""

import asyncio
from types import SimpleNamespace

import pytest

from services.file_replication.s3_client import S3Browser
from services.nas_sync import ripristino

ELENCO = """<?xml version="1.0"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
<Name>b</Name><Prefix>ufficio/Duerre/</Prefix><IsTruncated>true</IsTruncated>
<NextContinuationToken>abc</NextContinuationToken>
<Contents><Key>ufficio/Duerre/zeta.xls</Key><LastModified>2026-12-09T16:40:00.000Z</LastModified><Size>2048</Size></Contents>
<Contents><Key>ufficio/Duerre/Alfa.doc</Key><LastModified>2026-12-01T08:00:00.000Z</LastModified><Size>10</Size></Contents>
<CommonPrefixes><Prefix>ufficio/Duerre/GV/</Prefix></CommonPrefixes>
<CommonPrefixes><Prefix>ufficio/Duerre/ELENA/</Prefix></CommonPrefixes>
</ListBucketResult>"""

VERSIONI = """<?xml version="1.0"?><ListVersionsResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
<Version><Key>ufficio/Duerre/a.xls</Key><VersionId>v1</VersionId><IsLatest>false</IsLatest><LastModified>2026-12-01T08:00:00.000Z</LastModified><Size>5</Size></Version>
<DeleteMarker><Key>ufficio/Duerre/a.xls</Key><VersionId>v3</VersionId><IsLatest>true</IsLatest><LastModified>2026-12-09T08:00:00.000Z</LastModified></DeleteMarker>
<Version><Key>ufficio/Duerre/a.xls</Key><VersionId>v2</VersionId><IsLatest>false</IsLatest><LastModified>2026-12-05T08:00:00.000Z</LastModified><Size>7</Size></Version>
<Version><Key>ufficio/Duerre/a.xls.bak</Key><VersionId>x</VersionId><IsLatest>true</IsLatest><LastModified>2026-12-05T08:00:00.000Z</LastModified><Size>7</Size></Version>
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
    esito = asyncio.run(_browser(ELENCO, viste).elenca("/ufficio/Duerre/", "tok"))
    assert viste[0]["prefix"] == "ufficio/Duerre/" and viste[0]["continuation-token"] == "tok"
    assert esito["cartelle"] == ["ELENA", "GV"]
    assert [f["nome"] for f in esito["file"]] == ["Alfa.doc", "zeta.xls"]
    assert esito["file"][1]["byte"] == 2048 and esito["continua"] == "abc"


def test_versioni_solo_di_quel_file_dalla_piu_recente():
    v = asyncio.run(_browser(VERSIONI, []).versioni_file("ufficio/Duerre/a.xls"))
    assert [x["id"] for x in v] == ["v3", "v2", "v1"]
    assert v[0]["cancellato"] and v[0]["attuale"] and v[1]["byte"] == 7


def test_percorso_nel_bucket_non_esce_dal_job():
    job = SimpleNamespace(source_paths=["/Duerre"], dest_base_path="ufficio")
    assert ripristino.percorso_nel_bucket(job, "/Duerre", "GV/2026/") == "ufficio/Duerre/GV/2026"
    with pytest.raises(ValueError):
        ripristino.percorso_nel_bucket(job, "/Duerre", "GV/../../altro")
    with pytest.raises(ValueError):
        ripristino.percorso_nel_bucket(job, "/Altro", "")
