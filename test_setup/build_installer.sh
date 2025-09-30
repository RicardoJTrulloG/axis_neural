#!/bin/bash
# build_installer.sh - Instalación en directorio del sistema

set -e

VERSION="1.0.0"
BUILD_DIR="axis-neural-build"
DIST_DIR="axis-neural-installer"
VENV_DIR="build_venv"

echo "AXIS NEURAL INSTALLER BUILDER v$VERSION"
echo "=========================================="

# Verificar configuración
if [ ! -f "config.env" ]; then
    echo "ERROR: No se encontró config.env"
    echo "Ejecuta: python3 config_builder.py"
    exit 1
fi

echo "✓ Configuración encontrada"

# Mostrar resumen
echo ""
echo "RESUMEN DE CONFIGURACIÓN:"
echo "------------------------"
grep -E "^export (ID|IP_SERVER|DB_NAME|CAMERA_RTSP_URL)" config.env | sed 's/export //' | sed 's/"//g'
echo "------------------------"

read -p "¿Continuar con la construcción? (s/n): " -n 1 -r
echo
if [[ ! $REPLY =~ ^[SsYy]$ ]]; then
    echo "Construcción cancelada"
    exit 1
fi

# Verificar archivos fuente
required_files=(
    "axis_neural.py"
    "config_sync.py" 
    "device_heartbeat.py"
    "gps_reader.py"
    "pmv_controller.py"
    "init_system.py"
    "setup.sh"
)

echo "Verificando archivos fuente..."
for file in "${required_files[@]}"; do
    if [ ! -f "$file" ]; then
        echo "ERROR: Archivo faltante: $file"
        exit 1
    fi
    echo "  ✓ $file"
done

# Limpiar y crear directorios
rm -rf $BUILD_DIR $DIST_DIR $VENV_DIR
mkdir -p $BUILD_DIR $DIST_DIR

! sudo systemctl stop wg-quick@wg0

echo ""
echo "PASO 1: Preparando archivos con rutas corregidas..."

# Copiar archivos base
cp *.py *.sh config.env $BUILD_DIR/

# CORRECCIÓN CRÍTICA: Actualizar setup.sh para usar /opt/axis-neural
echo "Actualizando rutas en setup.sh..."
sed -i 's|/home/nextmez/axis_neural/test_setup|/opt/axis-neural|g' $BUILD_DIR/setup.sh
sed -i 's|WorkingDirectory=.*axis_neural.*|WorkingDirectory=/opt/axis-neural|g' $BUILD_DIR/setup.sh
sed -i 's|AXIS_DIR=.*|AXIS_DIR="/opt/axis-neural"|g' $BUILD_DIR/setup.sh

echo "PASO 2: Configurando entorno virtual..."
python3 -m venv $VENV_DIR
source $VENV_DIR/bin/activate
pip install --upgrade pip
pip install pyarmor==8.5.11


echo "PASO 2.5: Verificando dependencias del sistema..."

# Instalar flask-cors en el sistema si no existe
if ! python3 -c "import flask_cors" 2>/dev/null; then
    echo "Instalando flask-cors en el sistema..."
    sudo apt update
    sudo apt install -y python3-flask-cors || {
        echo "flask-cors no disponible via apt, se manejará en código"
    }
fi

#cd ..

echo "PASO 3: Ofuscando archivos Python..."
cd $BUILD_DIR
mkdir -p dist

python_files=("axis_neural.py" "config_sync.py" "device_heartbeat.py" "gps_reader.py" "pmv_controller.py" "init_system.py")

for py_file in "${python_files[@]}"; do
    if [ -f "$py_file" ]; then
        echo "  → Ofuscando $py_file con runtime incluido..."
        
        # Usar --pack para generar archivos autocontenidos
        ../$VENV_DIR/bin/pyarmor gen --pack dist "$py_file" || {
            echo "    Ofuscación con --pack falló, intentando método estándar..."
            ../$VENV_DIR/bin/pyarmor gen --output dist "$py_file" || {
                echo "    Ofuscación falló completamente, usando original..."
                cp "$py_file" "dist/"
            }
        }
    fi
done

echo "Verificando archivos de runtime PyArmor..."
if ls dist/pyarmor_runtime_* >/dev/null 2>&1; then
    echo "Archivos de runtime encontrados"
    ls -la dist/pyarmor_runtime_*
elif ls pyarmor_runtime_* >/dev/null 2>&1; then
    echo "Copiando archivos de runtime al directorio dist..."
    cp pyarmor_runtime_* dist/
fi

# deactivate
cd ..

echo "PASO 4: Creando instalador con rutas corregidas..."

# Preparar paquete completo
TEMP_PACK_DIR="temp_pack"
rm -rf $TEMP_PACK_DIR
mkdir -p $TEMP_PACK_DIR

# Copiar archivos actualizados
cp $BUILD_DIR/setup.sh $TEMP_PACK_DIR/
cp $BUILD_DIR/config.env $TEMP_PACK_DIR/

# Copiar archivos Python (ofuscados si existen)
echo "Copiando archivos ofuscados y runtime..."
if [ -d "$BUILD_DIR/dist" ]; then
    # Usar cp -r para copiar recursivamente (incluye subdirectorios)
    cp -r $BUILD_DIR/dist/* $TEMP_PACK_DIR/
    
    echo "Archivos copiados al paquete:"
    ls -la $TEMP_PACK_DIR/
    
    # Verificar específicamente que el runtime se copió
    if [ -d "$TEMP_PACK_DIR/pyarmor_runtime_000000" ]; then
        echo "   Runtime PyArmor incluido:"
        ls -la $TEMP_PACK_DIR/pyarmor_runtime_000000/
    else
        echo "    Runtime PyArmor no encontrado - puede causar errores"
    fi
else
    echo "  Directorio dist no existe, usando archivos originales..."
    for py_file in "${python_files[@]}"; do
        if [ -f "$BUILD_DIR/$py_file" ]; then
            cp "$BUILD_DIR/$py_file" "$TEMP_PACK_DIR/"
            echo "   $py_file (original)"
        fi
    done
fi

echo ""
echo "Contenido COMPLETO del paquete final:"
find $TEMP_PACK_DIR -type f | sort

# Comprimir paquete
tar -czf temp_pack.tar.gz -C $TEMP_PACK_DIR .
base64 -w 0 temp_pack.tar.gz > install_package.tmp
INSTALL_PACKAGE=$(cat install_package.tmp)

# Crear instalador final
cat > $DIST_DIR/install-axis-neural.py << INSTALLER_EOF
#!/usr/bin/env python3
"""
AXIS Neural System - Instalador v1.0.0
Instalación en /opt/axis-neural con rutas del sistema
"""

import base64
import os
import sys
import subprocess
import tempfile
import shutil
import tarfile
from pathlib import Path

# Configuración de instalación
INSTALL_DIR = "/opt/axis-neural"
SYSTEM_USER = os.getenv('SUDO_USER', 'pi')

def check_system():
    """Verificaciones del sistema"""
    if os.geteuid() != 0:
        print("ERROR: Este instalador debe ejecutarse como root")
        print("Comando: sudo python3 install-axis-neural.py")
        sys.exit(1)

def show_header():
    """Cabecera del instalador"""
    print("=" * 70)
    print("AXIS NEURAL SYSTEM - INSTALADOR AUTOMÁTICO v1.0.0")
    print("=" * 70)
    print("Directorio de instalación: /opt/axis-neural")
    print("Usuario del sistema: " + SYSTEM_USER)
    print("Características:")
    print("  ✓ Código protegido y ofuscado")
    print("  ✓ Servicios systemd automatizados")
    print("  ✓ Base de datos PostgreSQL")
    print("  ✓ Integración GPS y Panel PMV")
    print("=" * 70)
    print()

# Paquete embebido
INSTALL_PACKAGE_DATA = "$INSTALL_PACKAGE"

def extract_and_install():
    """Extracción e instalación"""
    temp_dir = tempfile.mkdtemp(prefix='axis-install-')
    
    try:
        print("Extrayendo paquete de instalación...")
        
        # Decodificar paquete
        package_data = base64.b64decode(INSTALL_PACKAGE_DATA)
        package_path = os.path.join(temp_dir, 'package.tar.gz')
        
        with open(package_path, 'wb') as f:
            f.write(package_data)
        
        # Extraer archivos
        with tarfile.open(package_path, 'r:gz') as tar:
            tar.extractall(temp_dir)
        
        print("  ✓ Archivos extraídos al directorio temporal")
        
        # Crear directorio de instalación permanente
        print(f"Creando directorio de instalación: {INSTALL_DIR}")
        Path(INSTALL_DIR).mkdir(parents=True, exist_ok=True)
        
        # Copiar archivos al directorio permanente
        print("Copiando archivos al directorio de instalación...")
        # Extraer preservando estructura completa
        with tarfile.open(package_path, 'r:gz') as tar:
            tar.extractall(temp_dir)

        # Copiar TODO recursivamente (no solo archivos individuales)
        for root, dirs, files in os.walk(temp_dir):
            # Calcular ruta relativa
            rel_path = os.path.relpath(root, temp_dir)
            
            if rel_path != '.' and not rel_path.endswith('.tar.gz'):
                # Crear directorio en destino si no existe
                dest_dir = os.path.join(INSTALL_DIR, rel_path)
                os.makedirs(dest_dir, exist_ok=True)
                print(f"  📁 {rel_path}/")
            
            # Copiar archivos
            for file in files:
                if not file.endswith('.tar.gz'):
                    src_file = os.path.join(root, file)
                    
                    if rel_path == '.':
                        dest_file = os.path.join(INSTALL_DIR, file)
                    else:
                        dest_file = os.path.join(INSTALL_DIR, rel_path, file)
                    
                    shutil.copy2(src_file, dest_file)
                    
                    # Establecer permisos ejecutables
                    if file.endswith('.py') or file.endswith('.sh'):
                        os.chmod(dest_file, 0o755)
                    
                    print(f"  ✓ {os.path.join(rel_path, file) if rel_path != '.' else file}")
        
        # Establecer propietario correcto
        shutil.chown(INSTALL_DIR, user=SYSTEM_USER, group=SYSTEM_USER)
        for root, dirs, files in os.walk(INSTALL_DIR):
            for d in dirs:
                shutil.chown(os.path.join(root, d), user=SYSTEM_USER, group=SYSTEM_USER)
            for f in files:
                shutil.chown(os.path.join(root, f), user=SYSTEM_USER, group=SYSTEM_USER)
        
        # Verificar archivos críticos
        critical_files = ['setup.sh', 'config.env', 'axis_neural.py', 'config_sync.py']
        missing_files = []
        
        print("Verificando archivos críticos...")
        for file in critical_files:
            file_path = os.path.join(INSTALL_DIR, file)
            if os.path.exists(file_path):
                print(f"  ✓ {file}")
            else:
                print(f"  ✗ {file} - FALTANTE")
                missing_files.append(file)
        
        if missing_files:
            print(f"ERROR: Archivos faltantes: {missing_files}")
            return False

        print("\nVerificando dependencias Python del sistema...")
        
        # Lista de dependencias críticas y opcionales
        critical_deps = {
            'flask': 'python3-flask',
            'psycopg2': 'python3-psycopg2', 
            'requests': 'python3-requests'
        }
        
        optional_deps = {
            'flask_cors': 'python3-flask-cors',
            'serial': 'python3-serial'
        }
        
        missing_critical = []
        missing_optional = []
        
        # Verificar dependencias críticas
        for dep, apt_package in critical_deps.items():
            try:
                __import__(dep)
                print(f"  ✓ {dep}")
            except ImportError:
                missing_critical.append((dep, apt_package))
                print(f"  ✗ {dep} - CRÍTICO")
        
        # Verificar dependencias opcionales
        for dep, apt_package in optional_deps.items():
            try:
                __import__(dep)
                print(f"  ✓ {dep}")
            except ImportError:
                missing_optional.append((dep, apt_package))
                print(f"  ⚠ {dep} - opcional")
        
        # Instalar dependencias críticas faltantes
        if missing_critical:
            print(f"\nInstalando dependencias críticas faltantes...")
            try:
                subprocess.run(['apt', 'update'], check=True, capture_output=True)
                
                for dep, apt_package in missing_critical:
                    print(f"  → Instalando {dep} ({apt_package})...")
                    result = subprocess.run(['apt', 'install', '-y', apt_package], 
                                          capture_output=True, text=True)
                    if result.returncode == 0:
                        print(f"    ✓ {dep} instalado")
                    else:
                        print(f"    ✗ Error instalando {dep}: {result.stderr}")
                        return False
                        
            except subprocess.CalledProcessError as e:
                print(f"ERROR: No se pudieron instalar dependencias críticas: {e}")
                return False
        
        # Instalar dependencias opcionales (sin fallar si no se puede)
        if missing_optional:
            print(f"Instalando dependencias opcionales...")
            for dep, apt_package in missing_optional:
                try:
                    print(f"  → Instalando {dep} ({apt_package})...")
                    result = subprocess.run(['apt', 'install', '-y', apt_package], 
                                          capture_output=True, text=True)
                    if result.returncode == 0:
                        print(f"    ✓ {dep} instalado")
                    else:
                        print(f"    ⚠ {dep} no se pudo instalar (continuando sin él)")
                except:
                    print(f"    ⚠ {dep} no se pudo instalar (continuando sin él)")
        
        print("Verificación de dependencias completada")

        # Mostrar configuración
        config_path = os.path.join(INSTALL_DIR, 'config.env')
        print("\nCONFIGURACIÓN DEL SISTEMA:")
        print("-" * 30)
        
        with open(config_path, 'r') as f:
            for line in f:
                line = line.strip()
                if line.startswith('export ') and '=' in line:
                    key_value = line[7:]
                    key, value = key_value.split('=', 1)
                    value = value.strip('"')
                    
                    # Mostrar variables importantes
                    show_vars = ['ID', 'IP_SERVER', 'PORT_SERVER', 'DB_NAME', 'DB_USER', 'CAMERA_RTSP_URL']
                    if key in show_vars:
                        if 'PASSWORD' in key:
                            display_value = value[:3] + "*" * max(0, len(value) - 3)
                        else:
                            display_value = value
                        print(f"  {key}: {display_value}")
        
        print("-" * 30)
        
        # Confirmar instalación
        confirm = input("\n¿Proceder con la instalación del sistema? (s/n): ").lower()
        if confirm not in ['s', 'si', 'y', 'yes']:
            print("Instalación cancelada")
            return False
        
        # Cambiar al directorio de instalación y ejecutar setup
        original_dir = os.getcwd()
        os.chdir(INSTALL_DIR)
        
        print("\nEjecutando configuración del sistema...")
        print("(Proceso puede tomar varios minutos)")
        print("=" * 50)
        
        # Ejecutar setup.sh desde el directorio de instalación
        setup_path = os.path.join(INSTALL_DIR, 'setup.sh')
        result = subprocess.run([setup_path], capture_output=False, cwd=INSTALL_DIR)
        
        print("=" * 50)
        
        if result.returncode == 0:
            print("INSTALACIÓN COMPLETADA EXITOSAMENTE")
            print("")
            print("GESTIÓN DEL SISTEMA:")
            print("  systemctl start axis-neural.target    # Iniciar")
            print("  axis-control status                    # Estado") 
            print("  axis-control logs                      # Logs")
            print("  axis-control restart                   # Reiniciar")
            print("")
            print("Archivos instalados en: /opt/axis-neural")
            return True
        else:
            print(f"ERROR EN LA INSTALACIÓN (código: {result.returncode})")
            return False
            
    except Exception as e:
        print(f"ERROR DURANTE INSTALACIÓN: {e}")
        import traceback
        traceback.print_exc()
        return False
    finally:
        os.chdir(original_dir)
        shutil.rmtree(temp_dir, ignore_errors=True)

if __name__ == "__main__":
    try:
        check_system()
        show_header()
        
        if extract_and_install():
            print("\nSistema AXIS Neural instalado correctamente")
        else:
            print("\nInstalación falló")
            sys.exit(1)
            
    except KeyboardInterrupt:
        print("\nInstalación cancelada por usuario")
        sys.exit(1)
INSTALLER_EOF

chmod +x $DIST_DIR/install-axis-neural.py

echo "PASO 5: Creando documentación..."
cat > $DIST_DIR/README.md << 'EOF'
# AXIS Neural System - Instalador v1.0.0

## Instalación
\`\`\`bash
sudo python3 install-axis-neural.py
\`\`\`

## Ubicación de archivos

- Sistema: \`/opt/axis-neural/\`
- Configuración: \`/etc/axis-neural/\`
- Logs: \`journalctl -u axis-neural.target\`

## Gestión

\`\`\`bash
axis-control start      # Iniciar sistema
axis-control stop       # Detener sistema  
axis-control restart    # Reiniciar sistema
axis-control status     # Ver estado
axis-control logs       # Ver logs
\`\`\`
EOF

echo "PASO 6: Creando paquete final..."
tar -czf axis-neural-installer-v$VERSION.tar.gz $DIST_DIR/

# Limpieza
rm -rf $BUILD_DIR $VENV_DIR $TEMP_PACK_DIR temp_pack.tar.gz install_package.tmp

# Resultado
PACKAGE_SIZE=$(du -h axis-neural-installer-v$VERSION.tar.gz | cut -f1)

echo ""
echo "INSTALADOR COMPLETADO"
echo "===================="
echo "Archivo: axis-neural-installer-v$VERSION.tar.gz"  
echo "Tamaño: $PACKAGE_SIZE"
echo ""
echo "INSTALACIÓN EN RASPBERRY PI:"
echo "1. tar -xzf axis-neural-installer-v$VERSION.tar.gz"
echo "2. cd axis-neural-installer"
echo "3. sudo python3 install-axis-neural.py"
echo ""
echo "El sistema se instalará en /opt/axis-neural/"
echo "===================="