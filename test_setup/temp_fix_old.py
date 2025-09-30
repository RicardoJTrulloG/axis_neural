import sys
import re

# Leer archivo original
with open('axis_neural.py', 'r') as f:
    content = f.read()

# Buscar y mover imports de logging al inicio
lines = content.split('\n')
fixed_lines = []
logging_imports = []
logging_config = []
other_lines = []

for line in lines:
    if 'import logging' in line or 'logging.basicConfig' in line or 'logger = logging.getLogger' in line:
        if 'import logging' in line:
            logging_imports.append(line)
        else:
            logging_config.append(line)
    else:
        other_lines.append(line)

# Reconstruir archivo con orden correcto
# 1. Imports normales hasta Flask
# 2. Logging imports y configuración
# 3. Resto del código

flask_import_index = -1
for i, line in enumerate(other_lines):
    if 'from flask import Flask' in line:
        flask_import_index = i
        break

if flask_import_index != -1:
    # Insertar logging después de imports pero antes del resto
    result_lines = other_lines[:flask_import_index+1]
    result_lines.extend(logging_imports)
    result_lines.extend(logging_config)
    result_lines.extend(other_lines[flask_import_index+1:])
else:
    result_lines = logging_imports + logging_config + other_lines

# Escribir archivo corregido
with open('axis_neural.py', 'w') as f:
    f.write('\n'.join(result_lines))

print("axis_neural.py corregido para evitar problemas de logger")
