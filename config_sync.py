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

# Configuración de logging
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
        
        logger.info(f"ConfigSync iniciado - Checkpoint ID: {self.checkpoint_id}, Pull frequency: {self.pull_frequency}s")
    
    def get_db_connection(self):
        """Obtiene conexión a la base de datos"""
        try:
            return psycopg2.connect(**self.db_config)
        except Exception as e:
            logger.error(f"Error conectando a BD: {e}")
            return None
    
    def get_local_config(self):
        """Obtiene la configuración actual de la tabla local"""
        conn = self.get_db_connection()
        if not conn:
            return None
        
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT * FROM checkpoints WHERE id = %s;", (self.checkpoint_id,))
            config = cur.fetchone()
            cur.close()
            conn.close()
            return dict(config) if config else None
        except Exception as e:
            logger.error(f"Error leyendo configuración local: {e}")
            return None
    
    def fetch_remote_config(self):
        """Consulta la configuración del servidor remoto"""
        url = f"{self.remote_server}/check-point/{self.checkpoint_id}"
        
        try:
            logger.debug(f"Consultando: {url}")
            response = self.session.get(url)
            
            if response.status_code == 200:
                remote_config = response.json()
                logger.debug(f"Configuración remota recibida: {remote_config.get('name', 'Sin nombre')}")
                return remote_config
            elif response.status_code == 404:
                logger.warning(f"Checkpoint {self.checkpoint_id} no encontrado en servidor remoto")
                return None
            else:
                logger.warning(f"Error del servidor remoto: {response.status_code} - {response.text}")
                return None
                
        except requests.exceptions.RequestException as e:
            logger.error(f"Error de conexión con servidor remoto: {e}")
            return None
        except Exception as e:
            logger.error(f"Error inesperado consultando servidor remoto: {e}")
            return None
    
    def update_local_config(self, remote_config):
        """Actualiza la configuración local con datos del servidor remoto"""
        conn = self.get_db_connection()
        if not conn:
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
            
            cur.execute(update_sql, (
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
            ))
            
            if cur.rowcount > 0:
                conn.commit()
                logger.info(f"Configuración local actualizada desde servidor remoto")
                
                # Actualizar variables de entorno con nuevos valores
                self.update_environment_vars(remote_config)
                return True
            else:
                logger.warning(f"No se actualizó ningún registro para checkpoint {self.checkpoint_id}")
                return False
                
        except Exception as e:
            logger.error(f"Error actualizando configuración local: {e}")
            return False
        finally:
            cur.close()
            conn.close()
    
    def update_environment_vars(self, remote_config):
        """Actualiza variables de entorno con nuevos valores"""
        if remote_config.get('pull_frequency'):
            new_pull_freq = int(remote_config['pull_frequency'])
            if new_pull_freq != self.pull_frequency:
                self.pull_frequency = new_pull_freq
                os.environ['PULL_FREQUENCY'] = str(new_pull_freq)
                logger.info(f"Pull frequency actualizado a {new_pull_freq} segundos")
        
        if remote_config.get('push_frequency'):
            os.environ['PUSH_FREQUENCY'] = str(remote_config['push_frequency'])
        
        if remote_config.get('alive_frequency'):
            os.environ['ALIVE_FREQUENCY'] = str(remote_config['alive_frequency'])
        
        if remote_config.get('ip_server') and remote_config.get('port_server'):
            new_url = f"http://{remote_config['ip_server']}:{remote_config['port_server']}"
            os.environ['REMOTE_SERVER_URL'] = new_url
            self.remote_server = new_url
            logger.info(f"URL servidor remoto actualizada: {new_url}")
    
    def config_has_changed(self, local_config, remote_config):
        """Compara configuraciones para detectar cambios"""
        if not local_config or not remote_config:
            return True
        
        # Campos importantes para comparar
        important_fields = [
            'speed_limit', 'lat', 'long', 'name', 'state', 'check_point_type',
            'typical_presentation_interval', 'minimal_presentation_interval',
            'pull_frequency', 'push_frequency', 'alive_frequency',
            'ip_server', 'port_server'
        ]
        
        for field in important_fields:
            if local_config.get(field) != remote_config.get(field):
                logger.debug(f"Campo {field} cambió: {local_config.get(field)} -> {remote_config.get(field)}")
                return True
        
        return False
    
    def sync_config(self):
        """Realiza una sincronización de configuración"""
        logger.debug("Iniciando sincronización de configuración...")
        
        # Obtener configuración actual
        local_config = self.get_local_config()
        if not local_config:
            logger.error("No se pudo leer configuración local")
            return False
        
        # Consultar servidor remoto
        remote_config = self.fetch_remote_config()
        if not remote_config:
            logger.debug("No se pudo obtener configuración remota")
            return False
        
        # Verificar si hay cambios
        if self.config_has_changed(local_config, remote_config):
            logger.info("Configuración remota ha cambiado, actualizando...")
            return self.update_local_config(remote_config)
        else:
            logger.debug("Configuración sin cambios")
            return True
    
    def start_sync_worker(self):
        """Inicia el worker de sincronización en hilo separado"""
        def worker():
            logger.info(f"Worker de sincronización iniciado - ejecutándose cada {self.pull_frequency} segundos")
            
            while self.running:
                try:
                    self.sync_config()
                    time.sleep(self.pull_frequency)
                except KeyboardInterrupt:
                    logger.info("Sincronización detenida por usuario")
                    break
                except Exception as e:
                    logger.error(f"Error en worker de sincronización: {e}")
                    time.sleep(self.pull_frequency)
        
        sync_thread = threading.Thread(target=worker, daemon=True, name="ConfigSync")
        sync_thread.start()
        logger.info("Worker de sincronización iniciado en hilo separado")
        return sync_thread
    
    def stop(self):
        """Detiene la sincronización"""
        self.running = False
        logger.info("Sincronización de configuración detenida")

def main():
    """Función principal para ejecutar como script independiente"""
    logger.info("Iniciando sincronización de configuración...")
    
    # Cargar configuración desde archivo si existe
    config_file = "config.env"
    if os.path.exists(config_file):
        with open(config_file, 'r') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    if line.startswith('export '):
                        line = line[7:]
                    key, value = line.split('=', 1)
                    value = value.strip('"').strip("'").rstrip(',')
                    os.environ[key] = value
    
    # Iniciar sincronización
    config_sync = ConfigSync()
    
    try:
        # Realizar sincronización inicial
        config_sync.sync_config()
        
        # Iniciar worker en bucle continuo
        worker_thread = config_sync.start_sync_worker()
        
        # Mantener el script ejecutándose
        while True:
            time.sleep(1)
            
    except KeyboardInterrupt:
        logger.info("Deteniendo sincronización...")
        config_sync.stop()

if __name__ == "__main__":
    main()