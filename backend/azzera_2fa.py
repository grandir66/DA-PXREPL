#!/usr/bin/env python3
"""Azzera la verifica in due passaggi di un utente: ultima risorsa, da root sul CT.

Serve quando l'unico admin ha perso il telefono e i codici di recupero (deciso
da Riccardo l'11/12/2026). Si lancia come ``update_db_schema.py``:

    cd /opt/dapx-unified/backend && /opt/dapx-unified/venv/bin/python3 azzera_2fa.py <utente>
    cd /opt/dapx-unified/backend && /opt/dapx-unified/venv/bin/python3 azzera_2fa.py --elenca

Toglie segreto e codici di recupero, chiude le sessioni dell'utente e scrive
``2fa_azzerata_da_shell`` nel registro. Se la 2FA gli è imposta (dall'admin o
dall'obbligo generale) dovrà riconfigurarla al prossimo accesso. Non serve
DAPX_SECRET_KEY e non stampa mai segreti.
"""

import argparse
import sys


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Azzera la verifica in due passaggi di un utente di DA-PXREPL."
    )
    parser.add_argument("utente", nargs="?", help="nome dell'utente da sbloccare")
    parser.add_argument("--elenca", action="store_true", help="mostra gli utenti e lo stato della 2FA")
    args = parser.parse_args(argv)

    import database
    from services import due_fattori as df

    db = database.SessionLocal()
    try:
        if args.elenca:
            for u in db.query(database.User).order_by(database.User.username).all():
                stato = "✓ attiva" if u.totp_attiva else "— spenta"
                obbligo = " · obbligatoria" if df.obbligata(db, u) else ""
                print(f"{u.username:<24} {u.role:<9} {stato}{obbligo}")
            return 0

        if not args.utente:
            parser.error("indica il nome dell'utente, oppure --elenca")

        user = db.query(database.User).filter(database.User.username == args.utente.lower()).first()
        if not user:
            print(f"✕ Utente non trovato: {args.utente}")
            return 1
        if not user.totp_attiva and not user.totp_segreto:
            print(f"● {user.username} non ha la verifica in due passaggi attiva: niente da fare.")
            return 0

        df.azzera(db, user)
        db.add(database.AuditLog(
            user_id=user.id, action="2fa_azzerata_da_shell", resource_type="auth",
            details=f"Azzerata da shell per {user.username}",
        ))
        db.commit()
        print(f"✓ Verifica in due passaggi azzerata per {user.username}; sessioni chiuse.")
        if df.obbligata(db, user):
            print("▲ È obbligatoria: al prossimo accesso dovrà configurarla di nuovo.")
        print("▲ Fino ad allora basta la password: fai entrare subito l'utente e riaccenderla.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
