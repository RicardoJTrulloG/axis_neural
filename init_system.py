#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import psycopg2
import subprocess
import logging
from psycopg2.extras import RealDictCursor

# Configuración de logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

CONFIG_FILE = "config.env"

def load_config():
    """Carga la configuración desde el archivo config.env"""
    if not os.path.exists(CONFIG_FILE):
        logger.error(f"Archivo de configuración {CONFIG_FILE} no encontrado")
        return False
    
    try:
        with open(CONFIG_FILE, 'r') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    # Parsear líneas como: export VAR="value"
                    if line.startswith('export '):
                        line = line[7:]  # Remover 'export '
                    
                    key, value = line.split('=', 1)
                    # Remover comillas si las hay
                    value = value.strip('"').strip("'").rstrip(',')
                    os.environ[key] = value
                    logger.debug(f"Cargado: {key}={value}")
        
        logger.info("Configuración cargada exitosamente")
        return True
    except Exception as e:
        logger.error(f"Error cargando configuración: {e}")
        return False

def get_db_connection():
    """Obtiene conexión a la base de datos usando variables de entorno"""
    try:
        conn = psycopg2.connect(
            host=os.environ.get('DB_HOST', 'localhost'),
            database=os.environ.get('DB_NAME', 'camera_events'),
            user=os.environ.get('DB_USER', 'nextmez'),
            password=os.environ.get('DB_PASSWORD', 'raspberry'),
            port=int(os.environ.get('DB_PORT', '5432'))
        )
        return conn
    except Exception as e:
        logger.error(f"Error conectando a la base de datos: {e}")
        return None

def check_checkpoints_table():
    """Verifica si la tabla checkpoints existe y tiene datos"""
    conn = get_db_connection()
    if not conn:
        return False, 0
    
    try:
        cur = conn.cursor()
        
        # Verificar si la tabla existe
        cur.execute("""
            SELECT EXISTS (
                SELECT FROM information_schema.tables 
                WHERE table_name = 'checkpoints'
            );
        """)
        table_exists = cur.fetchone()[0]
        
        if not table_exists:
            logger.warning("Tabla 'checkpoints' no existe")
            cur.close()
            conn.close()
            return False, 0
        
        # Contar registros
        cur.execute("SELECT COUNT(*) FROM checkpoints;")
        count = cur.fetchone()[0]
        
        cur.close()
        conn.close()
        logger.info(f"Tabla 'checkpoints' tiene {count} registros")
        return True, count
        
    except Exception as e:
        logger.error(f"Error verificando tabla checkpoints: {e}")
        return False, 0

def populate_checkpoints():
    """Popula la tabla checkpoints con datos de configuración"""
    conn = get_db_connection()
    if not conn:
        return False
    
    try:
        cur = conn.cursor()
        
        insert_sql = """
        INSERT INTO checkpoints 
        (id, speed_limit, pull_frequency, push_frequency, alive_frequency, ip_server, port_server)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET
            speed_limit = EXCLUDED.speed_limit,
            pull_frequency = EXCLUDED.pull_frequency,
            push_frequency = EXCLUDED.push_frequency,
            alive_frequency = EXCLUDED.alive_frequency,
            ip_server = EXCLUDED.ip_server,
            port_server = EXCLUDED.port_server,
            "updatedAt" = CURRENT_TIMESTAMP;
        """
        
        cur.execute(insert_sql, (
            int(os.environ.get('ID', '1')),
            int(os.environ.get('SPEED_LIMIT', '60')),
            int(os.environ.get('PULL_FREQUENCY', '60')),
            int(os.environ.get('PUSH_FREQUENCY', '60')),
            int(os.environ.get('ALIVE_FREQUENCY', '60')),
            os.environ.get('IP_SERVER', '168.231.72.149'),
            int(os.environ.get('PORT_SERVER', '3000'))
        ))
        
        conn.commit()
        cur.close()
        conn.close()
        
        logger.info("Tabla checkpoints actualizada con configuración")
        return True
        
    except Exception as e:
        logger.error(f"Error actualizando tabla checkpoints: {e}")
        return False

def get_checkpoint_config():
    """Lee la configuración desde la tabla checkpoints"""
    conn = get_db_connection()
    if not conn:
        return None
    
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        
        checkpoint_id = int(os.environ.get('ID', '1'))
        cur.execute("SELECT * FROM checkpoints WHERE id = %s;", (checkpoint_id,))
        config = cur.fetchone()
        
        cur.close()
        conn.close()
        
        if config:
            logger.info(f"Configuración leída de checkpoints: {config['name'] or 'Sin nombre'}")
            return dict(config)
        else:
            logger.warning(f"No se encontró configuración para checkpoint ID {checkpoint_id}")
            return None
            
    except Exception as e:
        logger.error(f"Error leyendo configuración de checkpoints: {e}")
        return None

def start_axis_neural():
    """Ejecuta el script axis_neural.py"""
    try:
        logger.info("Iniciando axis_neural.py...")
        
        # Ejecutar axis_neural.py en el mismo proceso para mantener variables de entorno
        subprocess.run([sys.executable, "axis_neural_v2.py"], check=True)
        
    except subprocess.CalledProcessError as e:
        logger.error(f"Error ejecutando axis_neural.py: {e}")
        return False
    except FileNotFoundError:
        logger.error("Archivo axis_neural_v2.py no encontrado")
        return False
    except Exception as e:
        logger.error(f"Error inesperado ejecutando axis_neural: {e}")
        return False

def main():
    """Función principal"""
    logger.info("🚀 Iniciando sistema de cámaras AXIS")
    
    # 1. Cargar configuración desde archivo
    if not load_config():
        logger.error("❌ Error cargando configuración. Sistema no puede iniciar.")
        sys.exit(1)
    
    # 2. Verificar tabla checkpoints
    table_exists, record_count = check_checkpoints_table()
    
    if not table_exists:
        logger.error("❌ Tabla 'checkpoints' no existe. Ejecute primero create_checkpoints_table.sh")
        sys.exit(1)
    
    # 3. Poplar tabla si está vacía
    if record_count == 0:
        logger.info("📝 Tabla checkpoints vacía. Poblando con configuración inicial...")
        if not populate_checkpoints():
            logger.error("❌ Error poblando tabla checkpoints")
            sys.exit(1)
    else:
        logger.info(f"✅ Tabla checkpoints ya tiene {record_count} registros")
    
    # 4. Leer configuración final de la tabla
    config = get_checkpoint_config()
    if config:
        # Actualizar variables de entorno con datos de la tabla
        if config.get('pull_frequency'):
            os.environ['PULL_FREQUENCY'] = str(config['pull_frequency'])
        if config.get('push_frequency'):
            os.environ['PUSH_FREQUENCY'] = str(config['push_frequency'])
        if config.get('alive_frequency'):
            os.environ['ALIVE_FREQUENCY'] = str(config['alive_frequency'])
        if config.get('ip_server'):
            os.environ['REMOTE_SERVER_URL'] = f"http://{config['ip_server']}:{config.get('port_server', 3000)}"
        
        logger.info("✅ Configuración sincronizada desde base de datos")
    
    # 5. Iniciar axis_neural
    logger.info("🔄 Iniciando aplicación principal...")
    start_axis_neural()

if __name__ == "__main__":
    main()