"""update.sh si rilancia da una copia prima di aggiornarsi (28/12/2026).

Lo script fa `git reset --hard` su se stesso mentre bash lo legge: dalla 3.63.0
alla 3.67.0 riprendeva dal file nuovo a metà di una riga e usciva con un errore
di sintassi. Qui si esegue il blocco vero, tolto da update.sh, in uno script che
a metà corsa riscrive il proprio file come farebbe il reset.
"""

import os
import subprocess
from pathlib import Path

RADICE = Path(__file__).resolve().parents[2]


def _blocco() -> str:
    testo = (RADICE / "update.sh").read_text()
    return testo[testo.index("# >>> rilancio da una copia"):testo.index("# <<< rilancio da una copia")]


def _riscrittura(s: Path) -> str:
    return f"""python3 - "{s}" <<'PY'
import sys
p = sys.argv[1]
testo = open(p).read()
open(p, "w").write("# riga di riempimento ) ( con parentesi\\n" * 200 + testo)
PY"""


def _script(tmp_path, riscrivi: bool = True) -> Path:
    s = tmp_path / "update.sh"
    # Il «reset»: il file viene riscritto con 200 righe in più in testa, così
    # allo stesso byte del file nuovo c'è un pezzo di riga senza senso.
    s.write_text(f"""#!/bin/bash
set -e
{_blocco()}
echo "COPIA=${{DAPX_UPDATE_COPIA:-}}"
echo "ARGOMENTI=$*"
{_riscrittura(s) if riscrivi else ""}
echo "DOPO IL RESET"
echo FINE
""")
    s.chmod(0o755)
    return s


def test_gira_da_una_copia_e_arriva_in_fondo(tmp_path):
    s = _script(tmp_path)
    r = subprocess.run(["bash", str(s), "-y", "--anche-con-corse-aperte", "main"],
                       capture_output=True, text=True,
                       env={**os.environ, "TMPDIR": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    righe = r.stdout.splitlines()
    copia = righe[0].removeprefix("COPIA=")
    assert copia and copia != str(s) and copia.startswith(str(tmp_path))
    assert "ARGOMENTI=-y --anche-con-corse-aperte main" in righe
    assert righe[-2:] == ["DOPO IL RESET", "FINE"]
    assert "syntax error" not in r.stderr


def test_dalla_copia_non_si_rilancia_ancora(tmp_path):
    s = _script(tmp_path, riscrivi=False)
    r = subprocess.run(["bash", str(s)], capture_output=True, text=True,
                       env={**os.environ, "DAPX_UPDATE_COPIA": "/gia/copia", "TMPDIR": str(tmp_path)})
    # Già dentro la copia: niente secondo exec, gira il file così com'è.
    assert r.stdout.splitlines()[0] == "COPIA=/gia/copia"
    assert not list(tmp_path.glob("dapx-update.*"))


def test_l_uscita_toglie_la_copia():
    testo = (RADICE / "update.sh").read_text()
    trap = testo[testo.index("_dapx_on_exit() {"):testo.index("trap _dapx_on_exit EXIT")]
    assert 'rm -f "$DAPX_UPDATE_COPIA"' in trap
    # Il blocco sta prima di qualunque lavoro: subito dopo `set -e`.
    assert testo.index("# >>> rilancio da una copia") < testo.index("SERVICE_WAS_RUNNING=0")
