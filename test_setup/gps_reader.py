#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import serial
import time
import threading
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

class GPSReader:
    def __init__(self, port='/dev/ttyACM0', baudrate=9600):
        self.port = port
        self.baudrate = baudrate
        self.serial_conn = None
        self.running = False
        self.latest_data = {
            'lat': None,
            'lon': None,
            'status': 'disconnected',
            'satellites': 0,
            'altitude': None,
            'speed': None,
            'timestamp': None,
            'quality': 0
        }
        self.lock = threading.Lock()
    
    def connect(self):
        """Conecta al puerto serie del GPS"""
        try:
            self.serial_conn = serial.Serial(
                self.port, 
                self.baudrate, 
                timeout=1,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE
            )
            logger.info(f"GPS conectado en {self.port}")
            return True
        except Exception as e:
            logger.error(f"Error conectando GPS: {e}")
            return False
    
    def disconnect(self):
        """Desconecta del GPS"""
        self.running = False
        if self.serial_conn and self.serial_conn.is_open:
            self.serial_conn.close()
            logger.info("GPS desconectado")
    
    def parse_coordinate(self, coord_str, direction):
        """Convierte coordenada NMEA a decimal"""
        try:
            if not coord_str or not direction:
                return None
            
            # Determinar si es latitud o longitud por el formato
            # Latitud: DDMM.MMMMM (2 dígitos para grados)
            # Longitud: DDDMM.MMMMM (3 dígitos para grados)
            
            # Buscar la posición del punto decimal
            dot_pos = coord_str.find('.')
            if dot_pos == -1:
                return None
            
            # Determinar formato basado en la posición del punto
            if dot_pos == 4:  # DDMM.MMMMM (latitud)
                degrees = float(coord_str[:2])
                minutes = float(coord_str[2:])
            elif dot_pos == 5:  # DDDMM.MMMMM (longitud)
                degrees = float(coord_str[:3])
                minutes = float(coord_str[3:])
            else:
                logger.warning(f"Formato de coordenada no reconocido: {coord_str}")
                return None
            
            decimal = degrees + (minutes / 60.0)
            
            # Aplicar dirección
            if direction in ['S', 'W']:
                decimal = -decimal
                
            return round(decimal, 8)
            
        except Exception as e:
            logger.error(f"Error parseando coordenada {coord_str}: {e}")
            return None
    
    def parse_nmea_sentence(self, sentence):
        """Parsea una sentencia NMEA"""
        try:
            if not sentence.startswith('$'):
                return
            
            parts = sentence.strip().split(',')
            sentence_type = parts[0]
            
            # Parsear GPRMC (Recommended Minimum Course)
            if sentence_type == '$GPRMC' and len(parts) >= 12:
                status = parts[2]  # A=active, V=void
                if status == 'A':
                    lat = self.parse_coordinate(parts[3], parts[4])
                    lon = self.parse_coordinate(parts[5], parts[6])
                    speed = float(parts[7]) if parts[7] else 0.0  # Nudos
                    
                    with self.lock:
                        self.latest_data.update({
                            'lat': lat,
                            'lon': lon,
                            'speed': speed * 1.852,  # Convertir a km/h
                            'status': 'active',
                            'timestamp': datetime.now()
                        })
            
            # Parsear GPGGA (Global Positioning System Fix Data)
            elif sentence_type == '$GPGGA' and len(parts) >= 14:
                quality = int(parts[6]) if parts[6] else 0
                satellites = int(parts[7]) if parts[7] else 0
                altitude = float(parts[9]) if parts[9] else None
                
                with self.lock:
                    self.latest_data.update({
                        'quality': quality,
                        'satellites': satellites,
                        'altitude': altitude,
                        'status': 'active' if quality > 0 else 'no_fix'
                    })
                    
        except Exception as e:
            logger.debug(f"Error parseando NMEA: {e}")
    
    def read_gps_data(self):
        """Lee datos del GPS en bucle"""
        self.running = True
        consecutive_errors = 0
        
        while self.running:
            try:
                if not self.serial_conn or not self.serial_conn.is_open:
                    if not self.connect():
                        time.sleep(5)
                        continue
                
                line = self.serial_conn.readline().decode('ascii', errors='ignore')
                if line:
                    self.parse_nmea_sentence(line)
                    consecutive_errors = 0
                else:
                    time.sleep(0.1)
                    
            except Exception as e:
                consecutive_errors += 1
                logger.error(f"Error leyendo GPS: {e}")
                
                if consecutive_errors >= 10:
                    with self.lock:
                        self.latest_data['status'] = 'error'
                    time.sleep(5)
                else:
                    time.sleep(1)
    
    def start_reading(self):
        """Inicia lectura del GPS en hilo separado"""
        thread = threading.Thread(target=self.read_gps_data, daemon=True)
        thread.start()
        logger.info("Lectura de GPS iniciada")
        return thread
    
    def get_latest_data(self):
        """Obtiene los últimos datos GPS con timestamps serializables"""
        with self.lock:
            data = self.latest_data.copy()
            # Convertir datetime a string para serialización
            if data.get('timestamp') and isinstance(data['timestamp'], datetime):
                data['timestamp'] = data['timestamp'].isoformat()
            return data
    
    def get_status(self):
        """Obtiene estado del GPS para logs con estados válidos para BD local"""
        data = self.get_latest_data()
        
        if data['status'] == 'active':
            return {
                'state': 'info', 
                'remote_state': 'active',  # Guardar estado para servidor remoto
                'message': f"GPS activo - {data['satellites']} satélites - Calidad: {data['quality']}",
                'gps_data': data
            }
        elif data['status'] == 'no_fix':
            return {
                'state': 'warning', 
                'remote_state': 'alert',  # Guardar estado para servidor remoto
                'message': f"GPS sin fix - {data['satellites']} satélites visibles",
                'gps_data': data
            }
        else:
            return {
                'state': 'error',  
                'remote_state': 'error',  # Guardar estado para servidor remoto
                'message': "GPS desconectado o error de comunicación",
                'gps_data': data
            }