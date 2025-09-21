'''
Ya con los chequeos realizados de personas activas en el mes, unimos a la base original con los años anteriores.
Pero primero, unimos base de personas registradas y empresas para obtener más info del entrenado 

'''

# unir_activos_pil.py
load_dotenv()

# --------------------- Config ---------------------
INPUTS_DIR = Path(os.getenv("INPUTS_DIR", "inputs"))
INPUTS_DIR.mkdir(parents=True, exist_ok=True)

RUN_OLD = os.getenv("RUN_OLD", "false").strip().lower() in {"1", "true", "yes", "si"}
TARGET_YYYY_MM = os.getenv("TARGET_YYYY_MM", "").strip()

if TARGET_YYYY_MM:
    try:
        fecha_base = datetime.strptime(TARGET_YYYY_MM, "%Y-%m")
    except ValueError:
        raise ValueError("TARGET_YYYY_MM debe tener formato YYYY-MM (ej: 2025-09)")
else:
    fecha_base = datetime.now()

fecha_str = fecha_base.strftime("%Y-%m")   # para nombres de archivos
mes_ts = pd.Timestamp(year=fecha_base.year, month=fecha_base.month, day=1)

# --------------------- Entradas ---------------------
F_PERSONAS   = INPUTS_DIR / "Personas registradas.csv"
F_ACTIVOS    = INPUTS_DIR / f"activosPIL_{fecha_str}.csv"
F_RUBROS     = INPUTS_DIR / "base_rubros.csv"
F_OLD        = INPUTS_DIR / "base_pil_old.csv"
F_OUT        = INPUTS_DIR / f"base_final_activos_pil_sql_{fecha_str}.csv"

# --------------------- Helpers ---------------------
def cols_lower_strip(df: pd.DataFrame) -> pd.DataFrame:
    df.columns = df.columns.str.lower().str.strip()
    return df

def safe_drop(df: pd.DataFrame, cols) -> pd.DataFrame:
    cols_exist = [c for c in cols if c in df.columns]
    if cols_exist:
        return df.drop(columns=cols_exist)
    return df

def ensure_int64(df: pd.DataFrame, col: str):
    if col in df.columns:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("Int64")

# --------------------- Carga de bases ---------------------
if not F_PERSONAS.exists():
    raise FileNotFoundError(f"No se encontró {F_PERSONAS}")
if not F_ACTIVOS.exists():
    raise FileNotFoundError(f"No se encontró {F_ACTIVOS}")
if not F_RUBROS.exists():
    raise FileNotFoundError(f"No se encontró {F_RUBROS}")

df_personas = pd.read_csv(F_PERSONAS, sep=";")
df_activos  = pd.read_csv(F_ACTIVOS)
df_rubros   = pd.read_csv(F_RUBROS)

df_personas = cols_lower_strip(df_personas)
df_activos  = cols_lower_strip(df_activos)
df_rubros   = cols_lower_strip(df_rubros)

# --------------------- Unión activos + personas ---------------------
# Asegurar llave 'cuil' numérica (permitiendo vacíos)
ensure_int64(df_personas, "cuil")
ensure_int64(df_activos,  "cuil")

df_activos = df_activos.merge(df_personas, on="cuil", how="left", suffixes=("", "_pers"))

# Inferir sexo si falta y el CUIL comienza por 20/27
if "sexo" in df_activos.columns:
    mask_na = df_activos["sexo"].isna()
    cuil_str = df_activos["cuil"].astype("string")
    df_activos.loc[mask_na & cuil_str.str.startswith("20", na=False), "sexo"] = "M"
    df_activos.loc[mask_na & cuil_str.str.startswith("27", na=False), "sexo"] = "F"
    # Normalizamos a una sola columna de género llamada 'f/m' como en tu flujo
    df_activos.rename(columns={"sexo": "f/m"}, inplace=True)
elif "f/m" not in df_activos.columns and "sexo" in df_personas.columns:
    # Fallback si no vino en activos pero sí en personas
    df_activos.rename(columns={"sexo": "f/m"}, inplace=True)

# Asegurar que 'arranca' esté en minúsculas si existe
if "arranca" in df_activos.columns:
    df_activos["arranca"] = df_activos["arranca"].astype(str).str.lower()

# --------------------- Unión con rubros (por cuit) ---------------------
# Normalizar CUIT
ensure_int64(df_activos, "cuit")
ensure_int64(df_rubros,  "cuit")

df_activos = df_activos.merge(df_rubros, on="cuit", how="left", suffixes=("_act", "_rub"))

# Completar rubro
if "rubro_rub" in df_activos.columns and "rubro_act" in df_activos.columns:
    df_activos["rubro"] = df_activos["rubro_rub"].combine_first(df_activos["rubro_act"])
elif "rubro" not in df_activos.columns:
    # si sólo llegó uno de los dos, dejar el existente
    pass

# Elegir columnas “_x/_y” coherentes
rename_map = {}
for par in [("edad", "_act"), ("estado", "_act"), ("programa", "_rub")]:
    base, pref = par
    col_pref = base + pref
    if col_pref in df_activos.columns:
        rename_map[col_pref] = base

df_activos.rename(columns=rename_map, inplace=True)

# Limpiar columnas duplicadas si quedaron
df_activos = safe_drop(df_activos, ["programa_act", "programa_x", "programa_y",
                                    "estado_rub", "estado_x", "estado_y",
                                    "rubro_act", "rubro_rub", "edad_rub", "edad_x", "edad_y"])

# --------------------- Mes actual para todos ---------------------
df_activos["mes"] = mes_ts

# --------------------- Homogeneización de variables ---------------------
# Drop si existen (evitamos error si no están)
df_activos = safe_drop(df_activos, [
    "f/m",  # la vamos a re-crear arriba con 'sexo' -> 'f/m' si aplica; si ya existe, la dejamos
    "nro. de proyecto",
    "monto a cargo del programa",
    "maximo nivel educativo"
])

# algunos archivos traen nombres alternativos:
rename_candidates = {}
if "importe" in df_activos.columns:
    rename_candidates["importe"] = "monto a cargo del programa"
if "maximoniveleducativo" in df_activos.columns:
    rename_candidates["maximoniveleducativo"] = "maximo nivel educativo"
# si re-creamos 'f/m' desde 'sexo' más arriba, ya se renombró; si no existía, no pasa nada.

df_activos.rename(columns=rename_candidates, inplace=True)

# Nomenclador AFIP a Int64 si existe
ensure_int64(df_activos, "cod_actividad_f883")

# --------------------- Rango de edad ---------------------
if "edad" in df_activos.columns:
    condiciones = [
        (df_activos["edad"] >= 18) & (df_activos["edad"] <= 25),
        (df_activos["edad"] >= 26) & (df_activos["edad"] <= 35),
        (df_activos["edad"] >= 36) & (df_activos["edad"] <= 45),
        (df_activos["edad"] >= 46),
    ]
    valores = ["18-25", "26-35", "36-45", "46 o más"]
    df_activos["rango de edad"] = np.select(condiciones, valores, default="S/D")

# --------------------- Tamaño empresa ---------------------
# Si no existe la columna, la creamos vacía para poder completar
if "tamaño empresa" not in df_activos.columns:
    df_activos["tamaño empresa"] = pd.Series(dtype="string")

if "dotación" in df_activos.columns:
    conds = [
        (df_activos["dotación"] >= 0) & (df_activos["dotación"] <= 5)   & df_activos["dotación"].notna(),
        (df_activos["dotación"] >= 6) & (df_activos["dotación"] <= 15)  & df_activos["dotación"].notna(),
        (df_activos["dotación"] >= 16)& (df_activos["dotación"] <= 80)  & df_activos["dotación"].notna(),
        (df_activos["dotación"] > 80) & df_activos["dotación"].notna(),
    ]
    tamanios = np.select(conds, ["micro", "pequeña", "mediana", "grande"], default=None)
    mask_nan = df_activos["tamaño empresa"].isna() | (df_activos["tamaño empresa"] == "")
    df_activos.loc[mask_nan, "tamaño empresa"] = pd.Series(tamanios)[mask_nan].astype("string")

# --------------------- Concatenar histórico (opcional) ---------------------
if RUN_OLD and F_OLD.exists():
    df_activos_historico = pd.read_csv(F_OLD)
    df_activos_historico = cols_lower_strip(df_activos_historico)
    # Alinear tipos de llaves si existen
    ensure_int64(df_activos_historico, "cuil")
    ensure_int64(df_activos_historico, "cuit")
    # Normalizar tamaño empresa
    if "tamaño empresa" in df_activos_historico.columns:
        df_activos_historico["tamaño empresa"] = df_activos_historico["tamaño empresa"].astype(str).str.lower()
    # Concatenar
    df_activos = pd.concat([df_activos_historico, df_activos], axis=0, ignore_index=True)

# --------------------- Renombres (SQL-friendly) ---------------------
# Limitar nombre de columna larguísima (<= 64 chars para MySQL).
long_col = "situación de los postulantes (todos los ingresantes al pil te sumo deben tener terminalidad educativa completa) - pil comun terminalidad educativa incompleta"
if long_col in df_activos.columns:
    df_activos.rename(columns={long_col: "situación de los postulantes"}, inplace=True)

# "\ufeffnombre" -> "nombre"
if "\ufeffnombre" in df_activos.columns:
    df_activos.rename(columns={"\ufeffnombre": "nombre"}, inplace=True)

# --------------------- Fecha / Mes a periodo ---------------------
if "mes" in df_activos.columns:
    df_activos["mes"] = pd.to_datetime(df_activos["mes"], errors="coerce")
    df_activos["mes"] = df_activos["mes"].dt.to_period("M").dt.to_timestamp()

# --------------------- Exportar ---------------------
df_activos.to_csv(F_OUT, index=False)
print(f"✔ Exportado: {F_OUT}")