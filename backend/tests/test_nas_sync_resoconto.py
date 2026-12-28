"""Resoconto della corsa di replica dati (10/12/2026: «i resoconti sono illeggibili»)."""

from services.nas_sync.execution import _step_exclude_lines
from services.nas_sync.resoconto import componi, frase_breve, leggi_statistiche, righe_problema

# Forma vera, presa dalla prova a vuoto su /Disegni in un'installazione.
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
        {"etichetta": "/Disegni/ELENA", "statistiche": leggi_statistiche(STATS),
         "problemi": ['rsync: send_files failed to open "a.xls": Permission denied (13)']},
        {"etichetta": "/Disegni/GV", "statistiche": {"controllati": 10, "cartelle": 2, "copiati": 0,
                                                    "byte_totali": 100, "byte_copiati": 0}, "problemi": []},
    ]
    testo = componi(nome_job="Disegni_share", origine="Synology-NAS2", destinazione="QNAP /share/DATI",
                    percorsi=["/Disegni"], durata_sec=144, passi=passi, esclusioni=["*.lnk", "@eaDir"],
                    nuovi=10, aggiornati=2)
    assert testo.startswith("RESOCONTO — Disegni_share")
    assert "69.058 file in 4.127 cartelle, a tutti i livelli" in testo
    assert "Copiati:      12 file" in testo and "10 nuovi, 2 aggiornati" in testo
    assert "Già uguali:   69.046" in testo
    assert "*.lnk" in testo and "Permission denied" in testo
    assert "/Disegni/ELENA" in testo and "altre 1 cartelle: già uguali" in testo
    assert "to-chk" not in testo
    assert frase_breve(passi) == "69.058 file controllati, 12 copiati (7.2 MiB), 1 saltati"


def test_esclusione_delle_cartelle_fatte_solo_al_primo_livello():
    assert _step_exclude_lines(["*.tmp"], {"exclude_dirs": ["ELENA"]}) == ["*.tmp", "/ELENA/", "/ELENA"]


def test_cartelle_non_lette_non_sono_file_non_copiati():
    """11/12/2026: 14 cartelle di /Reparto «Permission denied» e la corsa
    chiudeva «riuscita, con 38 segnalazioni di file non copiati»."""
    from services.nas_sync.resoconto import cartelle_non_lette, componi, frase_breve, totali

    coda = "rsync error: some files/attrs were not transferred (see previous errors) (code 23) at main.c(1462) [sender=3.1.2]"
    passi = [
        {"etichetta": "/Reparto/Acquisti", "statistiche": {},
         "problemi": ['rsync: change_dir "/volume2/Reparto/Acquisti" failed: Permission denied (13)', coda]},
        {"etichetta": "/Comune/Laser Kalo", "statistiche": {},
         "problemi": ['rsync: change_dir "/volume2/Comune/Laser Kalo" failed: No such file or directory (2)', coda]},
        {"etichetta": "/Comune/progetti", "statistiche": {"controllati": 10, "copiati": 1},
         "problemi": ["cannot delete non-empty directory: a/b.stp", coda]},
        {"etichetta": "/Comune/altro", "statistiche": {"controllati": 3}, "problemi": [coda]},
    ]
    chiuse = cartelle_non_lette(passi)
    assert [(c["percorso"], c["motivo"], c["assente"]) for c in chiuse] == [
        ("/volume2/Reparto/Acquisti", "Permission denied", False),
        ("/volume2/Comune/Laser Kalo", "No such file or directory", True),
    ]
    t = totali(passi)
    assert (t["non_lette"], t["assenti"], t["saltati"]) == (1, 1, 2)
    testo = componi(nome_job="Reparto", origine="a", destinazione="b", percorsi=["/Reparto"],
                    durata_sec=5, passi=passi, esclusioni=[])
    assert "Esito: ATTENZIONE: 1 cartelle non lette sull'origine, NON copiate; 2 file non copiati" in testo
    assert "  /volume2/Reparto/Acquisti — Permission denied" in testo
    assert "Non più presenti sull'origine: /volume2/Comune/Laser Kalo" in testo
    assert frase_breve(passi).startswith("ATTENZIONE: 1 cartelle non lette")
    # Senza cartelle chiuse resta com'era.
    assert "Esito: riuscita ·" in componi(nome_job="x", origine="a", destinazione="b", percorsi=["/x"],
                                          durata_sec=1, passi=[{"etichetta": "/x", "statistiche": {"controllati": 1}, "problemi": []}], esclusioni=[])
