#!/usr/bin/env python3
# config_builder.py - Configurador para AXIS Neural System

import os
import sys
import re
from pathlib import Path

class AxisConfigBuilder:
    def __init__(self):
        self.config_vars = {
            # Configuración del checkpoint/cámara
            'ID': {
                'description': 'ID único del checkpoint/cámara',
                'default': '3',
                'validation': r'^\d+$',
                'required': True,
                'group': 'CHECKPOINT'
            },
            'SPEED_LIMIT': {
                'description': 'Límite de velocidad (km/h)',
                'default': '60',
                'validation': r'^[1-9]\d*$',
                'required': True,
                'group': 'CHECKPOINT'
            },
            'TYPICAL_PRESENTATION_INTERVAL': {
                'description': 'Intervalo típico de presentación PMV (segundos)',
                'default': '3',
                'validation': r'^[1-9]\d*$',
                'required': True,
                'group': 'CHECKPOINT'
            },
            'MINIMAL_PRESENTATION_INTERVAL': {
                'description': 'Intervalo mínimo de presentación PMV (segundos)',
                'default': '3',
                'validation': r'^[1-9]\d*$',
                'required': True,
                'group': 'CHECKPOINT'
            },
            'PULL_FREQUENCY': {
                'description': 'Frecuencia de pull/sincronización (segundos)',
                'default': '60',
                'validation': r'^[1-9]\d*$',
                'required': True,
                'group': 'CHECKPOINT'
            },
            'PUSH_FREQUENCY': {
                'description': 'Frecuencia de push/envío (segundos)',
                'default': '60',
                'validation': r'^[1-9]\d*$',
                'required': True,
                'group': 'CHECKPOINT'
            },
            'ALIVE_FREQUENCY': {
                'description': 'Frecuencia de heartbeat (segundos)',
                'default': '60',
                'validation': r'^[1-9]\d*$',
                'required': True,
                'group': 'CHECKPOINT'
            },
            
            # Configuración del servidor remoto
            'IP_SERVER': {
                'description': 'IP del servidor remoto',
                'default': '168.231.72.149',
                'validation': r'^(\d{1,3}\.){3}\d{1,3}$',
                'required': True,
                'group': 'SERVIDOR'
            },
            'PORT_SERVER': {
                'description': 'Puerto del servidor remoto',
                'default': '3000',
                'validation': r'^[1-9]\d{1,4}$',
                'required': True,
                'group': 'SERVIDOR'
            },
            
            # Configuración de la base de datos
            'DB_HOST': {
                'description': 'Host de la base de datos',
                'default': 'localhost',
                'validation': None,
                'required': True,
                'group': 'BASE_DATOS'
            },
            'DB_NAME': {
                'description': 'Nombre de la base de datos',
                'default': 'camera_events',
                'validation': r'^[a-zA-Z_][a-zA-Z0-9_]*$',
                'required': True,
                'group': 'BASE_DATOS'
            },
            'DB_USER': {
                'description': 'Usuario de la base de datos',
                'default': 'nextmez',
                'validation': r'^[a-zA-Z_][a-zA-Z0-9_]*$',
                'required': True,
                'group': 'BASE_DATOS'
            },
            'DB_PASSWORD': {
                'description': 'Contraseña de la base de datos',
                'default': 'raspberry',
                'validation': None,
                'required': True,
                'group': 'BASE_DATOS'
            },
            'DB_PORT': {
                'description': 'Puerto de la base de datos',
                'default': '5432',
                'validation': r'^[1-9]\d{1,4}$',
                'required': True,
                'group': 'BASE_DATOS'
            },
            
            # Configuración del servidor Flask
            'PORT': {
                'description': 'Puerto local del servidor Flask',
                'default': '8080',
                'validation': r'^[1-9]\d{1,4}$',
                'required': True,
                'group': 'SERVIDOR'
            },
            
            # Configuración de streaming RTSP
            'CAMERA_RTSP_URL': {
                'description': 'URL RTSP de la cámara (rtsp://user:pass@ip/stream)',
                'default': 'rtsp://nextmeztest:test_098@192.168.1.7/stream1',
                'validation': r'^rtsp://.*',
                'required': True,
                'group': 'CAMARA'
            },
            'STREAMING_PORT': {
                'description': 'Puerto para streaming local',
                'default': '8554',
                'validation': r'^[1-9]\d{1,4}$',
                'required': True,
                'group': 'CAMARA'
            },
            'STREAMING_ENABLED': {
                'description': 'Habilitar streaming (true/false)',
                'default': 'true',
                'validation': r'^(true|false)$',
                'required': True,
                'group': 'CAMARA'
            },
            'STREAMING_QUALITY': {
                'description': 'Calidad de streaming (480p, 720p, 1080p)',
                'default': '720p',
                'validation': r'^(480p|720p|1080p)$',
                'required': True,
                'group': 'CAMARA'
            },
            
            # IP VPN
            'VPN_IP': {
                'description': 'IP de la VPN de la Raspberry Pi',
                'default': '10.0.0.2',
                'validation': r'^(\d{1,3}\.){3}\d{1,3}$',
                'required': True,
                'group': 'RED'
            }
        }
        
        self.config_values = {}
        self.groups = {
            'CHECKPOINT': 'CONFIGURACIÓN DEL CHECKPOINT',
            'SERVIDOR': 'CONFIGURACIÓN DEL SERVIDOR',
            'BASE_DATOS': 'CONFIGURACIÓN DE BASE DE DATOS',
            'CAMARA': 'CONFIGURACIÓN DE CÁMARA Y STREAMING',
            'RED': 'CONFIGURACIÓN DE RED'
        }
    
    def print_header(self):
        print("=" * 80)
        print("AXIS NEURAL SYSTEM - CONFIGURADOR DE INSTALACIÓN")
        print("=" * 80)
        print("Este configurador te guiará para establecer todos los parámetros del sistema.")
        print("Puedes:")
        print("  1. Cargar un archivo config.env existente")
        print("  2. Configurar cada variable manualmente")
        print("  3. Mezclar ambos enfoques")
        print()
    
    def ask_config_method(self) -> str:
        """Pregunta el método de configuración"""
        print("MÉTODO DE CONFIGURACIÓN:")
        print("1. Cargar archivo config.env existente")
        print("2. Configurar manualmente todas las variables")
        print("3. Cargar archivo y modificar variables específicas")
        
        while True:
            choice = input("\nSelecciona una opción (1-3): ").strip()
            if choice in ['1', '2', '3']:
                return choice
            print("Por favor selecciona 1, 2 o 3")
    
    def load_existing_config(self, filename: str = 'config.env') -> bool:
        """Carga configuración desde archivo existente"""
        if not os.path.exists(filename):
            print(f"Archivo {filename} no encontrado.")
            return False
        
        try:
            loaded_count = 0
            with open(filename, 'r') as f:
                for line_num, line in enumerate(f, 1):
                    line = line.strip()
                    if line and not line.startswith('#') and '=' in line:
                        if line.startswith('export '):
                            line = line[7:]
                        
                        key, value = line.split('=', 1)
                        value = value.strip('"').strip("'")
                        
                        if key in self.config_vars:
                            self.config_values[key] = value
                            loaded_count += 1
                        elif key == 'REMOTE_SERVER_URL':
                            # REMOTE_SERVER_URL se construye automáticamente
                            pass
                        else:
                            print(f"Advertencia línea {line_num}: Variable desconocida '{key}'")
            
            print(f"Configuración cargada desde {filename}")
            print(f"Variables cargadas: {loaded_count}/{len(self.config_vars)}")
            return True
            
        except Exception as e:
            print(f"Error cargando {filename}: {e}")
            return False
    
    def ask_custom_config_file(self) -> str:
        """Pregunta por archivo de configuración personalizado"""
        while True:
            filename = input("Ruta del archivo config.env [config.env]: ").strip()
            if not filename:
                filename = 'config.env'
            
            if os.path.exists(filename):
                return filename
            else:
                print(f"Archivo '{filename}' no encontrado.")
                retry = input("¿Intentar con otra ruta? (s/n): ").lower()
                if retry not in ['s', 'si', 'y', 'yes']:
                    return None
    
    def validate_value(self, key: str, value: str) -> bool:
        """Valida un valor según las reglas definidas"""
        if not value and self.config_vars[key]['required']:
            return False
        
        validation = self.config_vars[key]['validation']
        if validation and not re.match(validation, value):
            return False
        
        return True
    
    def get_user_input(self, key: str, force_input: bool = False) -> str:
        """Obtiene input del usuario para una variable"""
        var_info = self.config_vars[key]
        current_value = self.config_values.get(key, var_info['default'])
        
        # Si ya tiene valor y no se fuerza input, usar el actual
        if current_value and not force_input:
            return current_value
        
        while True:
            prompt = f"{var_info['description']}"
            if current_value:
                prompt += f" [{current_value}]"
            prompt += ": "
            
            user_input = input(prompt).strip()
            
            # Si no ingresó nada, usar valor actual o default
            if not user_input:
                user_input = current_value
            
            # Validar
            if self.validate_value(key, user_input):
                return user_input
            else:
                validation_msg = var_info['validation'] if var_info['validation'] else "valor válido"
                print(f"Valor inválido. Formato esperado: {validation_msg}")
    
    def configure_by_groups(self, force_all: bool = False):
        """Configura variables organizadas por grupos"""
        for group_key, group_name in self.groups.items():
            print(f"\n--- {group_name} ---")
            
            group_vars = [k for k, v in self.config_vars.items() if v['group'] == group_key]
            
            for var in group_vars:
                self.config_values[var] = self.get_user_input(var, force_all)
    
    def ask_modify_variables(self) -> list:
        """Pregunta qué variables modificar"""
        print("\nVARIABLES ACTUALES:")
        for i, (key, value) in enumerate(self.config_values.items(), 1):
            desc = self.config_vars[key]['description']
            print(f"{i:2d}. {desc}: {value}")
        
        print(f"{len(self.config_values)+1:2d}. Modificar todas")
        print(f"{len(self.config_values)+2:2d}. No modificar nada - continuar")
        
        while True:
            selection = input(f"\nSelecciona números separados por comas (1-{len(self.config_values)+2}): ").strip()
            
            if not selection:
                continue
                
            try:
                if selection == str(len(self.config_values)+2):
                    return []
                elif selection == str(len(self.config_values)+1):
                    return list(self.config_values.keys())
                else:
                    indices = [int(x.strip()) for x in selection.split(',')]
                    var_keys = list(self.config_values.keys())
                    return [var_keys[i-1] for i in indices if 1 <= i <= len(var_keys)]
            except (ValueError, IndexError):
                print("Selección inválida. Usa números separados por comas.")
    
    def show_summary(self):
        """Muestra resumen de la configuración"""
        print("\n" + "=" * 80)
        print("RESUMEN DE CONFIGURACIÓN FINAL")
        print("=" * 80)
        
        # Construir REMOTE_SERVER_URL automáticamente
        ip_server = self.config_values.get('IP_SERVER', '')
        port_server = self.config_values.get('PORT_SERVER', '')
        if ip_server and port_server:
            remote_url = f"http://{ip_server}:{port_server}"
            print(f"{'URL servidor remoto (auto)':40} : {remote_url}")
        
        # Mostrar por grupos
        for group_key, group_name in self.groups.items():
            print(f"\n{group_name}:")
            group_vars = [k for k, v in self.config_vars.items() if v['group'] == group_key]
            for key in group_vars:
                if key in self.config_values:
                    desc = self.config_vars[key]['description']
                    value = self.config_values[key]
                    # Ocultar parcialmente contraseñas
                    if 'password' in key.lower() and len(value) > 3:
                        display_value = value[:3] + "*" * (len(value) - 3)
                    else:
                        display_value = value
                    print(f"  {desc:38} : {display_value}")
        
        print("=" * 80)
    
    def confirm_config(self) -> bool:
        """Confirma la configuración con el usuario"""
        while True:
            response = input("\n¿La configuración es correcta y completa? (s/n): ").lower()
            if response in ['s', 'si', 'y', 'yes']:
                return True
            elif response in ['n', 'no']:
                return False
            else:
                print("Responde 's' para sí o 'n' para no")
    
    def save_config(self, filename: str = 'config.env'):
        """Guarda la configuración en formato bash"""
        try:
            with open(filename, 'w') as f:
                f.write("#!/bin/bash\n")
                f.write("# Configuración del sistema de cámaras AXIS\n")
                f.write("# Este archivo es leído por init_system.py al iniciar\n")
                f.write("# Generado automáticamente por el configurador\n\n")
                
                # Escribir por grupos
                for group_key, group_name in self.groups.items():
                    f.write(f"# {group_name}\n")
                    group_vars = [k for k, v in self.config_vars.items() if v['group'] == group_key]
                    for var in group_vars:
                        if var in self.config_values:
                            f.write(f'export {var}="{self.config_values[var]}"\n')
                    f.write("\n")
                
                # Generar REMOTE_SERVER_URL automáticamente
                ip_server = self.config_values.get('IP_SERVER', '')
                port_server = self.config_values.get('PORT_SERVER', '')
                if ip_server and port_server:
                    f.write("# URL completa del servidor remoto (generada automáticamente)\n")
                    f.write(f'export REMOTE_SERVER_URL="http://{ip_server}:{port_server}"\n')
            
            print(f"Configuración guardada en {filename}")
            return True
            
        except Exception as e:
            print(f"Error guardando configuración: {e}")
            return False
    
    def run(self):
        """Ejecuta el configurador completo"""
        self.print_header()
        
        # Seleccionar método de configuración
        method = self.ask_config_method()
        
        if method == '1':
            # Solo cargar archivo
            config_file = self.ask_custom_config_file()
            if config_file and self.load_existing_config(config_file):
                # Verificar que todas las variables estén presentes
                missing = [k for k in self.config_vars.keys() if k not in self.config_values]
                if missing:
                    print(f"\nVariables faltantes: {', '.join(missing)}")
                    print("Configurando variables faltantes...")
                    for var in missing:
                        self.config_values[var] = self.get_user_input(var, True)
            else:
                print("No se pudo cargar configuración. Configurando manualmente...")
                self.configure_by_groups(force_all=True)
        
        elif method == '2':
            # Configurar manualmente
            self.configure_by_groups(force_all=True)
        
        elif method == '3':
            # Cargar y modificar
            config_file = self.ask_custom_config_file()
            if config_file and self.load_existing_config(config_file):
                # Completar variables faltantes
                missing = [k for k in self.config_vars.keys() if k not in self.config_values]
                for var in missing:
                    self.config_values[var] = self.get_user_input(var, True)
                
                # Preguntar qué modificar
                vars_to_modify = self.ask_modify_variables()
                for var in vars_to_modify:
                    self.config_values[var] = self.get_user_input(var, True)
            else:
                print("No se pudo cargar configuración. Configurando manualmente...")
                self.configure_by_groups(force_all=True)
        
        # Mostrar resumen y confirmar
        self.show_summary()
        
        if self.confirm_config():
            if self.save_config():
                print("\n" + "=" * 60)
                print("CONFIGURACIÓN COMPLETADA")
                print("=" * 60)
                print("Siguiente paso: Ejecutar el constructor de instalador")
                print("Comando: ./build_installer.sh")
                print("=" * 60)
                return True
        else:
            print("Configuración cancelada.")
            retry = input("¿Deseas reiniciar el configurador? (s/n): ")
            if retry.lower() in ['s', 'si', 'y', 'yes']:
                return self.run()
            return False

if __name__ == "__main__":
    configurator = AxisConfigBuilder()
    success = configurator.run()
    sys.exit(0 if success else 1)