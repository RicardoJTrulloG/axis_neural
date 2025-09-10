# Script completo para limpiar y recrear todo correctamente
sudo -u postgres psql camera_events << EOF
-- Eliminar tabla existente y recrear con nextmez como propietario
DROP TABLE IF EXISTS "Events_local_devices" CASCADE;

-- Crear tabla nueva con nextmez como propietario
CREATE TABLE "Events_local_devices" (
    "id" SERIAL PRIMARY KEY,
    "lat" FLOAT,
    "long" FLOAT,
    "gps_lat" FLOAT,
    "gps_long" FLOAT,
    "speed" FLOAT,
    "event_date" TIMESTAMP,
    "check_point_id" INTEGER,
    "state" VARCHAR(20) DEFAULT 'pending',
    "vehicle_plate" VARCHAR(20),
    "vehicle_lane_id" VARCHAR(50),
    "vehicle_make" VARCHAR(100),
    "vehicle_model" VARCHAR(100),
    "vehicle_class" VARCHAR(50),
    "vehicle_color" VARCHAR(50),
    "additional_data" JSONB,
    "created_at" TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Crear índices
CREATE INDEX idx_state ON "Events_local_devices"("state");
CREATE INDEX idx_event_date ON "Events_local_devices"("event_date");

-- Cambiar propietario a nextmez
ALTER TABLE "Events_local_devices" OWNER TO nextmez;
ALTER SEQUENCE "Events_local_devices_id_seq" OWNER TO nextmez;

-- Dar permisos explícitos
GRANT ALL PRIVILEGES ON TABLE "Events_local_devices" TO nextmez;
GRANT ALL PRIVILEGES ON SEQUENCE "Events_local_devices_id_seq" TO nextmez;

-- Verificar propietario
SELECT schemaname, tablename, tableowner 
FROM pg_tables 
WHERE tablename = 'Events_local_devices';
EOF