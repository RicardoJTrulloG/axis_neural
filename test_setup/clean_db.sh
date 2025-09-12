#!/bin/bash

# =============================
# Script para limpiar datos de la base de datos AXIS
# Mantiene la estructura, solo borra los datos
# =============================

set -euo pipefail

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

# Cargar configuración
load_config() {
    if [ -f "config.env" ]; then
        source config.env
        log_info "Configuración cargada desde config.env"
    else
        # Valores por defecto
        DB_HOST=${DB_HOST:-localhost}
        DB_NAME=${DB_NAME:-camera_events}
        DB_USER=${DB_USER:-nextmez}
        DB_PASSWORD=${DB_PASSWORD:-raspberry}
        DB_PORT=${DB_PORT:-5432}
        log_warn "No se encontró config.env, usando valores por defecto"
    fi
}

# Verificar conexión a la base de datos
check_db_connection() {
    log_step "Verificando conexión a la base de datos..."
    
    export PGPASSWORD="$DB_PASSWORD"
    
    if ! psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c "SELECT 1;" >/dev/null 2>&1; then
        unset PGPASSWORD
        error_exit "No se puede conectar a la base de datos. Verifica las credenciales."
    fi
    
    unset PGPASSWORD
    log_info "Conexión a base de datos exitosa"
}

# Mostrar información de las tablas antes de borrar
show_table_info() {
    log_step "Información actual de las tablas:"
    
    export PGPASSWORD="$DB_PASSWORD"
    
    # Contar eventos
    EVENTS_COUNT=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c \
    "SELECT COUNT(*) FROM \"Events_local_devices\";" 2>/dev/null | xargs || echo "0")
    
    # Contar checkpoints
    CHECKPOINTS_COUNT=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c \
    "SELECT COUNT(*) FROM \"checkpoints\";" 2>/dev/null | xargs || echo "0")
    
    # Eventos por estado
    echo -e "${BLUE}[TABLA]${NC} Events_local_devices: $EVENTS_COUNT registros"
    if [ "$EVENTS_COUNT" -gt 0 ]; then
        psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c \
        "SELECT state, COUNT(*) as count FROM \"Events_local_devices\" GROUP BY state;"
    fi
    
    echo -e "${BLUE}[TABLA]${NC} checkpoints: $CHECKPOINTS_COUNT registros"
    if [ "$CHECKPOINTS_COUNT" -gt 0 ]; then
        psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c \
        "SELECT id, name, pull_frequency, push_frequency FROM \"checkpoints\";"
    fi
    
    unset PGPASSWORD
}

# Función para confirmación
confirm_action() {
    local message="$1"
    log_warn "$message"
    read -p "¿Estás seguro? Escribe 'SI' para confirmar: " confirmation
    if [ "$confirmation" != "SI" ]; then
        log_info "Operación cancelada"
        exit 0
    fi
}

# Borrar solo eventos (mantener checkpoints)
cleanup_events_only() {
    log_step "Borrando solo eventos (manteniendo checkpoints)..."
    
    export PGPASSWORD="$DB_PASSWORD"
    
    # Contar eventos antes
    EVENTS_BEFORE=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c \
    "SELECT COUNT(*) FROM \"Events_local_devices\";" | xargs)
    
    # Borrar eventos
    psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c \
    "DELETE FROM \"Events_local_devices\";"
    
    # Reiniciar secuencia de IDs
    psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c \
    "ALTER SEQUENCE \"Events_local_devices_id_seq\" RESTART WITH 1;"
    
    unset PGPASSWORD
    
    log_info "Eventos borrados: $EVENTS_BEFORE registros eliminados"
    log_info "Secuencia de IDs reiniciada"
}

# Borrar eventos de un estado específico
cleanup_events_by_state() {
    local state="$1"
    log_step "Borrando eventos con estado: $state"
    
    export PGPASSWORD="$DB_PASSWORD"
    
    # Contar eventos antes
    EVENTS_BEFORE=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c \
    "SELECT COUNT(*) FROM \"Events_local_devices\" WHERE state = '$state';" | xargs)
    
    if [ "$EVENTS_BEFORE" -eq 0 ]; then
        log_info "No hay eventos con estado '$state' para borrar"
        unset PGPASSWORD
        return
    fi
    
    # Borrar eventos del estado específico
    psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c \
    "DELETE FROM \"Events_local_devices\" WHERE state = '$state';"
    
    unset PGPASSWORD
    
    log_info "Eventos borrados: $EVENTS_BEFORE registros con estado '$state' eliminados"
}

# Borrar eventos antiguos (más de X días)
cleanup_old_events() {
    local days="$1"
    log_step "Borrando eventos más antiguos de $days días..."
    
    export PGPASSWORD="$DB_PASSWORD"
    
    # Contar eventos antes
    EVENTS_BEFORE=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c \
    "SELECT COUNT(*) FROM \"Events_local_devices\" WHERE created_at < NOW() - INTERVAL '$days days';" | xargs)
    
    if [ "$EVENTS_BEFORE" -eq 0 ]; then
        log_info "No hay eventos más antiguos de $days días para borrar"
        unset PGPASSWORD
        return
    fi
    
    # Borrar eventos antiguos
    psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c \
    "DELETE FROM \"Events_local_devices\" WHERE created_at < NOW() - INTERVAL '$days days';"
    
    unset PGPASSWORD
    
    log_info "Eventos borrados: $EVENTS_BEFORE registros más antiguos de $days días eliminados"
}

# Limpiar completamente todas las tablas (PELIGROSO)
cleanup_all_data() {
    log_step "BORRANDO TODOS LOS DATOS DE TODAS LAS TABLAS..."
    
    export PGPASSWORD="$DB_PASSWORD"
    
    # Borrar todos los eventos
    psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c \
    "DELETE FROM \"Events_local_devices\";"
    
    # Borrar todos los checkpoints
    psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c \
    "DELETE FROM \"checkpoints\";"
    
    # Reiniciar secuencias de IDs
    psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c \
    "ALTER SEQUENCE \"Events_local_devices_id_seq\" RESTART WITH 1;"
    
    psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c \
    "ALTER SEQUENCE \"checkpoints_id_seq\" RESTART WITH 1;"
    
    unset PGPASSWORD
    
    log_info "TODOS LOS DATOS BORRADOS"
    log_info "Secuencias de IDs reiniciadas"
    log_warn "Necesitarás recrear los checkpoints con el setup"
}

# Resetear solo checkpoints (mantener eventos)
reset_checkpoints() {
    log_step "Reseteando tabla checkpoints (manteniendo eventos)..."
    
    export PGPASSWORD="$DB_PASSWORD"
    
    # Borrar checkpoints
    psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c \
    "DELETE FROM \"checkpoints\";"
    
    # Reiniciar secuencia
    psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c \
    "ALTER SEQUENCE \"checkpoints_id_seq\" RESTART WITH 1;"
    
    unset PGPASSWORD
    
    log_info "Tabla checkpoints borrada y secuencia reiniciada"
    log_warn "Necesitarás recrear los checkpoints con el setup"
}

# Función para mostrar el menú
show_menu() {
    echo ""
    echo "============================================"
    echo "        LIMPIEZA DE BASE DE DATOS AXIS"
    echo "============================================"
    echo ""
    echo "Opciones disponibles:"
    echo ""
    echo "1) Ver información de tablas"
    echo "2) Borrar solo eventos (mantener checkpoints)"
    echo "3) Borrar eventos por estado (pending/synced/failed)"
    echo "4) Borrar eventos antiguos (especificar días)"
    echo "5) Resetear solo checkpoints (mantener eventos)"
    echo "6) BORRAR TODO (eventos + checkpoints) - PELIGROSO"
    echo "7) Salir"
    echo ""
}

# Función principal
main() {
    echo "Iniciando script de limpieza de base de datos..."
    
    load_config
    check_db_connection
    
    while true; do
        show_menu
        read -p "Selecciona una opción (1-7): " choice
        
        case $choice in
            1)
                show_table_info
                ;;
            2)
                show_table_info
                confirm_action "Esto borrará TODOS los eventos pero mantendrá los checkpoints."
                cleanup_events_only
                ;;
            3)
                echo ""
                echo "Estados disponibles: pending, synced, failed"
                read -p "Ingresa el estado de eventos a borrar: " state
                if [[ "$state" =~ ^(pending|synced|failed)$ ]]; then
                    confirm_action "Esto borrará todos los eventos con estado '$state'."
                    cleanup_events_by_state "$state"
                else
                    log_error "Estado inválido. Use: pending, synced, o failed"
                fi
                ;;
            4)
                read -p "Ingresa el número de días (ej: 7 para borrar eventos más antiguos de 7 días): " days
                if [[ "$days" =~ ^[0-9]+$ ]] && [ "$days" -gt 0 ]; then
                    confirm_action "Esto borrará eventos más antiguos de $days días."
                    cleanup_old_events "$days"
                else
                    log_error "Número de días inválido"
                fi
                ;;
            5)
                show_table_info
                confirm_action "Esto borrará TODOS los checkpoints pero mantendrá los eventos."
                reset_checkpoints
                ;;
            6)
                show_table_info
                confirm_action "PELIGRO: Esto borrará TODOS los datos de TODAS las tablas."
                echo ""
                log_error "CONFIRMACIÓN ADICIONAL REQUERIDA"
                read -p "Escribe 'BORRAR TODO' para confirmar: " final_confirm
                if [ "$final_confirm" = "BORRAR TODO" ]; then
                    cleanup_all_data
                else
                    log_info "Operación cancelada"
                fi
                ;;
            7)
                log_info "Saliendo..."
                exit 0
                ;;
            *)
                log_error "Opción inválida"
                ;;
        esac
        
        echo ""
        read -p "Presiona Enter para continuar..."
    done
}

# Ejecutar función principal
main "$@"