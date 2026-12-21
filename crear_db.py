import sqlite3

# Conectar (o crear) el archivo de base de datos
conn = sqlite3.connect('spe_database.db')
cursor = conn.cursor()

# 1. Tabla de Socios SPE
cursor.execute('''
CREATE TABLE IF NOT EXISTS socios (
    id_socio TEXT PRIMARY KEY,
    nombre TEXT NOT NULL,
    carrera TEXT NOT NULL,
    estatus TEXT NOT NULL,
    vigencia TEXT NOT NULL
)
''')

# 2. Tabla de Locales Afiliados
cursor.execute('''
CREATE TABLE IF NOT EXISTS locales (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre_negocio TEXT NOT NULL,
    descuento TEXT NOT NULL,
    categoria TEXT NOT NULL,
    direccion TEXT NOT NULL,
    descripcion TEXT
)
''')

# Insertar datos de prueba en Socios
cursor.executemany('''
INSERT OR REPLACE INTO socios VALUES (?, ?, ?, ?, ?)
''', [
    ('SPE-2026-001', 'Juan Pérez Gómez', 'Ing. Petrolera', 'ACTIVO', 'Diciembre 2026'),
    ('SPE-2026-002', 'María López Hernández', 'Ing. Petrolera', 'INACTIVO', 'Mayo 2026')
])

# Insertar datos de prueba en Locales
cursor.executemany('''
INSERT INTO locales (nombre_negocio, descuento, categoria, direccion, descripcion) VALUES (?, ?, ?, ?, ?)
''', [
    ('Café Petrolero', '15% de descuento', 'Alimentos y Bebidas', 'Av. Concordia #45', 'Descuento válido en consumo mínimo de $100 en bebidas y repostería.'),
    ('Gimnasio FitZone', '20% en mensualidad', 'Salud y Deporte', 'Calle 31 #102', 'Inscripción gratis y descuento en la mensualidad mostrando tu credencial SPE.')
])

conn.commit()
conn.close()

print("¡Base de datos 'spe_database.db' creada y poblada con éxito!")