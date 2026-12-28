#!/bin/bash
#
# DAPX-Unified v3.17.4 - Script di Installazione
# Gestione centralizzata backup/replica per Proxmox VE
# Con autenticazione integrata Proxmox
#

set -e

# ============== CONFIGURAZIONE ==============
VERSION="3.17.4"
GITHUB_REPO="grandir66/DA-PXREPL"
INSTALL_DIR="/opt/dapx-unified"
DATA_DIR="/var/lib/dapx-unified"
LOG_DIR="/var/log/dapx-unified"
CONFIG_DIR="/etc/dapx-unified"
SERVICE_USER="root"
SERVICE_PORT="8420"
# HTTPS di default SOLO per nuove installazioni (fresh): porta 443 + certificato
# self-signed. Sugli upgrade la porta/SSL esistenti NON vengono toccati.
ENABLE_SSL=false
SSL_CERT_DAYS=730
PYTHON_MIN_VERSION="3.9"

# Reset mode: when true, wipe DB and config so the install starts from
# the initial-setup page (no users, no secret). Toggled via --reset.
RESET_MODE=${RESET_MODE:-false}

# Determina directory dello script (metodo robusto)
# Salviamo subito il path prima che cambi con cd
ORIGINAL_PWD="$(pwd)"
if [[ -n "${BASH_SOURCE[0]}" ]] && [[ -f "${BASH_SOURCE[0]}" ]]; then
    SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
elif [[ -n "$0" ]] && [[ -f "$0" ]]; then
    SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
else
    SCRIPT_DIR="$ORIGINAL_PWD"
fi

# Colori per output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
BLUE='\033[0;34m'
MAGENTA='\033[0;35m'
NC='\033[0m' # No Color
BOLD='\033[1m'

# ============== FUNZIONI UTILITÀ ==============

log_info() {
    echo -e "${CYAN}[INFO]${NC} $1"
}

log_success() {
    echo -e "${GREEN}[✓]${NC} $1"
}

log_warning() {
    echo -e "${YELLOW}[!]${NC} $1"
}

log_error() {
    echo -e "${RED}[✗]${NC} $1"
}

log_step() {
    echo -e "\n${BLUE}${BOLD}▶ $1${NC}"
}

print_banner() {
    clear
    echo -e "${CYAN}"
    cat << 'EOF'
    ╔═══════════════════════════════════════════════════════════════╗
    ║                                                               ║
    ║     ███████╗ █████╗ ███╗   ██╗ ██████╗ ██╗██████╗             ║
    ║     ██╔════╝██╔══██╗████╗  ██║██╔═══██╗██║██╔══██╗            ║
    ║     ███████╗███████║██╔██╗ ██║██║   ██║██║██║  ██║            ║
    ║     ╚════██║██╔══██║██║╚██╗██║██║   ██║██║██║  ██║            ║
    ║     ███████║██║  ██║██║ ╚████║╚██████╔╝██║██████╔╝            ║
    ║     ╚══════╝╚═╝  ╚═╝╚═╝  ╚═══╝ ╚═════╝ ╚═╝╚═════╝             ║
    ║                                                               ║
    ║              M A N A G E R   v2.0.0                           ║
    ║                                                               ║
    ║     Gestione centralizzata Snapshot ZFS e Replica             ║
    ║           per infrastrutture Proxmox VE                       ║
    ║                                                               ║
    ║     ✓ Autenticazione integrata Proxmox                        ║
    ║     ✓ Gestione multi-nodo via SSH                             ║
    ║     ✓ Scheduling replica automatico                           ║
    ║     ✓ Registrazione VM post-replica                           ║
    ║                                                               ║
    ╚═══════════════════════════════════════════════════════════════╝
EOF
    echo -e "${NC}"
}

print_progress() {
    local current=$1
    local total=$2
    local desc=$3
    local width=40
    local percentage=$((current * 100 / total))
    local filled=$((width * current / total))
    local empty=$((width - filled))
    
    printf "\r${CYAN}[${NC}"
    printf "%${filled}s" | tr ' ' '█'
    printf "%${empty}s" | tr ' ' '░'
    printf "${CYAN}]${NC} %3d%% - %s" "$percentage" "$desc"
}

confirm() {
    local prompt="$1"
    local default="${2:-y}"
    
    # Non-interactive mode
    if [[ "${NONINTERACTIVE:-false}" == "true" ]]; then
        return 0
    fi
    
    if [[ "$default" == "y" ]]; then
        prompt="$prompt [Y/n]: "
    else
        prompt="$prompt [y/N]: "
    fi
    
    read -p "$prompt" response
    response=${response:-$default}
    [[ "$response" =~ ^[Yy]$ ]]
}

# ============== VERIFICHE PRELIMINARI ==============

# ============== SELEZIONE MODALITÀ ==============

select_mode() {
    log_step "Selezione modalità installazione"

    if [[ -n "$DAPX_MODE" && "$DAPX_MODE" == "lb" ]]; then
        log_warn "Modalità 'lb' (Load Balancer) non più supportata; uso 'full'"
        INSTALL_MODE="full"
        return 0
    fi
    
    # Check enviroment variable first (for non-interactive)
    if [[ -n "$DAPX_MODE" ]]; then
         INSTALL_MODE="$DAPX_MODE"
         log_info "Modalità preimpostata: $INSTALL_MODE"
         return 0
    fi

    if [[ "${NONINTERACTIVE:-false}" == "true" ]]; then
        INSTALL_MODE="full"
        log_info "Modalità non interattiva: uso default 'full'"
        return 0
    fi

    INSTALL_MODE="full"
    log_info "Modalità selezionata: Full (Backup, Replica & Cluster/HA)"
}

check_root() {
    if [[ $EUID -ne 0 ]]; then
        log_error "Questo script deve essere eseguito come root"
        echo -e "Esegui: ${YELLOW}sudo $0${NC}"
        exit 1
    fi
}

check_os() {
    log_step "Verifica sistema operativo"
    
    if [[ -f /etc/os-release ]]; then
        . /etc/os-release
        OS_NAME="$NAME"
        OS_VERSION="$VERSION_ID"
        log_info "Sistema: $OS_NAME $OS_VERSION"
    else
        log_warning "Impossibile determinare il sistema operativo"
    fi
    
    # Check Proxmox
    if command -v pveversion &> /dev/null; then
        PVE_VERSION=$(pveversion --verbose 2>/dev/null | head -1 || echo "Proxmox VE")
        log_success "Rilevato: $PVE_VERSION"
        IS_PROXMOX=true
    else
        log_warning "Proxmox VE non rilevato (installazione su sistema Debian standard)"
        IS_PROXMOX=false
    fi
}

check_zfs() {
    log_step "Verifica ZFS (opzionale per installazione in LXC)"
    
    if ! command -v zfs &> /dev/null; then
        log_warning "ZFS non trovato localmente."
        echo -e "  ${CYAN}Nota: L'applicazione può gestire nodi Proxmox remoti via SSH.${NC}"
        echo -e "  ${CYAN}ZFS locale non è necessario se eseguito in un container LXC.${NC}"
        
        # In modalità non interattiva (deploy LXC), continua senza errore
        if [[ "${NONINTERACTIVE:-false}" == "true" ]]; then
            log_info "Modalità LXC: continuo senza ZFS locale"
            IS_LXC_MODE=true
            return 0
        fi
        
        # In modalità interattiva, chiedi conferma
        if confirm "Continuare senza ZFS locale?" "y"; then
            IS_LXC_MODE=true
            return 0
        else
            log_error "Installazione annullata. Per installare ZFS:"
            echo -e "  ${YELLOW}apt install zfsutils-linux${NC}"
            exit 1
        fi
    fi
    
    ZFS_VERSION=$(zfs version 2>/dev/null | head -1 || modinfo zfs 2>/dev/null | grep ^version | awk '{print $2}' || echo "installato")
    log_success "ZFS disponibile: $ZFS_VERSION"
    IS_LXC_MODE=false
    
    # Verifica pool ZFS
    POOLS=$(zpool list -H -o name 2>/dev/null | wc -l)
    if [[ "$POOLS" -eq 0 ]]; then
        log_warning "Nessun pool ZFS trovato. Creane uno prima di usare Sanoid Manager."
    else
        log_info "Pool ZFS trovati: $POOLS"
    fi
}

check_python() {
    log_step "Verifica Python"
    
    if command -v python3 &> /dev/null; then
        PYTHON_VERSION=$(python3 -c 'import sys; print(".".join(map(str, sys.version_info[:2])))')
        PYTHON_PATH=$(which python3)
        log_info "Python $PYTHON_VERSION trovato: $PYTHON_PATH"
        
        if python3 -c "import sys; exit(0 if sys.version_info >= (3, 9) else 1)" 2>/dev/null; then
            log_success "Python $PYTHON_VERSION è compatibile (>= $PYTHON_MIN_VERSION)"
            return 0
        else
            log_warning "Python $PYTHON_VERSION è troppo vecchio (richiesto >= $PYTHON_MIN_VERSION)"
            return 1
        fi
    else
        log_warning "Python 3 non trovato"
        return 1
    fi
}

check_existing_installation() {
    if [[ -d "$INSTALL_DIR" ]]; then
        log_warning "Installazione esistente trovata in $INSTALL_DIR"
        
        if systemctl is-active --quiet sanoid-manager 2>/dev/null; then
            log_info "Servizio sanoid-manager attualmente in esecuzione"
        fi
        
        if ! confirm "Vuoi aggiornare l'installazione esistente?"; then
            log_info "Installazione annullata"
            exit 0
        fi
        
        UPGRADE_MODE=true
    else
        UPGRADE_MODE=false
    fi
}

# ============== INSTALLAZIONE DIPENDENZE ==============

install_system_dependencies() {
    log_step "Installazione dipendenze di sistema"
    
    local packages=(
        python3
        python3-pip
        python3-venv
        python3-dev
        git
        curl
        wget
        # Strumenti per syncoid
        mbuffer
        pv
        # Compressione per syncoid
        lz4
        lzop
        pigz
        zstd
        gzip
        xz-utils
        # SSH + replica file NAS
        openssh-client
        rsync
        sshpass
        cifs-utils
        smbclient
        rclone
        # Build
        build-essential
        libffi-dev
        libssl-dev
    )
    
    log_info "Aggiornamento repository..."
    apt-get update -qq
    
    log_info "Installazione pacchetti..."
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${packages[@]}" 2>/dev/null
    
    log_success "Dipendenze di sistema installate"
}

install_sanoid() {
    log_step "Verifica/Installazione Sanoid"
    
    if command -v sanoid &> /dev/null; then
        SANOID_VERSION=$(sanoid --version 2>&1 | head -1 || echo "installato")
        log_success "Sanoid già installato: $SANOID_VERSION"
        return 0
    fi
    
    log_info "Installazione Sanoid da repository..."
    
    # Installa dipendenze Perl
    apt-get install -y -qq \
        debhelper \
        libcapture-tiny-perl \
        libconfig-inifiles-perl \
        2>/dev/null
    
    # Clona repository
    cd /tmp
    rm -rf sanoid 2>/dev/null || true
    
    log_info "Download Sanoid..."
    git clone --quiet https://github.com/jimsalterjrs/sanoid.git
    cd sanoid
    
    # Checkout ultima release stabile
    LATEST_TAG=$(git describe --tags $(git rev-list --tags --max-count=1) 2>/dev/null || echo "master")
    git checkout "$LATEST_TAG" --quiet 2>/dev/null || true
    log_info "Versione: $LATEST_TAG"
    
    # Prova build pacchetto Debian
    if [[ -d "packages/debian" ]]; then
        ln -sf packages/debian . 2>/dev/null || true
        
        if dpkg-buildpackage -uc -us -b 2>/dev/null; then
            apt-get install -y ../sanoid_*.deb 2>/dev/null || {
                log_warning "Installazione pacchetto fallita, uso metodo manuale"
                _install_sanoid_manual
            }
        else
            log_warning "Build pacchetto fallito, uso metodo manuale"
            _install_sanoid_manual
        fi
    else
        _install_sanoid_manual
    fi
    
    # Configura directory e file
    mkdir -p /etc/sanoid
    
    if [[ ! -f /etc/sanoid/sanoid.defaults.conf ]]; then
        if [[ -f /usr/share/sanoid/sanoid.defaults.conf ]]; then
            cp /usr/share/sanoid/sanoid.defaults.conf /etc/sanoid/
        elif [[ -f sanoid.defaults.conf ]]; then
            cp sanoid.defaults.conf /etc/sanoid/
        fi
    fi
    
    if [[ ! -f /etc/sanoid/sanoid.conf ]]; then
        cat > /etc/sanoid/sanoid.conf << 'SANOID_CONF'
# Sanoid configuration
# Managed by Sanoid Manager
# Configure via web interface: http://localhost:8420

# Default templates are defined in sanoid.defaults.conf
# Add your dataset configurations below or use the web UI
SANOID_CONF
    fi
    
    # Abilita timer systemd se disponibile
    if [[ -f /lib/systemd/system/sanoid.timer ]] || [[ -f /etc/systemd/system/sanoid.timer ]]; then
        systemctl daemon-reload
        systemctl enable sanoid.timer 2>/dev/null || true
        systemctl start sanoid.timer 2>/dev/null || true
        log_info "Timer Sanoid abilitato"
    fi
    
    # Cleanup
    cd /
    rm -rf /tmp/sanoid /tmp/sanoid_*.deb /tmp/sanoid_*.buildinfo /tmp/sanoid_*.changes 2>/dev/null || true
    
    log_success "Sanoid installato"
}

_install_sanoid_manual() {
    log_info "Installazione manuale Sanoid..."
    
    mkdir -p /usr/local/sbin
    cp sanoid syncoid findoid /usr/local/sbin/ 2>/dev/null || cp sanoid syncoid /usr/local/sbin/
    chmod +x /usr/local/sbin/sanoid /usr/local/sbin/syncoid
    [[ -f /usr/local/sbin/findoid ]] && chmod +x /usr/local/sbin/findoid
    
    mkdir -p /etc/sanoid
    [[ -f sanoid.defaults.conf ]] && cp sanoid.defaults.conf /etc/sanoid/
    
    # Crea servizio systemd
    cat > /etc/systemd/system/sanoid.service << 'SYSTEMD_SERVICE'
[Unit]
Description=Sanoid ZFS snapshot service
Requires=zfs.target
After=zfs.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/sanoid --cron
SYSTEMD_SERVICE

    cat > /etc/systemd/system/sanoid.timer << 'SYSTEMD_TIMER'
[Unit]
Description=Run Sanoid every 15 minutes

[Timer]
OnCalendar=*:0/15
Persistent=true

[Install]
WantedBy=timers.target
SYSTEMD_TIMER

    systemctl daemon-reload
}

# ============== INSTALLAZIONE APPLICAZIONE ==============

create_directories() {
    log_step "Creazione directory"
    
    mkdir -p "$INSTALL_DIR"
    mkdir -p "$DATA_DIR"
    mkdir -p "$LOG_DIR"
    mkdir -p "$CONFIG_DIR"
    
    chmod 750 "$DATA_DIR"
    chmod 750 "$LOG_DIR"
    chmod 750 "$CONFIG_DIR"
    
    log_success "Directory create"
}

create_virtual_environment() {
    log_step "Configurazione ambiente Python"
    
    if [[ "$UPGRADE_MODE" == true ]] && [[ -d "$INSTALL_DIR/venv" ]]; then
        log_info "Aggiornamento virtual environment esistente..."
    else
        log_info "Creazione virtual environment..."
        python3 -m venv "$INSTALL_DIR/venv"
    fi
    
    source "$INSTALL_DIR/venv/bin/activate"
    
    log_info "Aggiornamento pip..."
    pip install --upgrade pip --quiet
    
    log_success "Virtual environment pronto"
}

install_python_dependencies() {
    log_step "Installazione dipendenze Python"
    
    source "$INSTALL_DIR/venv/bin/activate"
    
    # Usa requirements.txt se disponibile
    if [[ -f "$SCRIPT_DIR/backend/requirements.txt" ]]; then
        log_info "Installazione da requirements.txt..."
        pip install -r "$SCRIPT_DIR/backend/requirements.txt" --quiet 2>/dev/null || \
            pip install -r "$SCRIPT_DIR/backend/requirements.txt"
    else
        # Fallback: lista dipendenze essenziali
        log_info "requirements.txt non trovato, installazione dipendenze essenziali..."
        local deps=(
            "fastapi>=0.104.0"
            "uvicorn[standard]>=0.24.0"
            "python-multipart>=0.0.6"
            "sqlalchemy>=2.0.0"
            "aiosqlite>=0.19.0"
            "paramiko>=3.3.0"
            "croniter>=2.0.0"
            "pydantic>=2.5.0"
            "pydantic[email]>=2.5.0"
            "python-dotenv>=1.0.0"
            "python-jose[cryptography]>=3.3.0"
            "bcrypt>=4.0.0"
            "aiohttp>=3.9.0"
            "aiosmtplib>=3.0.0"
            "httpx>=0.25.0"
            "cryptography>=41.0.0"
        )
        
        for dep in "${deps[@]}"; do
            pip install "$dep" --quiet 2>/dev/null || pip install "$dep" || true
        done
    fi
    
    deactivate
    log_success "Dipendenze Python installate"
}

copy_application_files() {
    log_step "Copia file applicazione"
    
    # Usa la directory determinata all'avvio dello script
    # Se non trova backend, prova con ORIGINAL_PWD (directory da cui è stato lanciato)
    if [[ ! -d "$SCRIPT_DIR/backend" ]]; then
        if [[ -d "$ORIGINAL_PWD/backend" ]]; then
            SCRIPT_DIR="$ORIGINAL_PWD"
        fi
    fi
    
    log_info "Directory sorgente: $SCRIPT_DIR"
    
    # Backup configurazione esistente se upgrade
    if [[ "$UPGRADE_MODE" == true ]]; then
        if [[ -f "$DATA_DIR/dapx.db" ]]; then
            cp "$DATA_DIR/dapx.db" "$DATA_DIR/dapx.db.backup-$(date +%Y%m%d%H%M%S)"
            log_info "Database backuppato"
        fi
    fi
    
    # Copia backend
    if [[ -d "$SCRIPT_DIR/backend" ]]; then
        log_info "Copia backend..."

        # Migrazione layout legacy ⇒ backend/ (introdotta in v3.17.4).
        # Le installazioni create prima della v3.17.4 avevano il
        # backend spalmato direttamente in $INSTALL_DIR (niente
        # cartella backend/). Su upgrade quei file devono essere
        # spostati in un backup, altrimenti convivono con la nuova
        # cartella backend/ e Python sceglie i file legacy a causa
        # del WorkingDirectory radice (vedi v3.17.4 fix).
        if [[ "$UPGRADE_MODE" == true ]] && [[ -f "$INSTALL_DIR/main.py" ]] && [[ -d "$INSTALL_DIR/routers" ]]; then
            local legacy_bak="$INSTALL_DIR/_legacy_backup_$(date +%Y%m%d%H%M%S)"
            log_warning "Layout legacy rilevato (main.py/routers/services in $INSTALL_DIR)"
            log_info "Sposto i file legacy in $legacy_bak per migrare al nuovo layout backend/"
            mkdir -p "$legacy_bak"
            for legacy_item in main.py database.py update_db_schema.py routers services; do
                if [[ -e "$INSTALL_DIR/$legacy_item" ]]; then
                    mv "$INSTALL_DIR/$legacy_item" "$legacy_bak/" 2>/dev/null || true
                fi
            done
            log_success "Layout legacy spostato (puoi rimuovere $legacy_bak dopo aver verificato)"
        fi

        # Layout deterministico: backend/ è una sottodirectory di
        # $INSTALL_DIR. Il systemd unit punta WorkingDirectory a
        # $INSTALL_DIR/backend (vedi sotto).
        mkdir -p "$INSTALL_DIR/backend"
        cp -r "$SCRIPT_DIR/backend/"* "$INSTALL_DIR/backend/"

        # Pulisci eventuali __pycache__ stale.
        find "$INSTALL_DIR/backend" -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true

        log_success "Backend copiato in $INSTALL_DIR/backend/"
    else
        log_error "Directory backend non trovata in $SCRIPT_DIR"
        log_error "Assicurati di eseguire lo script dalla directory del pacchetto estratto"
        log_info "Contenuto directory corrente:"
        ls -la "$SCRIPT_DIR" 2>/dev/null || ls -la "$(pwd)"
        exit 1
    fi
    
    # Copia frontend
    if [[ -d "$SCRIPT_DIR/frontend/dist" ]]; then
        log_info "Copia frontend pre-compilato..."
        FRONTEND_SRC=$(realpath "$SCRIPT_DIR/frontend/dist" 2>/dev/null || echo "$SCRIPT_DIR/frontend/dist")
        FRONTEND_DST=$(realpath "$INSTALL_DIR/frontend/dist" 2>/dev/null || echo "$INSTALL_DIR/frontend/dist")
        if [[ "$FRONTEND_SRC" == "$FRONTEND_DST" ]]; then
            log_success "Frontend pre-compilato già in $INSTALL_DIR/frontend/dist (nessuna copia necessaria)"
        else
            mkdir -p "$INSTALL_DIR/frontend/dist"
            cp -r "$SCRIPT_DIR/frontend/dist/"* "$INSTALL_DIR/frontend/dist/"
            log_success "Frontend copiato"
        fi
    elif [[ -d "$SCRIPT_DIR/frontend" ]] && [[ -f "$SCRIPT_DIR/frontend/package.json" ]]; then
        log_info "Frontend non compilato, avvio build..."
        build_frontend
    else
        log_warning "Directory frontend non trovata, l'interfaccia web potrebbe non funzionare"
    fi
    
    # Imposta permessi
    chown -R "$SERVICE_USER:$SERVICE_USER" "$INSTALL_DIR"
    chmod +x "$INSTALL_DIR/backend/main.py" 2>/dev/null || true
}

build_frontend() {
    log_step "Build Frontend"
    
    # Verifica/Installa Node.js
    if ! command -v node &> /dev/null; then
        log_info "Node.js non trovato, installazione..."
        
        # Installa Node.js via NodeSource
        curl -fsSL https://deb.nodesource.com/setup_20.x | bash - > /dev/null 2>&1
        apt-get install -y nodejs > /dev/null 2>&1
        
        if ! command -v node &> /dev/null; then
            log_error "Impossibile installare Node.js"
            log_warning "Il frontend non sarà disponibile"
            return 1
        fi
    fi
    
    NODE_VERSION=$(node --version)
    log_info "Node.js: $NODE_VERSION"
    
    # Build frontend
    cd "$SCRIPT_DIR/frontend"
    
    log_info "Installazione dipendenze npm..."
    npm install --silent 2>/dev/null || npm install
    
    log_info "Compilazione frontend (Vue + Vite)..."
    npm run build || {
        log_error "Build frontend fallita"
        return 1
    }
    
    # Copia dist solo se necessario (non copiare se siamo già nella directory di installazione)
    if [[ -d "dist" ]]; then
        # Verifica se siamo già nella directory di installazione
        FRONTEND_REALPATH=$(realpath "$SCRIPT_DIR/frontend/dist" 2>/dev/null || echo "$SCRIPT_DIR/frontend/dist")
        INSTALL_FRONTEND_PATH=$(realpath "$INSTALL_DIR/frontend/dist" 2>/dev/null || echo "$INSTALL_DIR/frontend/dist")
        
        if [[ "$FRONTEND_REALPATH" == "$INSTALL_FRONTEND_PATH" ]]; then
            log_success "Frontend compilato (già nella directory di installazione)"
        else
            mkdir -p "$INSTALL_DIR/frontend/dist"
            cp -r dist/* "$INSTALL_DIR/frontend/dist/"
            log_success "Frontend compilato e copiato"
        fi
    else
        log_error "Directory dist non creata dopo la build"
        return 1
    fi
    
    cd - > /dev/null
}

generate_secret_key() {
    log_step "Generazione chiave segreta"
    
    SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
    
    # Salva in file di configurazione
    cat > "$CONFIG_DIR/dapx-unified.env" << ENV_FILE
# DAPX Unified Configuration
# Generated: $(date)

# Secret key for JWT tokens (DO NOT SHARE!)
DAPX_SECRET_KEY=$SECRET_KEY

# Database path
DAPX_DB=$DATA_DIR/dapx.db

# Log directory (allineato a systemd StandardOutput in install.sh)
DAPX_LOG_DIR=$LOG_DIR

# Web server port
DAPX_PORT=$SERVICE_PORT

# HTTPS abilitato (certificati in $DATA_DIR/certs)
DAPX_SSL=$ENABLE_SSL

# Token expiration (minutes)
SANOID_MANAGER_TOKEN_EXPIRE=480

# CORS origins (comma-separated, empty for same-origin only)
SANOID_MANAGER_CORS_ORIGINS=

# Log level
# Log level
SANOID_MANAGER_LOG_LEVEL=INFO

# Operation Mode
DAPX_MODE=$INSTALL_MODE

# Indirizzo di ascolto (default 0.0.0.0) e reti ammesse. Vuoto = solo reti
# private, loopback e VPN; elenco "192.168.50.0/24,203.0.113.7"; "*" = tutte.
#DAPX_HOST=0.0.0.0
#DAPX_ALLOWED_NETS=
ENV_FILE

    chmod 600 "$CONFIG_DIR/dapx-unified.env"
    log_success "Chiave segreta generata e salvata"
}

# ============== CONFIGURAZIONE SERVIZIO ==============

setup_https_default() {
    # Solo su fresh install (ENABLE_SSL impostato in do_install): genera un
    # certificato self-signed (validità SSL_CERT_DAYS) e abilita HTTPS su 443.
    # In caso di errore, fallback trasparente a HTTP sulla porta legacy 8420.
    [[ "$ENABLE_SSL" == true ]] || return 0
    log_step "Configurazione HTTPS di default (self-signed, ${SSL_CERT_DAYS} giorni)"

    local certs_dir="$DATA_DIR/certs"
    mkdir -p "$certs_dir"
    local host_ip host_fqdn
    host_ip=$(hostname -I 2>/dev/null | awk '{print $1}')
    host_fqdn=$(hostname -f 2>/dev/null || hostname 2>/dev/null || echo "dapx-unified")

    if "$INSTALL_DIR/venv/bin/python3" "$INSTALL_DIR/backend/scripts/generate_cert.py" \
            --hostname "$host_fqdn" ${host_ip:+--ip "$host_ip"} \
            --days "$SSL_CERT_DAYS" --output "$certs_dir" >/dev/null 2>&1 \
        && [[ -f "$certs_dir/server.crt" ]] && [[ -f "$certs_dir/server.key" ]]; then
        chmod 600 "$certs_dir/server.key" 2>/dev/null || true
        # Config persistente letta da dapx_systemd/update.sh (sopravvive agli update)
        cat > "$DATA_DIR/server_config.json" << SRVCFG
{
  "port": 443,
  "ssl_enabled": true
}
SRVCFG
        log_success "Certificato self-signed generato (validità ${SSL_CERT_DAYS} giorni); HTTPS su 443"
    else
        log_warning "Generazione certificato fallita: fallback a HTTP sulla porta 8420"
        SERVICE_PORT=8420
        ENABLE_SSL=false
    fi
}

create_systemd_service() {
    log_step "Configurazione servizio systemd"

    local exec_ssl=""
    if [[ "$ENABLE_SSL" == true ]] && [[ -f "$DATA_DIR/certs/server.crt" ]] && [[ -f "$DATA_DIR/certs/server.key" ]]; then
        exec_ssl=" --ssl-keyfile $DATA_DIR/certs/server.key --ssl-certfile $DATA_DIR/certs/server.crt"
    fi

    cat > /etc/systemd/system/dapx-unified.service << SYSTEMD_UNIT
[Unit]
Description=DAPX Unified Replication Manager
Documentation=https://github.com/grandir66/DA-PXREPL
After=network.target network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$SERVICE_USER
Group=$SERVICE_USER
WorkingDirectory=$INSTALL_DIR/backend

# Environment
EnvironmentFile=-$CONFIG_DIR/dapx-unified.env
Environment="PATH=$INSTALL_DIR/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

# Execution
ExecStart=$INSTALL_DIR/venv/bin/uvicorn main:app --host ${DAPX_HOST:-0.0.0.0} --port $SERVICE_PORT --workers 1$exec_ssl
ExecReload=/bin/kill -HUP \$MAINPID

# Restart policy
Restart=always
RestartSec=10
TimeoutStartSec=30
TimeoutStopSec=30

# Logging
StandardOutput=journal
StandardError=journal

# Security (relaxed for SSH operations)
NoNewPrivileges=false
ProtectSystem=false
PrivateTmp=true
ProtectHome=false

# Resource limits
LimitNOFILE=65535
LimitNPROC=4096

[Install]
WantedBy=multi-user.target
SYSTEMD_UNIT

    # Logrotate
    cat > /etc/logrotate.d/dapx-unified << LOGROTATE_CONF
$LOG_DIR/*.log {
    daily
    missingok
    rotate 14
    compress
    delaycompress
    notifempty
    copytruncate
    create 640 $SERVICE_USER $SERVICE_USER
}
LOGROTATE_CONF

    systemctl daemon-reload
    log_success "Servizio systemd configurato"
}

configure_firewall() {
    log_step "Configurazione firewall"
    
    # UFW: la porta non si apre piu' da soli (25/11/2026: su un Proxmox con IP
    # pubblico l'app rispondeva a chiunque). Si dice solo come farlo.
    if command -v ufw &> /dev/null && ufw status | grep -q "active"; then
        log_info "UFW attivo: per aprire la porta solo alla rete di gestione: ufw allow from <rete> to any port $SERVICE_PORT proto tcp"
    fi

    # Avviso se la macchina ha un indirizzo pubblico
    if command -v ip &> /dev/null; then
        local pubblici
        pubblici=$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 \
            | grep -Ev '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|169\.254\.|100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.)' | tr '\n' ' ')
        if [[ -n "${pubblici// /}" ]]; then
            log_warning "Questa macchina ha indirizzi pubblici: $pubblici"
            log_warning "L'app accetta solo reti private (DAPX_ALLOWED_NETS in $CONFIG_DIR/dapx-unified.env); chiudere comunque la porta $SERVICE_PORT col firewall e valutare DAPX_HOST."
        fi
    fi

    # iptables (solo se non c'è già la regola)
    if command -v iptables &> /dev/null; then
        if ! iptables -C INPUT -p tcp --dport $SERVICE_PORT -j ACCEPT 2>/dev/null; then
            # Non aggiungiamo automaticamente, solo info
            log_info "Per aprire la porta manualmente: iptables -I INPUT -p tcp --dport $SERVICE_PORT -j ACCEPT"
        fi
    fi
    
    # Proxmox firewall
    if [[ "$IS_PROXMOX" == true ]] && [[ -d /etc/pve/firewall ]]; then
        log_info "Per Proxmox firewall, aggiungi la porta $SERVICE_PORT nelle regole del datacenter"
    fi
    
    log_success "Configurazione firewall completata"
}

# ============== CONFIGURAZIONE SSH ==============

setup_ssh_keys() {
    log_step "Configurazione chiavi SSH"
    
    SSH_DIR="/root/.ssh"
    SSH_KEY_PATH="$SSH_DIR/id_rsa"
    SSH_KEY_NAME="sanoid-manager@$(hostname -s)"
    
    mkdir -p "$SSH_DIR"
    chmod 700 "$SSH_DIR"
    
    if [[ ! -f "$SSH_KEY_PATH" ]]; then
        log_info "Generazione nuova chiave SSH..."
        ssh-keygen -t rsa -b 4096 -f "$SSH_KEY_PATH" -N "" -C "$SSH_KEY_NAME" -q
        log_success "Chiave SSH generata"
    else
        log_info "Chiave SSH esistente trovata"
    fi
    
    # Configura SSH client
    if [[ ! -f "$SSH_DIR/config" ]] || ! grep -q "StrictHostKeyChecking" "$SSH_DIR/config" 2>/dev/null; then
        cat >> "$SSH_DIR/config" << SSH_CONFIG

# Sanoid Manager SSH Configuration
Host *
    StrictHostKeyChecking accept-new
    ServerAliveInterval 60
    ServerAliveCountMax 3
    ConnectTimeout 10
SSH_CONFIG
        chmod 600 "$SSH_DIR/config"
    fi
    
    chmod 600 "$SSH_KEY_PATH"
    chmod 644 "$SSH_KEY_PATH.pub"
    
    log_success "Configurazione SSH completata"
}

# ============== AVVIO SERVIZIO ==============

migrate_database() {
    log_step "Migrazione database"
    
    local DB_FILE="$DATA_DIR/dapx.db"
    
    if [[ ! -f "$DB_FILE" ]]; then
        log_info "Database non esistente, verrà creato all'avvio"
        return 0
    fi
    
    log_info "Verifica e aggiornamento schema database..."
    
    # Lista delle migrazioni da applicare
    # Ogni migrazione controlla se la colonna esiste prima di aggiungerla
    
    # Migrazione: notification_config.smtp_to
    if ! sqlite3 "$DB_FILE" "PRAGMA table_info(notification_config);" | grep -q "smtp_to"; then
        log_info "Aggiunta colonna smtp_to..."
        sqlite3 "$DB_FILE" "ALTER TABLE notification_config ADD COLUMN smtp_to VARCHAR(500);" 2>/dev/null || true
    fi
    
    # Migrazione: notification_config.smtp_subject_prefix
    if ! sqlite3 "$DB_FILE" "PRAGMA table_info(notification_config);" | grep -q "smtp_subject_prefix"; then
        log_info "Aggiunta colonna smtp_subject_prefix..."
        sqlite3 "$DB_FILE" "ALTER TABLE notification_config ADD COLUMN smtp_subject_prefix VARCHAR(100) DEFAULT '[Sanoid Manager]';" 2>/dev/null || true
    fi
    
    # Migrazione: sync_jobs.dest_vm_id
    if ! sqlite3 "$DB_FILE" "PRAGMA table_info(sync_jobs);" | grep -q "dest_vm_id"; then
        log_info "Aggiunta colonna dest_vm_id..."
        sqlite3 "$DB_FILE" "ALTER TABLE sync_jobs ADD COLUMN dest_vm_id INTEGER;" 2>/dev/null || true
    fi
    
    # Migrazione: sync_jobs.vm_group_id
    if ! sqlite3 "$DB_FILE" "PRAGMA table_info(sync_jobs);" | grep -q "vm_group_id"; then
        log_info "Aggiunta colonna vm_group_id..."
        sqlite3 "$DB_FILE" "ALTER TABLE sync_jobs ADD COLUMN vm_group_id VARCHAR(50);" 2>/dev/null || true
    fi
    
    # Migrazione: sync_jobs.disk_name
    if ! sqlite3 "$DB_FILE" "PRAGMA table_info(sync_jobs);" | grep -q "disk_name"; then
        log_info "Aggiunta colonna disk_name..."
        sqlite3 "$DB_FILE" "ALTER TABLE sync_jobs ADD COLUMN disk_name VARCHAR(50);" 2>/dev/null || true
    fi
    
    # Migrazione: sync_jobs.source_storage
    if ! sqlite3 "$DB_FILE" "PRAGMA table_info(sync_jobs);" | grep -q "source_storage"; then
        log_info "Aggiunta colonna source_storage..."
        sqlite3 "$DB_FILE" "ALTER TABLE sync_jobs ADD COLUMN source_storage VARCHAR(100);" 2>/dev/null || true
    fi
    
    # Migrazione: sync_jobs.dest_storage
    if ! sqlite3 "$DB_FILE" "PRAGMA table_info(sync_jobs);" | grep -q "dest_storage"; then
        log_info "Aggiunta colonna dest_storage..."
        sqlite3 "$DB_FILE" "ALTER TABLE sync_jobs ADD COLUMN dest_storage VARCHAR(100);" 2>/dev/null || true
    fi
    
    log_success "Migrazione database completata"
}

start_service() {
    log_step "Avvio servizio"
    
    systemctl enable dapx-unified
    
    # Esegui migrazione database prima dell'avvio
    migrate_database
    
    if [[ "$UPGRADE_MODE" == true ]]; then
        log_info "Riavvio servizio..."
        systemctl restart dapx-unified
    else
        log_info "Avvio servizio..."
        systemctl start dapx-unified
    fi
    
    # Attendi avvio
    sleep 3
    
    # Verifica stato
    local retries=5
    while [[ $retries -gt 0 ]]; do
        if systemctl is-active --quiet dapx-unified; then
            log_success "Servizio avviato correttamente"
            return 0
        fi
        sleep 2
        ((retries--))
    done
    
    log_error "Errore avvio servizio"
    echo -e "Controlla i log con: ${YELLOW}journalctl -u dapx-unified -n 50${NC}"
    return 1
}

verify_installation() {
    log_step "Verifica installazione"
    
    # Test API health (scheme in base a SSL; -k per cert self-signed)
    sleep 2
    local _scheme="http" _curlk=""
    if [[ "$ENABLE_SSL" == true ]]; then _scheme="https"; _curlk="-k"; fi
    if curl -s $_curlk -o /dev/null -w "%{http_code}" "$_scheme://localhost:$SERVICE_PORT/api/health" | grep -q "200"; then
        log_success "API health check: OK"
    else
        log_warning "API health check: FAILED (il servizio potrebbe essere ancora in avvio)"
    fi
    
    # Verifica file
    [[ -f "$INSTALL_DIR/backend/main.py" ]] && log_success "Backend: OK" || log_warning "Backend: MISSING"
    [[ -f "$INSTALL_DIR/frontend/dist/index.html" ]] && log_success "Frontend: OK" || log_warning "Frontend: MISSING"
    [[ -f "$CONFIG_DIR/dapx-unified.env" ]] && log_success "Config: OK" || log_warning "Config: MISSING"
}

# ============== OUTPUT FINALE ==============

print_ssh_key() {
    echo ""
    echo -e "${YELLOW}══════════════════════════════════════════════════════════════${NC}"
    echo -e "${YELLOW}  IMPORTANTE: Chiave pubblica SSH per i nodi remoti${NC}"
    echo -e "${YELLOW}══════════════════════════════════════════════════════════════${NC}"
    echo ""
    cat "/root/.ssh/id_rsa.pub"
    echo ""
    echo -e "${CYAN}Copia questa chiave su ogni nodo Proxmox da gestire:${NC}"
    echo ""
    echo -e "  ${GREEN}ssh-copy-id -i /root/.ssh/id_rsa.pub root@<IP-NODO>${NC}"
    echo ""
}

print_completion() {
    local LOCAL_IP=$(hostname -I 2>/dev/null | awk '{print $1}' || echo "localhost")
    
    echo ""
    echo -e "${GREEN}"
    cat << 'EOF'
    ╔═══════════════════════════════════════════════════════════════╗
    ║                                                               ║
    ║         ✓ INSTALLAZIONE COMPLETATA CON SUCCESSO!              ║
    ║                                                               ║
    ╚═══════════════════════════════════════════════════════════════╝
EOF
    echo -e "${NC}"
    
    local _scheme="http" _hostport="${LOCAL_IP}:${SERVICE_PORT}" _lh="localhost:${SERVICE_PORT}"
    [[ "$ENABLE_SSL" == true ]] && _scheme="https"
    if [[ "$SERVICE_PORT" == "443" ]]; then _hostport="${LOCAL_IP}"; _lh="localhost"; fi

    echo -e "${BOLD}Accedi all'interfaccia web:${NC}"
    echo ""
    echo -e "    ${GREEN}➜${NC}  ${_scheme}://${_hostport}"
    echo -e "    ${GREEN}➜${NC}  ${_scheme}://${_lh}"
    if [[ "$ENABLE_SSL" == true ]]; then
        echo -e "    ${YELLOW}(certificato self-signed: il browser mostrerà un avviso, è normale)${NC}"
    fi
    echo ""
    
    echo -e "${BOLD}Primo accesso:${NC}"
    echo ""
    echo -e "    1. Apri il browser all'indirizzo sopra"
    echo -e "    2. Crea l'account amministratore nel wizard di setup"
    echo -e "    3. Configura l'autenticazione (Proxmox o locale)"
    echo -e "    4. Aggiungi i nodi Proxmox usando la chiave SSH mostrata sopra"
    echo ""
    
    echo -e "${BOLD}Comandi utili:${NC}"
    echo ""
    echo -e "    Stato servizio:     ${CYAN}systemctl status dapx-unified${NC}"
    echo -e "    Riavvia servizio:   ${CYAN}systemctl restart dapx-unified${NC}"
    echo -e "    Visualizza log:     ${CYAN}journalctl -u dapx-unified -f${NC}"
    echo -e "    Log applicazione:   ${CYAN}tail -f $LOG_DIR/dapx-unified.log${NC}"
    echo ""
    
    echo -e "${BOLD}Directory:${NC}"
    echo ""
    echo -e "    Applicazione:   $INSTALL_DIR"
    echo -e "    Configurazione: $CONFIG_DIR"
    echo -e "    Database:       $DATA_DIR/dapx.db"
    echo -e "    Log:            $LOG_DIR"
    echo ""
    
    echo -e "${BOLD}Documentazione API:${NC}"
    echo ""
    echo -e "    Swagger UI:     ${_scheme}://${_hostport}/docs"
    echo -e "    Health Check:   ${_scheme}://${_hostport}/api/health"
    echo ""
    
    echo -e "${BOLD}Porta:${NC} ${GREEN}$SERVICE_PORT${NC}"
    echo ""
}

# ============== DISINSTALLAZIONE ==============

uninstall() {
    print_banner
    log_step "Disinstallazione Sanoid Manager"
    
    # Stop servizio
    if systemctl is-active --quiet sanoid-manager 2>/dev/null; then
        log_info "Arresto servizio..."
        systemctl stop sanoid-manager
    fi
    
    # Disabilita servizio
    systemctl disable sanoid-manager 2>/dev/null || true
    
    # Rimuovi file systemd
    rm -f /etc/systemd/system/sanoid-manager.service
    rm -f /etc/logrotate.d/sanoid-manager
    systemctl daemon-reload
    
    log_success "Servizio rimosso"
    
    # Chiedi conferma per dati
    echo ""
    if confirm "Eliminare i dati (database, configurazione)?"; then
        rm -rf "$DATA_DIR"
        rm -rf "$CONFIG_DIR"
        log_success "Dati eliminati"
    else
        log_info "Dati mantenuti in $DATA_DIR e $CONFIG_DIR"
    fi
    
    # Chiedi conferma per applicazione
    if confirm "Eliminare l'applicazione ($INSTALL_DIR)?"; then
        rm -rf "$INSTALL_DIR"
        log_success "Applicazione eliminata"
    else
        log_info "Applicazione mantenuta in $INSTALL_DIR"
    fi
    
    # Log directory
    if confirm "Eliminare i log ($LOG_DIR)?"; then
        rm -rf "$LOG_DIR"
        log_success "Log eliminati"
    fi
    
    echo ""
    log_success "Disinstallazione completata"
    echo ""
    echo -e "${CYAN}Nota: Sanoid/Syncoid NON sono stati rimossi.${NC}"
    echo -e "Per rimuoverli: ${YELLOW}apt remove sanoid${NC}"
}

# ============== FUNZIONI GITHUB ==============

download_from_github() {
    local version="${1:-latest}"
    local temp_dir="/tmp/sanoid-manager-download"
    
    rm -rf "$temp_dir"
    mkdir -p "$temp_dir"
    
    if [[ "$version" == "latest" ]]; then
        log_info "Recupero ultima versione da GitHub..."
        local api_url="https://api.github.com/repos/${GITHUB_REPO}/releases/latest"
        version=$(curl -s "$api_url" | grep -oP '"tag_name": "\K[^"]+' | sed 's/^v//' || echo "")
        
        if [[ -z "$version" ]]; then
            log_error "Impossibile ottenere l'ultima versione da GitHub"
            return 1
        fi
        log_info "Ultima versione: $version"
    fi
    
    local download_url="https://github.com/${GITHUB_REPO}/releases/download/v${version}/sanoid-manager-${version}.tar.gz"
    local archive="$temp_dir/sanoid-manager-${version}.tar.gz"
    
    log_info "Download da: $download_url"
    
    if ! curl -L -o "$archive" "$download_url" 2>/dev/null; then
        # Prova senza 'v' prefix
        download_url="https://github.com/${GITHUB_REPO}/releases/download/${version}/sanoid-manager-${version}.tar.gz"
        if ! curl -L -o "$archive" "$download_url" 2>/dev/null; then
            log_error "Download fallito"
            return 1
        fi
    fi
    
    log_info "Estrazione archivio..."
    tar -xzf "$archive" -C "$temp_dir"
    
    # Trova la directory estratta
    local extracted=$(find "$temp_dir" -maxdepth 1 -type d -name "sanoid-manager*" | head -1)
    if [[ -z "$extracted" ]]; then
        extracted="$temp_dir"
    fi
    
    # Aggiorna SCRIPT_DIR per puntare ai file scaricati
    SCRIPT_DIR="$extracted"
    
    log_success "Download completato"
    return 0
}

install_from_github() {
    local version="${1:-latest}"
    
    echo ""
    log_info "Installazione da GitHub..."
    
    if ! download_from_github "$version"; then
        exit 1
    fi
    
    # Continua con installazione normale
    do_install
}

show_install_menu() {
    echo ""
    echo -e "${CYAN}Scegli modalità di installazione:${NC}"
    echo ""
    echo "  1) Installa da file locali (questa directory)"
    echo "  2) Installa da GitHub (ultima versione)"
    echo "  3) Installa da GitHub (versione specifica)"
    echo "  4) Aggiorna installazione esistente"
    echo "  5) Disinstalla"
    echo "  6) Esci"
    echo ""
    read -p "Seleziona [1-6]: " choice
    
    case $choice in
        1)
            do_install
            ;;
        2)
            install_from_github "latest"
            ;;
        3)
            read -p "Versione (es: 3.0.0): " ver
            install_from_github "$ver"
            ;;
        4)
            update_existing
            ;;
        5)
            uninstall
            ;;
        6)
            exit 0
            ;;
        *)
            log_error "Opzione non valida"
            show_install_menu
            ;;
    esac
}

update_existing() {
    if [[ ! -d "$INSTALL_DIR" ]]; then
        log_error "Sanoid Manager non installato"
        show_install_menu
        return
    fi
    
    echo ""
    log_info "Aggiornamento installazione esistente..."
    
    # Usa lo script update.sh se disponibile
    if [[ -f "$INSTALL_DIR/update.sh" ]]; then
        bash "$INSTALL_DIR/update.sh"
    else
        # Fallback: reinstalla da GitHub
        install_from_github "latest"
    fi
}

reset_state_if_requested() {
    if [[ "$RESET_MODE" != true ]]; then
        return 0
    fi
    log_step "Reset richiesto: pulizia stato applicativo"
    systemctl stop dapx-unified 2>/dev/null || true
    rm -f  "$DATA_DIR/dapx.db" "$DATA_DIR/dapx.db-wal" "$DATA_DIR/dapx.db-shm"
    rm -f  "$CONFIG_DIR/dapx-unified.env"
    # Backup + rimozione della keypair del service user, così l'install
    # ne genera una pulita (le voci stale lato remote vengono ripulite al
    # prossimo run del job tramite il marker "# dapx-executor:<host>").
    local home_dir
    home_dir=$(getent passwd "$SERVICE_USER" | cut -d: -f6)
    if [[ -n "$home_dir" ]] && [[ -d "$home_dir/.ssh" ]]; then
        local stamp
        stamp=$(date +%Y%m%d%H%M%S)
        for f in id_rsa id_rsa.pub id_ed25519 id_ed25519.pub; do
            if [[ -f "$home_dir/.ssh/$f" ]]; then
                mv "$home_dir/.ssh/$f" "$home_dir/.ssh/$f.bak-$stamp"
            fi
        done
        log_info "Keypair SSH precedente spostata in $home_dir/.ssh/*.bak-$stamp"
    fi
    log_success "Stato resettato (DB, secret e keypair SSH). L'install partirà dal Setup iniziale."
}

do_install() {
    check_existing_installation
    # HTTPS su 443 di default SOLO su installazione realmente nuova: nessun unit
    # systemd, nessuno stato (server_config.json / DB) preesistente. Robusto anche
    # con deploy_lxc che pre-popola INSTALL_DIR. Gli upgrade reali (unit+DB presenti,
    # es. installazioni cliente su 8420) restano INVARIATI.
    if [[ ! -f /etc/systemd/system/dapx-unified.service ]] \
        && [[ ! -f "$DATA_DIR/server_config.json" ]] \
        && [[ ! -f "$DATA_DIR/dapx.db" ]]; then
        SERVICE_PORT=443
        ENABLE_SSL=true
        log_info "Installazione nuova: default HTTPS su 443 con certificato self-signed (${SSL_CERT_DAYS} giorni)"
    fi
    select_mode
    
    echo ""
    if ! confirm "Procedere con l'installazione di Sanoid Manager v$VERSION?"; then
        log_info "Installazione annullata"
        exit 0
    fi
    
    echo ""
    log_info "Inizio installazione..."
    echo ""
    
    # Installazione
    install_system_dependencies
    
    if ! check_python; then
        log_error "Python >= $PYTHON_MIN_VERSION richiesto"
        exit 1
    fi
    
    install_sanoid
    reset_state_if_requested
    create_directories
    create_virtual_environment
    install_python_dependencies
    copy_application_files
    generate_secret_key
    setup_https_default
    create_systemd_service
    configure_firewall
    setup_ssh_keys
    start_service
    verify_installation
    
    # Output finale
    print_ssh_key
    print_completion
}

# ============== FUNZIONE PRINCIPALE ==============

main() {
    print_banner
    
    check_root
    check_os
    check_zfs
    
    # Gestione parametri da riga di comando
    case "${1:-}" in
        --github)
            install_from_github "${2:-latest}"
            exit 0
            ;;
        --update)
            update_existing
            exit 0
            ;;
        --uninstall)
            uninstall
            exit 0
            ;;
        --local)
            do_install
            exit 0
            ;;
        --reset)
            RESET_MODE=true
            shift
            # --reset è un modificatore: senza altri arg = install --local
            if [[ $# -eq 0 ]]; then
                do_install
                exit 0
            fi
            RESET_MODE=true exec "$0" "$@"
            ;;
        --help|-h)
            echo "Uso: $0 [OPZIONE]"
            echo ""
            echo "Opzioni:"
            echo "  --local           Installa da file locali"
            echo "  --github [VER]    Installa da GitHub (default: latest)"
            echo "  --update          Aggiorna installazione esistente"
            echo "  --reset           Cancella DB e secret prima di installare"
            echo "                    (forza il Setup iniziale al primo avvio)"
            echo "  --uninstall       Disinstalla"
            echo "  --help            Mostra questo help"
            echo ""
            echo "Senza opzioni: mostra menu interattivo"
            exit 0
            ;;
        "")
            show_install_menu
            ;;
        *)
            log_error "Opzione sconosciuta: $1"
            echo "Usa --help per vedere le opzioni disponibili"
            exit 1
            ;;
    esac
}

print_completion_message_old() {
    # Vecchia funzione, mantenuta per compatibilità
    print_ssh_key
    print_completion
}

# ============== HELP ==============

show_help() {
    echo "Sanoid Manager Installer v$VERSION"
    echo ""
    echo "Uso: $0 [COMANDO]"
    echo ""
    echo "Comandi:"
    echo "  (nessuno)       Installa o aggiorna Sanoid Manager"
    echo "  --uninstall     Disinstalla Sanoid Manager"
    echo "  --status        Mostra stato del servizio"
    echo "  --version       Mostra versione"
    echo "  --help, -h      Mostra questo messaggio"
    echo ""
    echo "Esempi:"
    echo "  $0              # Installa Sanoid Manager"
    echo "  $0 --uninstall  # Disinstalla"
    echo "  $0 --status     # Verifica stato"
    echo ""
}

show_status() {
    print_banner
    
    echo -e "${BOLD}Stato Sanoid Manager:${NC}"
    echo ""
    
    if systemctl is-active --quiet sanoid-manager 2>/dev/null; then
        echo -e "  Servizio:    ${GREEN}● Attivo${NC}"
    else
        echo -e "  Servizio:    ${RED}○ Non attivo${NC}"
    fi
    
    if systemctl is-enabled --quiet sanoid-manager 2>/dev/null; then
        echo -e "  Autostart:   ${GREEN}● Abilitato${NC}"
    else
        echo -e "  Autostart:   ${YELLOW}○ Disabilitato${NC}"
    fi
    
    echo ""
    echo -e "${BOLD}Informazioni:${NC}"
    echo ""
    
    [[ -f "$INSTALL_DIR/backend/main.py" ]] && echo -e "  Installazione: ${GREEN}$INSTALL_DIR${NC}" || echo -e "  Installazione: ${RED}Non trovata${NC}"
    [[ -f "$DATA_DIR/sanoid-manager.db" ]] && echo -e "  Database:      ${GREEN}Presente${NC}" || echo -e "  Database:      ${YELLOW}Non inizializzato${NC}"
    
    echo ""
    
    if systemctl is-active --quiet sanoid-manager 2>/dev/null; then
        echo -e "${BOLD}Health Check:${NC}"
        echo ""
        curl -s "http://localhost:$SERVICE_PORT/api/health" 2>/dev/null | python3 -m json.tool 2>/dev/null || echo "  Non disponibile"
        echo ""
    fi
}

# ============== ENTRY POINT ==============

case "${1:-}" in
    --uninstall)
        check_root
        uninstall
        ;;
    --status)
        show_status
        ;;
    --version|-v)
        echo "Sanoid Manager Installer v$VERSION"
        ;;
    --help|-h)
        show_help
        ;;
    *)
        main
        ;;
esac

