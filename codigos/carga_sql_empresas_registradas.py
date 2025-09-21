import os
import sys
from pathlib import Path

import pandas as pd
import pymysql
from pymysql.constants import CLIENT
from dotenv import load_dotenv

load_dotenv()

# -------- Config desde .env --------
INPUT_CSV = Path(os.getenv("INPUT_EMPRESAS_ATENDIDAS", "inputs/empresas_atendidas.csv")).resolve()

MYSQL_HOST = os.getenv("MYSQL_HOST")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("MYSQL_USER")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD")
MYSQL_DB = os.getenv("MYSQL_DB", "datos_oe")
MYSQL_TABLE = os.getenv("MYSQL_TABLE", "base_empresas_registradas")

# SSL opcional (por ej. Amazon RDS / Cloud SQL)
MYSQL_SSL_CA = os.getenv("MYSQL_SSL_CA")  # ruta a .pem si aplica, ej: /etc/ssl/certs/ca-certificates.crt

# Corrección manual (opcional)
PATCH_CUIT = os.getenv("PATCH_CUIT")  # ej: 27361146439
PATCH_DELEGACION = os.getenv("PATCH_DELEGACION")  # ej: Sede Central

# -------- Validaciones mínimas --------
missing = [k for k,v in {
    "MYSQL_HOST": MYSQL_HOST,
    "MYSQL_USER": MYSQL_USER,
    "MYSQL_PASSWORD": MYSQL_PASSWORD
}.items() if not v]
if missing:
    print(f"Faltan variables de entorno: {', '.join(missing)}", file=sys.stderr)
    sys.exit(1)

if not INPUT_CSV.exists():
    print(f"No se encontró el CSV de entrada: {INPUT_CSV}", file=sys.stderr)
    sys.exit(1)

# -------- Cargar CSV --------
df = pd.read_csv(INPUT_CSV)
if "cuit" not in df.columns:
    raise ValueError("El CSV debe contener la columna 'cuit' (clave primaria).")

# Normalización básica
df.columns = [c if isinstance(c, str) and c.strip() else f"col_{i}" for i, c in enumerate(df.columns)]
df = df.fillna("")

# -------- Conexión MySQL --------
connect_kwargs = dict(
    host=MYSQL_HOST,
    user=MYSQL_USER,
    password=MYSQL_PASSWORD,
    port=MYSQL_PORT,
    database=MYSQL_DB,
    client_flag=CLIENT.MULTI_STATEMENTS
)
if MYSQL_SSL_CA:
    connect_kwargs["ssl"] = {"ca": MYSQL_SSL_CA}

cnx = pymysql.connect(**connect_kwargs)
cursor = cnx.cursor()
print("Conectado a MySQL.")

# -------- Crear tabla si no existe (cuit como PK) --------
# cuit VARCHAR(20) PRIMARY KEY, el resto TEXT
def backtick(name: str) -> str:
    return f"`{name.replace('`','``')}`"

columns = list(df.columns)
if "cuit" not in columns:
    raise ValueError("No se encontró 'cuit' en las columnas luego de normalizar.")

create_cols_sql = []
for col in columns:
    if col == "cuit":
        create_cols_sql.append(f"{backtick(col)} VARCHAR(20) NOT NULL")
    else:
        create_cols_sql.append(f"{backtick(col)} TEXT")

create_table_sql = (
    f"CREATE TABLE IF NOT EXISTS {backtick(MYSQL_TABLE)} ("
    + ", ".join(create_cols_sql)
    + f", PRIMARY KEY ({backtick('cuit')})"
    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
)
cursor.execute(create_table_sql)
cnx.commit()
print(f"Tabla asegurada: {MYSQL_TABLE}")

# -------- Alinear esquema (agregar columnas faltantes) --------
# Si el CSV trae nuevas columnas, se agregan como TEXT
cursor.execute(f"SHOW COLUMNS FROM {backtick(MYSQL_TABLE)}")
existing_cols = {row[0] for row in cursor.fetchall()}
new_cols = [c for c in columns if c not in existing_cols]
for col in new_cols:
    alter = f"ALTER TABLE {backtick(MYSQL_TABLE)} ADD COLUMN {backtick(col)} TEXT"
    cursor.execute(alter)
    print(f"Columna agregada: {col}")
if new_cols:
    cnx.commit()

# -------- UPSERT con INSERT ... ON DUPLICATE KEY UPDATE --------
# Construimos la cláusula ON DUPLICATE con todas las columnas (excepto cuit)
insert_cols = [c for c in columns]
update_cols = [c for c in columns if c != "cuit"]

cols_sql = ", ".join(backtick(c) for c in insert_cols)
placeholders = ", ".join(["%s"] * len(insert_cols))
update_assigns = ", ".join(f"{backtick(c)} = VALUES({backtick(c)})" for c in update_cols)

upsert_sql = (
    f"INSERT INTO {backtick(MYSQL_TABLE)} ({cols_sql}) VALUES ({placeholders}) "
    f"ON DUPLICATE KEY UPDATE {update_assigns}"
)

# Insertar por lotes
chunk_size = int(os.getenv("BULK_CHUNK_SIZE", "5000"))
total = len(df)
print(f"Subiendo {total} filas (chunk={chunk_size}) con UPSERT…")

rows = [tuple(df.loc[i, insert_cols]) for i in range(total)]
for start in range(0, total, chunk_size):
    end = min(start + chunk_size, total)
    chunk = rows[start:end]
    cursor.executemany(upsert_sql, chunk)
    cnx.commit()
    print(f"  ✔ Filas {start+1}-{end}/{total}")

# -------- Parche opcional (evitar hardcode en código) --------
if PATCH_CUIT and PATCH_DELEGACION:
    patch_sql = (
        f"UPDATE {backtick(MYSQL_TABLE)} "
        f"SET {backtick('zona (delegacion municipal)')} = %s "
        f"WHERE {backtick('cuit')} = %s "
        f"AND (TRIM({backtick('zona (delegacion municipal)')}) = '' "
        f"OR {backtick('zona (delegacion municipal)')} IS NULL)"
    )
    cursor.execute(patch_sql, (PATCH_DELEGACION, str(PATCH_CUIT)))
    cnx.commit()
    if cursor.rowcount > 0:
        print(f"✔ Parche aplicado a CUIT {PATCH_CUIT}")
    else:
        print(f"ℹ Parche no aplicado (sin cambios) para CUIT {PATCH_CUIT}")

# -------- Verificación liviana (opcional) --------
try:
    cursor.execute(
        f"SELECT COUNT(*) FROM {backtick(MYSQL_TABLE)}"
    )
    cnt = cursor.fetchone()[0]
    print(f"Total de filas en {MYSQL_TABLE}: {cnt}")
except Exception:
    pass

cursor.close()
cnx.close()
print("Carga/actualización completadas.")