"""Riga di un job NAS: ogni cartella segnalata ha un caso solo (Riccardo, 28/12/2026:
«continua ad essere oscuro cosa capita»). Prima una frase sola per casi diversi.
"""

from services.nas_sync.cartelle_sospette import frase
from services.nas_sync.du_catalog import confronta_con_precedente, parse_du_output
from services.nas_sync.state import cartelle_da_controllare

_DU = (
    "5000000000\t/volume1/Dati\n"
    "du: cannot read directory '/volume1/Dati/Chiusa': Permission denied\n"
    "60\t/volume1/Dati/Chiusa\n"
    "du: cannot read directory '/volume1/Dati/Mista/A: uno/Interna': Permission denied\n"
    "du: cannot read directory '/volume1/Dati/Mista/Due': Permission denied\n"
    "du: cannot read directory '/volume1/Dati/Mista/#recycle': Permission denied\n"
    "4000000000\t/volume1/Dati/Mista\n"
    "du: cannot read directory '/volume1/Dati/Cestino/#recycle': Permission denied\n"
    "du: cannot access '/volume1/Dati/Cestino/a.txt': No such file or directory\n"
    "10\t/volume1/Dati/Cestino\n"
    "du: cannot read directory '/volume1/Dati/Rotta/x': Input/output error\n"
    "10\t/volume1/Dati/Rotta\n"
    "10\t/volume1/Dati/Svuotata\n"
)


def _voci(testo=_DU, prima=None):
    folders, _ = parse_du_output(testo, "/volume1/Dati/", "/Dati", ["#recycle", "*.tmp"])
    folders = confronta_con_precedente(folders, prima)
    return {v["path"]: v for v in cartelle_da_controllare({"catalog": {"/Dati": {"folders": folders}}})}


def test_ogni_cartella_ha_il_suo_caso():
    v = _voci(prima={"folders": [{"path": "/Dati/Svuotata", "bytes": 2 * 1024 ** 3}]})
    assert {p: x["caso"] for p, x in v.items()} == {
        "/Dati/Chiusa": "chiusa", "/Dati/Mista": "parziale", "/Dati/Rotta": "errore", "/Dati/Svuotata": "ridotta"}
    assert v["/Dati/Mista"]["chiuse"] == ["/Dati/Mista/A: uno/Interna", "/Dati/Mista/Due"]
    assert v["/Dati/Mista"]["chiuse_totale"] == 2
    assert v["/Dati/Rotta"]["motivo"] == "Input/output error"


def test_busybox_senza_apici():
    v = _voci("du: /volume1/Dati/Chiusa: Permission denied\n60\t/volume1/Dati/Chiusa\n")
    assert v["/Dati/Chiusa"]["caso"] == "chiusa"


def test_catalogo_salvato_prima_dice_almeno_una():
    vecchio = {"catalog": {"/Dati": {"folders": [
        {"path": "/Dati/Mista", "bytes": 9, "illeggibile": "du: cannot read directory '/volume1/Dati/Mista/Due': Permission denied"},
        {"path": "/Dati/Chiusa", "bytes": 9, "illeggibile": "du: cannot read directory '/volume1/Dati/Chiusa': Permission denied"}]}}}
    mista, chiusa = cartelle_da_controllare(vecchio)
    assert (mista["caso"], mista["chiuse"], mista["chiuse_totale"]) == ("parziale", ["/Dati/Mista/Due"], None)
    assert chiusa["caso"] == "chiusa"


def test_la_frase_tiene_separati_i_casi():
    testo = frase(list(_voci().values()), "copie")
    assert "«copie» non può aprire, quindi non si copiano: /Dati/Chiusa;" in testo
    assert "copiate solo in parte" in testo and "/Dati/Rotta (Input/output error)" in testo
    assert "catalogo prima" not in testo
