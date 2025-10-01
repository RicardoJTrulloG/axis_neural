#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import json
import time
import threading
import subprocess
import psutil
import requests
import psycopg2
import logging
from datetime import datetime
from flask import Flask, request, jsonify
from psycopg2.extras import RealDictCursor
from gps_reader import GPSReader

# Configuración de logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - [HEARTBEAT] - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Configuración de base de datos
DB_CONFIG = {
    'host': os.environ.get('DB_HOST', 'localhost'),
    'database': os.environ.get('DB_NAME', 'camera_events'),
    'user': os.environ.get('DB_USER', 'nextmez'),
    'password': os.environ.get('DB_PASSWORD', 'raspberry'),
    'port': int(os.environ.get('DB_PORT', '5432'))
}

# Configuración del servidor remoto
REMOTE_SERVER_URL = os.environ.get("REMOTE_SERVER_URL", "http://168.231.72.149:3000")
DEVICE_LOG_ENDPOINT = "/device-log"

# ID del dispositivo desde configuración
DEVICE_ID = int(os.environ.get('ID', '3'))


class HeartbeatProcessor:
    def __init__(self):
        self.db_config = DB_CONFIG
        self.session = requests.Session()
        self.session.timeout = 15
    
    def get_db_connection(self):
        """Obtiene conexión a la base de datos"""
        return psycopg2.connect(**self.db_config)

    def get_current_gps_coordinates(self):
        """Obtiene coordenadas GPS actuales"""
        try:
            conn = self.get_db_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            
            # Buscar último log con datos GPS válidos (últimos 5 minutos)
            cur.execute("""
                SELECT additional_data 
                FROM logs 
                WHERE device_id = %s 
                AND additional_data::text LIKE '%%gps_lat%%'
                AND "createdAt" > NOW() - INTERVAL '5 minutes'
                ORDER BY "createdAt" DESC 
                LIMIT 1
            """, (DEVICE_ID,))
            
            result = cur.fetchone()
            cur.close()
            conn.close()
            
            if result and result['additional_data']:
                gps_data = result['additional_data']
                return {
                    'gps_lat': gps_data.get('gps_lat'),
                    'gps_long': gps_data.get('gps_long'),
                    'gps_status': gps_data.get('gps_status', 'unknown'),
                    'gps_satellites': gps_data.get('gps_satellites', 0),
                    'gps_quality': gps_data.get('gps_quality', 0)
                }
            else:
                logger.warning("No se encontraron datos GPS recientes en logs")
                return {
                    'gps_lat': None,
                    'gps_long': None,
                    'gps_status': 'no_data',
                    'gps_satellites': 0,
                    'gps_quality': 0
                }
                
        except Exception as e:
            logger.error(f"Error obteniendo coordenadas GPS desde logs: {e}")
            return {
                'gps_lat': None,
                'gps_long': None,
                'gps_status': 'error',
                'gps_satellites': 0,
                'gps_quality': 0
            }

    def process_gps_status(self):
        """Procesa estado del GPS para logs"""
        try:
            # Obtener coordenadas desde logs (axis_neural las escribe)
            gps_coords = self.get_current_gps_coordinates()
            
            # Determinar estado basado en datos disponibles
            gps_status = gps_coords.get('gps_status', 'unknown')
            satellites = gps_coords.get('gps_satellites', 0)
            
            if gps_status == 'active' and gps_coords.get('gps_lat') and gps_coords.get('gps_long'):
                local_state = 'info'
                remote_state = 'active'
                message = f"GPS activo - {satellites} satélites - Coords disponibles"
            elif gps_status == 'no_data':
                local_state = 'warning'
                remote_state = 'alert'
                message = "GPS: No hay datos recientes disponibles"
            else:
                local_state = 'error'
                remote_state = 'error'
                message = f"GPS: Estado {gps_status}"
            
            # Agregar datos GPS
            gps_data_with_remote = {
                'gps_lat': gps_coords.get('gps_lat'),
                'gps_long': gps_coords.get('gps_long'),
                'gps_status': gps_status,
                'gps_satellites': satellites,
                'remote_state': remote_state,
                'log_type': 'gps_status'
            }
            
            # Insertar en logs locales
            log_id = self.insert_log_entry(
                DEVICE_ID, 
                local_state,
                message, 
                gps_data_with_remote
            )
            
            logger.info(f"Estado GPS guardado localmente (ID: {log_id})")
            return True
            
        except Exception as e:
            logger.error(f"Error procesando estado GPS: {e}")
            return False

    def get_alive_frequency(self):
        """Obtiene alive_frequency desde la tabla checkpoints"""
        try:
            conn = self.get_db_connection()
            cur = conn.cursor()
            
            cur.execute("SELECT alive_frequency FROM checkpoints WHERE id = %s;", (DEVICE_ID,))
            result = cur.fetchone()
            
            cur.close()
            conn.close()
            
            if result and result[0]:
                alive_freq = int(result[0])
                logger.debug(f"alive_frequency obtenida de BD: {alive_freq} segundos")
                return alive_freq
            else:
                logger.warning(f"No se encontró alive_frequency para device_id {DEVICE_ID}, usando 300s por defecto")
                return 300
                
        except Exception as e:
            logger.error(f"Error leyendo alive_frequency: {e}")
            return 300  # Valor por defecto
    
    def parse_camera_heartbeat(self, raw_data):
        """Parsea el heartbeat de la cámara"""
        try:
            # Extraer JSON
            json_start = raw_data.find('{')
            if json_start == -1:
                raise ValueError("No se encontró JSON válido")
            
            json_data = raw_data[json_start:]
            
            # Buscar el último } para delimitar el JSON
            json_end = json_data.rfind('}')
            if json_end != -1:
                json_data = json_data[:json_end + 1]
            
            # Limpiar caracteres no imprimibles excepto los necesarios
            import re
            json_clean = ''.join(char for char in json_data if ord(char) >= 32 or char in '\t\n\r')
            
            # Log para debug
            logger.info(f"Procesando JSON de {len(json_clean)} caracteres")
            
            # Parsear JSON
            data = json.loads(json_clean)
            heartbeat = data.get('Heartbeat', {})
            
            # Extraer datos de LPRCamera
            lpr_camera = heartbeat.get('Cameras', {}).get('LPRCamera', {})
            
            parsed_data = {
                'timestamp': heartbeat.get('DateHour'),
                'sd_free_space': heartbeat.get('SDFreeSpace'),
                'camera_free_space': heartbeat.get('CameraFreeSpace'),
                'results_count': heartbeat.get('Results'),
                'camera_id': lpr_camera.get('Id'),
                'camera_name': lpr_camera.get('Name'),
                'camera_status': lpr_camera.get('Status'),
                'camera_fps': lpr_camera.get('FPS')
            }
            
            logger.info(f"Heartbeat OK: {lpr_camera.get('Name', 'Unknown')} - Status: {lpr_camera.get('Status')} - FPS: {lpr_camera.get('FPS')}")
            return parsed_data
        
        except Exception as e:
            logger.error(f"Error procesando heartbeat: {e}")
            # Escribir datos problemáticos a archivo para debug
            try:
                with open('/tmp/heartbeat_debug.txt', 'w') as f:
                    f.write(f"Error: {e}\n")
                    f.write(f"Raw data: {repr(raw_data)}\n")
                    f.write(f"Length: {len(raw_data)}\n")
            except:
                pass
            return None
    
    def get_raspberry_stats(self):
        """Obtiene estadísticas de la Raspberry Pi"""
        try:
            # CPU usage
            cpu_percent = psutil.cpu_percent(interval=1)
            
            # Memory usage
            memory = psutil.virtual_memory()
            memory_percent = memory.percent
            
            # Disk usage
            disk = psutil.disk_usage('/')
            disk_percent = disk.percent
            
            # Temperature (si está disponible)
            temp = None
            try:
                result = subprocess.run(['vcgencmd', 'measure_temp'], 
                                      capture_output=True, text=True, timeout=5)
                if result.returncode == 0:
                    temp_str = result.stdout.strip()
                    temp = float(temp_str.split('=')[1].split("'")[0])
            except:
                pass
            
            # Network status
            network_interfaces = []
            for interface, stats in psutil.net_if_stats().items():
                if interface != 'lo' and stats.isup:
                    network_interfaces.append({
                        'interface': interface,
                        'is_up': stats.isup,
                        'speed': stats.speed
                    })
            
            # Servicios críticos
            services_status = {}
            critical_services = ['axis-neural.service', 'axis-config-sync.service', 'postgresql.service']
            for service in critical_services:
                try:
                    result = subprocess.run(['systemctl', 'is-active', service], 
                                          capture_output=True, text=True, timeout=5)
                    services_status[service] = result.stdout.strip()
                except:
                    services_status[service] = 'unknown'
            
            stats = {
                'cpu_percent': cpu_percent,
                'memory_percent': memory_percent,
                'disk_percent': disk_percent,
                'temperature': temp,
                'network_interfaces': network_interfaces,
                'services_status': services_status,
                'timestamp': datetime.now().isoformat()
            }
            
            logger.debug(f"Stats Raspberry Pi: CPU {cpu_percent}%, RAM {memory_percent}%, Disk {disk_percent}%")
            return stats
            
        except Exception as e:
            logger.error(f"Error obteniendo stats de Raspberry Pi: {e}")
            return None
    
    def insert_log_entry(self, device_id, state, message, additional_data):
        """Inserta entrada en la tabla logs"""
        try:
            conn = self.get_db_connection()
            cur = conn.cursor()

            def json_serial(obj):
                if isinstance(obj, datetime):
                    return obj.isoformat()
                raise TypeError(f"Object of type {type(obj)} is not JSON serializable")
        
            # Serializar additional_data correctamente
            if additional_data:
                additional_data_json = json.dumps(additional_data, default=json_serial, ensure_ascii=False)
            else:
                additional_data_json = '{}'
            
            insert_sql = """
            INSERT INTO logs (device_id, state, message, additional_data, "createdAt", "updatedAt")
            VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            RETURNING id;
            """
            
            cur.execute(insert_sql, (device_id, state, message, additional_data_json))
            log_id = cur.fetchone()[0]
            
            conn.commit()
            cur.close()
            conn.close()
            
            logger.debug(f"Log insertado con ID: {log_id}")
            return log_id
            
        except Exception as e:
            logger.error(f"Error insertando log: {e}")
            return None
    
    def send_to_remote_server(self, log_data):
        """Envía datos al servidor remoto"""
        try:
            url = f"{REMOTE_SERVER_URL}{DEVICE_LOG_ENDPOINT}"
            
            logger.info(f"Enviando al servidor: {log_data}")
            
            response = self.session.post(
                url,
                json=log_data,
                headers={'Content-Type': 'application/json'}
            )
            
            if response.status_code == 200:
                logger.info("Datos enviados exitosamente al servidor remoto")
                return True
            else:
                logger.warning(f"Error enviando al servidor remoto: {response.status_code} - {response.text}")
                return False
            
        except Exception as e:
            logger.error(f"Error de conexión con servidor remoto: {e}")
            return False
    
    def process_camera_heartbeat(self, raw_heartbeat):
        """Procesa heartbeat de la cámara - SOLO guarda localmente"""
        try:
            # Parsear heartbeat
            parsed_data = self.parse_camera_heartbeat(raw_heartbeat)
            if not parsed_data:
                return False
            
            # Determinar estado basado en datos
            camera_status = parsed_data.get('camera_status', '0')
            fps = float(parsed_data.get('camera_fps', 0))
            
            if camera_status == '1' and fps > 0:
                local_state = 'info'
                remote_state = 'active'
                message = f"Camera {parsed_data.get('camera_name')} funcionando correctamente"
            elif camera_status == '0':
                local_state = 'error'
                remote_state = 'inactive'
                message = f"Camera {parsed_data.get('camera_name')} desconectada"
            elif fps == 0:
                local_state = 'warning'
                remote_state = 'alert'
                message = f"Camera {parsed_data.get('camera_name')} sin FPS"
            else:
                local_state = 'info'
                remote_state = 'active'
                message = f"Camera {parsed_data.get('camera_name')} estado: {camera_status}"
            
            # SOLO insertar en logs locales con datos para envío remoto
            parsed_data['remote_state'] = remote_state  # Guardar estado para envío remoto
            log_id = self.insert_log_entry(DEVICE_ID, local_state, message, parsed_data)
            
            logger.info(f"Heartbeat cámara guardado localmente (ID: {log_id})")
            return True
            
        except Exception as e:
            logger.error(f"Error procesando heartbeat de cámara: {e}")
            return False
    
    def process_raspberry_stats(self):
        """Procesa estadísticas de Raspberry Pi - SOLO guarda localmente"""
        try:
            # Obtener stats
            stats = self.get_raspberry_stats()
            if not stats:
                return False
            
            # Determinar estado basado en stats
            cpu = stats.get('cpu_percent', 0)
            memory = stats.get('memory_percent', 0)
            disk = stats.get('disk_percent', 0)
            temp = stats.get('temperature')
            
            # Lógica de estados
            if cpu > 90 or memory > 90 or disk > 90:
                local_state = 'error'
                remote_state = 'error'
                message = f"Recursos críticos: CPU {cpu}%, RAM {memory}%, Disk {disk}%"
            elif cpu > 70 or memory > 70 or disk > 80 or (temp and temp > 70):
                local_state = 'warning'
                remote_state = 'alert'
                message = f"Recursos altos: CPU {cpu}%, RAM {memory}%, Disk {disk}%"
            else:
                local_state = 'info'
                remote_state = 'active'
                message = f"Sistema saludable: CPU {cpu}%, RAM {memory}%, Disk {disk}%"
            
            # SOLO insertar en logs locales con datos para envío remoto
            stats['remote_state'] = remote_state  # Guardar estado para envío remoto
            stats['log_type'] = 'device_stats'     # Identificar tipo de log
            log_id = self.insert_log_entry(DEVICE_ID, local_state, message, stats)
            
            logger.info(f"Stats del sistema guardadas localmente (ID: {log_id})")
            return True
            
        except Exception as e:
            logger.error(f"Error procesando stats de Raspberry Pi: {e}")
            return False

    def send_pending_logs_batch(self):
        """Envía todos los logs pendientes al servidor remoto en lote"""
        try:
            # Obtener logs no enviados
            conn = self.get_db_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            
            # Buscar logs que no se han enviado (asumiendo que no tienen un campo 'sent')
            # Vamos a usar logs de las últimas 24 horas para evitar enviar datos muy antiguos
            cur.execute("""
                SELECT * FROM logs 
                WHERE device_id = %s 
                AND "createdAt" > NOW() - INTERVAL '24 hours'
                ORDER BY "createdAt" ASC
            """, (DEVICE_ID,))
            
            pending_logs = cur.fetchall()
            cur.close()
            conn.close()
            
            if not pending_logs:
                logger.info("No hay logs pendientes para enviar")
                return True
            
            # Preparar datos para envío en lote
            batch_data = []
            log_ids_to_mark = []
            
            for log in pending_logs:
                # Parsear additional_data
                additional_data = log['additional_data']
                if isinstance(additional_data, str):
                    import json
                    try:
                        additional_data = json.loads(additional_data)
                    except:
                        additional_data = {}
                
                # Determinar estado remoto
                remote_state = additional_data.get('remote_state', 'active')
                
                # Preparar datos para servidor remoto
                remote_log = {
                    'device_id': DEVICE_ID,
                    'state': remote_state,
                    'message': log['message'],
                    'aditional_data': additional_data,
                    'timestamp': log['createdAt'].isoformat() if hasattr(log['createdAt'], 'isoformat') else str(log['createdAt'])
                }
                
                batch_data.append(remote_log)
                log_ids_to_mark.append(log['id'])
            
            logger.info(f"Enviando lote de {len(batch_data)} logs al servidor remoto")
            
            # Enviar lote al servidor remoto
            success = self.send_batch_to_remote_server(batch_data)
            
            if success:
                # Marcar logs como enviados (agregar timestamp de envío)
                self.mark_logs_as_sent(log_ids_to_mark)
                logger.info(f"Lote de {len(batch_data)} logs enviado exitosamente")
            else:
                logger.warning(f"Falló el envío del lote de {len(batch_data)} logs")
            
            return success
            
        except Exception as e:
            logger.error(f"Error enviando lote de logs: {e}")
            return False

    def send_batch_to_remote_server(self, batch_data):
        """Envía múltiples logs al servidor remoto"""
        try:
            # Enviar cada log individualmente (el servidor puede no soportar arrays)
            success_count = 0
            total_count = len(batch_data)
            
            for log_data in batch_data:
                url = f"{REMOTE_SERVER_URL}{DEVICE_LOG_ENDPOINT}"
                
                response = self.session.post(
                    url,
                    json=log_data,
                    headers={'Content-Type': 'application/json'}
                )
                
                if response.status_code == 200:
                    success_count += 1
                else:
                    logger.warning(f"Error enviando log individual: {response.status_code}")
            
            success_rate = success_count / total_count
            logger.info(f"Lote enviado: {success_count}/{total_count} exitosos ({success_rate:.1%})")
            
            # Considerar exitoso si se envió al menos el 80%
            return success_rate >= 0.8
            
        except Exception as e:
            logger.error(f"Error en envío de lote: {e}")
            return False

    def mark_logs_as_sent(self, log_ids):
        """Marca logs como enviados agregando timestamp"""
        try:
            conn = self.get_db_connection()
            cur = conn.cursor()
            
            # Actualizar logs para marcarlos como enviados
            # Usaremos el campo updatedAt para indicar cuando se enviaron
            for log_id in log_ids:
                cur.execute("""
                    UPDATE logs SET 
                    "updatedAt" = CURRENT_TIMESTAMP
                    WHERE id = %s
                """, (log_id,))
            
            conn.commit()
            cur.close()
            conn.close()
            
            logger.debug(f"Marcados como enviados {len(log_ids)} logs")
            
        except Exception as e:
            logger.error(f"Error marcando logs como enviados: {e}")

# Instancia global
heartbeat_processor = HeartbeatProcessor()

# Flask app para recibir heartbeats
heartbeat_app = Flask(__name__)

@heartbeat_app.route('/heartbeat', methods=['POST'])
def receive_heartbeat():
    """Endpoint para recibir heartbeats de la cámara"""
    try:
        # Obtener datos raw
        raw_data = request.get_data(as_text=True)
        
        if not raw_data:
            return jsonify({'status': 'error', 'message': 'No data received'}), 400
        
        # Procesar heartbeat
        success = heartbeat_processor.process_camera_heartbeat(raw_data)
        
        if success:
            return jsonify({'status': 'ok', 'message': 'Heartbeat processed'}), 200
        else:
            return jsonify({'status': 'error', 'message': 'Failed to process heartbeat'}), 500
            
    except Exception as e:
        logger.error(f"Error en endpoint heartbeat: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500

@heartbeat_app.route('/heartbeat/status', methods=['GET'])
def heartbeat_status():
    """Endpoint para verificar estado del servicio de heartbeat"""
    try:
        # Obtener últimos logs
        conn = heartbeat_processor.get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        
        cur.execute("""
            SELECT * FROM logs 
            WHERE device_id = %s 
            ORDER BY "createdAt" DESC 
            LIMIT 5
        """, (DEVICE_ID,))
        
        recent_logs = [dict(log) for log in cur.fetchall()]
        
        cur.close()
        conn.close()
        
        return jsonify({
            'status': 'ok',
            'device_id': DEVICE_ID,
            'recent_logs': recent_logs
        }), 200
        
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500

def stats_worker():
    """Worker que acumula datos y los envía cada alive_frequency"""
    logger.info("Worker de envío por lotes iniciado - usando alive_frequency desde BD")
    
    while True:
        try:
            # 1. Procesar estadísticas del sistema (guardar localmente)
            heartbeat_processor.process_raspberry_stats()

            # 2. Procesar estado del GPS
            heartbeat_processor.process_gps_status()
            
            # 3. Enviar todos los logs pendientes al servidor remoto
            heartbeat_processor.send_pending_logs_batch()
            
            # 4. Obtener frecuencia para próximo envío
            alive_frequency = heartbeat_processor.get_alive_frequency()
            
            logger.info(f"Próximo envío por lotes en {alive_frequency} segundos")
            time.sleep(alive_frequency)
            
        except Exception as e:
            logger.error(f"Error en worker de envío por lotes: {e}")
            time.sleep(60)

if __name__ == "__main__":
    # Cargar configuración
    if os.path.exists('config.env'):
        with open('config.env', 'r') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    if line.startswith('export '):
                        line = line[7:]
                    key, value = line.split('=', 1)
                    value = value.strip('"').strip("'").rstrip(',')
                    os.environ[key] = value
    
    logger.info(f"Iniciando servicio de heartbeat para device_id: {DEVICE_ID}")
    
    # Iniciar worker de estadísticas
    stats_thread = threading.Thread(target=stats_worker, daemon=True)
    stats_thread.start()
    
    # Iniciar servidor Flask
    port = int(os.environ.get("HEARTBEAT_PORT", "8081"))
    logger.info(f"Servidor de heartbeat iniciando en puerto {port}")
    logger.info("Endpoints disponibles:")
    logger.info(f"  POST /heartbeat     - Recibir heartbeats de cámara")
    logger.info(f"  GET /heartbeat/status - Estado del servicio")
    
    heartbeat_app.run(host="0.0.0.0", port=port, debug=False, threaded=True)