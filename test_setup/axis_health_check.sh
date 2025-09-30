#!/bin/bash

# =============================
# Script de Bootstrap y Monitor AXIS Permanente
# 1. Ejecuta setup automático si es necesario
# 2. Monitorea servicios y archivos permanentemente
# 3. Detecta cambios en archivos en tiempo real con inotify
# 4. Reinicia servicios automáticamente cuando hay cambios
# =============================

# Configuración
LOG_FILE="/var/log/axis-bootstrap-monitor.log"
AXIS_DIR="/home/nextmez/axis_neural/test_setup"
SETUP_SCRIPT="$AXIS_DIR/setup.sh"
SETUP_MARKER="/etc/axis-neural/setup_completed"
SERVICE_CHECK_INTERVAL=60  # 1 minuto entre verificaciones de servicios
MAX_SETUP_ATTEMPTS=3

# Control de hilos
MONITOR_PID=""
FILE_MONITOR_PID=""

# Archivos a monitorear para cambios
declare -a MONITORED_FILES=(
    "$AXIS_DIR/config.env"
    "$AXIS_DIR/axis_neural.py"
    "$AXIS_DIR/axis_neural_v2.py"
    "$AXIS_DIR/config_sync.py"
    "$AXIS_DIR/init_system.py"
    "/etc/axis-neural/environment"
)

# Función de logging optimizada (SIN sudo repetitivo)
log_message() {
    local timestamp=$(date '+%Y-%m-%d %H:%M:%S')
    local message="[$timestamp] $1"
    
    # Escribir al archivo de log directamente (el servicio ya corre como root)
    echo "$message" >> "$LOG_FILE"
    
    # Mostrar en pantalla solo si no estamos en servicio
    if [ -t 1 ]; then
        echo "$message"
    fi
}

# Función para verificar si el setup ya se ejecutó
is_setup_completed() {
    [ -f "$SETUP_MARKER" ] && [ -f "/etc/axis-neural/environment" ] && systemctl is-enabled axis-neural.target >/dev/null 2>&1
}

# Función para marcar setup como completado
mark_setup_completed() {
    sudo mkdir -p "$(dirname "$SETUP_MARKER")"
    sudo touch "$SETUP_MARKER"
    log_message "Setup marcado como completado"
}

# Función para configurar DNS temporal para instalaciones
setup_installation_dns() {
    log_message "[DNS-FIX] Configurando DNS temporal para instalación..."
    
    # Backup del DNS actual
    if [ -L /etc/resolv.conf ]; then
        cp /etc/resolv.conf /tmp/resolv.conf.axis-backup 2>/dev/null || true
        rm /etc/resolv.conf
    else
        cp /etc/resolv.conf /tmp/resolv.conf.axis-backup
    fi
    
    # Configurar DNS directo
    cat > /etc/resolv.conf << EOF
# DNS temporal para instalación AXIS
nameserver 8.8.8.8
nameserver 1.1.1.1
nameserver 9.9.9.9
options timeout:3 attempts:2
EOF
    
    # Verificar que funciona
    if nslookup archive.ubuntu.com >/dev/null 2>&1; then
        log_message "[DNS-FIX] DNS temporal configurado y funcionando"
        return 0
    else
        log_message "[DNS-FIX] ERROR: DNS temporal no funciona"
        restore_installation_dns
        return 1
    fi
}

# Función para restaurar DNS original
restore_installation_dns() {
    log_message "[DNS-FIX] Restaurando DNS original..."
    
    if [ -f /tmp/resolv.conf.axis-backup ]; then
        # Si era un symlink, recrearlo
        if systemctl is-active systemd-resolved >/dev/null 2>&1; then
            rm -f /etc/resolv.conf
            ln -sf /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf
        else
            cp /tmp/resolv.conf.axis-backup /etc/resolv.conf
        fi
        rm -f /tmp/resolv.conf.axis-backup
    else
        # Restaurar symlink por defecto
        rm -f /etc/resolv.conf
        ln -sf /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf
    fi
    
    log_message "[DNS-FIX] DNS original restaurado"
}

# Función para verificar prerequisitos para setup (MEJORADA CON WIREGUARD)
check_setup_prerequisites() {
    log_message "Verificando prerequisitos para setup..."
    
    # Verificar que existe el directorio y el script de setup
    if [ ! -d "$AXIS_DIR" ]; then
        log_message "ERROR: Directorio AXIS no encontrado: $AXIS_DIR"
        return 1
    fi
    
    if [ ! -f "$SETUP_SCRIPT" ]; then
        log_message "ERROR: Script de setup no encontrado: $SETUP_SCRIPT"
        return 1
    fi
    
    # Verificar archivo de configuración
    if [ ! -f "$AXIS_DIR/config.env" ]; then
        log_message "ERROR: Archivo config.env no encontrado en $AXIS_DIR"
        return 1
    fi
    
    # Verificar conectividad básica (MEJORADA - incluye 10.0.0.1)
    local connectivity_ok=false
    local test_ips=("8.8.8.8" "10.0.0.1" "1.1.1.1")
    local wireguard_stopped=false
    
    # Primer intento de conectividad
    for ip in "${test_ips[@]}"; do
        if ping -c 1 -W 5 "$ip" >/dev/null 2>&1; then
            log_message "Conectividad OK: Ping exitoso a $ip"
            connectivity_ok=true
            break
        else
            log_message "Ping fallido a $ip"
        fi
    done
    
    # Si no hay conectividad y WireGuard está activo, intentar detenerlo temporalmente
    if [ "$connectivity_ok" = false ] && systemctl is-active --quiet wg-quick@wg0; then
        log_message "[WIREGUARD] Sin conectividad con WireGuard activo, deteniendo temporalmente..."
        manage_wireguard "stop"
        wireguard_stopped=true
        
        # Reintentar conectividad
        sleep 3
        for ip in "${test_ips[@]}"; do
            if ping -c 1 -W 5 "$ip" >/dev/null 2>&1; then
                log_message "Conectividad OK sin WireGuard: Ping exitoso a $ip"
                connectivity_ok=true
                break
            fi
        done
    fi
    
    if [ "$connectivity_ok" = false ]; then
        log_message "ERROR: Sin conectividad de red para ejecutar setup"
        # Restaurar WireGuard si se detuvo
        if [ "$wireguard_stopped" = true ]; then
            manage_wireguard "start"
        fi
        return 1
    fi
    
    log_message "Prerequisitos para setup verificados"
    # Nota: WireGuard se mantendrá detenido para el setup y se reactivará después
    return 0
}

# Función para ejecutar setup automático
run_automatic_setup() {
    log_message "=========================================="
    log_message "EJECUTANDO SETUP AUTOMÁTICO"
    log_message "=========================================="
    
    if ! check_setup_prerequisites; then
        log_message "ERROR: Prerequisitos no cumplidos, abortando setup"
        return 1
    fi
    
    cd "$AXIS_DIR" || {
        log_message "ERROR: No se puede acceder al directorio $AXIS_DIR"
        return 1
    }
    
    # Hacer script ejecutable
    chmod +x "$SETUP_SCRIPT"
    
    # Ejecutar setup con respuesta automática "y" para iniciar servicios
    log_message "Iniciando setup.sh..."
    if echo "y" | timeout 1800 "$SETUP_SCRIPT" >> "$LOG_FILE" 2>&1; then
        log_message "Setup ejecutado exitosamente"
        mark_setup_completed
        return 0
    else
        log_message "ERROR: Falló la ejecución del setup"
        return 1
    fi
}

# Función para inicializar monitor de archivos con inotify
setup_file_monitor() {
    log_message "[FILE-MONITOR] Configurando monitor de archivos en tiempo real..."
    
    # Verificar que inotify-tools esté instalado
    if ! command -v inotifywait &> /dev/null; then
        log_message "[FILE-MONITOR] Instalando inotify-tools..."
        apt-get update && apt-get install -y inotify-tools
    fi
    
    # Crear lista de archivos existentes para monitorear
    local existing_files=()
    for file in "${MONITORED_FILES[@]}"; do
        if [ -f "$file" ]; then
            existing_files+=("$file")
            log_message "[FILE-MONITOR] Monitoreando: $file"
        else
            log_message "[FILE-MONITOR] WARN: Archivo no existe: $file"
        fi
    done
    
    if [ ${#existing_files[@]} -eq 0 ]; then
        log_message "[FILE-MONITOR] ERROR: No hay archivos válidos para monitorear"
        return 1
    fi
    
    # Iniciar monitor de archivos en background
    monitor_files_daemon "${existing_files[@]}" &
    FILE_MONITOR_PID=$!
    
    log_message "[FILE-MONITOR] Monitor de archivos iniciado (PID: $FILE_MONITOR_PID)"
    return 0
}

# Función daemon para monitorear archivos con inotify (MEJORADA)
monitor_files_daemon() {
    local files=("$@")
    log_message "[FILE-MONITOR] Daemon iniciado - monitoreando ${#files[@]} archivos"
    
    while true; do
        # Usar inotifywait para detectar cambios en tiempo real
        local changed_file
        changed_file=$(inotifywait -q -e modify,move,create,delete "${files[@]}" --format '%w' 2>/dev/null)
        
        if [ $? -eq 0 ] && [ -n "$changed_file" ]; then
            log_message "[FILE-MONITOR] CAMBIO DETECTADO: $changed_file"
            
            # Manejar diferentes tipos de archivos
            if [[ "$changed_file" == *"config.env" ]]; then
                log_message "[FILE-MONITOR] Cambio en config.env detectado - reinicio completo necesario"
                handle_config_env_changes "$changed_file"
            else
                log_message "[FILE-MONITOR] Cambio en archivo de código - reinicio de servicios"
                handle_file_changes
            fi
            
            # Esperar un poco para evitar reinicios múltiples por cambios consecutivos
            sleep 10
        else
            # Si inotifywait falla, esperar y reintentar
            sleep 5
        fi
    done
}

# Función específica para manejar cambios en config.env
handle_config_env_changes() {
    local config_file="$1"
    log_message "[CONFIG-RESTART] Cambios en config.env detectados, reinicio completo necesario"
    
    # 1. Detener todos los servicios AXIS
    log_message "[CONFIG-RESTART] Deteniendo todos los servicios AXIS..."
    systemctl stop axis-neural.target
    sleep 5
    
    # 2. Recargar configuración desde config.env
    log_message "[CONFIG-RESTART] Recargando configuración desde $config_file..."
    if [ -f "$config_file" ]; then
        source "$config_file"
        log_message "[CONFIG-RESTART] Nueva configuración cargada:"
        log_message "[CONFIG-RESTART]   ID: $ID"
        log_message "[CONFIG-RESTART]   SERVIDOR: $IP_SERVER:$PORT_SERVER"
        log_message "[CONFIG-RESTART]   PUERTO: $PORT"
        log_message "[CONFIG-RESTART]   FRECUENCIAS: PULL=$PULL_FREQUENCY, PUSH=$PUSH_FREQUENCY, ALIVE=$ALIVE_FREQUENCY"
        
        # 3. Actualizar archivo de entorno del sistema
        update_system_environment_file
        
    else
        log_message "[CONFIG-RESTART] ERROR: No se puede leer $config_file"
        return 1
    fi
    
    # 4. Recargar systemd por si hay cambios en configuración
    systemctl daemon-reload
    
    # 5. Reiniciar servicios con nueva configuración
    log_message "[CONFIG-RESTART] Iniciando servicios con nueva configuración..."
    systemctl start axis-neural.target
    
    # 6. Esperar a que se inicien correctamente
    sleep 20
    
    # 7. Verificar que todo funciona
    if check_service "axis-neural.target" && check_database && check_local_endpoint; then
        log_message "[CONFIG-RESTART] OK: Servicios reiniciados exitosamente con nueva configuración"
        
        # 8. Mostrar estado actualizado
        show_updated_config_status
        return 0
    else
        log_message "[CONFIG-RESTART] ERROR: Servicios no funcionan correctamente con nueva configuración"
        return 1
    fi
}

# Función para actualizar el archivo de entorno del sistema
update_system_environment_file() {
    log_message "[CONFIG-RESTART] Actualizando /etc/axis-neural/environment..."
    
    local env_file="/etc/axis-neural/environment"
    
    # Crear backup
    if [ -f "$env_file" ]; then
        cp "$env_file" "${env_file}.backup"
    fi
    
    # Crear archivo actualizado
    cat > "$env_file" << EOF
# Variables de entorno para el sistema de cámaras AXIS
# Actualizado automáticamente: $(date)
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
    
    log_message "[CONFIG-RESTART] Archivo de entorno actualizado"
}

# Función para mostrar estado de configuración actualizada
show_updated_config_status() {
    log_message "[CONFIG-RESTART] ===== ESTADO DE NUEVA CONFIGURACIÓN ====="
    
    # Mostrar variables clave
    if [ -f "/etc/axis-neural/environment" ]; then
        source /etc/axis-neural/environment
        log_message "[CONFIG-RESTART] Variables de entorno:"
        log_message "[CONFIG-RESTART]   ID: $ID"
        log_message "[CONFIG-RESTART]   SERVIDOR: $IP_SERVER:$PORT_SERVER"
        log_message "[CONFIG-RESTART]   PUERTO LOCAL: $PORT"
        log_message "[CONFIG-RESTART]   PULL_FREQUENCY: $PULL_FREQUENCY"
        log_message "[CONFIG-RESTART]   PUSH_FREQUENCY: $PUSH_FREQUENCY"
        log_message "[CONFIG-RESTART]   ALIVE_FREQUENCY: $ALIVE_FREQUENCY"
    fi
    
    # Verificar servicios
    local services=("axis-neural.target" "axis-config-sync.service" "axis-neural.service" "axis-heartbeat.service")
    log_message "[CONFIG-RESTART] Estado de servicios:"
    for service in "${services[@]}"; do
        if check_service "$service"; then
            log_message "[CONFIG-RESTART]   $service: ACTIVO"
        else
            log_message "[CONFIG-RESTART]   $service: INACTIVO"
        fi
    done
    
    # Verificar endpoints
    local port=${PORT:-8080}
    if curl -s -f "http://localhost:$port/" >/dev/null 2>&1; then
        log_message "[CONFIG-RESTART]   Endpoint local: OK"
    else
        log_message "[CONFIG-RESTART]   Endpoint local: ERROR"
    fi
    
    log_message "[CONFIG-RESTART] =============================================="
}

# Función para monitorear servicios permanentemente
monitor_services_daemon() {
    log_message "[SERVICE-MONITOR] Daemon iniciado - verificando cada $SERVICE_CHECK_INTERVAL segundos"
    
    local cycle_count=0
    
    while true; do
        cycle_count=$((cycle_count + 1))
        local restart_needed=false
        
        log_message "[SERVICE-MONITOR] [CYCLE $cycle_count] Verificando servicios..."
        
        # Verificar servicios
        local services=("axis-neural.target" "axis-config-sync.service" "axis-neural.service")
        
        for service in "${services[@]}"; do
            if check_service "$service"; then
                log_message "[SERVICE-MONITOR] [CYCLE $cycle_count] OK: $service activo"
            else
                log_message "[SERVICE-MONITOR] [CYCLE $cycle_count] ERROR: $service INACTIVO"
                restart_needed=true
            fi
        done
        
        # Verificar base de datos
        if check_database; then
            log_message "[SERVICE-MONITOR] [CYCLE $cycle_count] OK: Base de datos accesible"
        else
            log_message "[SERVICE-MONITOR] [CYCLE $cycle_count] ERROR: Base de datos NO accesible"
            restart_needed=true
        fi
        
        # Verificar endpoint local
        if check_local_endpoint; then
            log_message "[SERVICE-MONITOR] [CYCLE $cycle_count] OK: Endpoint local respondiendo"
        else
            log_message "[SERVICE-MONITOR] [CYCLE $cycle_count] ERROR: Endpoint local NO responde"
            restart_needed=true
        fi
        
        # Verificar estado de configuración
        if check_config_sync_status; then
            log_message "[SERVICE-MONITOR] [CYCLE $cycle_count] OK: Endpoint de configuración disponible"
        else
            log_message "[SERVICE-MONITOR] [CYCLE $cycle_count] WARN: Endpoint de configuración no disponible"
        fi
        
        # Reiniciar si es necesario
        if [ "$restart_needed" = true ]; then
            log_message "[SERVICE-MONITOR] [CYCLE $cycle_count] ACCIÓN: Reiniciando servicios por fallas detectadas"
            handle_service_restart
        else
            log_message "[SERVICE-MONITOR] [CYCLE $cycle_count] OK: Todos los servicios funcionando correctamente"
        fi
        
        sleep $SERVICE_CHECK_INTERVAL
    done
}

# Función para reiniciar servicios por cambios de archivos
handle_file_changes() {
    log_message "[RESTART] Cambios en archivos detectados, reiniciando servicios..."
    
    # Detener servicios
    log_message "[RESTART] Deteniendo axis-neural.target..."
    systemctl stop axis-neural.target
    sleep 5
    
    # Recargar configuración de systemd por si hay cambios en servicios
    systemctl daemon-reload
    
    # Recargar archivo de entorno
    if [ -f "/etc/axis-neural/environment" ]; then
        log_message "[RESTART] Recargando variables de entorno del sistema..."
        source /etc/axis-neural/environment
    fi
    
    # Reiniciar servicios
    log_message "[RESTART] Iniciando axis-neural.target..."
    systemctl start axis-neural.target
    
    # Esperar a que se inicien
    sleep 15
    
    # Verificar que los servicios estén funcionando
    if check_service "axis-neural.target"; then
        log_message "[RESTART] OK: Servicios reiniciados exitosamente por cambios de archivos"
        return 0
    else
        log_message "[RESTART] ERROR: Servicios no se iniciaron correctamente después del reinicio"
        return 1
    fi
}

# Función para reiniciar servicios por fallas de servicios
handle_service_restart() {
    log_message "[RESTART] Fallas en servicios detectadas, reiniciando..."
    
    # Intentar reinicio de servicios individuales primero
    log_message "[RESTART] Reiniciando servicios individuales..."
    systemctl restart axis-config-sync.service
    sleep 5
    systemctl restart axis-neural.service
    sleep 10
    
    # Verificar si funcionó
    if check_service "axis-neural.target" && check_service "axis-config-sync.service" && check_service "axis-neural.service"; then
        log_message "[RESTART] OK: Servicios reiniciados exitosamente"
        return 0
    else
        # Si falla, reiniciar el target completo
        log_message "[RESTART] Reinicio individual falló, reiniciando target completo..."
        systemctl restart axis-neural.target
        sleep 15
        
        if check_service "axis-neural.target"; then
            log_message "[RESTART] OK: Target reiniciado exitosamente"
            return 0
        else
            log_message "[RESTART] ERROR: Fallo crítico en reinicio de servicios"
            return 1
        fi
    fi
}

# Función para verificar si un servicio está activo
check_service() {
    local service_name="$1"
    systemctl is-active --quiet "$service_name"
}

# Función para verificar base de datos
check_database() {
    # Cargar variables de entorno
    if [ -f "/etc/axis-neural/environment" ]; then
        source /etc/axis-neural/environment
    fi
    
    DB_HOST=${DB_HOST:-localhost}
    DB_NAME=${DB_NAME:-camera_events}
    DB_USER=${DB_USER:-nextmez}
    DB_PASSWORD=${DB_PASSWORD:-raspberry}
    
    export PGPASSWORD="$DB_PASSWORD"
    
    if psql -h "$DB_HOST" -U "$DB_USER" -d "$DB_NAME" -c "SELECT 1;" >/dev/null 2>&1; then
        unset PGPASSWORD
        return 0
    else
        unset PGPASSWORD
        return 1
    fi
}

# Función para verificar endpoint local
check_local_endpoint() {
    if [ -f "/etc/axis-neural/environment" ]; then
        source /etc/axis-neural/environment
    fi
    
    local port=${PORT:-8080}
    curl -s -f "http://localhost:$port/" >/dev/null 2>&1
}

# Función para verificar estado de configuración remota
check_config_sync_status() {
    if [ -f "/etc/axis-neural/environment" ]; then
        source /etc/axis-neural/environment
    fi
    
    local port=${PORT:-8080}
    # Intentar consultar el endpoint de estado de configuración
    if curl -s -f "http://localhost:$port/config-status" >/dev/null 2>&1; then
        return 0
    else
        return 1
    fi
}

# Función para mostrar estadísticas del sistema
show_system_status() {
    log_message "=========================================="
    log_message "ESTADO ACTUAL DEL SISTEMA"
    log_message "=========================================="
    
    # Servicios
    log_message "SERVICIOS:"
    local services=("axis-neural.target" "axis-config-sync.service" "axis-neural.service")
    for service in "${services[@]}"; do
        if check_service "$service"; then
            log_message "  $service: ACTIVO"
        else
            log_message "  $service: INACTIVO"
        fi
    done
    
    # Base de datos
    if check_database; then
        log_message "BASE DE DATOS: OK"
    else
        log_message "BASE DE DATOS: ERROR"
    fi
    
    # Endpoint
    if check_local_endpoint; then
        log_message "ENDPOINT LOCAL: OK"
    else
        log_message "ENDPOINT LOCAL: ERROR"
    fi
    
    # Archivos monitoreados
    log_message "ARCHIVOS MONITOREADOS:"
    for file in "${MONITORED_FILES[@]}"; do
        if [ -f "$file" ]; then
            local size=$(stat -c%s "$file" 2>/dev/null)
            local modified=$(stat -c%y "$file" 2>/dev/null | cut -d'.' -f1)
            log_message "  $file: OK (${size}B, mod: $modified)"
        else
            log_message "  $file: NO EXISTE"
        fi
    done
    
    log_message "=========================================="
}

# Función de monitoreo permanente
start_permanent_monitoring() {
    log_message "=========================================="
    log_message "INICIANDO MONITOREO PERMANENTE"
    log_message "=========================================="
    
    # Iniciar monitor de archivos
    if setup_file_monitor; then
        log_message "[MAIN] Monitor de archivos iniciado correctamente"
    else
        log_message "[MAIN] ERROR: No se pudo iniciar monitor de archivos"
        return 1
    fi
    
    # Iniciar monitor de servicios
    monitor_services_daemon &
    MONITOR_PID=$!
    log_message "[MAIN] Monitor de servicios iniciado (PID: $MONITOR_PID)"
    
    log_message "[MAIN] Monitoreo permanente activo - presiona Ctrl+C para detener"
    log_message "=========================================="
    
    # Mantener el proceso principal vivo y mostrar estado cada 5 minutos
    local status_interval=300  # 5 minutos
    while true; do
        sleep $status_interval
        log_message "[MAIN] === ESTADO DE MONITORES ==="
        
        # Verificar que los daemons sigan ejecutándose
        if kill -0 $FILE_MONITOR_PID 2>/dev/null; then
            log_message "[MAIN] Monitor de archivos: ACTIVO (PID: $FILE_MONITOR_PID)"
        else
            log_message "[MAIN] Monitor de archivos: INACTIVO - Reiniciando..."
            setup_file_monitor
        fi
        
        if kill -0 $MONITOR_PID 2>/dev/null; then
            log_message "[MAIN] Monitor de servicios: ACTIVO (PID: $MONITOR_PID)"
        else
            log_message "[MAIN] Monitor de servicios: INACTIVO - Reiniciando..."
            monitor_services_daemon &
            MONITOR_PID=$!
        fi
        
        log_message "[MAIN] === FIN ESTADO ==="
    done
}

# Función principal
main() {
    log_message "=========================================="
    log_message "INICIANDO AXIS BOOTSTRAP & MONITOR PERMANENTE v2.0"
    log_message "=========================================="
    
    # Mostrar información del sistema
    log_message "Directorio de trabajo: $AXIS_DIR"
    log_message "Archivo de log: $LOG_FILE"
    log_message "Intervalo de verificación de servicios: $SERVICE_CHECK_INTERVAL segundos"
    log_message "Archivos monitoreados: ${#MONITORED_FILES[@]}"
    
    # Verificar si necesita ejecutar setup
    if ! is_setup_completed; then
        log_message "Setup no completado, ejecutando instalación automática..."
        
        local attempt=1
        while [ $attempt -le $MAX_SETUP_ATTEMPTS ]; do
            log_message "Intento de setup $attempt/$MAX_SETUP_ATTEMPTS"
            
            if run_automatic_setup; then
                log_message "Setup completado exitosamente"
                break
            else
                log_message "Falló intento $attempt de setup"
                
                if [ $attempt -eq $MAX_SETUP_ATTEMPTS ]; then
                    log_message "CRÍTICO: Agotados intentos de setup automático"
                    exit 1
                fi
                
                attempt=$((attempt + 1))
                log_message "Esperando 60 segundos antes del siguiente intento..."
                sleep 60
            fi
        done
    else
        log_message "Setup ya completado, saltando instalación"
    fi
    
    # Mostrar estado actual del sistema
    show_system_status
    
    # Verificar que servicios estén funcionando después del setup
    log_message "Verificando estado post-setup..."
    sleep 30  # Dar tiempo a que los servicios se inicien
    
    if check_service "axis-neural.target" && check_database; then
        log_message "Sistema funcionando correctamente, iniciando monitoreo permanente..."
        start_permanent_monitoring
    else
        log_message "ERROR: Sistema no funciona correctamente después del setup"
        show_system_status
        exit 1
    fi
}

# Función para manejo de señales
cleanup() {
    log_message "=========================================="
    log_message "Recibida señal de terminación, limpiando..."
    log_message "=========================================="
    
    # Terminar daemons de monitoreo
    if [ -n "$FILE_MONITOR_PID" ] && kill -0 $FILE_MONITOR_PID 2>/dev/null; then
        log_message "[CLEANUP] Terminando monitor de archivos (PID: $FILE_MONITOR_PID)"
        kill $FILE_MONITOR_PID
        wait $FILE_MONITOR_PID 2>/dev/null
    fi
    
    if [ -n "$MONITOR_PID" ] && kill -0 $MONITOR_PID 2>/dev/null; then
        log_message "[CLEANUP] Terminando monitor de servicios (PID: $MONITOR_PID)"
        kill $MONITOR_PID
        wait $MONITOR_PID 2>/dev/null
    fi
    
    # Terminar cualquier proceso inotifywait que pueda quedar
    pkill -f "inotifywait.*axis" 2>/dev/null
    
    log_message "[CLEANUP] Limpieza completada"
    exit 0
}

# Configurar manejadores de señales
trap cleanup SIGTERM SIGINT

# Crear directorio de log
sudo mkdir -p "$(dirname "$LOG_FILE")"
sudo touch "$LOG_FILE"
sudo chmod 644 "$LOG_FILE"

# Verificar que se ejecuta como root
if [ "$(id -u)" -ne 0 ]; then
    log_message "ERROR: Este script debe ejecutarse como root"
    exit 1
fi

# Ejecutar función principal
main