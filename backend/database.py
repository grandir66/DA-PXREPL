"""
Database models per DAPX-Unified
Con supporto autenticazione integrata Proxmox
"""

from sqlalchemy import create_engine, Column, Integer, BigInteger, String, Boolean, DateTime, Text, ForeignKey, JSON, Enum
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship
from sqlalchemy.types import TypeDecorator


class SegretoCifrato(TypeDecorator):
    """Colonna di testo cifrata a riposo (11/12/2026, valutazione di sicurezza).

    Chi legge e chi scrive l'attributo vede il valore in chiaro: la cifratura
    (`services/secrets.py`, prefisso ``enc:v1:``, chiave `DAPX_SECRET_KEY`)
    avviene solo fra l'oggetto e il database. Un valore vecchio salvato in
    chiaro si legge com'e' e si cifra alla prima scrittura; all'avvio
    `update_db_schema.cifra_segreti_in_chiaro` cifra quelli rimasti.
    Chi legge la colonna con SQL scritto a mano riceve il valore cifrato:
    passare da `services.secrets.decrypt_secret`.
    """

    impl = String
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if not value:
            return value
        from services.secrets import encrypt_secret
        return encrypt_secret(value)

    def process_result_value(self, value, dialect):
        if not value:
            return value
        from services.secrets import decrypt_secret
        return decrypt_secret(value)
from datetime import datetime
import logging
import os
import enum

logger = logging.getLogger(__name__)

def get_default_db_path():
    """Determina il path del database in base al sistema operativo"""
    import platform
    
    # Se specificato via env var, usa quello (DAPX_DB preferito, legacy SANOID_MANAGER_DB)
    if os.environ.get("DAPX_DB"):
        return os.environ.get("DAPX_DB")
    if os.environ.get("SANOID_MANAGER_DB") and os.environ.get("SANOID_MANAGER_DB") != ":memory:":
        return os.environ.get("SANOID_MANAGER_DB")
    
    system = platform.system()
    
    if system == "Darwin":  # macOS
        base_dir = os.path.expanduser("~/.dapx-unified")
    elif system == "Linux":
        # Prova /var/lib se abbiamo permessi, altrimenti home
        if os.access("/var/lib", os.W_OK):
            base_dir = "/var/lib/dapx-unified"
        else:
            base_dir = os.path.expanduser("~/.dapx-unified")
    else:
        # Windows o altro
        base_dir = os.path.expanduser("~/.dapx-unified")
    
    return os.path.join(base_dir, "dapx.db")

DATABASE_PATH = get_default_db_path()
os.makedirs(os.path.dirname(DATABASE_PATH), exist_ok=True)

SQLALCHEMY_DATABASE_URL = f"sqlite:///{DATABASE_PATH}"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False, "timeout": 30},
)


# Configurazione SQLite a livello di connessione: WAL mode (concorrenza
# read-while-write), busy_timeout (evita "database is locked" sotto
# contesa scheduler+API+UI), foreign_keys ON (integrita' referenziale
# rispettata anche da SQLite). Synchronous=NORMAL e' un buon compromesso
# durabilita'/performance per il nostro use case.
from sqlalchemy import event as _sa_event


@_sa_event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_connection, connection_record):
    cur = dbapi_connection.cursor()
    try:
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA temp_store=MEMORY")
    except Exception:
        # Driver non SQLite o pragma non supportato: ignora.
        pass
    finally:
        try:
            cur.close()
        except Exception:
            pass


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ============== ENUMS ==============

class AuthMethod(str, enum.Enum):
    """Metodi di autenticazione supportati"""
    LOCAL = "local"
    PROXMOX = "proxmox"
    LDAP = "ldap"


class UserRole(str, enum.Enum):
    """Ruoli utente"""
    ADMIN = "admin"
    OPERATOR = "operator"
    VIEWER = "viewer"


class NodeType(str, enum.Enum):
    """Tipi di nodo supportati"""
    PVE = "pve"  # Proxmox VE (hypervisor)
    PBS = "pbs"  # Proxmox Backup Server


class StorageType(str, enum.Enum):
    """Tipi di storage supportati per la replica"""
    ZFS = "zfs"
    BTRFS = "btrfs"


class SyncMethod(str, enum.Enum):
    """Metodi di sincronizzazione"""
    SYNCOID = "syncoid"  # ZFS con syncoid
    BTRFS_SEND = "btrfs_send"  # BTRFS con btrfs send/receive
    PBS_RESTORE = "pbs_restore"  # Replica tramite backup PBS
    PVE_NATIVE = "pve_native"  # vzdump --mode snapshot + scp + qmrestore (nessun requisito ZFS/BTRFS/PBS)


class FileEndpointType(str, enum.Enum):
    """Tipi endpoint per replica file"""
    SYNOLOGY = "synology"
    QNAP = "qnap"
    LINUX = "linux"
    WINDOWS = "windows"
    S3 = "s3"  # bucket compatibile S3: solo destinazione, host=servizio, base_path=bucket


class FileEndpointRole(str, enum.Enum):
    """Ruolo endpoint replica file"""
    SOURCE = "source"
    DESTINATION = "destination"
    BOTH = "both"


class RecoveryJobStatus(str, enum.Enum):
    """Stati del recovery job"""
    PENDING = "pending"
    BACKING_UP = "backing_up"
    RESTORING = "restoring"
    REGISTERING = "registering"
    COMPLETED = "completed"
    FAILED = "failed"


# ============== AUTH MODELS ==============

class User(Base):
    """Utente del sistema"""
    __tablename__ = "users"
    
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(100), unique=True, index=True, nullable=False)
    email = Column(String(255), unique=True, index=True, nullable=True)
    password_hash = Column(String(255), nullable=True)  # Null per auth Proxmox
    full_name = Column(String(255), nullable=True)
    
    # Autenticazione
    auth_method = Column(String(20), default=AuthMethod.LOCAL.value)
    proxmox_userid = Column(String(100), nullable=True)  # es: root@pam
    proxmox_realm = Column(String(50), nullable=True)  # es: pam, pve, ldap
    
    # Ruolo e permessi
    role = Column(String(20), default=UserRole.VIEWER.value)
    is_active = Column(Boolean, default=True)
    must_change_password = Column(Boolean, default=False)

    # Verifica in due passaggi (TOTP), dal 11/12/2026: services/due_fattori.py.
    # Il segreto sta solo cifrato (prefisso enc:v1:), mai in chiaro né nei log.
    totp_segreto = Column(String(255), nullable=True)
    totp_attiva = Column(Boolean, default=False)
    totp_attivata_il = Column(DateTime, nullable=True)
    totp_imposta = Column(Boolean, default=False)  # imposta dall'admin a questo utente
    totp_ultimo_passo = Column(Integer, nullable=True)  # lo stesso codice non vale due volte
    # Cresce quando la 2FA si accende, si spegne o si azzera: i gettoni emessi
    # prima (anche quelli di rinnovo, che valgono 7 giorni) non valgono più.
    versione_token = Column(Integer, default=0)

    # Restrizioni nodi (JSON array di node_id, null = tutti)
    allowed_nodes = Column(JSON, nullable=True)
    
    # Timestamps
    last_login = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relationships
    sessions = relationship("UserSession", back_populates="user", cascade="all, delete-orphan")
    audit_logs = relationship("AuditLog", back_populates="user")
    codici_recupero = relationship("CodiceRecupero2FA", cascade="all, delete-orphan")


class CodiceRecupero2FA(Base):
    """Codici di recupero della verifica in due passaggi: ognuno vale una volta.

    Nel database c'è solo l'impronta (HMAC-SHA256 con DAPX_SECRET_KEY), mai il codice.
    """
    __tablename__ = "codici_recupero_2fa"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    impronta = Column(String(64), nullable=False)
    usato_il = Column(DateTime, nullable=True)
    creato_il = Column(DateTime, default=datetime.utcnow)


class UserSession(Base):
    """Sessioni utente attive"""
    __tablename__ = "user_sessions"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    
    token_hash = Column(String(255), nullable=False)  # Hash del token per revoca
    refresh_token_hash = Column(String(255), nullable=True)
    
    ip_address = Column(String(45), nullable=True)
    user_agent = Column(String(500), nullable=True)
    
    # Per auth Proxmox
    proxmox_ticket = Column(Text, nullable=True)
    proxmox_csrf = Column(String(255), nullable=True)
    
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=False)
    last_activity = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    user = relationship("User", back_populates="sessions")


class AuditLog(Base):
    """Log di audit per tracciare le azioni"""
    __tablename__ = "audit_logs"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    
    action = Column(String(100), nullable=False)  # login, logout, create_job, etc.
    resource_type = Column(String(50), nullable=True)  # node, job, user, etc.
    resource_id = Column(Integer, nullable=True)
    
    details = Column(Text, nullable=True)
    ip_address = Column(String(45), nullable=True)
    user_agent = Column(String(500), nullable=True)
    
    status = Column(String(20), default="success")  # success, failed
    created_at = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    user = relationship("User", back_populates="audit_logs")


# ============== CONFIG MODELS ==============


class AccessoRegistrato(Base):
    """Registro degli accessi all'interfaccia: un tentativo, una riga.

    Riccardo, 11/12/2026: indirizzo, nome utente, MAC della macchina vista,
    accessi falliti ed eseguiti, in un archivio locale; servira' poi al blocco
    automatico. Lo scrive `services/registro_accessi.py`. Il MAC c'e' solo per
    chi sta sulla stessa rete del CT (tabella dei vicini): oltre un router
    resta vuoto.
    """
    __tablename__ = "accessi"

    id = Column(Integer, primary_key=True, index=True)
    quando = Column(DateTime, default=datetime.utcnow, index=True)
    esito = Column(String(10), nullable=False, index=True)  # riuscito, fallito
    username = Column(String(150), nullable=True, index=True)  # come e' stato scritto
    user_id = Column(Integer, nullable=True)  # se l'utente esiste
    ip = Column(String(45), nullable=True, index=True)
    mac = Column(String(17), nullable=True, index=True)
    motivo = Column(String(200), nullable=True)
    user_agent = Column(String(300), nullable=True)


class SystemConfig(Base):
    """Configurazione di sistema"""
    __tablename__ = "system_config"
    
    id = Column(Integer, primary_key=True, index=True)
    key = Column(String(100), unique=True, nullable=False)
    value = Column(Text, nullable=True)
    value_type = Column(String(20), default="string")  # string, int, bool, json
    category = Column(String(50), default="general")
    description = Column(String(500), nullable=True)
    is_secret = Column(Boolean, default=False)  # Se true, non mostrare in API
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# Destinatario notifiche predefinito di ogni installazione (deciso 05/10/2026).
# Vale per le installazioni nuove e per quelle con smtp_to vuoto; un valore
# gia' impostato non viene mai sovrascritto.
DEFAULT_SMTP_TO = "proxmox@domarc.it"


class NotificationConfig(Base):
    """Configurazione notifiche"""
    __tablename__ = "notification_config"
    
    id = Column(Integer, primary_key=True, index=True)
    
    # Email SMTP
    smtp_enabled = Column(Boolean, default=False)
    smtp_host = Column(String(255), nullable=True)
    smtp_port = Column(Integer, default=587)
    smtp_user = Column(String(255), nullable=True)
    smtp_password = Column(String(255), nullable=True)  # Encrypted
    smtp_from = Column(String(255), nullable=True)
    smtp_to = Column(String(500), nullable=True, default=DEFAULT_SMTP_TO)  # Destinatari (separati da virgola)
    smtp_subject_prefix = Column(String(100), default="[DAPX]")  # Prefisso soggetto
    smtp_tls = Column(Boolean, default=True)
    
    # Webhook
    webhook_enabled = Column(Boolean, default=False)
    webhook_url = Column(String(500), nullable=True)
    webhook_secret = Column(String(255), nullable=True)
    
    # Telegram
    telegram_enabled = Column(Boolean, default=False)
    telegram_bot_token = Column(String(255), nullable=True)
    telegram_chat_id = Column(String(100), nullable=True)
    
    # Notifiche abilitate
    notify_on_success = Column(Boolean, default=False)
    notify_on_failure = Column(Boolean, default=True)
    notify_on_warning = Column(Boolean, default=True)
    
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# ============== CLUSTER MODELS ==============

class ProxmoxCluster(Base):
    """
    Cluster Proxmox per gestione HA e Load Balancer.
    Separato dal modello Node che è usato per sincronizzazioni SSH.
    """
    __tablename__ = "proxmox_clusters"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), unique=True, nullable=False)  # Friendly name (e.g., "Production Cluster")
    
    # Connection settings
    hosts = Column(String(500), nullable=False)  # Comma-separated IPs (e.g., "192.168.1.10, 192.168.1.11")
    api_user = Column(String(100), nullable=True)  # API user (e.g., root@pam)
    api_token_id = Column(String(100), nullable=True)  # Token ID (e.g., pxmon)
    api_token_secret = Column(SegretoCifrato(500), nullable=True)  # Token secret (encrypted)
    api_password = Column(SegretoCifrato(500), nullable=True)  # Alternative: password instead of token
    verify_ssl = Column(Boolean, default=False)
    
    # Status (cached from API)
    is_initialized = Column(Boolean, default=False)
    cluster_name = Column(String(100), nullable=True)  # Actual name from Proxmox API
    node_count = Column(Integer, default=0)
    quorum_ok = Column(Boolean, default=False)
    last_check = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)
    
    # Flags
    is_active = Column(Boolean, default=True)
    is_default = Column(Boolean, default=False)  # Default cluster for UI selection
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# ============== NODE MODELS ==============

class Node(Base):
    """Nodo Proxmox gestito (PVE o PBS)"""
    __tablename__ = "nodes"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), unique=True, index=True)
    hostname = Column(String(255), nullable=False)
    ssh_port = Column(Integer, default=22)
    ssh_user = Column(String(100), default="root")
    ssh_key_path = Column(String(500), default="/root/.ssh/id_rsa")
    
    # Tipo di nodo: pve (Proxmox VE) o pbs (Proxmox Backup Server)
    node_type = Column(String(20), default=NodeType.PVE.value)
    
    # API Proxmox (per autenticazione integrata)
    proxmox_api_url = Column(String(500), nullable=True)  # https://host:8006/api2/json
    proxmox_api_token = Column(SegretoCifrato(500), nullable=True)  # user@pam!tokenid=secret
    proxmox_verify_ssl = Column(Boolean, default=False)
    is_auth_node = Column(Boolean, default=False)  # Nodo usato per autenticazione
    
    # PBS Specific (quando node_type == 'pbs')
    pbs_datastore = Column(String(100), nullable=True)  # Nome datastore PBS
    pbs_fingerprint = Column(String(255), nullable=True)  # Fingerprint SSL PBS
    pbs_username = Column(String(100), nullable=True, default="root@pam")  # Utente PBS (es: root@pam, backup@pbs)
    pbs_password = Column(SegretoCifrato(500), nullable=True)  # Password API PBS
    
    # Storage type support (per PVE)
    storage_type = Column(String(20), default=StorageType.ZFS.value)  # zfs, btrfs
    
    # BTRFS specific configuration
    btrfs_mount = Column(String(500), nullable=True)  # es: /mnt/btrfs-storage
    btrfs_snapshot_dir = Column(String(500), nullable=True)  # es: /mnt/btrfs-storage/.snapshots
    btrfs_available = Column(Boolean, default=False)
    btrfs_version = Column(String(50), nullable=True)
    
    is_active = Column(Boolean, default=True)
    is_online = Column(Boolean, default=False)
    last_check = Column(DateTime, nullable=True)
    sanoid_installed = Column(Boolean, default=False)
    sanoid_version = Column(String(50), nullable=True)
    
    # PBS specific status
    pbs_version = Column(String(50), nullable=True)
    pbs_available = Column(Boolean, default=False)
    
    # Caching host info
    host_info = Column(JSON, nullable=True)
    host_info_updated_at = Column(DateTime, nullable=True)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    notes = Column(Text, nullable=True)
    
    # Relationships
    datasets = relationship("Dataset", back_populates="node", cascade="all, delete-orphan")
    sync_jobs_source = relationship("SyncJob", foreign_keys="SyncJob.source_node_id", back_populates="source_node")
    sync_jobs_dest = relationship("SyncJob", foreign_keys="SyncJob.dest_node_id", back_populates="dest_node")
    recovery_jobs_source = relationship("RecoveryJob", foreign_keys="RecoveryJob.source_node_id", back_populates="source_node")
    recovery_jobs_pbs = relationship("RecoveryJob", foreign_keys="RecoveryJob.pbs_node_id", back_populates="pbs_node")
    recovery_jobs_dest = relationship("RecoveryJob", foreign_keys="RecoveryJob.dest_node_id", back_populates="dest_node")
    backup_jobs_source = relationship("BackupJob", foreign_keys="BackupJob.source_node_id", back_populates="source_node")
    backup_jobs_pbs = relationship("BackupJob", foreign_keys="BackupJob.pbs_node_id", back_populates="pbs_node")
    migration_jobs_source = relationship("MigrationJob", foreign_keys="MigrationJob.source_node_id", back_populates="source_node")
    migration_jobs_dest = relationship("MigrationJob", foreign_keys="MigrationJob.dest_node_id", back_populates="dest_node")
    
    # Cached VMs
    vms = relationship("VirtualMachine", back_populates="node", cascade="all, delete-orphan")


class VirtualMachine(Base):
    """Cache delle VM presenti sul nodo (aggiornato asincronamente)"""
    __tablename__ = "virtual_machines"
    
    id = Column(Integer, primary_key=True, index=True)
    node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    vmid = Column(Integer, nullable=False, index=True)
    name = Column(String(200), nullable=True)
    type = Column(String(10), default="qemu") # qemu, lxc
    status = Column(String(20), default="stopped") # running, stopped, etc.
    
    # Extra info cached
    memory = Column(BigInteger, nullable=True) # Bytes
    cpus = Column(Integer, nullable=True)
    uptime = Column(BigInteger, nullable=True)
    
    last_updated = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    node = relationship("Node", back_populates="vms")


class Dataset(Base):
    """Dataset ZFS su un nodo"""
    __tablename__ = "datasets"
    
    id = Column(Integer, primary_key=True, index=True)
    node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    name = Column(String(500), nullable=False)  # es: rpool/data/vm-100-disk-0
    mountpoint = Column(String(500), nullable=True)
    used = Column(String(50), nullable=True)
    available = Column(String(50), nullable=True)
    snapshot_count = Column(Integer, default=0)
    
    # Sanoid configuration
    sanoid_enabled = Column(Boolean, default=False)
    sanoid_template = Column(String(100), default="default")
    hourly = Column(Integer, default=24)
    daily = Column(Integer, default=30)
    weekly = Column(Integer, default=4)
    monthly = Column(Integer, default=12)
    yearly = Column(Integer, default=0)
    autosnap = Column(Boolean, default=True)
    autoprune = Column(Boolean, default=True)
    
    last_snapshot = Column(DateTime, nullable=True)
    last_updated = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    node = relationship("Node", back_populates="datasets")


# ============== SYNC JOB MODELS ==============

class SyncJob(Base):
    """Job di sincronizzazione Syncoid/BTRFS"""
    __tablename__ = "sync_jobs"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    
    # Sync method: syncoid (ZFS) or btrfs_send (BTRFS)
    sync_method = Column(String(20), default=SyncMethod.SYNCOID.value)
    
    source_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    source_dataset = Column(String(500), nullable=False)
    
    dest_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    dest_dataset = Column(String(500), nullable=False)
    dest_subfolder = Column(String(100), nullable=True)  # Sottocartella ZFS di destinazione (opzionale)
    
    # Opzioni Syncoid (ZFS)
    recursive = Column(Boolean, default=False)
    compress = Column(String(20), default="lz4")  # none, gzip, lz4, zstd
    mbuffer_size = Column(String(20), default="128M")
    no_sync_snap = Column(Boolean, default=False)
    force_delete = Column(Boolean, default=False)
    extra_args = Column(String(500), nullable=True)
    
    # Opzioni BTRFS
    btrfs_snapshot_dir = Column(String(500), nullable=True)  # Directory snapshot sorgente
    btrfs_dest_snapshot_dir = Column(String(500), nullable=True)  # Directory snapshot destinazione
    btrfs_max_snapshots = Column(Integer, default=5)  # Numero max snapshot da mantenere
    btrfs_full_sync = Column(Boolean, default=False)  # Forza sync completo invece di incrementale
    
    # Scheduling (cron format)
    schedule = Column(String(100), nullable=True)  # es: "0 */4 * * *" ogni 4 ore
    schedule_config = Column(JSON, nullable=True)  # Struttura "human" {kind, time, weekdays, ...} (vedi services/schedule_translator.py)
    is_active = Column(Boolean, default=True)
    # Stato in tempo reale (per coerenza con BackupJob/RecoveryJob).
    # Valori: 'idle' | 'running' | 'failed' | 'success'.
    current_status = Column(String(20), default="idle", nullable=True)

    # VM Registration
    register_vm = Column(Boolean, default=False)
    vm_id = Column(Integer, nullable=True)  # VMID Proxmox sorgente
    dest_vm_id = Column(Integer, nullable=True)  # VMID Proxmox destinazione (se diverso)
    vm_type = Column(String(10), nullable=True)  # qemu o lxc
    vm_name = Column(String(100), nullable=True)
    dest_vm_name_suffix = Column(String(50), nullable=True)  # Suffisso per nome VM su destinazione (es: -replica)
    force_cpu_host = Column(Boolean, default=True)  # Forza CPU type a 'host' su destinazione
    
    # Grouping - per raggruppare job multipli di una stessa VM
    vm_group_id = Column(String(50), nullable=True)  # UUID gruppo (tutti i dischi di una VM)
    disk_name = Column(String(50), nullable=True)  # Nome disco (es: scsi0, virtio0)
    
    # Storage mapping per registrazione VM
    source_storage = Column(String(100), nullable=True)  # Storage Proxmox sorgente (es: local-zfs)
    dest_storage = Column(String(100), nullable=True)  # Storage Proxmox destinazione (es: replica-zfs)

    # Override dei parametri VM sul nodo destinazione (registrazione VM).
    # Se non impostati, i valori del file di config sorgente vengono
    # mantenuti.
    dest_vm_name = Column(String(100), nullable=True)  # Override completo del nome VM
    dest_bridge = Column(String(50), nullable=True)    # es: "vmbr0" (sostituisce bridge=... in netN)
    dest_vlan = Column(Integer, nullable=True)         # es: 100 (aggiunge/sostituisce tag=NN in netN)

    # Identita' della replica (3.22.0, incidente DTS 2026-09-21): la replica
    # porta un uuid DERIVATO dalla sorgente, mai lo stesso (Veeam escludeva la
    # produzione dal backup per «same BIOS ID»). Gli originali restano qui e
    # nella `description` della replica, per «Attiva DR».
    source_smbios_uuid = Column(String(36), nullable=True)
    source_vmgenid = Column(String(36), nullable=True)
    replica_smbios_uuid = Column(String(36), nullable=True)

    # Ritorno all'originale (3.27.0, caso 3CX di DTS del 24/11/2026): a ogni
    # corsa si fotografa la conf dell'originale (nome, bridge, onboot, tag,
    # uuid), perche' al momento del ritorno puo' non esistere piu'. Lo stato
    # del ritorno sta qui e non in memoria: il servizio puo' riavviarsi a meta'.
    # ritorno_stato: nessuno | preparazione | pronto | scambio | completato | fallito
    source_config_snapshot = Column(Text, nullable=True)
    source_config_at = Column(DateTime, nullable=True)
    ritorno_stato = Column(String(30), nullable=True)
    ritorno_dettaglio = Column(Text, nullable=True)

    # Il job segue la VM (3.23.0): `source_node_id` viene aggiornato quando
    # la VM risulta migrata su un altro nodo censito. Dopo una migrazione
    # LIVE la destinazione non ha snapshot in comune con la sorgente e
    # syncoid si rifiuta: `richiede_replica_completa` lo segna (la UI
    # propone «Esegui con replica completa»); `resync_dopo_migrazione`, se
    # acceso, fa ripartire da solo con --force-delete su quella corsa.
    # Nasce spento: una manutenzione di un nodo non deve produrre N repliche
    # complete contemporanee sul link.
    resync_dopo_migrazione = Column(Boolean, default=False)
    richiede_replica_completa = Column(Boolean, default=False)
    # Job per id VM (3.36.0, Riccardo 09/12/2026): da dove è arrivata la VM e
    # quando; `da_riallineare` resta acceso dallo spostamento alla prima corsa
    # riuscita (è ciò che autorizza la replica completa automatica);
    # `dest_vecchia` è il nome con cui la destinazione di prima è stata messa
    # da parte durante una replica completa (sta qui e non in memoria: il
    # servizio può riavviarsi a metà).
    nodo_precedente = Column(String(100), nullable=True)
    spostata_il = Column(DateTime, nullable=True)
    da_riallineare = Column(Boolean, default=False)
    dest_vecchia = Column(String(500), nullable=True)
    # Job con più VM (3.37.0): il lotto a cui la VM di questo job appartiene.
    lotto_id = Column(Integer, nullable=True, index=True)

    # Parametri specifici per sync_method = "pve_native"
    # (vzdump --mode snapshot + scp + qmrestore, qualunque storage).
    dump_dir = Column(String(255), nullable=True)         # default runtime: /var/lib/vz/dump
    bandwidth_limit_kb = Column(Integer, nullable=True)   # vzdump --bwlimit (kbit/s)
    pve_compress = Column(String(10), default="zstd", nullable=True)  # lzo|gzip|zstd|none
    cleanup_after = Column(Boolean, default=True)         # rimuove archivio source dopo restore OK
    replace_existing = Column(Boolean, default=False)     # destroy+ricrea se VM dest esiste
    
    # Notifiche
    notify_mode = Column(String(20), default="daily")  # daily, always, failure, never
    notify_subject = Column(String(200), nullable=True)
    
    # Retention - numero di snapshot da mantenere sulla destinazione
    keep_snapshots = Column(Integer, default=0)  # 0 = solo ultima, N = mantieni ultime N
    
    # Retry policy
    # Riprova: UNA, dopo un'ora (deciso dall'utente il 2026-09-08). Una
    # replica non si dichiara fallita al primo colpo — syncoid cade anche per
    # un «dataset is busy» o uno snapshot ancora in corso, cose che un'ora
    # dopo non ci sono più. Fallita è quella che non passa nemmeno alla
    # riprova. Fino a quel giorno queste tre colonne c'erano ed erano lettera
    # morta: le API le accettavano, nessun servizio le leggeva.
    retry_on_failure = Column(Boolean, default=True)
    max_retries = Column(Integer, default=1)
    retry_delay_minutes = Column(Integer, default=60)
    
    # Stats
    last_run = Column(DateTime, nullable=True)
    last_status = Column(String(50), nullable=True)  # success, failed, running
    last_duration = Column(Integer, nullable=True)  # secondi
    last_transferred = Column(String(50), nullable=True)  # es: "1.5G"
    last_sync_type = Column(String(20), nullable=True)  # full, incremental (per BTRFS)
    run_count = Column(Integer, default=0)
    error_count = Column(Integer, default=0)
    consecutive_failures = Column(Integer, default=0)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    
    # Relationships
    source_node = relationship("Node", foreign_keys=[source_node_id], back_populates="sync_jobs_source")
    dest_node = relationship("Node", foreign_keys=[dest_node_id], back_populates="sync_jobs_dest")


class RecoveryJob(Base):
    """
    Job di recovery automatica basata su PBS (Proxmox Backup Server).
    Permette di replicare VM anche con filesystem non supportati (LVM, local, etc.)
    attraverso il ciclo: backup su PBS -> restore su nodo destinazione -> registrazione
    """
    __tablename__ = "recovery_jobs"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    
    # VM sorgente
    source_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    vm_id = Column(Integer, nullable=False)  # VMID sorgente
    vm_type = Column(String(10), default="qemu")  # qemu, lxc
    vm_name = Column(String(100), nullable=True)
    
    # PBS (intermediario)
    pbs_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    pbs_datastore = Column(String(100), nullable=True)  # Override datastore del nodo
    pbs_storage_id = Column(String(100), nullable=True)  # Nome storage PBS configurato su nodo sorgente (es: pbs-backup)
    
    # Nodo destinazione
    dest_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    dest_vm_id = Column(Integer, nullable=True)  # VMID destinazione (null = stesso del sorgente)
    dest_vm_name_suffix = Column(String(50), nullable=True)  # Suffisso nome VM (es: "-replica", "-dr")
    dest_storage = Column(String(100), nullable=True)  # Storage target per restore (es: local-lvm, local-zfs)
    
    # Opzioni backup
    backup_mode = Column(String(20), default="snapshot")  # snapshot, stop, suspend
    backup_compress = Column(String(20), default="zstd")  # none, lzo, gzip, zstd
    include_all_disks = Column(Boolean, default=True)  # Include tutti i dischi
    
    # Opzioni restore
    restore_start_vm = Column(Boolean, default=False)  # Avvia VM dopo restore
    restore_unique = Column(Boolean, default=True)  # Genera nuovi UUID per dischi
    overwrite_existing = Column(Boolean, default=True)  # Sovrascrive se esiste
    
    # Scheduling
    schedule = Column(String(100), nullable=True)  # Cron format
    schedule_config = Column(JSON, nullable=True)  # Struttura "human" (vedi services/schedule_translator.py)
    backup_schedule = Column(String(100), nullable=True)  # Schedule separato per backup (null = stesso di restore)
    is_active = Column(Boolean, default=True)

    # Stato corrente
    current_status = Column(String(20), default=RecoveryJobStatus.PENDING.value)
    last_backup_time = Column(DateTime, nullable=True)
    last_backup_id = Column(String(100), nullable=True)  # ID backup PBS
    last_restore_time = Column(DateTime, nullable=True)
    
    # Stats
    last_run = Column(DateTime, nullable=True)
    last_status = Column(String(50), nullable=True)  # success, failed
    last_duration = Column(Integer, nullable=True)  # secondi
    last_error = Column(Text, nullable=True)
    run_count = Column(Integer, default=0)
    error_count = Column(Integer, default=0)
    consecutive_failures = Column(Integer, default=0)
    
    # Retry policy
    # Riprova: UNA, dopo un'ora (deciso dall'utente il 2026-09-08). Una
    # replica non si dichiara fallita al primo colpo — syncoid cade anche per
    # un «dataset is busy» o uno snapshot ancora in corso, cose che un'ora
    # dopo non ci sono più. Fallita è quella che non passa nemmeno alla
    # riprova. Fino a quel giorno queste tre colonne c'erano ed erano lettera
    # morta: le API le accettavano, nessun servizio le leggeva.
    retry_on_failure = Column(Boolean, default=True)
    max_retries = Column(Integer, default=1)
    retry_delay_minutes = Column(Integer, default=60)
    
    # Notifiche
    notify_on_each_run = Column(Boolean, default=False)  # True = notifica ogni esecuzione, False = solo report giornaliero
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    
    # Relationships
    source_node = relationship("Node", foreign_keys=[source_node_id], back_populates="recovery_jobs_source")
    pbs_node = relationship("Node", foreign_keys=[pbs_node_id], back_populates="recovery_jobs_pbs")
    dest_node = relationship("Node", foreign_keys=[dest_node_id], back_populates="recovery_jobs_dest")


class BackupJobStatus(str, enum.Enum):
    """Stati del backup job"""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class BackupJob(Base):
    """
    Job di backup VM verso PBS (Proxmox Backup Server).
    Solo backup, senza restore automatico.
    """
    __tablename__ = "backup_jobs"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    
    # VM sorgente
    source_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    vm_id = Column(Integer, nullable=False)  # VMID da backuppare
    vm_type = Column(String(10), default="qemu")  # qemu, lxc
    vm_name = Column(String(100), nullable=True)
    
    # PBS destinazione
    pbs_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    pbs_datastore = Column(String(100), nullable=True)  # Datastore PBS
    pbs_storage_id = Column(String(100), nullable=True)  # Nome storage PBS configurato (es: pbs-backup)
    
    # Opzioni backup
    backup_mode = Column(String(20), default="snapshot")  # snapshot, stop, suspend
    backup_compress = Column(String(20), default="zstd")  # none, lzo, gzip, zstd
    include_all_disks = Column(Boolean, default=True)
    bandwidth_limit = Column(Integer, nullable=True)  # KB/s, null = no limit
    
    # Retention policy
    keep_last = Column(Integer, default=3)  # Mantieni ultimi N backup
    keep_daily = Column(Integer, nullable=True)
    keep_weekly = Column(Integer, nullable=True)
    keep_monthly = Column(Integer, nullable=True)
    
    # Scheduling
    schedule = Column(String(100), nullable=True)  # Cron format
    schedule_config = Column(JSON, nullable=True)  # Struttura "human" (vedi services/schedule_translator.py)
    is_active = Column(Boolean, default=True)

    # Stato corrente
    current_status = Column(String(20), default=BackupJobStatus.PENDING.value)
    last_backup_time = Column(DateTime, nullable=True)
    last_backup_id = Column(String(100), nullable=True)  # ID backup PBS
    last_backup_size = Column(BigInteger, nullable=True)  # Bytes
    
    # Stats
    last_run = Column(DateTime, nullable=True)
    last_status = Column(String(50), nullable=True)
    last_duration = Column(Integer, nullable=True)  # secondi
    last_error = Column(Text, nullable=True)
    run_count = Column(Integer, default=0)
    error_count = Column(Integer, default=0)
    consecutive_failures = Column(Integer, default=0)
    
    # Notifiche
    notify_on_each_run = Column(Boolean, default=False)
    notify_on_failure = Column(Boolean, default=True)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    
    # Relationships
    source_node = relationship("Node", foreign_keys=[source_node_id], back_populates="backup_jobs_source")
    pbs_node = relationship("Node", foreign_keys=[pbs_node_id], back_populates="backup_jobs_pbs")


class HostBackupJob(Base):
    """
    Job di backup configurazione host Proxmox (PVE/PBS).
    Salva i file di configurazione del sistema per disaster recovery.
    """
    __tablename__ = "host_backup_jobs"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    
    # Nodo da backuppare
    node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    
    # Opzioni backup
    dest_path = Column(String(500), default="/var/backups/proxmox-config")
    compress = Column(Boolean, default=True)
    encrypt = Column(Boolean, default=False)
    encrypt_password = Column(SegretoCifrato(500), nullable=True)  # Password per cifratura AES
    
    # Retention policy
    keep_last = Column(Integer, default=7)
    # Vuota = nessuno ha ancora detto sì: gli archivi vecchi non si toccano.
    # Così i job di prima della migrazione aspettano una conferma in pagina.
    conservazione_confermata = Column(Boolean, nullable=True)
    
    # Scheduling
    schedule = Column(String(100), nullable=True)  # Cron format
    schedule_config = Column(JSON, nullable=True)  # Struttura "human" (vedi services/schedule_translator.py)
    is_active = Column(Boolean, default=True)

    # Notifiche
    notify_mode = Column(String(20), default="daily")  # daily, always, failure, never
    notify_subject = Column(String(200), nullable=True)
    
    # Stato corrente
    current_status = Column(String(20), default="pending")
    last_backup_time = Column(DateTime, nullable=True)
    last_backup_file = Column(String(500), nullable=True)
    last_backup_size = Column(BigInteger, nullable=True)
    last_solo_sul_nodo = Column(Boolean, nullable=True)  # None = non verificato
    
    # Stats
    last_run = Column(DateTime, nullable=True)
    last_status = Column(String(50), nullable=True)
    last_duration = Column(Integer, nullable=True)  # secondi
    last_error = Column(Text, nullable=True)
    run_count = Column(Integer, default=0)
    error_count = Column(Integer, default=0)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    
    # Relationships
    node = relationship("Node", foreign_keys=[node_id])


class FileEndpoint(Base):
    """Endpoint remoto per replica file (Synology, QNAP, Linux, Windows)."""
    __tablename__ = "file_endpoints"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    endpoint_type = Column(Enum(FileEndpointType), nullable=False)
    role = Column(Enum(FileEndpointRole), nullable=False, default=FileEndpointRole.SOURCE)
    host = Column(String(255), nullable=False)
    port = Column(Integer, nullable=False, default=22)
    protocol = Column(String(20), nullable=False, default="ssh")
    username = Column(String(100), nullable=False)
    password_enc = Column(String(500), nullable=True)
    ssh_key_path = Column(String(500), nullable=True)
    domain = Column(String(100), nullable=True)
    base_path = Column(String(500), nullable=True)
    extra_config = Column(JSON, nullable=True, default=dict)
    last_test_at = Column(DateTime, nullable=True)
    last_test_status = Column(String(20), nullable=True)
    last_test_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    source_jobs = relationship(
        "FileReplicationJob",
        foreign_keys="FileReplicationJob.source_endpoint_id",
        back_populates="source_endpoint",
    )
    dest_jobs = relationship(
        "FileReplicationJob",
        foreign_keys="FileReplicationJob.dest_endpoint_id",
        back_populates="dest_endpoint",
    )


class FileReplicationJob(Base):
    """Job replica file monodirezionale verso QNAP QuTS hero staging."""
    __tablename__ = "file_replication_jobs"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    source_endpoint_id = Column(Integer, ForeignKey("file_endpoints.id"), nullable=False)
    dest_endpoint_id = Column(Integer, ForeignKey("file_endpoints.id"), nullable=False)
    source_paths = Column(JSON, nullable=False, default=list)
    dest_staging_path = Column(String(500), nullable=False)
    sync_method = Column(String(30), nullable=False, default="rsync_ssh")
    delete_on_dest = Column(Boolean, default=True)
    on_source_delete = Column(String(20), default="keep")
    exclude_presets = Column(JSON, nullable=False, default=list)
    exclude_patterns = Column(JSON, nullable=False, default=list)
    bandwidth_limit_kb = Column(Integer, nullable=True)
    extra_rsync_args = Column(String(500), nullable=True)
    immutability_strategy = Column(String(50), default="qnap_immutable_snapshot")
    snapshot_policy_hint = Column(JSON, nullable=True, default=dict)
    schedule = Column(String(100), nullable=True)
    schedule_config = Column(JSON, nullable=True)
    is_active = Column(Boolean, default=True)
    current_status = Column(String(20), nullable=True)
    last_run_at = Column(DateTime, nullable=True)
    last_run_status = Column(String(20), nullable=True)
    last_run_duration_sec = Column(Integer, nullable=True)
    last_bytes_transferred = Column(BigInteger, nullable=True)
    last_files_transferred = Column(Integer, nullable=True)
    next_run_at = Column(DateTime, nullable=True)
    notify_mode = Column(String(20), default="daily")
    notify_subject = Column(String(200), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    source_endpoint = relationship(
        "FileEndpoint",
        foreign_keys=[source_endpoint_id],
        back_populates="source_jobs",
    )
    dest_endpoint = relationship(
        "FileEndpoint",
        foreign_keys=[dest_endpoint_id],
        back_populates="dest_jobs",
    )


class MigrationJob(Base):
    """
    Job di migrazione/copia VM tra nodi Proxmox usando funzionalità native.
    Supporta riconfigurazione hardware (network, storage, RAM, CPU) durante la migrazione.
    """
    __tablename__ = "migration_jobs"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    
    # VM sorgente
    source_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    vm_id = Column(Integer, nullable=False)  # VMID sorgente
    vm_type = Column(String(10), default="qemu")  # qemu, lxc
    vm_name = Column(String(100), nullable=True)
    
    # Nodo destinazione
    dest_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    dest_vm_id = Column(Integer, nullable=True)  # VMID destinazione (null = stesso del sorgente)
    dest_vm_name_suffix = Column(String(50), nullable=True)  # Suffisso nome VM (es: "-migrated", "-replica")
    
    # Opzioni migrazione
    migration_type = Column(String(20), default="copy")  # copy, move
    create_snapshot = Column(Boolean, default=True)  # Crea snapshot prima della migrazione
    keep_snapshots = Column(Integer, default=1)  # Numero snapshot da mantenere (1 per migrazione, più per replica)
    start_after_migration = Column(Boolean, default=False)  # Avvia VM dopo migrazione
    
    # Riconfigurazione Hardware (JSON per flessibilità)
    # Esempio: {"memory": 4096, "cores": 2, "network": {"net0": "bridge=vmbr1"}, "storage": {"scsi0": "local-lvm:vm-100-disk-0"}}
    hw_config = Column(JSON, nullable=True)  # Configurazione hardware personalizzata
    # Segno lasciato nelle note della copia: solo quella si può sostituire (services/copia_segno.py)
    copia_gettone = Column(String(64), nullable=True)
    nuovi_mac = Column(Boolean, default=False)  # la copia prende indirizzi MAC nuovi
    
    # Scheduling
    schedule = Column(String(100), nullable=True)  # Cron format (null = manuale)
    is_active = Column(Boolean, default=True)
    
    # Notifiche
    notify_mode = Column(String(20), default="daily")  # daily, always, failure, never
    notify_subject = Column(String(200), nullable=True)
    
    # Stats
    last_run = Column(DateTime, nullable=True)
    last_status = Column(String(50), nullable=True)  # success, failed, running
    last_duration = Column(Integer, nullable=True)  # secondi
    last_transferred = Column(String(50), nullable=True)  # es: "10.5G"
    last_error = Column(Text, nullable=True)
    run_count = Column(Integer, default=0)
    error_count = Column(Integer, default=0)
    consecutive_failures = Column(Integer, default=0)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    
    # Relationships
    source_node = relationship("Node", foreign_keys=[source_node_id], back_populates="migration_jobs_source")
    dest_node = relationship("Node", foreign_keys=[dest_node_id], back_populates="migration_jobs_dest")


class JobLog(Base):
    """Log delle esecuzioni"""
    __tablename__ = "job_logs"
    
    id = Column(Integer, primary_key=True, index=True)
    job_type = Column(String(50), nullable=False)  # sync, snapshot, register, recovery, backup, restore
    job_id = Column(Integer, nullable=True)  # ID del SyncJob/RecoveryJob se applicabile
    node_name = Column(String(100), nullable=True)
    dataset = Column(String(500), nullable=True)
    
    status = Column(String(50), nullable=False)  # started, success, failed
    message = Column(Text, nullable=True)
    output = Column(Text, nullable=True)
    error = Column(Text, nullable=True)
    
    duration = Column(Integer, nullable=True)  # secondi
    transferred = Column(String(50), nullable=True)
    
    # PBS specific
    backup_id = Column(String(100), nullable=True)  # ID backup PBS
    
    # Retry info
    attempt_number = Column(Integer, default=1)
    
    started_at = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime, nullable=True)
    
    triggered_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    trigger_source = Column(String(20), nullable=True)  # 'scheduled' | 'manual' (NON è il FK triggered_by)


class Settings(Base):
    """Impostazioni globali (legacy, usare SystemConfig)"""
    __tablename__ = "settings"
    
    id = Column(Integer, primary_key=True, index=True)
    key = Column(String(100), unique=True, nullable=False)
    value = Column(Text, nullable=True)
    description = Column(String(500), nullable=True)


class VMRegistry(Base):
    """Registro VM replicate"""
    __tablename__ = "vm_registry"
    
    id = Column(Integer, primary_key=True, index=True)
    vm_id = Column(Integer, nullable=False)
    vm_type = Column(String(10), nullable=False)  # qemu, lxc
    vm_name = Column(String(100), nullable=True)
    
    source_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    source_dataset = Column(String(500), nullable=False)
    
    dest_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    dest_dataset = Column(String(500), nullable=False)
    
    config_backup = Column(Text, nullable=True)  # Backup del file .conf
    is_registered = Column(Boolean, default=False)
    registered_vmid = Column(Integer, nullable=True)  # VMID sul nodo destinazione
    
    last_sync = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class VMSnapshotConfig(Base):
    """Configurazione snapshot Sanoid per VM"""
    __tablename__ = "vm_snapshot_config"
    
    id = Column(Integer, primary_key=True, index=True)
    node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    vm_id = Column(Integer, nullable=False)
    vm_type = Column(String(10), nullable=False)  # qemu, lxc
    
    enabled = Column(Boolean, default=False)
    schedule = Column(String(100), nullable=True)  # Cron expression
    
    # Retention settings
    hourly = Column(Integer, default=0)
    daily = Column(Integer, default=7)
    weekly = Column(Integer, default=4)
    monthly = Column(Integer, default=3)
    yearly = Column(Integer, default=0)
    
    template = Column(String(50), default="production")
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Unique constraint: una sola config per VM
    __table_args__ = (
        {'sqlite_autoincrement': True},
    )


class ReplicaLotto(Base):
    """Job di replica con più VM (3.37.0, Riccardo 09/12/2026).

    Tiene le scelte comuni; i job veri restano in `sync_jobs` (uno per disco,
    `vm_group_id` per VM) e portano `lotto_id`.
    """
    __tablename__ = "replica_lotti"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), nullable=False)
    dest_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    dest_pool = Column(String(200), nullable=True)
    dest_subfolder = Column(String(200), nullable=True)
    dest_storage = Column(String(200), nullable=True)
    somma_id = Column(Integer, default=0)
    suffisso = Column(String(50), nullable=True)
    schedule = Column(String(100), nullable=True)
    schedule_config = Column(Text, nullable=True)
    keep_snapshots = Column(Integer, default=0)
    register_vm = Column(Boolean, default=True)
    created_by = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class ReplicaPBSJob(Base):
    """Replica di una VM via PBS, senza ZFS (3.53.0, Riccardo 13/12/2026).

    A ogni giro: backup della VM sorgente nel namespace `dapx-replica` del PBS,
    poi sulla destinazione si scrivono solo i blocchi da 4 MiB cambiati rispetto
    al giro prima (confronto degli indici `.fidx`). Il primo giro è un ripristino
    completo con la mappatura. Una riga per VM: il wizard ne crea una per ogni VM
    scelta. Disegno: `docs/replica-senza-zfs.md`.
    """
    __tablename__ = "replica_pbs_jobs"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    gruppo = Column(String(120), nullable=True)  # nome comune delle VM create insieme
    source_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    vm_id = Column(Integer, nullable=False)
    vm_name = Column(String(100), nullable=True)
    # PBS dove va il backup (namespace fisso NAMESPACE_REPLICA_PBS)
    pbs_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    pbs_datastore = Column(String(100), nullable=True)
    # Lettura dal PBS di destinazione (facoltativa): pull dal remote configurato là
    pbs_lettura_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=True)
    pbs_lettura_datastore = Column(String(100), nullable=True)
    pbs_lettura_remote = Column(String(100), nullable=True)
    pbs_lettura_remote_store = Column(String(100), nullable=True)
    # Destinazione e mappatura
    dest_node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False)
    dest_vm_id = Column(Integer, nullable=False)
    dest_vm_name = Column(String(100), nullable=True)
    dest_storage = Column(String(100), nullable=False)
    dischi_storage = Column(JSON, nullable=True)   # {"scsi1": "altro-storage"}
    reti = Column(JSON, nullable=True)             # {"net0": {"bridge": "vmbr0", "vlan": 20}}
    rete_staccata = Column(Boolean, default=True)
    togli_cicustom = Column(Boolean, default=True)
    togli_hookscript = Column(Boolean, default=True)
    backup_mode = Column(String(20), default="snapshot")
    # Pianificazione e notifiche
    schedule = Column(String(100), nullable=True)
    schedule_config = Column(JSON, nullable=True)
    is_active = Column(Boolean, default=True)
    notify_mode = Column(String(20), default="daily")
    # Stato
    current_status = Column(String(20), default="idle")  # idle, running
    fase = Column(String(60), nullable=True)
    primo_giro_fatto = Column(Boolean, default=False)
    replica_coerente = Column(Boolean, default=True)
    ultimo_snapshot = Column(String(40), nullable=True)   # backup-time dell'ultimo applicato
    tieni = Column(Integer, nullable=True)  # backup da tenere sul PBS; vuoto = 3
    ultimo_backup_at = Column(DateTime, nullable=True)
    last_run = Column(DateTime, nullable=True)
    last_status = Column(String(20), nullable=True)
    last_error = Column(Text, nullable=True)
    last_duration = Column(Integer, nullable=True)
    last_blocchi = Column(Integer, nullable=True)
    last_byte = Column(BigInteger, nullable=True)
    run_count = Column(Integer, default=0)
    error_count = Column(Integer, default=0)
    consecutive_failures = Column(Integer, default=0)
    created_by = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# ============== API KEY MODELS ==============

class PBSTask(Base):
    """Task letti dal PBS (backup ricevuti, verify, prune, garbage collection, sync) — 3.30.0."""
    __tablename__ = "pbs_tasks"

    id = Column(Integer, primary_key=True, index=True)
    node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False, index=True)
    upid = Column(String(500), nullable=False, unique=True)
    worker_type = Column(String(50), nullable=False, index=True)
    worker_id = Column(String(500), nullable=True)
    datastore = Column(String(100), nullable=True)
    utente = Column(String(100), nullable=True)
    started_at = Column(DateTime, nullable=False, index=True)
    ended_at = Column(DateTime, nullable=True)
    status = Column(String(500), nullable=True)      # testo del PBS: «OK», «WARNINGS: 2», l'errore
    esito = Column(String(20), nullable=False, default="running", index=True)  # running|success|warning|failed
    log_coda = Column(Text, nullable=True)           # ultime righe del log, solo per i task non riusciti
    inviato = Column(Boolean, default=False)         # esito già passato al collettore (o da non passare)


class PBSDatastoreStato(Base):
    """Ultima fotografia di un datastore del PBS: una riga per nodo e datastore."""
    __tablename__ = "pbs_datastore_stato"

    id = Column(Integer, primary_key=True, index=True)
    node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False, index=True)
    datastore = Column(String(100), nullable=False)
    total = Column(BigInteger, nullable=True)        # byte
    used = Column(BigInteger, nullable=True)
    avail = Column(BigInteger, nullable=True)
    dedup = Column(String(20), nullable=True)        # fattore, es. «40.37» (testo: SQLite non ha decimali esatti)
    disk_bytes = Column(BigInteger, nullable=True)   # dati su disco dopo la deduplica
    index_data_bytes = Column(BigInteger, nullable=True)  # dati visti dai backup
    pending_bytes = Column(BigInteger, nullable=True)
    gruppi = Column(Integer, nullable=True)
    snapshot = Column(Integer, nullable=True)
    stima_pieno = Column(DateTime, nullable=True)
    gc_schedule = Column(String(100), nullable=True)
    gc_ultima_fine = Column(DateTime, nullable=True)
    gc_ultimo_stato = Column(String(500), nullable=True)
    gc_durata_s = Column(Integer, nullable=True)
    gc_prossima = Column(DateTime, nullable=True)
    aggiornato = Column(DateTime, default=datetime.utcnow)


class PBSDatastoreStorico(Base):
    """Un campione al giorno per datastore: il PBS tiene circa un mese, qui si va oltre."""
    __tablename__ = "pbs_datastore_storico"

    id = Column(Integer, primary_key=True, index=True)
    node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False, index=True)
    datastore = Column(String(100), nullable=False)
    giorno = Column(String(10), nullable=False, index=True)  # AAAA-MM-GG (UTC)
    total = Column(BigInteger, nullable=True)
    used = Column(BigInteger, nullable=True)
    avail = Column(BigInteger, nullable=True)
    dedup = Column(String(20), nullable=True)
    snapshot = Column(Integer, nullable=True)


class PBSJobPianificato(Base):
    """Job definiti sul PBS (sync, verify, prune): la loro configurazione, com'è sul PBS."""
    __tablename__ = "pbs_job_pianificati"

    id = Column(Integer, primary_key=True, index=True)
    node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False, index=True)
    tipo = Column(String(20), nullable=False)        # sync|verify|prune
    job_id = Column(String(200), nullable=False)
    datastore = Column(String(100), nullable=True)
    schedule = Column(String(100), nullable=True)
    config = Column(JSON, nullable=True)
    aggiornato = Column(DateTime, default=datetime.utcnow)


class SalvanzaCliente(Base):
    """Cliente dei client Salvanza (3.51.0): namespace, utente PBS e chiave di cifratura.

    La chiave è cifrata con `encrypt_secret`; la copia di sicurezza in domarc.kdbx la tiene
    Riccardo. Senza chiave i backup dei PC del cliente non si leggono.
    """
    __tablename__ = "salvanza_clienti"

    id = Column(Integer, primary_key=True, index=True)
    node_id = Column(Integer, ForeignKey("nodes.id"), nullable=False, index=True)
    datastore = Column(String(100), nullable=False)
    codice = Column(String(40), nullable=False)
    nome = Column(String(200), nullable=False)
    namespace = Column(String(120), nullable=False)
    utente_pbs = Column(String(120), nullable=False)
    chiave_cifrata = Column(Text, nullable=False)
    chiave_impronta = Column(String(120), nullable=True)
    impronta_cert = Column(String(120), nullable=True)
    cartelle = Column(JSON, nullable=True)
    orario = Column(String(5), nullable=True)
    esclusioni = Column(JSON, nullable=True)
    giorni_fermo = Column(Integer, nullable=True)    # dopo quanti giorni un PC è «fermo» (None = di serie)
    conservazione = Column(JSON, nullable=True)      # {"keep-daily": 14, …}: scritta, mai applicata da qui
    creato = Column(DateTime, default=datetime.utcnow)
    creato_da = Column(String(100), nullable=True)


class SalvanzaPC(Base):
    """PC di un cliente Salvanza: il suo gettone sul PBS. Il segreto non si salva mai."""
    __tablename__ = "salvanza_pc"

    id = Column(Integer, primary_key=True, index=True)
    cliente_id = Column(Integer, ForeignKey("salvanza_clienti.id"), nullable=False, index=True)
    nome = Column(String(60), nullable=False)
    sistema = Column(String(20), nullable=False, default="windows")
    token_id = Column(String(200), nullable=False)
    stato = Column(String(20), nullable=False, default="attivo")   # attivo|revocato
    creato = Column(DateTime, default=datetime.utcnow)
    creato_da = Column(String(100), nullable=True)
    ultimo_pacchetto = Column(DateTime, nullable=True)


class SalvanzaLink(Base):
    """Link monouso per scaricare il pacchetto di un PC senza accesso (Riccardo, 13/12/2026).

    Si salva solo l'impronta del codice; il gettone sul PBS nasce al momento del download.
    """
    __tablename__ = "salvanza_link"

    id = Column(Integer, primary_key=True, index=True)
    pc_id = Column(Integer, ForeignKey("salvanza_pc.id", ondelete="CASCADE"), nullable=False, index=True)
    impronta = Column(String(64), nullable=False, unique=True, index=True)
    scade = Column(DateTime, nullable=False)
    usato = Column(DateTime, nullable=True)
    creato = Column(DateTime, default=datetime.utcnow)


class APIKey(Base):
    """API Keys per accesso programmatico"""
    __tablename__ = "api_keys"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    
    name = Column(String(100), nullable=False)
    key_hash = Column(String(255), nullable=False)  # Hash della key
    key_prefix = Column(String(10), nullable=False)  # Primi caratteri per identificazione
    
    # Permessi
    permissions = Column(JSON, nullable=True)  # Lista di permessi specifici
    allowed_ips = Column(JSON, nullable=True)  # Lista IP consentiti
    
    is_active = Column(Boolean, default=True)
    expires_at = Column(DateTime, nullable=True)
    
    last_used = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


# ============== HELPER FUNCTIONS ==============

def migrate_legacy_cluster(db):
    """Migrates legacy node configuration to ProxmoxCluster"""
    # Check if any cluster exists
    try:
        if db.query(ProxmoxCluster).first():
            return
    except Exception:
        return

    # Check for active nodes to migrate from
    try:
        nodes = db.query(Node).filter(Node.is_active == True).all()
        if not nodes:
            return

        hosts = []
        user = "root@pam"
        token_name = None
        token_value = None
        
        for node in nodes:
            if node.hostname and node.hostname not in hosts:
                hosts.append(node.hostname)
            
            # Try to find credentials
            if node.proxmox_api_token and "=" in node.proxmox_api_token:
                try:
                    full_user, secret = node.proxmox_api_token.split("=", 1)
                    if "!" in full_user:
                        u, t = full_user.split("!", 1)
                        user = u
                        token_name = t
                        token_value = secret
                except:
                    pass

        if not hosts:
            return
        
        cluster = ProxmoxCluster(
            name="Imported Cluster",
            hosts=",".join(hosts),
            api_user=user,
            api_token_id=token_name,
            api_token_secret=token_value,
            verify_ssl=False,
            is_default=True,
            is_active=True,
            is_initialized=True
        )
        db.add(cluster)
        db.commit()
    except Exception as e:
        logger.warning(f"Migration error: {e}")


def init_default_config(db_session):
    """Inizializza configurazione di default se non esiste"""
    
    # Run migrations
    migrate_legacy_cluster(db_session)
    
    defaults = [
        # Autenticazione
        ("auth_method", "proxmox", "string", "auth", "Metodo autenticazione: local, proxmox"),
        ("auth_proxmox_node", "", "string", "auth", "Nodo Proxmox per autenticazione"),
        ("auth_proxmox_port", "8006", "int", "auth", "Porta API Proxmox"),
        ("auth_proxmox_verify_ssl", "false", "bool", "auth", "Verifica SSL Proxmox"),
        ("auth_session_timeout", "480", "int", "auth", "Timeout sessione in minuti"),
        ("auth_allow_local_fallback", "true", "bool", "auth", "Permetti login locale se Proxmox non disponibile"),
        ("auth_2fa_obbligo", "nessuno", "string", "auth", "Verifica in due passaggi obbligatoria per: nessuno, admin_operator, tutti"),
        
        # Syncoid defaults (ZFS)
        ("syncoid_default_compress", "lz4", "string", "syncoid", "Compressione default"),
        ("syncoid_default_mbuffer", "128M", "string", "syncoid", "Buffer size default"),
        ("syncoid_timeout", "3600", "int", "syncoid", "Timeout sync in secondi"),
        
        # BTRFS defaults
        ("btrfs_default_mount", "/mnt/btrfs-storage", "string", "btrfs", "Mount point BTRFS default"),
        ("btrfs_default_snapshot_dir", ".snapshots", "string", "btrfs", "Subdirectory snapshot (relativa al mount)"),
        ("btrfs_max_snapshots", "5", "int", "btrfs", "Numero massimo snapshot da mantenere"),
        ("btrfs_sync_timeout", "3600", "int", "btrfs", "Timeout sync BTRFS in secondi"),
        
        # PBS defaults
        ("pbs_default_datastore", "datastore1", "string", "pbs", "Datastore PBS default"),
        ("pbs_backup_mode", "snapshot", "string", "pbs", "Modalità backup: snapshot, stop, suspend"),
        ("pbs_backup_compress", "zstd", "string", "pbs", "Compressione backup: none, lzo, gzip, zstd"),
        ("pbs_restore_timeout", "7200", "int", "pbs", "Timeout restore in secondi"),
        ("pbs_backup_timeout", "7200", "int", "pbs", "Timeout backup in secondi"),
        
        # Retention
        ("log_retention_days", "30", "int", "retention", "Giorni retention log"),
        ("audit_retention_days", "90", "int", "retention", "Giorni retention audit log"),
        
        # Notifiche
        ("daily_summary_hour", "8", "int", "notifications", "Ora invio riepilogo giornaliero (0-23, UTC)"),
        ("daily_summary_enabled", "true", "bool", "notifications", "Abilita riepilogo giornaliero"),
        
        # Scheduler
        ("scheduler_recupero_avvio", "false", "bool", "scheduler", "All'avvio rilancia una volta i job che hanno saltato l'ultimo orario"),

        # Syslog remoto (3.25.0): nasce spento
        ("syslog_enabled", "false", "bool", "syslog", "Invia tutto il log a un syslog remoto"),
        ("syslog_host", "", "string", "syslog", "Indirizzo del syslog remoto (es. Wazuh)"),
        ("syslog_port", "514", "int", "syslog", "Porta del syslog remoto"),
        ("syslog_protocol", "udp", "string", "syslog", "Protocollo: udp o tcp"),
        # Esiti dei lavori verso il collettore dei backup (3.29.0): nasce spento
        ("syslog_esiti_enabled", "false", "bool", "syslog", "Invia l'esito di ogni lavoro al collettore dei backup"),
        ("syslog_esiti_host", "", "string", "syslog", "Collettore dei backup (es. syslog.domarc.it)"),
        ("syslog_esiti_port", "4514", "int", "syslog", "Porta del collettore dei backup"),
        ("syslog_esiti_protocol", "tcp", "string", "syslog", "Protocollo: udp o tcp"),
        ("syslog_esiti_cliente_codice", "", "string", "syslog", "Codice cliente nel gestionale"),
        ("syslog_esiti_cliente_nome", "", "string", "syslog", "Nome del cliente"),

        # UI
        ("ui_theme", "dark", "string", "ui", "Tema interfaccia"),
        ("ui_refresh_interval", "30", "int", "ui", "Intervallo refresh in secondi"),
    ]
    
    for key, value, value_type, category, description in defaults:
        existing = db_session.query(SystemConfig).filter(SystemConfig.key == key).first()
        if not existing:
            config = SystemConfig(
                key=key,
                value=value,
                value_type=value_type,
                category=category,
                description=description
            )
            db_session.add(config)
    
    # Inizializza NotificationConfig se non esiste
    notif = db_session.query(NotificationConfig).first()
    if not notif:
        db_session.add(NotificationConfig(smtp_to=DEFAULT_SMTP_TO))
    elif not (notif.smtp_to or "").strip():
        # Idempotente: riempie solo se vuoto, mai un valore esistente.
        notif.smtp_to = DEFAULT_SMTP_TO
    
    # Se non esistono utenti, il setup iniziale avverrà via /api/auth/setup
    if db_session.query(User).count() == 0:
        logger.warning(
            "Nessun utente configurato. Usa /api/auth/setup per creare il primo amministratore."
        )
    
    db_session.commit()


def get_config_value(db_session, key: str, default=None):
    """Ottiene un valore di configurazione"""
    config = db_session.query(SystemConfig).filter(SystemConfig.key == key).first()
    if not config:
        return default
    
    value = config.value
    if config.value_type == "int":
        return int(value) if value else default
    elif config.value_type == "bool":
        return value.lower() in ("true", "1", "yes") if value else default
    elif config.value_type == "json":
        import json
        return json.loads(value) if value else default
    return value


def set_config_value(db_session, key: str, value, value_type: str = "string"):
    """Imposta un valore di configurazione"""
    config = db_session.query(SystemConfig).filter(SystemConfig.key == key).first()
    
    if value_type == "bool":
        value = "true" if value else "false"
    elif value_type == "json":
        import json
        value = json.dumps(value)
    else:
        value = str(value)
    
    if config:
        config.value = value
        config.value_type = value_type
    else:
        config = SystemConfig(key=key, value=value, value_type=value_type)
        db_session.add(config)
    
    db_session.commit()
