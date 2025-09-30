#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import time
import requests
import psycopg2
import logging
import threading
from datetime import datetime
from psycopg2.extras import RealDictCursor

# Configuración de logging más detallada
logging.basicConfig(level=logging.INFO, format='%(asctime)s - [CONFIG] - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

class ConfigSync:
    def __init__(self):
        self.session = requests.Session()
        self.session.timeout = 10
        self.running = True
        
        # Configuración desde variables de entorno
        self.checkpoint_id = int(os.environ.get('ID', '1'))
        self.pull_frequency = int(os.environ.get('PULL_FREQUENCY', '60'))
        self.remote_server = os.environ.get('REMOTE_SERVER_URL', 'http://168.231.72.149:3000')
        
        # Configuración de base de datos
        self.db_config = {
            'host': os.environ.get('DB_HOST', 'localhost'),
            'database': os.environ.get('DB_NAME', 'camera_events'),
            'user': os.environ.get('DB_USER', 'nextmez'),
            'password': os.environ.get('DB_PASSWORD', 'raspberry'),
            'port': int(os.environ.get('DB_PORT', '5432'))
        }
        
        logger.info(f"[INIT] ===== INICIO CONFIGURACIÓN SYNC =====")
        logger.info(f"[INIT] Checkpoint ID: {self.checkpoint_id}")
        logger.info(f"[INIT] Pull frequency inicial: {self.pull_frequency}s")
        logger.info(f"[INIT] Servidor remoto: {self.remote_server}")
        logger.info(f"[INIT] Variables de entorno actuales:")
        logger.info(f"[INIT]   PULL_FREQUENCY: {os.environ.get('PULL_FREQUENCY', 'NO DEFINIDA')}")
        logger.info(f"[INIT]   PUSH_FREQUENCY: {os.environ.get('PUSH_FREQUENCY', 'NO DEFINIDA')}")
        logger.info(f"[INIT]   ALIVE_FREQUENCY: {os.environ.get('ALIVE_FREQUENCY', 'NO DEFINIDA')}")
        logger.info(f"[INIT] ========================================")
    
    def get_db_connection(self):
        """Obtiene conexión a la base de datos"""
        try:
            return psycopg2.connect(**self.db_config)
        except Exception as e:
            logger.error(f"[DB] Error conectando a BD: {e}")
            return None

    def update_local_devices(self, devices_data, cursor):
        """Actualiza la tabla de devices con datos del servidor remoto"""
        logger.info(f"[DEVICES] Procesando {len(devices_data)} dispositivos desde servidor remoto...")
        
        for device in devices_data:
            try:
                device_id = device.get('id')
                logger.info(f"[DEVICES] Procesando device ID: {device_id} - {device.get('name', 'Sin nombre')}")
                
                # Verificar si el device ya existe
                cursor.execute("SELECT id FROM devices WHERE id = %s;", (device_id,))
                exists = cursor.fetchone()
                
                # Preparar datos del device
                device_data = {
                    'id': device.get('id'),
                    'name': device.get('name'),
                    'lat': device.get('lat'),
                    'long': device.get('long'),
                    'serial': device.get('serial'),
                    'marca': device.get('marca'),
                    'referencia': device.get('referencia'),
                    'ip': device.get('ip'),
                    'access_url': device.get('access_url'),
                    'uss': device.get('uss'),
                    'pss': device.get('pss'),
                    'device_type': device.get('device_type'),
                    'state': device.get('state', 'inactive'),
                    'state_data': device.get('state_datail', '{}')  # Mapeo state_datail -> state_data
                }
                
                if exists:
                    # Actualizar device existente
                    update_device_sql = """
                    UPDATE devices SET
                        name = %s,
                        lat = %s,
                        long = %s,
                        serial = %s,
                        marca = %s,
                        referencia = %s,
                        ip = %s,
                        access_url = %s,
                        uss = %s,
                        pss = %s,
                        device_type = %s,
                        state = %s,
                        state_data = %s,
                        "updatedAt" = CURRENT_TIMESTAMP
                    WHERE id = %s;
                    """
                    
                    cursor.execute(update_device_sql, (
                        device_data['name'],
                        device_data['lat'],
                        device_data['long'],
                        device_data['serial'],
                        device_data['marca'],
                        device_data['referencia'],
                        device_data['ip'],
                        device_data['access_url'],
                        device_data['uss'],
                        device_data['pss'],
                        device_data['device_type'],
                        device_data['state'],
                        device_data['state_data'],
                        device_id
                    ))
                    
                    logger.info(f"[DEVICES] Device {device_id} actualizado: {device_data['name']}")
                    
                else:
                    # Insertar nuevo device
                    insert_device_sql = """
                    INSERT INTO devices (
                        id, name, lat, long, serial, marca, referencia, 
                        ip, access_url, uss, pss, device_type, state, state_data,
                        "createdAt", "updatedAt"
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                    );
                    """
                    
                    cursor.execute(insert_device_sql, (
                        device_data['id'],
                        device_data['name'],
                        device_data['lat'],
                        device_data['long'],
                        device_data['serial'],
                        device_data['marca'],
                        device_data['referencia'],
                        device_data['ip'],
                        device_data['access_url'],
                        device_data['uss'],
                        device_data['pss'],
                        device_data['device_type'],
                        device_data['state'],
                        device_data['state_data']
                    ))
                    
                    logger.info(f"[DEVICES] Device {device_id} creado: {device_data['name']}")
                
                # Log de detalles del device
                logger.info(f"[DEVICES]   IP: {device_data['ip']}")
                logger.info(f"[DEVICES]   Tipo: {device_data['device_type']}")
                logger.info(f"[DEVICES]   Estado: {device_data['state']}")
                logger.info(f"[DEVICES]   Ubicación: {device_data['lat']}, {device_data['long']}")
                
            except Exception as e:
                logger.error(f"[DEVICES] ERROR procesando device {device.get('id', 'UNKNOWN')}: {e}")
                # Continuar con el siguiente device en caso de error
                continue
        
        logger.info(f"[DEVICES] Procesamiento de dispositivos completado")
    
    def get_local_config(self):
        """Obtiene la configuración actual de la tabla local, la crea desde remoto si no existe"""
        logger.debug(f"[LOCAL] Leyendo configuración local para checkpoint {self.checkpoint_id}")
        
        conn = self.get_db_connection()
        if not conn:
            logger.error("[LOCAL] ERROR: No se pudo conectar a la base de datos para leer configuración local")
            return None
        
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT * FROM checkpoints WHERE id = %s;", (self.checkpoint_id,))
            config = cur.fetchone()
            cur.close()
            conn.close()
            
            if config:
                config_dict = dict(config)
                logger.info(f"[LOCAL] OK: Configuración local leída:")
                logger.info(f"[LOCAL]   pull_frequency: {config_dict.get('pull_frequency', 'NULL')}")
                logger.info(f"[LOCAL]   push_frequency: {config_dict.get('push_frequency', 'NULL')}")
                logger.info(f"[LOCAL]   alive_frequency: {config_dict.get('alive_frequency', 'NULL')}")
                logger.info(f"[LOCAL]   ip_server: {config_dict.get('ip_server', 'NULL')}")
                logger.info(f"[LOCAL]   port_server: {config_dict.get('port_server', 'NULL')}")
                return config_dict
            else:
                logger.warning(f"[LOCAL] WARN: No se encontró configuración local para checkpoint {self.checkpoint_id}")
                logger.info(f"[LOCAL] Intentando crear desde servidor remoto...")
                
                # Intentar crear desde servidor remoto
                return self.create_from_remote()
                
        except Exception as e:
            logger.error(f"[LOCAL] ERROR: Error leyendo configuración local: {e}")
            return None
    
    def create_from_remote(self):
        """Crea configuración local desde servidor remoto si no existe"""
        logger.info(f"[CREATE] Creando checkpoint {self.checkpoint_id} desde servidor remoto...")
        
        # Obtener configuración remota
        remote_config = self.fetch_remote_config()
        if not remote_config:
            logger.error("[CREATE] ERROR: No se pudo obtener configuración del servidor remoto")
            return None
        
        # Crear registro en base de datos local
        conn = self.get_db_connection()
        if not conn:
            logger.error("[CREATE] ERROR: No se pudo conectar a la base de datos")
            return None
        
        try:
            cur = conn.cursor()
            
            # Insertar nuevo checkpoint
            insert_sql = """
            INSERT INTO checkpoints (
                id, speed_limit, lat, long, name, state, check_point_type,
                typical_presentation_interval, minimal_presentation_interval,
                pull_frequency, push_frequency, alive_frequency,
                ip_server, port_server, "createdAt", "updatedAt"
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW()
            );
            """
            
            cur.execute(insert_sql, (
                self.checkpoint_id,
                remote_config.get('speed_limit'),
                remote_config.get('lat'),
                remote_config.get('long'),
                remote_config.get('name'),
                remote_config.get('state'),
                remote_config.get('check_point_type'),
                remote_config.get('typical_presentation_interval'),
                remote_config.get('minimal_presentation_interval'),
                remote_config.get('pull_frequency'),
                remote_config.get('push_frequency'),
                remote_config.get('alive_frequency'),
                remote_config.get('ip_server'),
                remote_config.get('port_server')
            ))
            
            conn.commit()
            logger.info(f"[CREATE] OK: Checkpoint {self.checkpoint_id} creado desde servidor remoto")
            
            # Procesar devices si existen en la respuesta
            if remote_config.get('devices'):
                logger.info(f"[CREATE] Procesando devices para nuevo checkpoint...")
                self.update_local_devices(remote_config['devices'], cur)
                conn.commit()  # Commit adicional para los devices
            
            # Obtener el registro recién creado
            cur.execute("SELECT * FROM checkpoints WHERE id = %s;", (self.checkpoint_id,))
            new_config = cur.fetchone()
            
            if new_config:
                # Actualizar variables de entorno con nueva configuración
                self.update_environment_vars(remote_config)
                logger.info(f"[CREATE] Variables de entorno actualizadas")
                
                # Convertir a dict para retornar
                columns = [desc[0] for desc in cur.description]
                config_dict = dict(zip(columns, new_config))
                cur.close()
                conn.close()
                return config_dict
            else:
                logger.error(f"[CREATE] ERROR: No se pudo leer configuración recién creada")
                cur.close()
                conn.close()
                return None
                
        except Exception as e:
            logger.error(f"[CREATE] ERROR: Error creando checkpoint: {e}")
            if conn:
                conn.rollback()
            return None
        finally:
            if 'cur' in locals():
                cur.close()
            if 'conn' in locals():
                conn.close()
    
    def fetch_remote_config(self):
        """Consulta la configuración del servidor remoto"""
        url = f"{self.remote_server}/check-point/{self.checkpoint_id}"
        
        logger.info(f"[REMOTE] Consultando servidor remoto: {url}")
        
        try:
            response = self.session.get(url)
            
            logger.info(f"[REMOTE] Respuesta del servidor: HTTP {response.status_code}")
            
            if response.status_code == 200:
                remote_config = response.json()
                logger.info(f"[REMOTE] OK: Configuración remota recibida exitosamente:")
                logger.info(f"[REMOTE]   Nombre: {remote_config.get('name', 'Sin nombre')}")
                logger.info(f"[REMOTE]   pull_frequency: {remote_config.get('pull_frequency', 'NULL')}")
                logger.info(f"[REMOTE]   push_frequency: {remote_config.get('push_frequency', 'NULL')}")
                logger.info(f"[REMOTE]   alive_frequency: {remote_config.get('alive_frequency', 'NULL')}")
                logger.info(f"[REMOTE]   ip_server: {remote_config.get('ip_server', 'NULL')}")
                logger.info(f"[REMOTE]   port_server: {remote_config.get('port_server', 'NULL')}")
                logger.info(f"[REMOTE]   state: {remote_config.get('state', 'NULL')}")
                logger.info(f"[REMOTE]   speed_limit: {remote_config.get('speed_limit', 'NULL')}")
                
                # Log completo de la respuesta para depuración
                logger.debug(f"[REMOTE] DEBUG: Configuración remota completa: {remote_config}")
                
                return remote_config
            elif response.status_code == 404:
                logger.warning(f"[REMOTE] WARN: Checkpoint {self.checkpoint_id} no encontrado en servidor remoto")
                return None
            else:
                logger.warning(f"[REMOTE] WARN: Error del servidor remoto: {response.status_code}")
                logger.warning(f"[REMOTE] WARN: Contenido de respuesta: {response.text[:200]}...")
                return None
                
        except requests.exceptions.RequestException as e:
            logger.error(f"[REMOTE] ERROR: Error de conexión con servidor remoto: {e}")
            return None
        except Exception as e:
            logger.error(f"[REMOTE] ERROR: Error inesperado consultando servidor remoto: {e}")
            return None
    
    def update_local_config(self, remote_config):
        """Actualiza la configuración local con datos del servidor remoto"""
        logger.info(f"[UPDATE] Iniciando actualización de configuración local...")
        
        conn = self.get_db_connection()
        if not conn:
            logger.error("[UPDATE] ERROR: No se pudo conectar a la base de datos para actualizar")
            return False
        
        try:
            cur = conn.cursor()
            
            # Mapear campos del servidor remoto a la tabla local
            update_sql = """
            UPDATE checkpoints SET
                speed_limit = %s,
                lat = %s,
                long = %s,
                name = %s,
                state = %s,
                check_point_type = %s,
                typical_presentation_interval = %s,
                minimal_presentation_interval = %s,
                pull_frequency = %s,
                push_frequency = %s,
                alive_frequency = %s,
                ip_server = %s,
                port_server = %s,
                "updatedAt" = CURRENT_TIMESTAMP
            WHERE id = %s;
            """
            
            # Preparar valores para la actualización
            values = (
                remote_config.get('speed_limit'),
                remote_config.get('lat'),
                remote_config.get('long'),
                remote_config.get('name'),
                remote_config.get('state'),
                remote_config.get('check_point_type'),
                remote_config.get('typical_presentation_interval'),
                remote_config.get('minimal_presentation_interval'),
                remote_config.get('pull_frequency'),
                remote_config.get('push_frequency'),
                remote_config.get('alive_frequency'),
                remote_config.get('ip_server'),
                remote_config.get('port_server'),
                self.checkpoint_id
            )
            
            logger.info(f"[UPDATE] Valores a actualizar en BD:")
            logger.info(f"[UPDATE]   pull_frequency: {remote_config.get('pull_frequency')}")
            logger.info(f"[UPDATE]   push_frequency: {remote_config.get('push_frequency')}")
            logger.info(f"[UPDATE]   alive_frequency: {remote_config.get('alive_frequency')}")
            
            cur.execute(update_sql, values)
            
            if cur.rowcount > 0:
                conn.commit()
                logger.info(f"[UPDATE] OK: Configuración local actualizada exitosamente ({cur.rowcount} filas)")
                
                # Verificar la actualización leyendo de nuevo
                cur.execute("SELECT pull_frequency, push_frequency, alive_frequency FROM checkpoints WHERE id = %s;", (self.checkpoint_id,))
                updated_values = cur.fetchone()
                logger.info(f"[UPDATE] VERIFICACION: Post-actualización en BD:")
                logger.info(f"[UPDATE]   pull_frequency: {updated_values[0] if updated_values else 'ERROR'}")
                logger.info(f"[UPDATE]   push_frequency: {updated_values[1] if updated_values else 'ERROR'}")
                logger.info(f"[UPDATE]   alive_frequency: {updated_values[2] if updated_values else 'ERROR'}")
                
                # Actualizar variables de entorno con nuevos valores
                self.update_environment_vars(remote_config)
                return True
            else:
                logger.warning(f"[UPDATE] WARN: No se actualizó ningún registro para checkpoint {self.checkpoint_id}")
                return False
                
        except Exception as e:
            logger.error(f"[UPDATE] ERROR: Error actualizando configuración local: {e}")
            conn.rollback()
            return False
        finally:
            cur.close()
            conn.close()
    
    def update_environment_vars(self, remote_config):
        """Actualiza variables de entorno con nuevos valores"""
        logger.info(f"[ENV] Actualizando variables de entorno...")
        
        # Variables antes de la actualización
        logger.info(f"[ENV] Variables ANTES de actualizar:")
        logger.info(f"[ENV]   PULL_FREQUENCY: {os.environ.get('PULL_FREQUENCY', 'NO DEFINIDA')}")
        logger.info(f"[ENV]   PUSH_FREQUENCY: {os.environ.get('PUSH_FREQUENCY', 'NO DEFINIDA')}")
        logger.info(f"[ENV]   ALIVE_FREQUENCY: {os.environ.get('ALIVE_FREQUENCY', 'NO DEFINIDA')}")
        logger.info(f"[ENV]   REMOTE_SERVER_URL: {os.environ.get('REMOTE_SERVER_URL', 'NO DEFINIDA')}")
        
        # Actualizar pull_frequency
        if remote_config.get('pull_frequency'):
            new_pull_freq = int(remote_config['pull_frequency'])
            old_pull_freq = self.pull_frequency
            if new_pull_freq != old_pull_freq:
                self.pull_frequency = new_pull_freq
                os.environ['PULL_FREQUENCY'] = str(new_pull_freq)
                logger.info(f"[ENV] CAMBIO: PULL_FREQUENCY actualizado: {old_pull_freq} -> {new_pull_freq} segundos")
            else:
                logger.info(f"[ENV] INFO: PULL_FREQUENCY sin cambios: {new_pull_freq} segundos")
        else:
            logger.warning(f"[ENV] WARN: pull_frequency no recibido del servidor remoto")
        
        # Actualizar push_frequency
        if remote_config.get('push_frequency'):
            old_push_freq = os.environ.get('PUSH_FREQUENCY', 'NO DEFINIDA')
            new_push_freq = str(remote_config['push_frequency'])
            os.environ['PUSH_FREQUENCY'] = new_push_freq
            logger.info(f"[ENV] CAMBIO: PUSH_FREQUENCY actualizado: {old_push_freq} -> {new_push_freq} segundos")
        else:
            logger.warning(f"[ENV] WARN: push_frequency no recibido del servidor remoto")
        
        # Actualizar alive_frequency
        if remote_config.get('alive_frequency'):
            old_alive_freq = os.environ.get('ALIVE_FREQUENCY', 'NO DEFINIDA')
            new_alive_freq = str(remote_config['alive_frequency'])
            os.environ['ALIVE_FREQUENCY'] = new_alive_freq
            logger.info(f"[ENV] CAMBIO: ALIVE_FREQUENCY actualizado: {old_alive_freq} -> {new_alive_freq} segundos")
        else:
            logger.warning(f"[ENV] WARN: alive_frequency no recibido del servidor remoto")
        
        # Actualizar servidor remoto
        if remote_config.get('ip_server') and remote_config.get('port_server'):
            old_url = self.remote_server
            new_url = f"http://{remote_config['ip_server']}:{remote_config['port_server']}"
            if new_url != old_url:
                os.environ['REMOTE_SERVER_URL'] = new_url
                self.remote_server = new_url
                logger.info(f"[ENV] CAMBIO: REMOTE_SERVER_URL actualizado: {old_url} -> {new_url}")
            else:
                logger.info(f"[ENV] INFO: REMOTE_SERVER_URL sin cambios: {new_url}")
        else:
            logger.warning(f"[ENV] WARN: ip_server o port_server no recibidos del servidor remoto")
        
        # Variables después de la actualización
        logger.info(f"[ENV] Variables DESPUÉS de actualizar:")
        logger.info(f"[ENV]   PULL_FREQUENCY: {os.environ.get('PULL_FREQUENCY', 'NO DEFINIDA')}")
        logger.info(f"[ENV]   PUSH_FREQUENCY: {os.environ.get('PUSH_FREQUENCY', 'NO DEFINIDA')}")
        logger.info(f"[ENV]   ALIVE_FREQUENCY: {os.environ.get('ALIVE_FREQUENCY', 'NO DEFINIDA')}")
        logger.info(f"[ENV]   REMOTE_SERVER_URL: {os.environ.get('REMOTE_SERVER_URL', 'NO DEFINIDA')}")
        
        # Escribir variables actualizadas al archivo de entorno del sistema
        self.write_system_environment_file()
    
    def write_system_environment_file(self):
        """Escribe las variables actualizadas al archivo de entorno del sistema"""
        try:
            env_file = "/etc/axis-neural/environment"
            logger.info(f"[FILE] Actualizando archivo de entorno del sistema: {env_file}")
            
            # Leer archivo actual para preservar otras variables
            current_vars = {}
            if os.path.exists(env_file):
                with open(env_file, 'r') as f:
                    for line in f:
                        line = line.strip()
                        if line and '=' in line and not line.startswith('#'):
                            key, value = line.split('=', 1)
                            current_vars[key] = value
            
            # Actualizar con nuevos valores
            current_vars['PULL_FREQUENCY'] = os.environ.get('PULL_FREQUENCY', '60')
            current_vars['PUSH_FREQUENCY'] = os.environ.get('PUSH_FREQUENCY', '60')
            current_vars['ALIVE_FREQUENCY'] = os.environ.get('ALIVE_FREQUENCY', '60')
            current_vars['REMOTE_SERVER_URL'] = os.environ.get('REMOTE_SERVER_URL', self.remote_server)
            
            # Escribir archivo actualizado
            import subprocess
            env_content = '\n'.join([f"{k}={v}" for k, v in current_vars.items()])
            subprocess.run(['sudo', 'tee', env_file], input=env_content, text=True, capture_output=True)
            
            logger.info(f"[FILE] OK: Archivo de entorno del sistema actualizado")
            
        except Exception as e:
            logger.error(f"[FILE] ERROR: Error actualizando archivo de entorno del sistema: {e}")
    
    def config_has_changed(self, local_config, remote_config):
        """Compara configuraciones para detectar cambios"""
        if not local_config or not remote_config:
            logger.info(f"[COMPARE] Configuración faltante - local: {'SI' if local_config else 'NO'}, remota: {'SI' if remote_config else 'NO'}")
            return True
        
        # Campos importantes para comparar
        important_fields = [
            'speed_limit', 'lat', 'long', 'name', 'state', 'check_point_type',
            'typical_presentation_interval', 'minimal_presentation_interval',
            'pull_frequency', 'push_frequency', 'alive_frequency',
            'ip_server', 'port_server'
        ]
        
        logger.info(f"[COMPARE] Comparando configuraciones...")
        changes_detected = False
        
        for field in important_fields:
            local_val = local_config.get(field)
            remote_val = remote_config.get(field)
            
            if local_val != remote_val:
                logger.info(f"[COMPARE] CAMBIO en campo {field}: {local_val} -> {remote_val}")
                changes_detected = True
            else:
                logger.debug(f"[COMPARE] INFO: Campo {field} sin cambios: {local_val}")
        
        if not changes_detected:
            logger.info(f"[COMPARE] INFO: No se detectaron cambios en la configuración")
        
        return changes_detected
    
    def sync_config(self):
        """Realiza una sincronización de configuración"""
        logger.info(f"[SYNC] ===== INICIANDO SINCRONIZACIÓN DE CONFIGURACIÓN =====")
        logger.info(f"[SYNC] Timestamp: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        
        # Obtener configuración actual (puede crearla desde remoto si no existe)
        local_config = self.get_local_config()
        if not local_config:
            logger.error("[SYNC] ERROR: No se pudo obtener configuración local ni crearla desde remoto")
            return False
        
        # Consultar servidor remoto
        remote_config = self.fetch_remote_config()
        if not remote_config:
            logger.warning("[SYNC] WARN: No se pudo obtener configuración remota")
            # Si acabamos de crear local_config desde remoto, eso es suficiente
            if local_config:
                logger.info("[SYNC] INFO: Usando configuración local recién creada desde remoto")
                return True
            return False
        
        # Verificar si hay cambios
        if self.config_has_changed(local_config, remote_config):
            logger.info("[SYNC] Configuración remota ha cambiado, iniciando actualización...")
            success = self.update_local_config(remote_config)
            if success:
                logger.info("[SYNC] OK: Sincronización completada exitosamente")
            else:
                logger.error("[SYNC] ERROR: Error durante la sincronización")
            return success
        else:
            logger.info("[SYNC] INFO: Configuración sin cambios")
            
            # AGREGAR ESTA PARTE: Procesar devices aunque no haya cambios en config
            if remote_config.get('devices'):
                logger.info("[SYNC] Procesando devices aunque no haya cambios en configuración...")
                conn = self.get_db_connection()
                if conn:
                    cur = conn.cursor()
                    self.update_local_devices(remote_config['devices'], cur)
                    conn.commit()
                    cur.close()
                    conn.close()
                    logger.info("[SYNC] Devices procesados exitosamente")
            
            return True
    
    
    def start_sync_worker(self):
        """Inicia el worker de sincronización en hilo separado"""
        def worker():
            logger.info(f"[WORKER] Worker de sincronización iniciado - ejecutándose cada {self.pull_frequency} segundos")
            
            while self.running:
                try:
                    logger.info(f"[WORKER] Ejecutando sincronización automática...")
                    self.sync_config()
                    
                    # Usar la frecuencia actualizada
                    current_pull_freq = int(os.environ.get('PULL_FREQUENCY', str(self.pull_frequency)))
                    if current_pull_freq != self.pull_frequency:
                        logger.info(f"[WORKER] CAMBIO: Frecuencia de sincronización actualizada: {self.pull_frequency} -> {current_pull_freq} segundos")
                        self.pull_frequency = current_pull_freq
                    
                    logger.info(f"[WORKER] Esperando {self.pull_frequency} segundos hasta la próxima sincronización...")
                    time.sleep(self.pull_frequency)
                    
                except KeyboardInterrupt:
                    logger.info("[WORKER] Sincronización detenida por usuario")
                    break
                except Exception as e:
                    logger.error(f"[WORKER] ERROR: Error en worker de sincronización: {e}")
                    logger.info(f"[WORKER] Esperando {self.pull_frequency} segundos antes de reintentar...")
                    time.sleep(self.pull_frequency)
        
        sync_thread = threading.Thread(target=worker, daemon=True, name="ConfigSync")
        sync_thread.start()
        logger.info("[WORKER] Worker de sincronización iniciado en hilo separado")
        return sync_thread
    
    def stop(self):
        """Detiene la sincronización"""
        self.running = False
        logger.info("[WORKER] Sincronización de configuración detenida")

def main():
    """Función principal para ejecutar como script independiente"""
    logger.info("[MAIN] Iniciando sincronización de configuración...")
    
    # Cargar configuración desde archivo si existe
    config_file = "config.env"
    if os.path.exists(config_file):
        logger.info(f"[MAIN] Cargando configuración desde {config_file}")
        with open(config_file, 'r') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    if line.startswith('export '):
                        line = line[7:]
                    key, value = line.split('=', 1)
                    value = value.strip('"').strip("'").rstrip(',')
                    os.environ[key] = value
                    logger.debug(f"[MAIN] Cargado: {key}={value}")
    
    # Iniciar sincronización
    config_sync = ConfigSync()
    
    try:
        # Realizar sincronización inicial
        logger.info("[MAIN] Ejecutando sincronización inicial...")
        config_sync.sync_config()
        
        # Iniciar worker en bucle continuo
        worker_thread = config_sync.start_sync_worker()
        
        # Mantener el script ejecutándose
        while True:
            time.sleep(1)
            
    except KeyboardInterrupt:
        logger.info("[MAIN] Deteniendo sincronización...")
        config_sync.stop()

if __name__ == "__main__":
    main()