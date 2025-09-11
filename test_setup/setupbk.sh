#!/bin/bash

# =============================
# Script de configuración completa para sistema de cámaras AXIS
# Raspberry Pi con Ubuntu - Instalación a nivel sistema
# =============================

set -euo pipefail  # Salir en caso de error, variable no definida o fallo en pipe

# Colores para output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Función para logging
log_info() {
    echo -e "${GREEN}[INFO]${NC} $1"
}

log_warn() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

log_step() {
    echo -e "${BLUE}[STEP]${NC} $1"
}

# Función para manejo de errores
error_exit() {
    log_error "$1"
    exit 1
}

# Variables globales
CURRENT_DIR=$(pwd)
CURRENT_USER=$(whoami)
CONFIG_FILE="config.env"

# Verificar si se ejecuta como usuario con privilegios sudo
check_sudo() {
    if ! sudo -n true 2>/dev/null; then
        error_exit "Este script requiere privilegios sudo. Ejecuta: sudo $0"
    fi
}

# Verificar conectividad de red
check_network() {
    log_step "Verificando conectividad de red..."
    if ! ping -c 1 8.8.8.8 &> /dev/null; then
        error_exit "No hay conectividad de red. Verifica tu conexión."
    fi
    log_info "Conectividad de red OK"
}

# Verificar arquitectura de Raspberry Pi
check_architecture() {
    log_step "Verificando arquitectura del sistema..."
    ARCH=$(uname -m)
    case $ARCH in
        aarch64|arm64)
            log_info "Arquitectura ARM64 detectada - Compatible"
            ;;
        armv7l|armhf)
            log_info "Arquitectura ARM32 detectada - Compatible"
            ;;
        *)
            log_warn "Arquitectura $ARCH - Puede no ser compatible con Raspberry Pi"
            ;;
    esac
}

# Verificar archivos necesarios
check_required_files() {
    log_step "Verificando archivos necesarios..."
    
    local required_files=(
        "config.env"
        "axis_neural.py"
        "init_system.py"
        "config_sync.py"
    )
    
    for file in "${required_files[@]}"; do
        if [ ! -f "$file" ]; then
            error_exit "Archivo requerido no encontrado: $file"
        fi
    done
    
    log_info "Todos los archivos necesarios están presentes"
}

# =============================
# Instalación de dependencias de sistema
# =============================
install_system_dependencies() {
    log_step "Instalando dependencias del sistema..."
    
    # Actualizar lista de paquetes
    sudo apt update || error_exit "Error al actualizar lista de paquetes"
    
    # Instalar paquetes básicos
    local packages=(
        "postgresql"
        "postgresql-contrib" 
        "python3"
        "python3-pip"
        "python3-dev"
        "libpq-dev"
        "curl"
        "wget"
        "unzip"
        "systemd"
        "build-essential"
    )
    
    for package in "${packages[@]}"; do
        if ! dpkg -l | grep -q "^ii.*$package "; then
            log_info "Instalando $package..."
            sudo apt install -y "$package" || error_exit "Error instalando $package"
        else
            log_info "$package ya está instalado"
        fi
    done
}

# =============================
# Instalación de dependencias Python a nivel sistema
# =============================
install_python_dependencies() {
    log_step "Instalando dependencias de Python a nivel sistema..."
    
    # Actualizar pip
    # sudo python3 -m pip install --upgrade pip || error_exit "Error actualizando pip"
    
    # Instalar dependencias específicas
    local python_packages=(
        "flask"
        "requests"
        "psycopg2"
        "werkzeug"
    )
    
    for package in "${python_packages[@]}"; do
        log_info "Instalando $package..."
        #sudo python3 -m pip install "$package" || error_exit "Error instalando $package"
        sudo apt install python3-"$package" -y || error_exit "Error instalando $package"
    done
    
    log_info "Dependencias de Python instaladas a nivel sistema"
}

# =============================
# Configuración de PostgreSQL
# =============================
setup_postgresql() {
    log_step "Configurando PostgreSQL..."
    
    # Verificar si PostgreSQL está ejecutándose
    if ! systemctl is-active --quiet postgresql; then
        log_info "Iniciando servicio PostgreSQL..."
        sudo systemctl start postgresql || error_exit "Error iniciando PostgreSQL"
        sudo systemctl enable postgresql
    fi
    
    # Verificar versión de PostgreSQL
    PG_VERSION=$(sudo -u postgres psql -t -c "SELECT version();" | head -1 | awk '{print $2}')
    log_info "PostgreSQL versión: $PG_VERSION"
}

# =============================
# Cargar configuración
# =============================
load_configuration() {
    log_step "Cargando configuración..."
    
    if [ -f "$CONFIG_FILE" ]; then
        log_info "Cargando configuración desde $CONFIG_FILE..."
        # Validar sintaxis del archivo de configuración
        if bash -n "$CONFIG_FILE" 2>/dev/null; then
            source "$CONFIG_FILE"
        else
            error_exit "Error de sintaxis en $CONFIG_FILE"
        fi
    else
        error_exit "No se encontró $CONFIG_FILE. Este archivo es obligatorio."
    fi
    
    # Exportar variables para que estén disponibles en subprocesos
    export ID DB_HOST DB_NAME DB_USER DB_PASSWORD DB_PORT
    export SPEED_LIMIT TYPICAL_PRESENTATION_INTERVAL MINIMAL_PRESENTATION_INTERVAL
    export PULL_FREQUENCY PUSH_FREQUENCY ALIVE_FREQUENCY
    export IP_SERVER PORT_SERVER PORT
    
    log_info "Configuración cargada: DB=$DB_NAME, Host=$DB_HOST:$DB_PORT"
    log_info "Checkpoint ID: $ID, Servidor: $IP_SERVER:$PORT_SERVER"
}

# =============================
# Configuración de base de datos
# =============================
setup_database() {
    log_step "Configurando base de datos..."
    
    # Configurar usuario y base de datos si no existen
    sudo -u postgres psql << EOF
-- Crear usuario si no existe
DO \$\$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '$DB_USER') THEN
        CREATE USER $DB_USER WITH PASSWORD '$DB_PASSWORD';
    END IF;
END
\$\$;

-- Crear base de datos si no existe
SELECT 'CREATE DATABASE $DB_NAME OWNER $DB_USER'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '$DB_NAME')\gexec

-- Otorgar privilegios
GRANT ALL PRIVILEGES ON DATABASE $DB_NAME TO $DB_USER;
EOF

    log_info "Base de datos configurada"
}

# =============================
# Verificar conexión a base de datos
# =============================
verify_database_connection() {
    log_step "Verificando conexión a base de datos..."
    
    export PGPASSWORD="$DB_PASSWORD"
    
    # Verificar si la base de datos existe y es accesible
    if ! psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c "SELECT 1;" >/dev/null 2>&1; then
        unset PGPASSWORD
        error_exit "No se puede conectar a la base de datos. Verifica las credenciales y que PostgreSQL esté ejecutándose."
    fi
    
    unset PGPASSWORD
    log_info "Conexión a base de datos exitosa"
}

# =============================
# Crear tablas
# =============================
create_tables() {
    log_step "Creando tablas necesarias..."
    
    export PGPASSWORD="$DB_PASSWORD"
    
    # Verificar qué tablas existen
    CHECKPOINTS_EXISTS=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c \
    "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'checkpoints');" 2>/dev/null | xargs)
    
    EVENTS_EXISTS=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c \
    "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'Events_local_devices');" 2>/dev/null | xargs)
    
    # Crear tabla checkpoints si no existe
    if [ "$CHECKPOINTS_EXISTS" = "f" ]; then
        log_info "Creando tabla checkpoints..."
        psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" << 'EOF'
CREATE TABLE IF NOT EXISTS "checkpoints" (
    "id" SERIAL PRIMARY KEY,
    "speed_limit" INTEGER,
    "lat" DOUBLE PRECISION,
    "long" DOUBLE PRECISION,
    "name" VARCHAR(255),
    "state" VARCHAR(50) DEFAULT 'active',
    "check_point_type" INTEGER,
    "typical_presentation_interval" INTEGER,
    "minimal_presentation_interval" INTEGER,
    "pull_frequency" INTEGER,
    "push_frequency" INTEGER,
    "alive_frequency" INTEGER,
    "ip_server" VARCHAR(45),
    "port_server" INTEGER,
    "createdAt" TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_checkpoints_state ON "checkpoints"("state");
CREATE INDEX IF NOT EXISTS idx_checkpoints_type ON "checkpoints"("check_point_type");
CREATE INDEX IF NOT EXISTS idx_checkpoints_name ON "checkpoints"("name");
CREATE INDEX IF NOT EXISTS idx_checkpoints_location ON "checkpoints"("lat", "long");
EOF
    else
        log_info "Tabla checkpoints ya existe"
    fi
    
    # Crear tabla Events_local_devices si no existe
    if [ "$EVENTS_EXISTS" = "f" ]; then
        log_info "Creando tabla Events_local_devices..."
        psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" << 'EOF'
CREATE TABLE IF NOT EXISTS "Events_local_devices" (
    "id" SERIAL PRIMARY KEY,
    "lat" FLOAT,
    "long" FLOAT,
    "gps_lat" FLOAT,
    "gps_long" FLOAT,
    "speed" FLOAT,
    "event_date" TIMESTAMP,
    "check_point_id" INTEGER,
    "state" VARCHAR(20) DEFAULT 'pending',
    "vehicle_plate" VARCHAR(20),
    "vehicle_lane_id" VARCHAR(50),
    "vehicle_make" VARCHAR(100),
    "vehicle_model" VARCHAR(100),
    "vehicle_class" VARCHAR(50),
    "vehicle_color" VARCHAR(50),
    "additional_data" JSONB,
    "created_at" TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_state ON "Events_local_devices"("state");
CREATE INDEX IF NOT EXISTS idx_event_date ON "Events_local_devices"("event_date");
EOF
    else
        log_info "Tabla Events_local_devices ya existe"
    fi
    
    unset PGPASSWORD
    log_info "Tablas creadas/verificadas correctamente"
}

# =============================
# Insertar datos iniciales en checkpoints
# =============================
insert_initial_checkpoint_data() {
    log_step "Verificando datos iniciales en checkpoints..."
    
    export PGPASSWORD="$DB_PASSWORD"
    
    COUNT=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c \
    "SELECT COUNT(*) FROM checkpoints WHERE id = $ID;" 2>/dev/null | xargs)
    
    if [ "$COUNT" -eq 0 ]; then
        log_info "Insertando datos iniciales en checkpoints..."
        psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" << EOF
INSERT INTO "checkpoints" (
    id, speed_limit, typical_presentation_interval, minimal_presentation_interval,
    pull_frequency, push_frequency, alive_frequency, ip_server, port_server
) VALUES (
    $ID, $SPEED_LIMIT, $TYPICAL_PRESENTATION_INTERVAL, $MINIMAL_PRESENTATION_INTERVAL,
    $PULL_FREQUENCY, $PUSH_FREQUENCY, $ALIVE_FREQUENCY, '$IP_SERVER', $PORT_SERVER
);
EOF
        log_info "Datos iniciales insertados correctamente"
    else
        log_info "El checkpoint con ID $ID ya existe en la base de datos"
    fi
    
    unset PGPASSWORD
}

# =============================
# Crear archivo de variables de entorno para servicios
# =============================
create_environment_file() {
    log_step "Creando archivo de variables de entorno para servicios..."
    
    ENV_FILE="/etc/axis-neural/environment"
    sudo mkdir -p "$(dirname "$ENV_FILE")"
    
    sudo tee "$ENV_FILE" > /dev/null << EOF
# Variables de entorno para el sistema de cámaras AXIS
ID=$ID
SPEED_LIMIT=$SPEED_LIMIT
TYPICAL_PRESENTATION_INTERVAL=$TYPICAL_PRESENTATION_INTERVAL
MINIMAL_PRESENTATION_INTERVAL=$MINIMAL_PRESENTATION_INTERVAL
PULL_FREQUENCY=$PULL_FREQUENCY
PUSH_FREQUENCY=$PUSH_FREQUENCY
ALIVE_FREQUENCY=$ALIVE_FREQUENCY
IP_SERVER=$IP_SERVER
PORT_SERVER=$PORT_SERVER
PORT=$PORT

DB_HOST=$DB_HOST
DB_NAME=$DB_NAME
DB_USER=$DB_USER
DB_PASSWORD=$DB_PASSWORD
DB_PORT=$DB_PORT

REMOTE_SERVER_URL=http://$IP_SERVER:$PORT_SERVER
EOF
    
    log_info "Archivo de variables de entorno creado en $ENV_FILE"
}

# =============================
# Crear servicio systemd para config_sync
# =============================
create_config_sync_service() {
    log_step "Creando servicio systemd para config_sync..."
    
    SERVICE_FILE="/etc/systemd/system/axis-config-sync.service"
    
    sudo tee "$SERVICE_FILE" > /dev/null << EOF
[Unit]
Description=AXIS Config Sync Service
After=network.target postgresql.service
Wants=postgresql.service
PartOf=axis-neural.target

[Service]
Type=simple
User=$CURRENT_USER
WorkingDirectory=$CURRENT_DIR
EnvironmentFile=/etc/axis-neural/environment
ExecStart=/usr/bin/python3 config_sync.py
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=axis-neural.target
EOF
    
    log_info "Servicio axis-config-sync creado"
}

# =============================
# Crear servicio systemd para axis_neural
# =============================
create_axis_neural_service() {
    log_step "Creando servicio systemd para axis_neural..."
    
    SERVICE_FILE="/etc/systemd/system/axis-neural.service"
    
    sudo tee "$SERVICE_FILE" > /dev/null << EOF
[Unit]
Description=AXIS Neural Network Service
After=network.target postgresql.service axis-config-sync.service
Wants=postgresql.service
Requires=axis-config-sync.service
PartOf=axis-neural.target

[Service]
Type=simple
User=$CURRENT_USER
WorkingDirectory=$CURRENT_DIR
EnvironmentFile=/etc/axis-neural/environment
ExecStart=/usr/bin/python3 axis_neural.py
Restart=always
RestartSec=15
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=axis-neural.target
EOF
    
    log_info "Servicio axis-neural creado"
}

# =============================
# Crear target systemd para gestionar todos los servicios
# =============================
create_system_target() {
    log_step "Creando target systemd para el sistema completo..."
    
    TARGET_FILE="/etc/systemd/system/axis-neural.target"
    
    sudo tee "$TARGET_FILE" > /dev/null << EOF
[Unit]
Description=AXIS Neural System Target
Requires=axis-config-sync.service axis-neural.service
After=axis-config-sync.service

[Install]
WantedBy=multi-user.target
EOF
    
    log_info "Target axis-neural creado"
}

# =============================
# Configurar y habilitar servicios
# =============================
setup_services() {
    log_step "Configurando servicios systemd..."
    
    # Recargar configuración de systemd
    sudo systemctl daemon-reload
    
    # Habilitar servicios
    sudo systemctl enable axis-config-sync.service
    sudo systemctl enable axis-neural.service
    sudo systemctl enable axis-neural.target
    
    log_info "Servicios configurados y habilitados"
    
    # Preguntar si iniciar servicios ahora
    read -p "¿Deseas iniciar los servicios ahora? (y/n): " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        log_info "Iniciando servicios..."
        sudo systemctl start axis-neural.target
        
        # Verificar estado de los servicios
        sleep 5
        log_info "Estado de los servicios:"
        sudo systemctl status axis-config-sync.service --no-pager -l
        sudo systemctl status axis-neural.service --no-pager -l
    else
        log_info "Servicios no iniciados. Para iniciarlos más tarde:"
        log_info "  sudo systemctl start axis-neural.target"
    fi
}

# =============================
# Crear script de control
# =============================
create_control_script() {
    log_step "Creando script de control del sistema..."
    
    CONTROL_SCRIPT="/usr/local/bin/axis-control"
    
    sudo tee "$CONTROL_SCRIPT" > /dev/null << 'EOF'
#!/bin/bash

case "$1" in
    start)
        echo "Iniciando sistema AXIS Neural..."
        sudo systemctl start axis-neural.target
        ;;
    stop)
        echo "Deteniendo sistema AXIS Neural..."
        sudo systemctl stop axis-neural.target
        ;;
    restart)
        echo "Reiniciando sistema AXIS Neural..."
        sudo systemctl restart axis-neural.target
        ;;
    status)
        echo "Estado del sistema AXIS Neural:"
        sudo systemctl status axis-neural.target axis-config-sync.service axis-neural.service --no-pager
        ;;
    logs)
        if [ -z "$2" ]; then
            echo "Logs del sistema completo:"
            sudo journalctl -u axis-neural.target -u axis-config-sync.service -u axis-neural.service -f
        else
            echo "Logs de $2:"
            sudo journalctl -u "axis-$2.service" -f
        fi
        ;;
    *)
        echo "Uso: $0 {start|stop|restart|status|logs [neural|config-sync]}"
        exit 1
        ;;
esac
EOF
    
    sudo chmod +x "$CONTROL_SCRIPT"
    log_info "Script de control creado en $CONTROL_SCRIPT"
    log_info "Comandos disponibles:"
    log_info "  axis-control start    - Iniciar sistema"
    log_info "  axis-control stop     - Detener sistema"
    log_info "  axis-control restart  - Reiniciar sistema"
    log_info "  axis-control status   - Ver estado"
    log_info "  axis-control logs     - Ver logs en tiempo real"
}

# =============================
# Función principal
# =============================
main() {
    log_info "Iniciando configuración completa del sistema de cámaras AXIS..."
    
    check_sudo
    check_network
    check_architecture
    check_required_files
    
    install_system_dependencies
    install_python_dependencies
    setup_postgresql
    
    load_configuration
    setup_database
    verify_database_connection
    create_tables
    insert_initial_checkpoint_data
    
    create_environment_file
    create_config_sync_service
    create_axis_neural_service
    create_system_target
    setup_services
    create_control_script
    
    log_info "Configuración completada exitosamente!"
    log_info "Base de datos: $DB_NAME en $DB_HOST:$DB_PORT"
    log_info "Checkpoint ID: $ID"
    log_info "Servidor remoto: $IP_SERVER:$PORT_SERVER"
    log_info "Puerto local: $PORT"
    
    # Mostrar información del sistema
    log_info "Información del sistema:"
    echo "  - Memoria libre: $(free -h | awk 'NR==2{printf "%.1f/%.1fGB (%.2f%%)", $3/1024/1024, $2/1024/1024, $3*100/$2}')"
    echo "  - Espacio en disco: $(df -h . | awk 'NR==2{print $4 " disponible (" $5 " usado)"}')"
    if command -v vcgencmd &> /dev/null; then
        echo "  - Temperatura CPU: $(vcgencmd measure_temp 2>/dev/null | cut -d'=' -f2 || echo "N/A")"
    fi
    
    log_info "Para gestionar el sistema usa: axis-control {start|stop|restart|status|logs}"
}

# Ejecutar función principal
main "$@"