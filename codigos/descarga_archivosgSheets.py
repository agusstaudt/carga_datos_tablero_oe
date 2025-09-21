# descarga_gdrive_sheets_seguro.py
import os
import json
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

# --- Google APIs ---
# Si usás PyDrive para buscar/descargar en Drive:
from pydrive.auth import GoogleAuth
from pydrive.drive import GoogleDrive

# Si usás gspread para leer Sheets:
import gspread
from google.oauth2.service_account import Credentials as SA_Credentials
from google.auth.transport.requests import Request

load_dotenv()  # NUNCA subas .env real

# ---------------- Configuración ----------------
# Directorio base de trabajo (por defecto ./inputs)
BASE_DIR = Path(os.getenv("BASE_DIR", ".")).resolve()
INPUTS_DIR = (BASE_DIR / os.getenv("INPUTS_DIR", "inputs")).resolve()
INPUTS_DIR.mkdir(parents=True, exist_ok=True)

# --- Modo de autenticación ---
# Opción A: OAuth de usuario (PyDrive) con token JSON (ruta por env, fuera del repo)
OAUTH_TOKEN_PATH = os.getenv("GOOGLE_OAUTH_TOKEN_PATH")  # e.g. /secure/my_credentials.json

# Opción B: Service Account (recomendado para jobs sin interacción)
#   1) Ruta a JSON (fuera del repo): GOOGLE_APPLICATION_CREDENTIALS=/secure/sa.json
#   2) O BIEN variable con el JSON entero: GOOGLE_SERVICE_ACCOUNT_JSON='{"type":"service_account",...}'
SA_PATH = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
SA_JSON_INLINE = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")  # opcional

# ---------------- Autenticación DRIVE (PyDrive) ----------------
def get_drive_client():
    """
    Devuelve un cliente de PyDrive usando OAuth de usuario.
    Token/cfg vienen desde un JSON externo (no versionado).
    """
    if not OAUTH_TOKEN_PATH or not Path(OAUTH_TOKEN_PATH).exists():
        raise RuntimeError(
            "Falta GOOGLE_OAUTH_TOKEN_PATH o el archivo no existe. "
            "El token OAuth debe estar fuera del repo."
        )
    with open(OAUTH_TOKEN_PATH, "r", encoding="utf-8") as fh:
        token_data = json.load(fh)

    # Reconstruimos credenciales OAuth2 con google-auth
    from google.oauth2.credentials import Credentials
    creds = Credentials(
        token=token_data.get("access_token"),
        refresh_token=token_data.get("refresh_token"),
        token_uri=token_data.get("token_uri"),
        client_id=token_data.get("client_id"),
        client_secret=token_data.get("client_secret"),
        scopes=token_data.get("scopes", ["https://www.googleapis.com/auth/drive.readonly"])
    )
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        token_data["access_token"] = creds.token
        token_data["token_expiry"] = creds.expiry.isoformat()
        with open(OAUTH_TOKEN_PATH, "w", encoding="utf-8") as out:
            json.dump(token_data, out)

    # PyDrive usa GoogleAuth; le inyectamos creds “a mano”
    gauth = GoogleAuth()
    gauth.credentials = creds  # reutilizamos las creds refrescadas
    return GoogleDrive(gauth)

# ---------------- Autenticación SHEETS (gspread) ----------------
def get_gspread_client():
    """
    Preferimos Service Account para jobs automáticos.
    Se obtiene de:
      - GOOGLE_SERVICE_ACCOUNT_JSON (inline), o
      - GOOGLE_APPLICATION_CREDENTIALS (ruta a JSON).
    """
    scopes = ["https://www.googleapis.com/auth/spreadsheets.readonly",
              "https://www.googleapis.com/auth/drive.readonly"]
    if SA_JSON_INLINE:
        info = json.loads(SA_JSON_INLINE)
        creds = SA_Credentials.from_service_account_info(info, scopes=scopes)
    elif SA_PATH and Path(SA_PATH).exists():
        creds = SA_Credentials.from_service_account_file(SA_PATH, scopes=scopes)
    else:
        raise RuntimeError(
            "Falta Service Account: define GOOGLE_SERVICE_ACCOUNT_JSON (inline) "
            "o GOOGLE_APPLICATION_CREDENTIALS (ruta fuera del repo)."
        )
    return gspread.authorize(creds)

# ---------------- Descarga desde DRIVE por nombre ----------------
def descargar_csvs_desde_drive_por_nombre(nombres):
    drive = get_drive_client()
    for file_name in nombres:
        # Nota: el “title = …” es de PyDrive v1. Para Drive API v3 sería name='…'
        query = f"title = '{file_name}' and trashed = false"
        file_list = drive.ListFile({'q': query}).GetList()
        if not file_list:
            print(f"⚠️  No se encontró: {file_name}")
            continue

        file = file_list[0]
        file_id = file["id"]
        # Si es Google Sheet, podés exportar CSV; si es CSV/Excel, usa GetContentFile directo
        # PyDrive se encarga del mimetype:
        out_path = INPUTS_DIR / f"{file_name}.csv"
        file.GetContentFile(str(out_path), mimetype="text/csv")
        print(f"✅ Descargado: {out_path}")

# ---------------- Descarga de hojas específicas (gspread) ----------------
def descargar_worksheet(sheet_id: str, sheet_name: str, out_name: str):
    gc = get_gspread_client()
    ss = gc.open_by_key(sheet_id)
    ws = ss.worksheet(sheet_name)
    data = ws.get_all_records()
    df = pd.DataFrame(data)
    out_path = INPUTS_DIR / f"{out_name}.csv"
    df.to_csv(out_path, index=False, encoding="utf-8")
    print(f"✅ Descargado: {out_path}")

# ---------------- MAIN ----------------
if __name__ == "__main__":
    # Lista de nombres a descargar vía Drive (PyDrive)
    FILE_NAMES = [
        "Oficina de Empleo - Formulario de Atención al Público",
        "AREA EMPRESA",
        "Registro Entrenamiento y PIL",
        "BASE COMPLETA HABILITACIONES",
        "EMPRESAS (OE)",
    ]
    try:
        descargar_csvs_desde_drive_por_nombre(FILE_NAMES)
    except Exception as e:
        print("⚠️ Error al descargar por Drive:", e)

    # Descargas de worksheets específicas (gspread + SA)
    # Estas IDs y nombres deben venir por ENV (no hardcodear en código público)
    # Ejemplo:
    SHEET_1_ID = os.getenv("SHEET_PIL_ID")               # "1jGa0g3ly0...."
    SHEET_1_TAB = os.getenv("SHEET_PIL_TAB", "PIL")      # "PIL"
    SHEET_1_OUT = os.getenv("SHEET_PIL_OUT", "PIL")      # nombre de archivo de salida

    SHEET_2_ID = os.getenv("SHEET_PLANILLA_ID")          # "1AqryxCNGC..."
    SHEET_2_TAB = os.getenv("SHEET_PLANILLA_TAB", "PLANILLA PARA CARGAR PIL")
    SHEET_2_OUT = os.getenv("SHEET_PLANILLA_OUT", "Area empresa - PLANILLA PARA CARGAR PIL")

    if SHEET_1_ID:
        descargar_worksheet(SHEET_1_ID, SHEET_1_TAB, SHEET_1_OUT)
    if SHEET_2_ID:
        descargar_worksheet(SHEET_2_ID, SHEET_2_TAB, SHEET_2_OUT)