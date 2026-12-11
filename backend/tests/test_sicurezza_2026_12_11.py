"""Correzioni di sicurezza dell'11/12/2026 (valutazione del 25/11, rilievi A3, A5, A8, A10)."""

from types import SimpleNamespace

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from database import Base, Node, User
from services.secrets import decrypt_secret, is_encrypted


def _db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine)()


def _px(userid, admin=False):
    nome, realm = userid.split("@")
    return SimpleNamespace(userid=userid, username=nome, realm=realm, email=None,
                           full_name=None, is_admin=admin)


# --- A8: segreti cifrati a riposo -------------------------------------------

def test_password_pbs_cifrata_nel_database_e_in_chiaro_per_chi_la_usa():
    engine, db = _db()
    db.add(Node(name="pbs1", hostname="10.0.0.9", pbs_password="Segreta!1"))
    db.commit()
    db.expire_all()
    grezzo = db.execute(text("SELECT pbs_password FROM nodes")).scalar()
    assert is_encrypted(grezzo) and "Segreta" not in grezzo
    assert db.query(Node).first().pbs_password == "Segreta!1"


def test_i_valori_vecchi_in_chiaro_si_leggono_e_si_cifrano_all_avvio():
    from update_db_schema import cifra_segreti_in_chiaro

    engine, db = _db()
    db.add(Node(name="pbs1", hostname="10.0.0.9"))
    db.commit()
    db.execute(text("UPDATE nodes SET pbs_password = 'vecchia'"))
    db.commit()
    db.expire_all()
    assert db.query(Node).first().pbs_password == "vecchia"  # ancora in chiaro: si legge

    with engine.connect() as conn:
        assert cifra_segreti_in_chiaro(conn) == 1
        assert cifra_segreti_in_chiaro(conn) == 0  # si può rilanciare
        conn.commit()
    db.expire_all()
    grezzo = db.execute(text("SELECT pbs_password FROM nodes")).scalar()
    assert is_encrypted(grezzo) and decrypt_secret(grezzo) == "vecchia"
    assert db.query(Node).first().pbs_password == "vecchia"


# --- A3: utenti Proxmox ------------------------------------------------------

def test_utente_proxmox_nuovo_nasce_viewer_e_tiene_la_promozione():
    from routers.auth import create_user_from_proxmox

    _, db = _db()
    u = create_user_from_proxmox(db, _px("zabbix@pve"))
    assert u.role == "viewer"
    u.role = "operator"  # lo promuove un admin
    db.commit()
    assert create_user_from_proxmox(db, _px("zabbix@pve")).role == "operator"
    assert create_user_from_proxmox(db, _px("zabbix@pve", admin=True)).role == "admin"
    # perde i privilegi alti su Proxmox: scende a viewer, non a operator
    assert create_user_from_proxmox(db, _px("zabbix@pve")).role == "viewer"


def test_un_account_proxmox_non_prende_il_posto_di_un_utente_locale_omonimo():
    from routers.auth import create_user_from_proxmox

    _, db = _db()
    db.add(User(username="admin", role="admin", auth_method="local", password_hash="x"))
    db.commit()
    assert create_user_from_proxmox(db, _px("admin@pve", admin=True)) is None
    locale = db.query(User).filter(User.username == "admin").one()
    assert locale.auth_method == "local" and locale.password_hash == "x"


# --- A5: l'uscita fa scadere anche il gettone di rinnovo ---------------------

def test_dopo_l_uscita_il_gettone_di_rinnovo_non_vale_piu():
    from services import due_fattori

    _, db = _db()
    db.add(User(username="mario", role="admin", auth_method="local"))
    db.commit()
    u = db.query(User).one()
    vecchio = {"sub": str(u.id), "ver": u.versione_token or 0}
    assert not due_fattori.gettone_revocato(u, vecchio)
    due_fattori.revoca_sessioni(db, u)  # quello che fa /logout
    db.commit()
    assert due_fattori.gettone_revocato(u, vecchio)
