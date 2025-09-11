#!/bin/bash

# =============================
# Script de configuración para Raspberry Pi con Ubuntu
# Versión mejorada con manejo de errores y validaciones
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
        "python3-venv"
        "python3-dev"
        "libpq-dev"
        "curl"
        "wget"
        "unzip"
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
# Instalación de dependencias de Python
# =============================
install_python_dependencies() {
    log_step "Configurando entorno Python..."
    
    # Verificar si existe requirements.txt
    if [ ! -f "requirements.txt" ]; then
        log_warn "No se encontró requirements.txt"
        return 0
    fi
    
    # Crear entorno virtual si no existe
    if [ ! -d "venv" ]; then
        log_info "Creando entorno virtual..."
        python3 -m venv venv || error_exit "Error creando entorno virtual"
    fi
    
    # Activar entorno virtual e instalar dependencias
    log_info "Instalando dependencias de Python..."
    source venv/bin/activate
    
    # Actualizar pip
    pip install --upgrade pip || error_exit "Error actualizando pip"
    
    # Instalar dependencias
    pip install -r requirements.txt || error_exit "Error instalando dependencias de Python"
    
    log_info "Dependencias de Python instaladas correctamente"
}

# =============================
# Cargar configuración
# =============================
load_configuration() {
    log_step "Cargando configuración..."
    
    CONFIG_FILE=".config"
    
    if [ -f "$CONFIG_FILE" ]; then
        log_info "Cargando configuración desde $CONFIG_FILE..."
        # Validar sintaxis del archivo de configuración
        if bash -n "$CONFIG_FILE" 2>/dev/null; then
            source "$CONFIG_FILE"
        else
            log_error "Error de sintaxis en $CONFIG_FILE"
            return 1
        fi
    else
        log_warn "No se encontró $CONFIG_FILE, usando valores por defecto"
    fi
    
    # Valores por defecto con validación
    DB_HOST=${DB_HOST:-"localhost"}
    DB_NAME=${DB_NAME:-"nextm"}
    DB_USER=${DB_USER:-"nextmez"}
    DB_PASSWORD=${DB_PASSWORD:-"raspberry"}
    DB_PORT=${DB_PORT:-"5432"}
    
    ID=${ID:-1}
    SPEED_LIMIT=${SPEED_LIMIT:-50}
    TYPICAL_PRESENTATION_INTERVAL=${TYPICAL_PRESENTATION_INTERVAL:-5}
    MINIMAL_PRESENTATION_INTERVAL=${MINIMAL_PRESENTATION_INTERVAL:-2}
    PULL_FREQUENCY=${PULL_FREQUENCY:-60}
    PUSH_FREQUENCY=${PUSH_FREQUENCY:-60}
    IP_SERVER=${IP_SERVER:-"127.0.0.1"}
    PORT_SERVER=${PORT_SERVER:-3000}
    
    # Validar valores numéricos
    if ! [[ "$DB_PORT" =~ ^[0-9]+$ ]] || [ "$DB_PORT" -lt 1 ] || [ "$DB_PORT" -gt 65535 ]; then
        error_exit "Puerto de base de datos inválido: $DB_PORT"
    fi
    
    log_info "Configuración cargada: DB=$DB_NAME, Host=$DB_HOST:$DB_PORT"
}

# =============================
# Función para ejecutar SQL de forma segura
# =============================
execute_sql() {
    local sql_command="$1"
    local description="$2"
    
    log_info "Ejecutando: $description"
    
    export PGPASSWORD="$DB_PASSWORD"
    
    if ! psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c "$sql_command" >/dev/null 2>&1; then
        unset PGPASSWORD
        error_exit "Error ejecutando: $description"
    fi
    
    unset PGPASSWORD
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
# Verificar existencia de tablas
# =============================
check_table_existence() {
    log_step "Verificando existencia de tablas..."
    
    export PGPASSWORD="$DB_PASSWORD"
    
    EVENT_EXISTS=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c \
    "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'event');" 2>/dev/null | xargs)
    
    CHECKPOINT_EXISTS=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c \
    "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'checkpoint');" 2>/dev/null | xargs)
    
    unset PGPASSWORD
    
    log_info "Tabla 'event' existe: $EVENT_EXISTS"
    log_info "Tabla 'checkpoint' existe: $CHECKPOINT_EXISTS"
}

# =============================
# Crear tablas según corresponda
# =============================
create_tables() {
    log_step "Creando tablas necesarias..."
    
    export PGPASSWORD="$DB_PASSWORD"
    
    if [ "$EVENT_EXISTS" = "t" ] && [ "$CHECKPOINT_EXISTS" = "f" ]; then
        log_info "Creando tabla checkpoint..."
        psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" << 'EOF'
CREATE TABLE "checkpoint" (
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

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_checkpoints_state ON "checkpoint"("state");
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_checkpoints_type ON "checkpoint"("check_point_type");
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_checkpoints_name ON "checkpoint"("name");
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_checkpoints_location ON "checkpoint"("lat", "long");
EOF

    elif [ "$EVENT_EXISTS" = "f" ] && [ "$CHECKPOINT_EXISTS" = "t" ]; then
        log_info "Creando tabla event..."
        psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" << 'EOF'
CREATE TABLE "event" (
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
    "created_at" TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY ("check_point_id") REFERENCES "checkpoint"("id")
);

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_event_state ON "event"("state");
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_event_date ON "event"("event_date");
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_event_checkpoint ON "event"("check_point_id");
EOF

    elif [ "$EVENT_EXISTS" = "f" ] && [ "$CHECKPOINT_EXISTS" = "f" ]; then
        log_info "Creando ambas tablas..."
        psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" << 'EOF'
CREATE TABLE "checkpoint" (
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

CREATE TABLE "event" (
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
    "created_at" TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY ("check_point_id") REFERENCES "checkpoint"("id")
);

-- Crear índices
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_checkpoints_state ON "checkpoint"("state");
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_checkpoints_type ON "checkpoint"("check_point_type");
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_checkpoints_name ON "checkpoint"("name");
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_checkpoints_location ON "checkpoint"("lat", "long");
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_event_state ON "event"("state");
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_event_date ON "event"("event_date");
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_event_checkpoint ON "event"("check_point_id");
EOF

    else
        log_info "Ambas tablas ya existen, saltando creación."
    fi
    
    unset PGPASSWORD
}

# =============================
# Insertar datos iniciales
# =============================
insert_initial_data() {
    log_step "Verificando datos iniciales..."
    
    if [ "$CHECKPOINT_EXISTS" = "t" ] || ([ "$EVENT_EXISTS" = "f" ] && [ "$CHECKPOINT_EXISTS" = "f" ]); then
        export PGPASSWORD="$DB_PASSWORD"
        
        COUNT=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c \
        "SELECT COUNT(*) FROM checkpoint;" 2>/dev/null | xargs)
        
        if [ "$COUNT" -eq 0 ]; then
            log_info "Insertando datos iniciales en checkpoint..."
            psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" << EOF
INSERT INTO "checkpoint" (
    id, speed_limit, typical_presentation_interval, minimal_presentation_interval,
    pull_frequency, push_frequency, ip_server, port_server
) VALUES (
    $ID, $SPEED_LIMIT, $TYPICAL_PRESENTATION_INTERVAL, $MINIMAL_PRESENTATION_INTERVAL,
    $PULL_FREQUENCY, $PUSH_FREQUENCY, '$IP_SERVER', $PORT_SERVER
) ON CONFLICT (id) DO NOTHING;
EOF
            log_info "Datos iniciales insertados correctamente"
        else
            log_info "La tabla checkpoint ya contiene datos ($COUNT registros)"
        fi
        
        unset PGPASSWORD
    fi
}

# =============================
# Crear archivo de servicio systemd (opcional)
# =============================
create_systemd_service() {
    read -p "¿Deseas crear un servicio systemd para la aplicación? (y/n): " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        log_step "Creando servicio systemd..."
        
        SERVICE_FILE="/etc/systemd/system/nextm.service"
        CURRENT_DIR=$(pwd)
        CURRENT_USER=$(whoami)
        
        sudo tee "$SERVICE_FILE" > /dev/null << EOF
[Unit]
Description=NextM Application
After=network.target postgresql.service
Wants=postgresql.service

[Service]
Type=simple
User=$CURRENT_USER
WorkingDirectory=$CURRENT_DIR
Environment=PATH=$CURRENT_DIR/venv/bin
ExecStart=$CURRENT_DIR/venv/bin/python main.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
        
        sudo systemctl daemon-reload
        log_info "Servicio systemd creado. Para habilitarlo: sudo systemctl enable nextm"
    fi
}

# =============================
# Función principal
# =============================
main() {
    log_info "Iniciando configuración del sistema en Raspberry Pi..."
    
    check_sudo
    check_network
    check_architecture
    
    install_system_dependencies
    setup_postgresql
    install_python_dependencies
    
    load_configuration
    verify_database_connection
    check_table_existence
    create_tables
    insert_initial_data
    
    create_systemd_service
    
    log_info "✅ Configuración completada exitosamente!"
    log_info "Base de datos: $DB_NAME en $DB_HOST:$DB_PORT"
    log_info "Servidor: $IP_SERVER:$PORT_SERVER"
    log_info "Dependencias Python instaladas en el sistema (sin entorno virtual)"
    
    # Verificar que Flask funciona correctamente
    log_info "Verificando instalación de Flask..."
    if python3 -c "from flask import Flask; app = Flask(__name__); print('Flask funcionando correctamente')" 2>/dev/null; then
        log_info "✓ Flask está funcionando correctamente"
    else
        log_warn "⚠ Puede haber problemas con Flask"
    fi
    
    # Mostrar información del sistema
    log_info "Información del sistema:"
    echo "  - Memoria libre: $(free -h | awk 'NR==2{printf "%.1f/%.1fGB (%.2f%%)", $3/1024/1024, $2/1024/1024, $3*100/$2}')"
    echo "  - Espacio en disco: $(df -h . | awk 'NR==2{print $4 " disponible (" $5 " usado)"}')"
    echo "  - Temperatura CPU: $(vcgencmd measure_temp 2>/dev/null | cut -d'=' -f2 || echo "N/A")"
}

# Ejecutar función principal
main "$@"