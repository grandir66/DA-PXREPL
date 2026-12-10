"""Resoconto della corsa di replica dati (10/12/2026: «i resoconti sono illeggibili»)."""

from services.nas_sync.execution import _step_exclude_lines
from services.nas_sync.resoconto import componi, frase_breve, leggi_statistiche, righe_problema

# Forma vera, presa dalla prova a vuoto su /Duerre a DTS.
STATS = [
    "Number of files: 73,173 (reg: 69,048, dir: 4,125)",
    "Number of created files: 12 (reg: 12)",
    "Number of regular files transferred: 12",
    "Total file size: 40,561,994,246 bytes",
    "Total transferred file size: 7,531,234 bytes",
]


def test_statistiche_dalla_forma_vera():
    s = leggi_statistiche(STATS)
    assert s == {"controllati": 69048, "cartelle": 4125, "copiati": 12,
                 "byte_totali": 40561994246, "byte_copiati": 7531234}


def test_statistiche_rsync_vecchio_e_assenti():
    assert leggi_statistiche(["Number of files: 250", "Number of files transferred: 3"]) == {
        "controllati": 250, "cartelle": 0, "copiati": 3}
    assert leggi_statistiche(["   0%    0.00kB/s    0:00:00 (xfr#0, to-chk=0/2)"]) == {}


def test_righe_problema():
    righe = [
        'rsync: send_files failed to open "/volume2/Comune/x.xls": Permission denied (13)',
        "file has vanished: /volume2/Comune/~tmp",
        "Could not chdir to home directory /var/services/homes/backup: No such file or directory",
        "<f+++++++++ buono.txt",
        "rsync error: some files/attrs were not transferred (code 23) at main.c(1338)",
    ]
    assert len(righe_problema(righe)) == 3


def test_resoconto_dice_livelli_copiati_e_saltati():
    passi = [
        {"etichetta": "/Duerre/ELENA", "statistiche": leggi_statistiche(STATS),
         "problemi": ['rsync: send_files failed to open "a.xls": Permission denied (13)']},
        {"etichetta": "/Duerre/GV", "statistiche": {"controllati": 10, "cartelle": 2, "copiati": 0,
                                                    "byte_totali": 100, "byte_copiati": 0}, "problemi": []},
    ]
    testo = componi(nome_job="Duerre_share", origine="Synology-DTS2", destinazione="QNAP /share/DATI",
                    percorsi=["/Duerre"], durata_sec=144, passi=passi, esclusioni=["*.lnk", "@eaDir"],
                    nuovi=10, aggiornati=2)
    assert testo.startswith("RESOCONTO — Duerre_share")
    assert "69.058 file in 4.127 cartelle, a tutti i livelli" in testo
    assert "Copiati:      12 file" in testo and "10 nuovi, 2 aggiornati" in testo
    assert "Già uguali:   69.046" in testo
    assert "*.lnk" in testo and "Permission denied" in testo
    assert "/Duerre/ELENA" in testo and "altre 1 cartelle: già uguali" in testo
    assert "to-chk" not in testo
    assert frase_breve(passi) == "69.058 file controllati, 12 copiati (7.2 MiB), 1 saltati"


def test_esclusione_delle_cartelle_fatte_solo_al_primo_livello():
    assert _step_exclude_lines(["*.tmp"], {"exclude_dirs": ["ELENA"]}) == ["*.tmp", "/ELENA/", "/ELENA"]
