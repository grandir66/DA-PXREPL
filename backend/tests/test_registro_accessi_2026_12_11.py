"""Registro degli accessi (Riccardo, 11/12/2026): indirizzo, utente, MAC,
accessi falliti ed eseguiti in un archivio locale."""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import AccessoRegistrato, AuditLog, Base, User
from services import registro_accessi as ra


def _db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_fallito_e_riuscito_passando_da_log_audit(monkeypatch):
    from routers.auth import log_audit

    monkeypatch.setattr(ra, "mac_di", lambda ip: "aa:bb:cc:dd:ee:ff" if ip == "10.0.0.5" else None)
    db = _db()
    db.add(User(username="mario", role="admin", auth_method="local"))
    db.commit()
    uid = db.query(User).first().id

    log_audit(db, None, "login_failed", "auth", details="User not found: pippo",
              ip_address="203.0.113.9", status="failed", username="pippo")
    log_audit(db, uid, "login_failed", "auth", details="Invalid password",
              ip_address="10.0.0.5", status="failed")
    log_audit(db, uid, "login_success", "auth", details="Method: local",
              ip_address="10.0.0.5", user_agent="prova")
    log_audit(db, uid, "logout", "auth", ip_address="10.0.0.5")  # non è un accesso

    righe = db.query(AccessoRegistrato).order_by(AccessoRegistrato.id).all()
    assert [(r.esito, r.username, r.ip, r.mac) for r in righe] == [
        ("fallito", "pippo", "203.0.113.9", None),
        ("fallito", "mario", "10.0.0.5", "aa:bb:cc:dd:ee:ff"),
        ("riuscito", "mario", "10.0.0.5", "aa:bb:cc:dd:ee:ff"),
    ]
    assert righe[2].user_agent == "prova"
    assert db.query(AuditLog).count() == 4  # l'audit resta com'era


def test_un_guasto_del_registro_non_ferma_l_accesso(monkeypatch):
    from routers.auth import log_audit

    def rotto(ip):
        raise RuntimeError("guasto")

    monkeypatch.setattr(ra, "mac_di", rotto)
    db = _db()
    log_audit(db, None, "login_failed", "auth", ip_address="10.0.0.5", status="failed", username="x")
    assert db.query(AuditLog).count() == 1
    assert db.query(AccessoRegistrato).count() == 0


def test_mac_di_scarta_cio_che_non_e_un_indirizzo():
    assert ra.mac_di(None) is None
    assert ra.mac_di("127.0.0.1") is None
    assert ra.mac_di("10.0.0.1; id") is None
