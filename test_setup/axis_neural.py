#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Servidor HTTP mejorado para recibir datos de cámaras AXIS
# - Guarda datos en PostgreSQL
# - Envía datos a servidor remoto
# - Gestiona estados de sincronización

from flask import Flask, request, jsonify
from datetime import datetime, timezone
import os
import json
import psycopg2
import requests
import threading
import time
from psycopg2.extras import RealDictCursor
import logging

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024  # hasta 100 MB

# Configuración de base de datos
DB_CONFIG = {
    'host': os.environ.get('DB_HOST', 'localhost'),
    'database': os.environ.get('DB_NAME', 'camera_events'),
    'user': os.environ.get('DB_USER', 'nextmez'),
    'password': os.environ.get('DB_PASSWORD', 'raspberry'),
    'port': int(os.environ.get('DB_PORT', '5432'))
}

# Configuración del servidor remoto
REMOTE_SERVER_URL = os.environ.get("REMOTE_SERVER_URL", f"http://{os.environ.get('IP_SERVER', '168.231.72.149')}:{os.environ.get('PORT_SERVER', '3000')}")
REMOTE_API_ENDPOINT = "/event/sync"

# Configuración de logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - [AXIS-NEURAL] - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Log inicial de configuración
logger.info("===== INICIO AXIS NEURAL =====")
logger.info(f"Base de datos: {DB_CONFIG['database']} en {DB_CONFIG['host']}:{DB_CONFIG['port']}")
logger.info(f"Servidor remoto: {REMOTE_SERVER_URL}")
logger.info(f"Variables de frecuencia iniciales:")
logger.info(f"  PUSH_FREQUENCY: {os.environ.get('PUSH_FREQUENCY', 'NO DEFINIDA')}")
logger.info(f"  PULL_FREQUENCY: {os.environ.get('PULL_FREQUENCY', 'NO DEFINIDA')}")
logger.info(f"  ALIVE_FREQUENCY: {os.environ.get('ALIVE_FREQUENCY', 'NO DEFINIDA')}")
logger.info("===============================")

class DatabaseManager:
    def __init__(self, config):
        self.config = config
    
    def get_connection(self):
        return psycopg2.connect(**self.config)
    
    def create_tables(self):
        """Crea las tablas necesarias si no existen"""
        create_table_sql = """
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
        """
        
        try:
            conn = self.get_connection()
            cur = conn.cursor()
            cur.execute(create_table_sql)
            conn.commit()
            cur.close()
            conn.close()
            logger.info("Tablas creadas/verificadas correctamente")
        except Exception as e:
            logger.error(f"Error creando tablas: {e}")
    
    def insert_event(self, event_data):
        """Inserta un nuevo evento en la base de datos"""
        insert_sql = """
        INSERT INTO "Events_local_devices" 
        (lat, long, gps_lat, gps_long, speed, event_date, check_point_id, 
         vehicle_plate, vehicle_lane_id, vehicle_make, vehicle_model, 
         vehicle_class, vehicle_color, additional_data, state)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id;
        """
        
        try:
            conn = self.get_connection()
            cur = conn.cursor()
            cur.execute(insert_sql, (
                event_data.get('lat'),
                event_data.get('long'),
                event_data.get('gps_lat'),
                event_data.get('gps_long'),
                event_data.get('speed'),
                event_data.get('event_date'),
                event_data.get('check_point_id'),
                event_data.get('vehicle_plate'),
                event_data.get('vehicle_lane_id'),
                event_data.get('vehicle_make'),
                event_data.get('vehicle_model'),
                event_data.get('vehicle_class'),
                event_data.get('vehicle_color'),
                json.dumps(event_data.get('additional_data')),
                'pending'
            ))
            event_id = cur.fetchone()[0]
            conn.commit()
            cur.close()
            conn.close()
            logger.info(f"Evento insertado con ID: {event_id}")
            return event_id
        except Exception as e:
            logger.error(f"Error insertando evento: {e}")
            return None
    
    def update_event_state(self, event_id, state):
        """Actualiza el estado de un evento"""
        update_sql = """
        UPDATE "Events_local_devices" 
        SET state = %s
        WHERE id = %s;
        """
        
        try:
            conn = self.get_connection()
            cur = conn.cursor()
            cur.execute(update_sql, (state, event_id))
            conn.commit()
            cur.close()
            conn.close()
            logger.debug(f"Estado actualizado para evento {event_id}: {state}")
            return True
        except Exception as e:
            logger.error(f"Error actualizando estado: {e}")
            return False
    
    def get_pending_events(self):
        """Obtiene eventos pendientes de sincronizar"""
        select_sql = """
        SELECT * FROM "Events_local_devices" 
        WHERE state = 'pending' 
        ORDER BY created_at ASC
        LIMIT 100;
        """
        
        try:
            conn = self.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(select_sql)
            events = cur.fetchall()
            cur.close()
            conn.close()
            return events
        except Exception as e:
            logger.error(f"Error obteniendo eventos pendientes: {e}")
            return []

class RemoteSync:
    def __init__(self, base_url, endpoint, db_manager):
        self.base_url = base_url
        self.endpoint = endpoint
        self.db_manager = db_manager
        self.session = requests.Session()
        self.session.timeout = 15
    
    def format_event_for_remote(self, event_data):
        """Formatea un evento para envío al servidor remoto"""
        # Convertir event_date a string si es datetime
        event_date = event_data.get('event_date')
        if hasattr(event_date, 'strftime'):
            event_date_str = event_date.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]  # Formato con 3 decimales
        else:
            event_date_str = str(event_date) if event_date else ''
        
        # Preparar additional_data
        additional_data = event_data.get('additional_data', {})
        if isinstance(additional_data, dict):
            additional_data_str = json.dumps(additional_data)
        else:
            additional_data_str = str(additional_data) if additional_data else '{}'
        
        # Convertir lane_id a entero
        lane_id = event_data.get('vehicle_lane_id', '')
        lane_id_int = 1  # Valor por defecto
        if lane_id:
            try:
                # Si es un número, usarlo directamente
                lane_id_int = int(lane_id)
            except ValueError:
                # Si es texto como "LANE2", extraer el número
                import re
                match = re.search(r'\d+', str(lane_id))
                if match:
                    lane_id_int = int(match.group())
                else:
                    lane_id_int = 1  # Valor por defecto si no se puede extraer
        
        return {
            'lat': float(event_data.get('lat') or 0.0),
            'long': float(event_data.get('long') or 0.0),
            'gps_lat': float(event_data.get('gps_lat') or 0.0),
            'gps_long': float(event_data.get('gps_long') or 0.0),
            'speed': float(event_data.get('speed') or 0.0),
            'event_date': event_date_str,
            'check_point_id': int(os.environ.get("ID", "3")),
            'vehicles': {
                'plate': str(event_data.get('vehicle_plate', '')),
                'lane_id': lane_id_int,
                'make': str(event_data.get('vehicle_make', '')),
                'model': str(event_data.get('vehicle_model', '')),
                'class': str(event_data.get('vehicle_class', '')),
                'color': str(event_data.get('vehicle_color', ''))
            },
            'additional_data': additional_data_str
        }
    
    def send_events_batch(self, events_data):
        """Envía un lote de eventos al servidor remoto"""
        if not events_data:
            return True, 0
            
        url = f"{self.base_url}{self.endpoint}"
        
        try:
            # Formatear eventos para el servidor remoto
            remote_data = []
            event_ids = []
            
            for event in events_data:
                formatted_event = self.format_event_for_remote(event)
                remote_data.append(formatted_event)
                event_ids.append(event['id'])
            
            logger.info(f"Enviando {len(remote_data)} eventos al servidor remoto")
            logger.debug(f"URL: {url}")
            
            # Enviar petición POST
            response = self.session.post(
                url, 
                json=remote_data,
                headers={
                    'Content-Type': 'application/json',
                    'User-Agent': 'AXIS-Camera-Sync/1.0'
                }
            )
            
            if response.status_code == 200:
                # Marcar eventos como sincronizados
                for event_id in event_ids:
                    self.db_manager.update_event_state(event_id, 'synced')
                logger.info(f"Lote de {len(event_ids)} eventos sincronizado exitosamente")
                return True, len(event_ids)
            else:
                logger.warning(f"Error enviando lote: {response.status_code} - {response.text}")
                return False, 0
                
        except requests.exceptions.RequestException as e:
            logger.error(f"Error de conexión enviando lote: {e}")
            return False, 0
        except Exception as e:
            logger.error(f"Error inesperado enviando lote: {e}")
            return False, 0
    
    def sync_pending_events(self):
        """Sincroniza eventos pendientes en lotes"""
        pending_events = self.db_manager.get_pending_events()
        
        if not pending_events:
            logger.debug("No hay eventos pendientes para sincronizar")
            return
        
        logger.info(f"Iniciando sincronización de {len(pending_events)} eventos pendientes")
        
        # Procesar en lotes de 10 eventos
        batch_size = 10
        total_synced = 0
        
        for i in range(0, len(pending_events), batch_size):
            batch = pending_events[i:i + batch_size]
            success, synced_count = self.send_events_batch(batch)
            total_synced += synced_count
            
            if success:
                logger.info(f"Lote {i//batch_size + 1} enviado exitosamente ({synced_count} eventos)")
            else:
                logger.warning(f"Falló el envío del lote {i//batch_size + 1}")
            
            # Pausa entre lotes para no saturar el servidor
            time.sleep(1)
        
        logger.info(f"Sincronización completada: {total_synced}/{len(pending_events)} eventos sincronizados")

# Inicializar componentes
db_manager = DatabaseManager(DB_CONFIG)
remote_sync = RemoteSync(REMOTE_SERVER_URL, REMOTE_API_ENDPOINT, db_manager)

def parse_camera_data(data):
    """Extrae y convierte los datos de la cámara al formato requerido"""
    # Los datos vienen en el campo 'infoplate'
    infoplate = data.get('infoplate', {})
    
    # Convertir fecha y hora
    date_hour = infoplate.get('DateHour', '')
    event_date = None
    if date_hour:
        try:
            # Formato: "2025-09-01 14:54:09.355"
            event_date = datetime.strptime(date_hour, "%Y-%m-%d %H:%M:%S.%f")
        except:
            try:
                event_date = datetime.strptime(date_hour, "%Y-%m-%d %H:%M:%S")
            except:
                event_date = datetime.now()
    else:
        event_date = datetime.now()
    
    # Extraer coordenadas GPS si están disponibles
    gps_lat = None
    gps_long = None
    if infoplate.get('GPSLat') and infoplate.get('GPSLon'):
        try:
            gps_lat = float(infoplate.get('GPSLat'))
            gps_long = float(infoplate.get('GPSLon'))
        except:
            pass
    
    # Extraer velocidad
    speed = None
    if infoplate.get('Speed'):
        try:
            speed = float(infoplate.get('Speed'))
        except:
            speed = 0.0
    
    # Preparar datos del evento
    event_data = {
        'lat': None,  # Coordenadas fijas de la cámara (configurar según ubicación)
        'long': None,
        'gps_lat': gps_lat,
        'gps_long': gps_long,
        'speed': speed,
        'event_date': event_date,
        'check_point_id': int(os.environ.get("ID", "3")),
        'vehicle_plate': infoplate.get('Plate', ''),
        'vehicle_lane_id': infoplate.get('LaneName', ''),
        'vehicle_make': infoplate.get('VehicleMake', 'UNKNOWN'),
        'vehicle_model': infoplate.get('VehicleModel', 'UNKNOWN'),
        'vehicle_class': infoplate.get('Type', 'UNKNOWN'),
        'vehicle_color': infoplate.get('VehicleColor', 'UNKNOWN'),
        'additional_data': {
            'original_data': data,
            'confidence': infoplate.get('Confidence', ''),
            'country': infoplate.get('Country', ''),
            'image_path': infoplate.get('Path', ''),
            'vehicle_class_confidence': infoplate.get('VehicleClassConfidence', ''),
            'char_confidence': infoplate.get('CharConfidence', ''),
            'proc_time': infoplate.get('ProcTime', 0),
            'char_height': infoplate.get('CharHeight', 0),
            'image_coordinates': {
                'left': infoplate.get('ImageLeft', 0),
                'top': infoplate.get('ImageTop', 0),
                'width': infoplate.get('ImageWidth', 0),
                'height': infoplate.get('ImageHeight', 0)
            }
        }
    }
    
    return event_data

def sync_worker():
    """Worker thread para sincronización periódica"""
    logger.info("Worker de sincronización iniciado")
    
    while True:
        try:
            remote_sync.sync_pending_events()
            
            # Leer frecuencia desde base de datos o variables de entorno
            push_frequency = get_current_push_frequency()
            logger.debug(f"Próxima sincronización en {push_frequency} segundos")
            time.sleep(push_frequency)
            
        except Exception as e:
            logger.error(f"Error en worker de sincronización: {e}")
            time.sleep(60)  # Valor por defecto en caso de error

def get_current_push_frequency():
    """Obtiene la frecuencia actual siempre desde BD con logging detallado"""
    logger.debug("[FREQ] === OBTENIENDO PUSH_FREQUENCY ===")
    
    try:
        # SIEMPRE leer desde BD en lugar de variables de entorno
        logger.debug("[FREQ] Consultando base de datos directamente...")
        
        conn = db_manager.get_connection()
        cur = conn.cursor()
        checkpoint_id = int(os.environ.get("ID", "3"))
        
        logger.debug(f"[FREQ] Consultando BD para checkpoint_id: {checkpoint_id}")
        
        cur.execute("SELECT push_frequency, pull_frequency, alive_frequency FROM checkpoints WHERE id = %s;", (checkpoint_id,))
        result = cur.fetchone()
        cur.close()
        conn.close()
        
        if result:
            db_push_freq, db_pull_freq, db_alive_freq = result
            logger.info(f"[FREQ] Frecuencias ACTUALES desde BD:")
            logger.info(f"[FREQ]   push_frequency: {db_push_freq}")
            logger.info(f"[FREQ]   pull_frequency: {db_pull_freq}")
            logger.info(f"[FREQ]   alive_frequency: {db_alive_freq}")
            
            final_freq = db_push_freq if db_push_freq else 60
            logger.info(f"[FREQ] Usando frecuencia desde BD: {final_freq}s")
            return final_freq
        else:
            logger.warning(f"[FREQ] No se encontró configuración en BD para checkpoint {checkpoint_id}")
            return 60
        
    except Exception as e:
        logger.warning(f"[FREQ] Error leyendo push_frequency, usando valor por defecto (60s): {e}")
        return 60

@app.route("/", methods=["GET"])
def health():
    # Mostrar estado de variables de frecuencia en el health check
    push_freq = get_current_push_frequency()
    return jsonify({
        "status": "ok", 
        "message": "receiver ready",
        "current_frequencies": {
            "push_frequency": push_freq,
            "pull_frequency": os.environ.get('PULL_FREQUENCY', 'NO DEFINIDA'),
            "alive_frequency": os.environ.get('ALIVE_FREQUENCY', 'NO DEFINIDA')
        }
    }), 200

@app.route("/", methods=["POST"])
def receive():
    # Procesar datos recibidos
    data = {}
    
    if request.is_json:
        data = request.get_json(silent=True) or {}
    elif request.mimetype in ("application/x-www-form-urlencoded", "text/plain"):
        data = {k: v for k, v in request.form.items()}
    elif request.mimetype and request.mimetype.startswith("multipart/"):
        data = {k: v for k, v in request.form.items()}

    # Procesar datos de la cámara y guardar en base de datos
    event_id = None
    files_received = len(request.files)
    
    if data:
        try:
            event_data = parse_camera_data(data)
            event_id = db_manager.insert_event(event_data)
            
            if event_id:
                logger.info(f"Evento insertado con ID: {event_id} - Placa: {event_data.get('vehicle_plate', 'N/A')}")
            
        except Exception as e:
            logger.error(f"Error procesando datos de cámara: {e}")

    # Respuesta al dispositivo
    response_data = {
        "status": "ok",
        "received": {
            "json_or_form": bool(data),
            "files": files_received,
        },
        "event_id": event_id
    }
    
    return jsonify(response_data), 200

@app.route("/sync", methods=["POST"])
def manual_sync():
    """Endpoint para sincronización manual"""
    try:
        remote_sync.sync_pending_events()
        return jsonify({"status": "ok", "message": "Synchronization completed"}), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/config-status", methods=["GET"])
def config_status():
    """Endpoint para verificar el estado actual de la configuración"""
    try:
        current_vars = {
            "PUSH_FREQUENCY": os.environ.get('PUSH_FREQUENCY', 'NO DEFINIDA'),
            "PULL_FREQUENCY": os.environ.get('PULL_FREQUENCY', 'NO DEFINIDA'),
            "ALIVE_FREQUENCY": os.environ.get('ALIVE_FREQUENCY', 'NO DEFINIDA'),
            "REMOTE_SERVER_URL": os.environ.get('REMOTE_SERVER_URL', 'NO DEFINIDA'),
            "ID": os.environ.get('ID', 'NO DEFINIDA')
        }
        
        # Leer también de la base de datos
        conn = db_manager.get_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        checkpoint_id = int(os.environ.get("ID", "3"))
        cur.execute("SELECT push_frequency, pull_frequency, alive_frequency, ip_server, port_server FROM checkpoints WHERE id = %s;", (checkpoint_id,))
        db_config = cur.fetchone()
        cur.close()
        conn.close()
        
        db_vars = {}
        if db_config:
            db_vars = {
                "push_frequency": db_config.get('push_frequency'),
                "pull_frequency": db_config.get('pull_frequency'),
                "alive_frequency": db_config.get('alive_frequency'),
                "ip_server": db_config.get('ip_server'),
                "port_server": db_config.get('port_server')
            }
        
        return jsonify({
            "status": "ok",
            "environment_variables": current_vars,
            "database_config": db_vars,
            "timestamp": datetime.now().isoformat()
        }), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/stats", methods=["GET"])
def stats():
    """Endpoint para estadísticas"""
    try:
        conn = db_manager.get_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        
        # Contar eventos por estado
        cur.execute("""
            SELECT state, COUNT(*) as count 
            FROM "Events_local_devices" 
            GROUP BY state;
        """)
        state_counts = dict(cur.fetchall())
        
        # Eventos recientes
        cur.execute("""
            SELECT COUNT(*) as count 
            FROM "Events_local_devices" 
            WHERE created_at > NOW() - INTERVAL '1 hour';
        """)
        recent_count = cur.fetchone()['count']
        
        cur.close()
        conn.close()
        
        return jsonify({
            "status": "ok",
            "stats": {
                "by_state": state_counts,
                "recent_events": recent_count
            }
        }), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

if __name__ == "__main__":
    # Crear tablas al iniciar
    db_manager.create_tables()
    
    # Mostrar configuración inicial detallada
    logger.info("=== CONFIGURACIÓN INICIAL DETALLADA ===")
    push_freq = get_current_push_frequency()
    logger.info(f"Push frequency efectiva: {push_freq}s")
    logger.info("=====================================")
    
    # Iniciar worker de sincronización
    sync_thread = threading.Thread(target=sync_worker, daemon=True)
    sync_thread.start()
    
    port = int(os.environ.get("PORT", "8080"))
    logger.info(f"Iniciando servidor en puerto {port}")
    logger.info("Endpoints disponibles:")
    logger.info(f"  GET /             - Health check con frecuencias")
    logger.info(f"  POST /            - Recibir datos de cámaras")
    logger.info(f"  GET /config-status - Estado actual de configuración")
    logger.info(f"  GET /stats        - Estadísticas de eventos")
    logger.info(f"  POST /sync        - Sincronización manual")
    
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)