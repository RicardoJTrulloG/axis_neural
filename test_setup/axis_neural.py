#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Servidor HTTP mejorado para recibir datos de cámaras AXIS
# - Guarda datos en PostgreSQL
# - Envía datos a servidor remoto
# - Gestiona estados de sincronización

from flask import Flask, request, jsonify, Response
from flask_cors import CORS
from datetime import datetime, timezone
import os
import json
import psycopg2
import requests
import threading
import time
from psycopg2.extras import RealDictCursor
from gps_reader import GPSReader
import logging
import subprocess
import signal

# Configuración de logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - [AXIS-NEURAL] - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)
gps_reader = GPSReader(port=None, baudrate=9600)

app = Flask(__name__)
CORS(app)
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024  # hasta 100 MB

# PMV
#pmv_controller = None
PMV_AVAILABLE = False
try:
    from pmv_controller import initialize_pmv
    # Inicializar PMV automáticamente
    pmv_controller = initialize_pmv()
    PMV_AVAILABLE = True
    logger.info("Sistema PMV integrado automáticamente")
except Exception as e:
    logger.warning(f"PMV no disponible: {e}")
    PMV_AVAILABLE = False

# Streaming
streaming_process = None
streaming_active = False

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
    
    # Obtener coordenadas GPS actuales
    gps_coords = gps_reader.get_latest_data() if gps_reader else {}
    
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
        'gps_lat': gps_coords.get('lat'),
        'gps_long': gps_coords.get('lon'),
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
            'gps_info': gps_coords,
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

    if pmv_controller and event_data.get('vehicle_plate') and speed and speed > 0:
        try:
            pmv_controller.add_vehicle_detection(
                event_data['vehicle_plate'], 
                speed,
                gps_coords
            )
        except Exception as e:
            logger.warning(f"Error PMV: {e}")
    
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
        # leer desde BD en lugar de variables de entorno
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

def start_streaming():
    """Inicia el streaming con configuración robusta"""
    global streaming_process, streaming_active
    
    if streaming_active:
        logger.info("Streaming ya está activo")
        return True
    
    camera_url = os.environ.get('CAMERA_RTSP_URL', '')
    
    if not camera_url:
        logger.error("CAMERA_RTSP_URL no configurada")
        return False
    
    try:
        # Configuración FFmpeg robusta contra desconexiones
        ffmpeg_cmd = [
            'ffmpeg',
            '-re',  # Leer input a velocidad nativa
            '-i', camera_url,
            '-c:v', 'copy',
            '-c:a', 'copy',
            '-f', 'hls',
            '-hls_time', '3',
            '-hls_list_size', '8',
            '-hls_flags', 'delete_segments+append_list',
            '-hls_segment_type', 'mpegts',
            '-hls_allow_cache', '1',
            '-avoid_negative_ts', 'disabled',
            '-fflags', '+genpts',
            '-use_wallclock_as_timestamps', '1',
            '/tmp/stream.m3u8'
        ]
        
        logger.info("Iniciando streaming con configuración robusta")
        streaming_process = subprocess.Popen(
            ffmpeg_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            preexec_fn=os.setsid
        )
        
        streaming_active = True
        logger.info("Streaming iniciado exitosamente")
        return True
        
    except Exception as e:
        logger.error(f"Error iniciando streaming: {e}")
        return False

def stop_streaming():
    """Detiene el streaming HTTP"""
    global streaming_process, streaming_active
    
    if not streaming_active:
        logger.info("Streaming no está activo")
        return True
    
    try:
        if streaming_process:
            os.killpg(os.getpgid(streaming_process.pid), signal.SIGTERM)
            streaming_process.wait(timeout=10)
            streaming_process = None
        
        streaming_active = False
        # Limpiar archivos temporales
        subprocess.run(['rm', '-f', '/tmp/stream.m3u8', '/tmp/stream*.ts'], check=False)
        logger.info("Streaming HTTP detenido")
        return True
        
    except Exception as e:
        logger.error(f"Error deteniendo streaming: {e}")
        return False

def check_stream_health():
    """Verificación más robusta de la salud del stream"""
    try:
        if not streaming_active:
            return True
        
        # 1. Verificar que el proceso FFmpeg sigue vivo
        global streaming_process
        if streaming_process and streaming_process.poll() is not None:
            logger.warning("HEALTH: Proceso FFmpeg terminado inesperadamente")
            return False
        
        # 2. Verificar archivos de segmentos recientes
        import glob
        segments = glob.glob('/tmp/stream*.ts')
        if not segments:
            logger.warning("HEALTH: No hay segmentos disponibles")
            return False
        
        # 3. Verificar playlist M3U8
        playlist_path = '/tmp/stream.m3u8'
        if not os.path.exists(playlist_path):
            logger.warning("HEALTH: Playlist M3U8 no existe")
            return False
        
        # 4. Verificar edad del playlist (debe actualizarse frecuentemente)
        playlist_age = time.time() - os.path.getmtime(playlist_path)
        if playlist_age > 15:  # Playlist debe actualizarse cada ~3-4 segundos
            logger.warning(f"HEALTH: Playlist obsoleto hace {playlist_age:.1f} segundos")
            return False
        
        # 5. Verificar segmentos recientes
        latest_segment = max(segments, key=os.path.getmtime)
        segment_age = time.time() - os.path.getmtime(latest_segment)
        if segment_age > 20:
            logger.warning(f"HEALTH: Último segmento hace {segment_age:.1f} segundos")
            return False
        
        logger.debug("HEALTH: Stream funcionando correctamente")
        return True
        
    except Exception as e:
        logger.error(f"HEALTH: Error verificando salud: {e}")
        return False

def force_restart_streaming():
    """Reinicio forzado más agresivo"""
    logger.warning("WATCHDOG: Ejecutando reinicio forzado...")
    
    # 1. Terminar proceso FFmpeg agresivamente
    global streaming_process, streaming_active
    
    if streaming_process:
        try:
            # Terminar grupo de procesos
            os.killpg(os.getpgid(streaming_process.pid), signal.SIGTERM)
            streaming_process.wait(timeout=5)
        except:
            try:
                # SIGKILL si SIGTERM no funciona
                os.killpg(os.getpgid(streaming_process.pid), signal.SIGKILL)
            except:
                pass
        streaming_process = None
    
    # 2. Matar cualquier proceso FFmpeg suelto
    try:
        subprocess.run(['pkill', '-f', 'ffmpeg.*stream'], check=False)
        time.sleep(2)
    except:
        pass
    
    # 3. Limpiar archivos
    try:
        subprocess.run(['rm', '-f', '/tmp/stream*'], check=False)
        time.sleep(1)
    except:
        pass
    
    # 4. Reset estado
    streaming_active = False
    time.sleep(3)
    
    # 5. Reiniciar
    success = start_streaming()
    if success:
        logger.info("WATCHDOG: Reinicio forzado exitoso")
    else:
        logger.error("WATCHDOG: Falló el reinicio forzado")
    
    return success

def streaming_watchdog():
    """Watchdog mejorado con verificación más frecuente"""
    logger.info("WATCHDOG: Iniciado - verificando cada 30 segundos")
    
    consecutive_failures = 0
    
    while True:
        try:
            if streaming_active:
                logger.debug("WATCHDOG: Verificando salud del stream...")
                
                if check_stream_health():
                    consecutive_failures = 0
                    logger.debug("WATCHDOG: Stream saludable")
                else:
                    consecutive_failures += 1
                    logger.warning(f"WATCHDOG: Falla #{consecutive_failures} detectada")
                    
                    if consecutive_failures >= 2:  # 2 fallas consecutivas = reinicio
                        force_restart_streaming()
                        consecutive_failures = 0
                    else:
                        logger.info("WATCHDOG: Esperando siguiente verificación antes de reiniciar")
            else:
                consecutive_failures = 0
                logger.debug("WATCHDOG: Stream no activo")
            
            time.sleep(30)  # Verificar cada 30 segundos en lugar de 60
            
        except Exception as e:
            logger.error(f"WATCHDOG: Error crítico: {e}")
            time.sleep(30)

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

                if event_data.get('gps_lat') and event_data.get('gps_long'):
                    try:
                        conn = db_manager.get_connection()
                        cur = conn.cursor()

                        gps_info = event_data.get('additional_data', {}).get('gps_info', {})
                        
                        gps_log_data = {
                            'gps_lat': event_data.get('gps_lat'),
                            'gps_long': event_data.get('gps_long'),
                            'gps_status': gps_info.get('status', 'unknown'),
                            'gps_satellites': gps_info.get('satellites', 0),
                            'gps_quality': gps_info.get('quality', 0),
                            'log_type': 'gps_update',
                            'event_id': event_id
                        }
                        
                        cur.execute("""
                            INSERT INTO logs (device_id, state, message, additional_data, "createdAt", "updatedAt")
                            VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                        """, (
                            int(os.environ.get("ID", "3")),
                            'info',
                            f'GPS actualizado desde evento {event_id}',
                            json.dumps(gps_log_data, default=str)
                        ))
                        
                        conn.commit()
                        cur.close()
                        conn.close()
                        
                        logger.debug(f"Coordenadas GPS guardadas en logs para heartbeat")
                    
                    except Exception as e:
                        logger.warning(f"Error guardando GPS en logs: {e}")
            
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

@app.route("/streaming/start", methods=["POST"])
def start_streaming_endpoint():
    """Endpoint para iniciar streaming"""
    try:
        if start_streaming():
            return jsonify({
                "status": "ok", 
                "message": "Streaming iniciado",
                "streaming_url": f"rtsp://{os.environ.get('VPN_IP', 'RASPBERRY_VPN_IP')}:{os.environ.get('STREAMING_PORT', '8554')}/live"
            }), 200
        else:
            return jsonify({"status": "error", "message": "Error iniciando streaming"}), 500
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/streaming/stop", methods=["POST"])
def stop_streaming_endpoint():
    """Endpoint para detener streaming"""
    try:
        if stop_streaming():
            return jsonify({"status": "ok", "message": "Streaming detenido"}), 200
        else:
            return jsonify({"status": "error", "message": "Error deteniendo streaming"}), 500
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/streaming/status", methods=["GET"])
def streaming_status():
    """Endpoint para verificar estado del streaming"""
    vpn_ip = os.environ.get('VPN_IP', '10.0.0.2')
    port = os.environ.get('PORT', '8080')
    return jsonify({
        "status": "ok",
        "streaming_active": streaming_active,
        "streaming_urls": {
            "http_direct": f"http://{vpn_ip}:{port}/stream",
            "hls_playlist": f"http://{vpn_ip}:{port}/stream/hls"
        } if streaming_active else None,
        "camera_url": os.environ.get('CAMERA_RTSP_URL', 'No configurada')
    }), 200

@app.route("/stream")
def video_feed():
    """Stream HTTP directo desde la cámara usando FFmpeg pipe"""
    try:
        camera_url = os.environ.get('CAMERA_RTSP_URL', '')
        if not camera_url:
            return "Camera URL not configured", 400
        
        def generate():
            cmd = [
                'ffmpeg',
                '-i', camera_url,
                '-vcodec', 'copy',
                '-acodec', 'copy',
                '-f', 'mpegts',
                '-'
            ]
            
            process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            
            try:
                while True:
                    data = process.stdout.read(8192)
                    if not data:
                        break
                    yield data
            finally:
                process.terminate()
                process.wait()
        
        return Response(generate(), mimetype='video/mp2t')
    except Exception as e:
        return f"Error: {str(e)}", 500

@app.route("/stream/hls")
def hls_playlist():
    """Servir playlist HLS con URLs absolutas"""
    try:
        if not streaming_active:
            return "Streaming not active", 400
        
        playlist_path = '/tmp/stream.m3u8'
        if not os.path.exists(playlist_path):
            return "Stream not ready yet, wait a few seconds", 404
            
        with open(playlist_path, 'r') as f:
            content = f.read()
        
        # Reemplazar nombres de archivo por URLs completas
        import re
        content = re.sub(r'(stream\d+\.ts)', r'/stream/segment/\1', content)
        
        return Response(content, mimetype='application/vnd.apple.mpegurl')
    except Exception as e:
        logger.error(f"Error serving HLS playlist: {e}")
        return f"Error: {str(e)}", 500

@app.route("/stream/segment/<filename>")
def hls_segment(filename):
    """Servir segmentos HLS"""
    try:
        if not streaming_active:
            return "Streaming not active", 400
            
        # Usar la ubicación correcta
        filepath = f'/tmp/{filename}'
        if not os.path.exists(filepath):
            return "Segment not found", 404
            
        with open(filepath, 'rb') as f:
            content = f.read()
            
        return Response(content, mimetype='video/mp2ts')
    except Exception as e:
        logger.error(f"Error serving segment: {e}")
        return f"Error: {str(e)}", 500

@app.route("/player")
def video_player():
    """Servir reproductor HTML directamente"""
    vpn_ip = os.environ.get('VPN_IP', '10.0.0.2')
    port = os.environ.get('PORT', '8080')
    
    html_content = f'''
<!DOCTYPE html>
<html>
<head>
    <title>AXIS Camera Stream - Live</title>
    <script src="https://cdn.jsdelivr.net/npm/hls.js@latest"></script>
    <style>
        body {{ font-family: Arial, sans-serif; margin: 20px; background: #f0f0f0; }}
        .container {{ max-width: 1200px; margin: 0 auto; background: white; padding: 20px; border-radius: 8px; box-shadow: 0 2px 10px rgba(0,0,0,0.1); }}
        #video {{ width: 100%; max-width: 800px; height: auto; background: #000; border-radius: 4px; }}
        .controls {{ margin: 20px 0; }}
        button {{ background: #4CAF50; color: white; border: none; padding: 10px 20px; margin: 5px; border-radius: 4px; cursor: pointer; }}
        button:hover {{ background: #45a049; }}
        .status {{ margin: 10px 0; padding: 10px; background: #e8f5e8; border-radius: 4px; font-family: monospace; }}
        .error {{ background: #ffe8e8; color: #d63384; }}
        .success {{ background: #d4edda; color: #0f5132; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>📹 AXIS Camera Live Stream</h1>
        
        <video id="video" controls muted></video>
        
        <div class="controls">
            <button onclick="startStream()">▶️ Iniciar Stream</button>
            <button onclick="stopStream()">⏹️ Detener Stream</button>
            <button onclick="reloadStream()">🔄 Recargar</button>
            <button onclick="checkStatus()">📊 Estado</button>
        </div>
        
        <div id="status" class="status">
            Cargando reproductor...
        </div>
        
        <div>
            <h3>Enlaces directos:</h3>
            <ul>
                <li><a href="/stream/hls" target="_blank">Playlist HLS (M3U8)</a></li>
                <li><a href="/stream" target="_blank">Stream directo (MPEGTS)</a></li>
                <li><a href="/streaming/status" target="_blank">Estado API</a></li>
            </ul>
        </div>
    </div>

    <script>
        const video = document.getElementById('video');
        const statusDiv = document.getElementById('status');
        let hls;
        
        function updateStatus(message, type = 'info') {{
            const timestamp = new Date().toLocaleTimeString();
            statusDiv.className = 'status ' + (type === 'error' ? 'error' : type === 'success' ? 'success' : '');
            statusDiv.innerHTML = timestamp + ' - ' + message;
            console.log(message);
        }}
        
        function setupHLS() {{
            if (Hls.isSupported()) {{
                hls = new Hls({{
                    debug: false,
                    lowLatencyMode: false,  
                    backBufferLength: 30,   
                    maxBufferLength: 60,
                    maxMaxBufferLength: 120,
                    maxBufferSize: 60 * 1000 * 1000,
                    maxBufferHole: 0.5,
                    startLevel: -1,
                    capLevelToPlayerSize: false
                }});
                
                hls.loadSource('/stream/hls');
                hls.attachMedia(video);
                
                hls.on(Hls.Events.MANIFEST_PARSED, function() {{
                    updateStatus('✅ Stream cargado correctamente', 'success');
                    video.play().catch(e => {{
                        updateStatus('ℹ️ Click para reproducir (autoplay bloqueado)', 'info');
                    }});
                }});
                
                hls.on(Hls.Events.ERROR, function(event, data) {{
                    console.error('HLS Error:', data);
                    if (data.fatal) {{
                        updateStatus('❌ Error fatal: ' + data.type, 'error');
                        switch(data.type) {{
                            case Hls.ErrorTypes.NETWORK_ERROR:
                                updateStatus('🔄 Error de red, reintentando...', 'error');
                                hls.startLoad();
                                break;
                            case Hls.ErrorTypes.MEDIA_ERROR:
                                updateStatus('🔄 Error de media, recuperando...', 'error');
                                hls.recoverMediaError();
                                break;
                            default:
                                updateStatus('💥 Error irrecuperable', 'error');
                                hls.destroy();
                                break;
                        }}
                    }}
                }});
                
            }} else if (video.canPlayType('application/vnd.apple.mpegurl')) {{
                video.src = '/stream/hls';
                updateStatus('🍎 Usando reproductor Safari nativo', 'success');
            }} else {{
                updateStatus('❌ Tu navegador no soporta HLS', 'error');
            }}
        }}
        
        async function startStream() {{
            try {{
                updateStatus('🔄 Iniciando streaming...');
                const response = await fetch('/streaming/start', {{
                    method: 'POST'
                }});
                const data = await response.json();
                
                if (data.status === 'ok') {{
                    updateStatus('✅ Streaming iniciado, esperando segmentos...', 'success');
                    setTimeout(() => {{
                        setupHLS();
                    }}, 3000);
                }} else {{
                    updateStatus('❌ Error iniciando: ' + data.message, 'error');
                }}
            }} catch (error) {{
                updateStatus('❌ Error de conexión: ' + error.message, 'error');
            }}
        }}
        
        async function stopStream() {{
            try {{
                if (hls) {{
                    hls.destroy();
                }}
                const response = await fetch('/streaming/stop', {{
                    method: 'POST'
                }});
                updateStatus('⏹️ Streaming detenido');
            }} catch (error) {{
                updateStatus('❌ Error deteniendo: ' + error.message, 'error');
            }}
        }}
        
        function reloadStream() {{
            updateStatus('🔄 Recargando stream...');
            if (hls) {{
                hls.destroy();
            }}
            setTimeout(setupHLS, 2000);
        }}
        
        async function checkStatus() {{
            try {{
                const response = await fetch('/streaming/status');
                const data = await response.json();
                updateStatus('📊 Estado: ' + (data.streaming_active ? 'Activo ✅' : 'Inactivo ❌'), 
                           data.streaming_active ? 'success' : 'error');
            }} catch (error) {{
                updateStatus('❌ Error consultando estado: ' + error.message, 'error');
            }}
        }}
        
        // Auto-inicialización
        window.onload = function() {{
            updateStatus('🚀 Iniciando reproductor...');
            checkStatus();
            // Auto-setup si ya está activo
            setTimeout(() => {{
                fetch('/streaming/status')
                    .then(r => r.json())
                    .then(data => {{
                        if (data.streaming_active) {{
                            setupHLS();
                        }}
                    }})
                    .catch(e => console.log('Status check failed:', e));
            }}, 1000);
        }}
    </script>
</body>
</html>'''
    
    return html_content

@app.route("/streaming/health", methods=["GET"])
def streaming_health():
    """Endpoint para verificar salud del streaming"""
    try:
        is_healthy = check_stream_health()
        
        # Información adicional
        segments = []
        try:
            import glob
            segment_files = glob.glob('/tmp/stream*.ts')
            for seg in sorted(segment_files)[-3:]:  # Últimos 3 segmentos
                age = time.time() - os.path.getmtime(seg)
                segments.append({
                    'file': os.path.basename(seg),
                    'age_seconds': round(age, 1)
                })
        except:
            pass
        
        return jsonify({
            "status": "ok",
            "healthy": is_healthy,
            "streaming_active": streaming_active,
            "recent_segments": segments,
            "timestamp": datetime.now().isoformat()
        }), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/streaming/restart", methods=["POST"])
def restart_streaming():
    """Endpoint para reiniciar streaming manualmente"""
    try:
        logger.info("Reinicio manual de streaming solicitado")
        stop_streaming()
        time.sleep(3)
        success = start_streaming()
        
        if success:
            return jsonify({"status": "ok", "message": "Streaming reiniciado"}), 200
        else:
            return jsonify({"status": "error", "message": "Error reiniciando"}), 500
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# Inicializar PMV
if PMV_AVAILABLE:
    try:
        initialize_pmv()
        # Iniciar worker PMV
        pmv_thread = threading.Thread(target=pmv_worker, daemon=True)
        pmv_thread.start()
        logger.info("Sistema PMV inicializado")
    except Exception as e:
        logger.error(f"Error inicializando PMV: {e}")

if __name__ == "__main__":
    # Crear tablas al iniciar
    db_manager.create_tables()
    
    # Mostrar configuración inicial detallada
    logger.info("=== CONFIGURACIÓN INICIAL DETALLADA ===")
    push_freq = get_current_push_frequency()
    logger.info(f"Push frequency efectiva: {push_freq}s")
    logger.info("=====================================")

    # Iniciar GPS
    if gps_reader:
        gps_reader.start_reading()
        logger.info("GPS Reader iniciado para eventos de cámara")
    
    # Iniciar worker de sincronización
    sync_thread = threading.Thread(target=sync_worker, daemon=True)
    sync_thread.start()

    # Iniciar watchdog en hilo separado
    watchdog_thread = threading.Thread(target=streaming_watchdog, daemon=True)
    watchdog_thread.start()
    logger.info("Watchdog de streaming iniciado")
    
    port = int(os.environ.get("PORT", "8080"))
    logger.info(f"Iniciando servidor en puerto {port}")
    logger.info("Endpoints disponibles:")
    logger.info(f"  GET /             - Health check con frecuencias")
    logger.info(f"  POST /            - Recibir datos de cámaras")
    logger.info(f"  GET /config-status - Estado actual de configuración")
    logger.info(f"  GET /stats        - Estadísticas de eventos")
    logger.info(f"  POST /sync        - Sincronización manual")
    
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)