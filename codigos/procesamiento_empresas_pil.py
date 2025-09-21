# procesamiento_empresas_pil.py
load_dotenv()

INPUTS_DIR = Path(os.getenv("INPUTS_DIR", "inputs"))
F_AREA = INPUTS_DIR / os.getenv("AREA_EMPRESA_FILE", "Area empresa - PLANILLA PARA CARGAR PIL.csv")
F_PIL_OLD = INPUTS_DIR / os.getenv("PIL_OLD_FILE", "PIL.csv")
F_OUT_OLD = INPUTS_DIR / "base_pil_old.csv"
F_OUT_CHEQUEO = INPUTS_DIR / "base_pil_chequeo_activos.csv"

# --- Carga bases ---
df_pil_new = pd.read_csv(F_AREA, sep=",")
df_pil_new.columns = df_pil_new.columns.str.lower().str.strip()

# --- Primer mes automatizado configurable (default abril 2025) ---
PRIMER_MES_AUTOM = os.getenv("PRIMER_MES_AUTOM", "abril 2025").strip().lower()

# Ubicar fila de corte; si no existe, no cortar
idx = df_pil_new.index[df_pil_new["mes"].astype(str).str.lower().eq(PRIMER_MES_AUTOM)]
if len(idx):
    df_pil_new = df_pil_new.loc[df_pil_new.index >= idx[0]]

# Selección y renombres
df_pil_new = df_pil_new[[
    "nro. de proyecto","mes","carpeta n°","nombre de la empresa o propietario",
    "cuit","puesto solicitado","nombre de los postulantes","cuil","rubro"
]].copy()

# Si existiera la variante con salto de línea, normalizar a 'cuit'
if "cuit\n  (sin guiones)" in df_pil_new.columns:
    df_pil_new.rename(columns={"cuit\n  (sin guiones)":"cuit"}, inplace=True)

df_pil_new["duración"] = 12

# --- mes "abril 2025" -> Timestamp(2025-04-01) ---
MESES_ES = {'enero':1,'febrero':2,'marzo':3,'abril':4,'mayo':5,'junio':6,'julio':7,'agosto':8,
            'septiembre':9,'octubre':10,'noviembre':11,'diciembre':12}

def convertir_mes(m):
    if pd.isna(m): return pd.NaT
    try:
        s = str(m).strip().split()
        return pd.Timestamp(year=int(s[1]), month=MESES_ES[s[0].lower()], day=1)
    except Exception:
        return pd.NaT

df_pil_new["mes"] = df_pil_new["mes"].apply(convertir_mes)

# Variables nuevas
hoy = datetime.today()
mes_actual = pd.Timestamp(year=hoy.year, month=hoy.month, day=1)
df_pil_new["arranca"] = (df_pil_new["mes"] == mes_actual).map({True: "si", False: "no"})
df_pil_new["programa"] = "PIL"

# Filtro de nuevos postulantes (solo si mes actual y con nro proyecto distinto de "INSERCIÓN DIRECTA")
mask = (df_pil_new["mes"] != mes_actual) | (
    (df_pil_new["mes"] == mes_actual) &
    df_pil_new["nro. de proyecto"].notna() &
    ~df_pil_new["nro. de proyecto"].astype(str).str.strip().eq("INSERCIÓN DIRECTA")
)
df_pil_new = df_pil_new.loc[mask].copy()

# --- Histórico ---
df_pil_old = pd.read_csv(F_PIL_OLD, sep=",")
df_pil_old.columns = df_pil_old.columns.str.lower().str.strip()
df_pil_old["mes"] = pd.to_datetime(df_pil_old["mes"], format="mixed", dayfirst=True, errors="coerce")

corte = pd.Timestamp("2025-03-01")
df_pil_old = df_pil_old.loc[df_pil_old["mes"] <= corte].copy()

# Renombres (confirma que 'cuil' es persona y 'cuit' empresa)
if "cuit" in df_pil_old.columns and "cuil" not in df_pil_old.columns:
    df_pil_old.rename(columns={"cuit": "cuil"}, inplace=True)
if "cuit\n (sin guiones)" in df_pil_old.columns:
    df_pil_old.rename(columns={"cuit\n (sin guiones)":"cuit"}, inplace=True)

df_pil_old["duración"] = 12
if "arranca" in df_pil_old.columns:
    df_pil_old["arranca"] = df_pil_old["arranca"].astype(str).str.lower()
    df_pil_old = df_pil_old.loc[df_pil_old["arranca"] == "si"].copy()
    df_pil_old["arranca"] = "no"  # porque no arrancan ahora

df_pil_old.to_csv(F_OUT_OLD, index=False)

# Unión y salida para chequeo
df_pil = pd.concat([df_pil_old, df_pil_new], axis=0, ignore_index=True)
df_pil.to_csv(F_OUT_CHEQUEO, index=False)