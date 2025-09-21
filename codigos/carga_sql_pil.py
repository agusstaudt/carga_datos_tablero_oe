# cargar_pil_sql.py
load_dotenv()

# ====================== Config ======================
INPUTS_DIR = Path(os.getenv("INPUTS_DIR", "inputs"))
INPUTS_DIR.mkdir(parents=True, exist_ok=True)

# Si querés forzar un mes concreto (YYYY-MM), setear TARGET_YYYY_MM; si no, usa mes actual
TARGET_YYYY_MM = os.getenv("TARGET_YYYY_MM", "").strip()
if TARGET_YYYY_MM:
    try:
        fecha_base = datetime.strptime(TARGET_YYYY_MM, "%Y-%m")
    except ValueError:
        raise ValueError("TARGET_YYYY_MM debe ser YYYY-MM")
else:
    fecha_base = datetime.today()

FECHA_STR = fecha_base.strftime("%Y-%m")
FECHA_TS = pd.Timestamp(year=fecha_base.year, month=fecha_base.month, day=1)

# MySQL
MYSQL_HOST = os.getenv("MYSQL_HOST")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("MYSQL_USER")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD")
MYSQL_DB = os.getenv("MYSQL_DB", "datos_oe")
MYSQL_SSL_CA = os.getenv("MYSQL_SSL_CA")  # ruta a CA .pem si aplica (opcional)

missing = [k for k, v in {
    "MYSQL_HOST": MYSQL_HOST,
    "MYSQL_USER": MYSQL_USER,
    "MYSQL_PASSWORD": MYSQL_PASSWORD,
}.items() if not v]
if missing:
    print(f"Faltan variables de entorno: {', '.join(missing)}", file=sys.stderr)
    sys.exit(1)

# Archivos
F_ACTIVOS   = INPUTS_DIR / f"base_final_activos_pil_sql_{FECHA_STR}.csv"
F_BAJAS     = INPUTS_DIR / f"inactivosPIL_{FECHA_STR}.csv"

if not F_ACTIVOS.exists():
    raise FileNotFoundError(f"No se encontró {F_ACTIVOS}")
if not F_BAJAS.exists():
    raise FileNotFoundError(f"No se encontró {F_BAJAS}")

# ====================== Utilidades ======================
def backtick(name: str) -> str:
    return f"`{name.replace('`', '``')}`"

def connect(db: str | None = MYSQL_DB):
    kwargs = dict(
        host=MYSQL_HOST,
        user=MYSQL_USER,
        password=MYSQL_PASSWORD,
        port=MYSQL_PORT,
        client_flag=CLIENT.MULTI_STATEMENTS,
    )
    if db:
        kwargs["database"] = db
    if MYSQL_SSL_CA:
        kwargs["ssl"] = {"ca": MYSQL_SSL_CA}
    return pymysql.connect(**kwargs)

def normalize_cuit_like_series(s: pd.Series) -> pd.Series:
    # Mantener como texto, quitar espacios, y forzar solo dígitos si es posible
    s = s.astype("string").str.strip()
    # Si vienen floats/NaN, to_numeric coerciona y luego formateamos sin decimales
    tmp = pd.to_numeric(s, errors="coerce")
    out = s.copy()
    mask_num = tmp.notna()
    out.loc[mask_num] = tmp.loc[mask_num].astype("Int64").astype("string")
    return out

def ensure_table_and_schema(cnx, table: str, df_cols: list[str], has_mes_date=True, keys=("cuit","cuil","mes")):
    cur = cnx.cursor()
    # Crear tabla si no existe (cuit/cuil/mes con tipos, resto TEXT)
    cols_sql = []
    for c in df_cols:
        if c == "cuit":
            cols_sql.append(f"{backtick(c)} VARCHAR(20)")
        elif c == "cuil":
            cols_sql.append(f"{backtick(c)} VARCHAR(20)")
        elif c == "mes" and has_mes_date:
            cols_sql.append(f"{backtick(c)} DATE")
        else:
            cols_sql.append(f"{backtick(c)} TEXT")

    create_sql = (
        f"CREATE TABLE IF NOT EXISTS {backtick(table)} ("
        + ", ".join(cols_sql)
        + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    )
    cur.execute(create_sql)
    cnx.commit()

    # Agregar columnas faltantes (como TEXT por defecto, excepto mes si definimos DATE)
    cur.execute(f"SHOW COLUMNS FROM {backtick(table)}")
    existing = {row[0]: row[1] for row in cur.fetchall()}
    for c in df_cols:
        if c not in existing:
            col_def = "DATE" if (c == "mes" and has_mes_date) else "TEXT"
            cur.execute(f"ALTER TABLE {backtick(table)} ADD COLUMN {backtick(c)} {col_def}")
            print(f"Columna agregada: {c}")
            cnx.commit()

    # Índice único (cuit,cuil,mes)
    idx_name = "uniq_cuit_cuil_mes"
    cur.execute(f"SHOW INDEX FROM {backtick(table)} WHERE Key_name = %s", (idx_name,))
    if cur.fetchone() is None:
        cur.execute(
            f"ALTER TABLE {backtick(table)} "
            f"ADD UNIQUE KEY {backtick(idx_name)} ({backtick(keys[0])}, {backtick(keys[1])}, {backtick(keys[2])})"
        )
        cnx.commit()

    cur.close()

def upsert_dataframe(cnx, table: str, df: pd.DataFrame, unique_keys=("cuit","cuil","mes")):
    cur = cnx.cursor()
    cols = list(df.columns)
    cols_sql = ", ".join(backtick(c) for c in cols)
    placeholders = ", ".join(["%s"] * len(cols))
    # ON DUPLICATE: actualizar todo excepto las keys
    upd_cols = [c for c in cols if c not in unique_keys]
    upd_assign = ", ".join(f"{backtick(c)} = VALUES({backtick(c)})" for c in upd_cols) or "cuit=cuit"  # no-op

    sql = (
        f"INSERT INTO {backtick(table)} ({cols_sql}) VALUES ({placeholders}) "
        f"ON DUPLICATE KEY UPDATE {upd_assign}"
    )

    data = [tuple(df.loc[i, cols]) for i in range(len(df))]
    if not data:
        cur.close()
        return

    chunk = int(os.getenv("BULK_CHUNK_SIZE", "5000"))
    for start in range(0, len(data), chunk):
        cur.executemany(sql, data[start:start+chunk])
        cnx.commit()
        print(f"UPSERT {table}: filas {start+1}-{min(start+chunk, len(data))}/{len(data)}")
    cur.close()

# ====================== Carga ACTIVOS ======================
df = pd.read_csv(F_ACTIVOS)

# Ordenar por mes (si existe)
if "mes" in df.columns:
    # intentar a datetime y de vuelta a str ISO-8601 YYYY-MM-01
    dmes = pd.to_datetime(df["mes"], errors="coerce")
    df["mes"] = dmes.dt.to_period("M").dt.to_timestamp().dt.strftime("%Y-%m-%d")

# Eliminar duplicados (cuit,cuil) conservando el último (el más nuevo tras ordenar)
if set(["cuit","cuil"]).issubset(df.columns):
    df = df.sort_values(by=["mes"] if "mes" in df.columns else df.columns[0])
    df = df.loc[~df[["cuit","cuil"]].duplicated(keep="last")].reset_index(drop=True)

# Normalizaciones de claves
if "cuit" in df.columns: df["cuit"] = normalize_cuit_like_series(df["cuit"])
if "cuil" in df.columns: df["cuil"] = normalize_cuit_like_series(df["cuil"])

# Asegurar columnas mínimas
for req in ["cuit","cuil","mes"]:
    if req not in df.columns:
        raise ValueError(f"Falta la columna requerida '{req}' en {F_ACTIVOS}")

# Relleno suave (evitar NaN en TEXT)
df = df.fillna("")

# Conexión y esquema
cnx = connect()
ensure_table_and_schema(cnx, "base_pil", list(df.columns), has_mes_date=True, keys=("cuit","cuil","mes"))
upsert_dataframe(cnx, "base_pil", df, unique_keys=("cuit","cuil","mes"))
cnx.close()

# ====================== Carga INACTIVOS (bajas) ======================
df_bajas = pd.read_csv(F_BAJAS)
df_bajas.columns = df_bajas.columns.str.lower().str.strip()
if "código cuit" in df_bajas.columns and "cuit" not in df_bajas.columns:
    df_bajas.rename(columns={"código cuit": "cuit"}, inplace=True)

# Normalizar claves
if "cuit" in df_bajas.columns: df_bajas["cuit"] = normalize_cuit_like_series(df_bajas["cuit"])
if "cuil" in df_bajas.columns: df_bajas["cuil"] = normalize_cuit_like_series(df_bajas["cuil"])

# Asegurar 'mes' como YYYY-MM-01 string (si existe)
if "mes" in df_bajas.columns:
    dmes_b = pd.to_datetime(df_bajas["mes"], errors="coerce")
    df_bajas["mes"] = dmes_b.dt.to_period("M").dt.to_timestamp().dt.strftime("%Y-%m-%d")

# Claves mínimas
for req in ["cuit","cuil","mes"]:
    if req not in df_bajas.columns:
        raise ValueError(f"Falta la columna requerida '{req}' en {F_BAJAS}")

df_bajas = df_bajas.fillna("")

cnx = connect()
ensure_table_and_schema(cnx, "base_pil_bajas", list(df_bajas.columns), has_mes_date=True, keys=("cuit","cuil","mes"))
upsert_dataframe(cnx, "base_pil_bajas", df_bajas, unique_keys=("cuit","cuil","mes"))
cnx.close()

print("✔ Carga completada para activos y bajas PIL.")
