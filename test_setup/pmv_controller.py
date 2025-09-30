#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import socket
import time
import random
import threading
import logging
import json
import os
import psycopg2
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple
from psycopg2.extras import RealDictCursor

logger = logging.getLogger(__name__)

class PMVController:
    """Controlador del Panel de Mensaje Variable (PMV) - Integración automática"""
    
    def __init__(self, ip: str = "192.168.1.222", port: int = 5200):
        self.ip = ip
        self.port = port
        self.socket = None
        self.db_config = {
            'host': os.environ.get('DB_HOST', 'localhost'),
            'database': os.environ.get('DB_NAME', 'camera_events'),
            'user': os.environ.get('DB_USER', 'nextmez'),
            'password': os.environ.get('DB_PASSWORD', 'raspberry'),
            'port': int(os.environ.get('DB_PORT', '5432'))
        }
        self.device_id = int(os.environ.get('ID', '3'))
        
        # Buffer para vehículos detectados
        self.vehicle_buffer = []
        self.buffer_lock = threading.Lock()
        
        # Configuración fija (no de BD)
        self.config = {
            'speed_limit': 50,  # Será actualizado desde BD
            'typical_presentation_interval': 5,  # Será actualizado desde BD
            'minimal_presentation_interval': 2,  # Será actualizado desde BD
            'dispersal_threshold': 5  # Fijo en código - 5 km/h
        }
        
        # Cargar configuración real desde BD
        self.load_config_from_db()
        
        # Estado del panel
        self.panel_status = {
            'connected': False,
            'last_heartbeat': None,
            'last_display_update': None,
            'error_count': 0
        }
        
        # Hilo de procesamiento
        self.running = True
        self.processing_thread = None
    
    def get_db_connection(self):
        """Obtiene conexión a la base de datos"""
        return psycopg2.connect(**self.db_config)
    
    def load_config_from_db(self):
        """Carga configuración desde tabla checkpoints (sin dispersal_threshold)"""
        try:
            conn = self.get_db_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            
            cur.execute("""
                SELECT speed_limit, typical_presentation_interval, 
                       minimal_presentation_interval
                FROM checkpoints WHERE id = %s
            """, (self.device_id,))
            
            result = cur.fetchone()
            cur.close()
            conn.close()
            
            if result:
                self.config.update({
                    'speed_limit': result.get('speed_limit', 50),
                    'typical_presentation_interval': result.get('typical_presentation_interval', 5),
                    'minimal_presentation_interval': result.get('minimal_presentation_interval', 2)
                })
                logger.info(f"Configuración PMV cargada desde BD: speed_limit={self.config['speed_limit']}, intervals={self.config['typical_presentation_interval']}/{self.config['minimal_presentation_interval']}")
            else:
                logger.warning("No se encontró configuración en BD, usando valores por defecto")
                
        except Exception as e:
            logger.error(f"Error cargando configuración PMV: {e}")
    
    def connect(self) -> bool:
        """Establece conexión TCP con el panel"""
        try:
            if self.socket:
                self.socket.close()
            
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.socket.settimeout(5)
            self.socket.connect((self.ip, self.port))
            
            self.panel_status['connected'] = True
            self.panel_status['last_heartbeat'] = datetime.now()
            self.panel_status['error_count'] = 0
            
            logger.info(f"PMV conectado en {self.ip}:{self.port}")
            self.log_panel_event('info', 'PMV conectado exitosamente')
            return True
            
        except Exception as e:
            self.panel_status['connected'] = False
            self.panel_status['error_count'] += 1
            logger.warning(f"PMV no disponible en {self.ip}:{self.port} - {e}")
            return False
    
    def disconnect(self):
        """Cierra la conexión"""
        self.running = False
        if self.socket:
            self.socket.close()
            self.socket = None
        self.panel_status['connected'] = False
    
    def _send_command(self, command: bytes, description: str = "") -> bool:
        """Envía comando al panel"""
        try:
            if not self.socket or not self.panel_status['connected']:
                if not self.connect():
                    return False
            
            self.socket.send(command)
            self.panel_status['last_display_update'] = datetime.now()
            
            if description:
                logger.debug(f"PMV: {description}")
            return True
            
        except Exception as e:
            self.panel_status['connected'] = False
            self.panel_status['error_count'] += 1
            logger.warning(f"Error enviando comando PMV: {e}")
            return False
    
    def get_speed_limit_image(self, speed_limit: int) -> int:
        """Determina qué imagen usar según el límite de velocidad"""
        if speed_limit < 35:
            return 3  # 30 km/h
        elif speed_limit < 45:
            return 4  # 40 km/h
        elif speed_limit < 55:
            return 5  # 50 km/h
        else:
            return 6  # 60 km/h
    
    def show_speed_limit_image(self, speed_limit: int) -> bool:
        """Ventana 1: Muestra imagen de límite de velocidad"""
        image_num = self.get_speed_limit_image(speed_limit)
        
        base_command = bytearray.fromhex("A5006832017B01130000000300000000000200000000733A")
        end_command = bytearray.fromhex("2E67696600")
        
        image_ascii_char = str(image_num)
        image_ascii_hex = image_ascii_char.encode('ascii').hex()
        checksum_val = 0x71 + (image_num - 1)
        
        final_command = (
            base_command +
            bytearray.fromhex(image_ascii_hex) +
            end_command +
            checksum_val.to_bytes(1, 'big') +
            bytearray.fromhex("03AE")
        )
        
        return self._send_command(bytes(final_command), f"Límite: {speed_limit} km/h (imagen {image_num})")
    
    def show_compliance_face(self, vehicle_speed: int, speed_limit: int) -> bool:
        """Ventana 2: Muestra carita según cumplimiento"""
        if vehicle_speed <= speed_limit:
            # Cara feliz (1.gif)
            command = bytes([
                0xA5, 0x00, 0x68, 0x32, 0x01, 0x7B, 0x01, 0x13,
                0x00, 0x00, 0x00, 0x03, 0x01, 0x00, 0x00, 0x00, 0x00,
                0x02, 0x00, 0x00, 0x00, 0x00, 0x73, 0x3A, 0x31,
                0x2E, 0x67, 0x69, 0x66, 0x00, 0x71, 0x03, 0xAE
            ])
            desc = f"Cumple: {vehicle_speed} <= {speed_limit}"
        else:
            # Cara triste (2.gif)
            command = bytes([
                0xA5, 0x00, 0x68, 0x32, 0x01, 0x7B, 0x01, 0x13,
                0x00, 0x00, 0x00, 0x03, 0x01, 0x00, 0x00, 0x00, 0x00,
                0x02, 0x00, 0x00, 0x00, 0x00, 0x73, 0x3A, 0x32,
                0x2E, 0x67, 0x69, 0x66, 0x00, 0x72, 0x03, 0xAE
            ])
            desc = f"Excede: {vehicle_speed} > {speed_limit}"
        
        return self._send_command(command, desc)
    
    def show_license_plate(self, plate: str) -> bool:
        """Ventana 3: Muestra placa vehicular"""
        plate = plate.upper()[:8]
        plate_ascii = [ord(c) for c in plate]
        
        base_sum = 0x050B
        base_ascii = [0x41, 0x42, 0x43, 0x31, 0x32, 0x33, 0x34, 0x35]
        base_total = sum(base_ascii)
        new_total = sum(plate_ascii)
        difference = new_total - base_total
        new_checksum = (base_sum + difference) & 0xFFFF
        checksum_low = new_checksum & 0xFF
        checksum_high = (new_checksum >> 8) & 0xFF
        
        command = bytearray([
            0xA5, 0x00, 0x68, 0x32, 0x01, 0x7B, 0x01, 0x14,
            0x00, 0x00, 0x00, 0x12, 0x02, 0x00, 0x05, 0x00, 0x00,
            0x03, 0x01, 0xFF, 0xFF, 0x00
        ])
        
        command.extend(plate_ascii)
        command.append(0x00)
        command.extend([checksum_low, checksum_high])
        command.append(0xAE)
        
        return self._send_command(bytes(command), f"Placa: {plate}")
    
    def show_vehicle_speed(self, speed: int) -> bool:
        """Ventana 4: Muestra velocidad del vehículo"""
        speed_str = f"{speed:03d}"
        speed_ascii = [ord(c) for c in speed_str]
        
        base_sum = 0x02E5
        base_ascii = [0x31, 0x38, 0x38]
        base_total = sum(base_ascii)
        new_total = sum(speed_ascii)
        difference = new_total - base_total
        new_checksum = (base_sum + difference) & 0xFFFF
        checksum_low = new_checksum & 0xFF
        checksum_high = (new_checksum >> 8) & 0xFF
        
        command = bytearray([
            0xA5, 0x00, 0x68, 0x32, 0x01, 0x7B, 0x01, 0x0F,
            0x00, 0x00, 0x00, 0x12, 0x03, 0x00, 0x06, 0x00, 0x00,
            0x00, 0x04, 0x00, 0xFF, 0x00
        ])
        
        command.extend(speed_ascii)
        command.append(0x00)
        command.extend([checksum_low, checksum_high])
        command.append(0xAE)
        
        return self._send_command(bytes(command), f"Velocidad: {speed} km/h")
    
    def display_vehicle_info(self, plate: str, speed: int, speed_limit: int) -> bool:
        """Muestra información completa del vehículo"""
        success = True
        
        success &= self.show_speed_limit_image(speed_limit)
        time.sleep(0.3)
        success &= self.show_compliance_face(speed, speed_limit)
        time.sleep(0.3)
        success &= self.show_license_plate(plate)
        time.sleep(0.3)
        success &= self.show_vehicle_speed(speed)
        
        if success:
            self.log_panel_event('info', f'Vehículo mostrado: {plate} - {speed} km/h')
        
        return success
    
    def add_vehicle_detection(self, plate: str, speed: float, gps_data: Dict = None):
        """Agrega detección de vehículo al buffer (llamado desde axis_neural)"""
        if not plate or speed <= 0:
            return
            
        vehicle_data = {
            'plate': plate,
            'speed': int(speed),
            'timestamp': datetime.now(),
            'gps_data': gps_data or {}
        }
        
        with self.buffer_lock:
            self.vehicle_buffer.append(vehicle_data)
            # Mantener solo los últimos 30 segundos
            cutoff_time = datetime.now() - timedelta(seconds=30)
            self.vehicle_buffer = [v for v in self.vehicle_buffer if v['timestamp'] > cutoff_time]
        
        logger.info(f"PMV: Vehículo agregado - {plate} {speed} km/h")
    
    def process_traffic_logic(self):
        """Procesa lógica de presentación (llamado automáticamente)"""
        if not self.panel_status['connected']:
            return
            
        typical_interval = self.config['typical_presentation_interval']
        recent_vehicles = []
        
        # Obtener vehículos del intervalo típico
        cutoff_time = datetime.now() - timedelta(seconds=typical_interval)
        with self.buffer_lock:
            recent_vehicles = [v for v in self.vehicle_buffer if v['timestamp'] > cutoff_time]
        
        if not recent_vehicles:
            return
        
        speeds = [v['speed'] for v in recent_vehicles]
        speed_limit = self.config['speed_limit']
        dispersal_threshold = self.config['dispersal_threshold']  # Fijo: 5 km/h
        
        if len(recent_vehicles) == 1:
            # Baja circulación
            vehicle = recent_vehicles[0]
            self.display_vehicle_info(vehicle['plate'], vehicle['speed'], speed_limit)
            self.log_panel_event('info', f'Baja circulación: {vehicle["plate"]} - {vehicle["speed"]} km/h')
            
        else:
            # Alta circulación
            max_speed = max(speeds)
            min_speed = min(speeds)
            speed_difference = max_speed - min_speed
            
            if speed_difference > dispersal_threshold:
                # Velocidades diversificadas
                self._handle_diversified_speeds(recent_vehicles, speed_limit)
            else:
                # Velocidades similares
                self._handle_similar_speeds(recent_vehicles, speed_limit)
    
    def _handle_diversified_speeds(self, vehicles: List[Dict], speed_limit: int):
        """Maneja velocidades diversificadas (prioridad por velocidad)"""
        sorted_vehicles = sorted(vehicles, key=lambda x: x['speed'], reverse=True)
        
        logger.info(f"PMV: Velocidades diversificadas - {len(sorted_vehicles)} vehículos")
        
        for i, vehicle in enumerate(sorted_vehicles):
            self.display_vehicle_info(vehicle['plate'], vehicle['speed'], speed_limit)
            if i < len(sorted_vehicles) - 1:  # No esperar en el último
                time.sleep(self.config['minimal_presentation_interval'])
    
    def _handle_similar_speeds(self, vehicles: List[Dict], speed_limit: int):
        """Maneja velocidades similares (prioridad infractores)"""
        violators = [v for v in vehicles if v['speed'] > speed_limit]
        non_violators = [v for v in vehicles if v['speed'] <= speed_limit]
        
        logger.info(f"PMV: Velocidades similares - {len(violators)} infractores, {len(non_violators)} cumplen")
        
        # Mostrar infractor aleatorio
        if violators:
            selected = random.choice(violators)
            self.display_vehicle_info(selected['plate'], selected['speed'], speed_limit)
            self.log_panel_event('warning', f'Infractor: {selected["plate"]} - {selected["speed"]} km/h')
            
        # Mostrar no infractor aleatorio si hay espacio
        elif non_violators:
            selected = random.choice(non_violators)
            self.display_vehicle_info(selected['plate'], selected['speed'], speed_limit)
    
    def log_panel_event(self, state: str, message: str):
        """Registra evento del panel en logs"""
        try:
            state_mapping = {'info': 'info', 'warning': 'warning', 'error': 'error'}
            remote_mapping = {'info': 'active', 'warning': 'alert', 'error': 'error'}
            
            log_data = {
                'panel_ip': self.ip,
                'panel_status': self.panel_status['connected'],
                'remote_state': remote_mapping.get(state, 'active'),
                'log_type': 'pmv_status',
                'timestamp': datetime.now().isoformat()
            }
            
            conn = self.get_db_connection()
            cur = conn.cursor()
            
            cur.execute("""
                INSERT INTO logs (device_id, state, message, additional_data, "createdAt", "updatedAt")
                VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """, (self.device_id, state_mapping.get(state, 'info'), message, json.dumps(log_data, default=str)))
            
            conn.commit()
            cur.close()
            conn.close()
            
        except Exception as e:
            logger.error(f"Error registrando evento PMV: {e}")
    
    def start_processing(self):
        """Inicia procesamiento automático en hilo separado"""
        def processing_loop():
            logger.info("PMV: Procesamiento automático iniciado")
            
            while self.running:
                try:
                    # Procesar lógica de presentación
                    self.process_traffic_logic()
                    
                    # Heartbeat cada 60 segundos
                    if not self.panel_status['last_heartbeat'] or \
                       (datetime.now() - self.panel_status['last_heartbeat']).total_seconds() > 60:
                        self.connect()  # Esto hace el heartbeat
                    
                    # Esperar intervalo típico
                    time.sleep(self.config['typical_presentation_interval'])
                    
                except Exception as e:
                    logger.error(f"Error en procesamiento PMV: {e}")
                    time.sleep(10)
        
        if not self.processing_thread or not self.processing_thread.is_alive():
            self.processing_thread = threading.Thread(target=processing_loop, daemon=True)
            self.processing_thread.start()

# Instancia global para uso en axis_neural
pmv_controller = None

def initialize_pmv():
    """Inicializa PMV automáticamente"""
    global pmv_controller
    
    pmv_ip = os.environ.get('PMV_IP', '192.168.1.222')
    pmv_port = int(os.environ.get('PMV_PORT', '5200'))
    
    pmv_controller = PMVController(pmv_ip, pmv_port)
    
    # Iniciar procesamiento automático
    pmv_controller.start_processing()
    
    logger.info(f"PMV inicializado automáticamente: {pmv_ip}:{pmv_port}")
    return pmv_controller