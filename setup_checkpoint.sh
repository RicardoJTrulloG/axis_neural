#!/bin/bash

# Script para crear la tabla checkpoints en PostgreSQL

# Configuración de la base de datos
DB_HOST="localhost"
DB_NAME="camera_events"
DB_USER="nextmez"
DB_PASSWORD="raspberry"
DB_PORT="5432"

# Configurar variable de entorno para la contraseña
export PGPASSWORD="$DB_PASSWORD"

echo "Creando tabla 'checkpoints'..."

# Ejecutar el comando SQL para crear la tabla
psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" << EOF
CREATE TABLE IF NOT EXISTS "checkpoints" (
    "id" SERIAL PRIMARY KEY,
    "speed_limit" INTEGER,
    "lat" DOUBLE PRECISION,
    "long" DOUBLE PRECISION,
    "name" VARCHAR(255),
    "state" VARCHAR(50) DEFAULT 'active',
    "check_point_type" INTEGER,
    "typical_presentation_interval" INTEGER,
    "minimal_presentation_interval" INTEGER,
    "pull_frequency" INTEGER,
    "push_frequency" INTEGER,
    "alive_frequency" INTEGER,
    "ip_server" VARCHAR(45),
    "port_server" INTEGER,
    "createdAt" TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_checkpoints_state ON "checkpoints"("state");
CREATE INDEX IF NOT EXISTS idx_checkpoints_type ON "checkpoints"("check_point_type");
CREATE INDEX IF NOT EXISTS idx_checkpoints_name ON "checkpoints"("name");
CREATE INDEX IF NOT EXISTS idx_checkpoints_location ON "checkpoints"("lat", "long");
EOF

# Verificar el resultado
if [ $? -eq 0 ]; then
    echo "✅ Tabla 'checkpoints' creada exitosamente"
else
    echo "❌ Error creando la tabla 'checkpoints'"
fi

# Limpiar variable de entorno
unset PGPASSWORD