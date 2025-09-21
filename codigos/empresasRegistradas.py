# procesar_empresas.py
# Selenium
try:
    from webdriver_manager.chrome import ChromeDriverManager
except ImportError:
    ChromeDriverManager = None  # opcional si usás Selenium Manager (Selenium 4.10+)

# --------- Cargar .env (no subir .env real) ----------
load_dotenv()

PORTAL_CUIT = os.getenv("PORTALEMPLEO_CUIT")
PORTAL_PASS = os.getenv("PORTALEMPLEO_PASSWORD")
INPUTS_DIR = Path(os.getenv("INPUTS_DIR", "inputs")).resolve()
INPUTS_DIR.mkdir(parents=True, exist_ok=True)

EMPRESAS_CSV = os.getenv("EMPRESAS_CSV", "Empresas Registradas.csv")
AFIP_MAP_CSV = os.getenv("AFIP_MAP_CSV", "Correspondencias AFIP.csv")

# Validaciones mínimas
if not PORTAL_CUIT or not PORTAL_PASS:
    print("Faltan PORTALEMPLEO_CUIT / PORTALEMPLEO_PASSWORD en .env", file=sys.stderr)
    sys.exit(1)

# --------- Helpers ----------
def leer_csv_relax(path: Path, sep=";", encoding="utf-8", **kwargs) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"No se encontró: {path}")
    return pd.read_csv(path, sep=sep, encoding=encoding, **kwargs)

def configurar_driver(download_dir: Path | None = None) -> webdriver.Chrome:
    options = webdriver.ChromeOptions()
    # Para headless en servidores:
    # options.add_argument("--headless=new")
    prefs = {
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "safebrowsing.enabled": True,
    }
    if download_dir:
        prefs["download.default_directory"] = str(download_dir)
    options.add_experimental_option("prefs", prefs)
    # detach = True solo en dev para que no cierre al final:
    # options.add_experimental_option("detach", True)

    if ChromeDriverManager:
        service = Service(ChromeDriverManager().install())
    else:
        service = Service()  # Selenium Manager
    return webdriver.Chrome(service=service, options=options)

def portal_login(driver: webdriver.Chrome, cuit: str, password: str):
    driver.get("https://oficinas.portalempleo.gob.ar/Home")
    wait = WebDriverWait(driver, 20)
    wait.until(EC.presence_of_element_located((By.ID, "content__login_Cuit"))).send_keys(cuit)
    driver.find_element(By.ID, "content__login_Password").send_keys(password, Keys.RETURN)
    # pequeña espera a que se autentique y renderice la home
    wait.until(EC.presence_of_element_located((By.TAG_NAME, "body")))

def navegar_a_empresas(driver: webdriver.Chrome):
    wait = WebDriverWait(driver, 20)
    # botón "Empresas" (sección /Empresa)
    wait.until(EC.element_to_be_clickable(
        (By.XPATH, "//a[contains(@class,'ut-grid') and contains(@href,'/Empresa')]")
    )).click()

def buscar_actividad_por_cuit(driver: webdriver.Chrome, cuit: str) -> str | None:
    wait = WebDriverWait(driver, 10)
    # caja de texto con id Q
    textbox = wait.until(EC.presence_of_element_located((By.XPATH, '//*[@id="Q"]')))
    textbox.clear()
    textbox.send_keys(str(cuit))

    # botón buscar
    wait.until(EC.element_to_be_clickable((By.CLASS_NAME, 'btn-primary'))).click()

    # elemento con "Actividad según AFIP: ..."
    try:
        elemento = wait.until(EC.presence_of_element_located(
            (By.XPATH, '//div[contains(text(), "Actividad según AFIP")]')
        ))
        texto = elemento.text or ""
        return texto.split(": ", 1)[-1].strip() or None
    except Exception:
        return None

def normalizar_columnas(df: pd.DataFrame) -> pd.DataFrame:
    df.columns = df.columns.str.lower().str.strip()
    return df

# --------- Main ----------
def main():
    # 1) Cargar empresas
    df_empresas = leer_csv_relax(INPUTS_DIR / EMPRESAS_CSV, sep=";")
    df_empresas = normalizar_columnas(df_empresas)

    # 2) Scraping actividades AFIP por CUIT (autenticado)
    driver = configurar_driver()
    try:
        portal_login(driver, PORTAL_CUIT, PORTAL_PASS)
        navegar_a_empresas(driver)

        df_rubros = pd.DataFrame(columns=["cuit", "actividad"])
        cuit_list = df_empresas["cuit"].astype(str).tolist()

        for i, cuit in enumerate(cuit_list, start=1):
            try:
                actividad = buscar_actividad_por_cuit(driver, cuit)
                df_rubros = pd.concat([df_rubros, pd.DataFrame({"cuit": [cuit], "actividad": [actividad]})],
                                      ignore_index=True)
                # pequeña pausa para no abusar del sitio (ajustá si hace falta)
                time.sleep(0.3)
                if i % 50 == 0:
                    print(f"[INFO] Procesados {i}/{len(cuit_list)} CUITs...")
            except Exception as e:
                print(f"[WARN] Error con CUIT {cuit}: {e}")
    finally:
        driver.quit()

    # 3) Normalizar / merge con dotación
    df_rubros["actividad"] = df_rubros["actividad"].astype(str).str.strip()
    df_rubros = df_rubros.merge(df_empresas[["cuit", "dotación"]], on="cuit", how="left")

    # 4) Mapear actividades AFIP → rubro
    df_afip = leer_csv_relax(INPUTS_DIR / AFIP_MAP_CSV, sep=",")
    df_afip = normalizar_columnas(df_afip)
    df_afip = df_afip.rename(columns={"desc_actividad_f883": "actividad"})
    df_afip = df_afip[["cod_actividad_f883", "actividad", "rubro", "rubro agrupado"]]
    df_afip["actividad"] = df_afip["actividad"].astype(str).str.strip().str.replace(r"\s{2,}", " ", regex=True)

    df_rubros = df_rubros.merge(df_afip, on="actividad", how="left")

    # 5) Export parcial
    out_rubros = INPUTS_DIR / "base_rubros.csv"
    df_rubros.to_csv(out_rubros, index=False, encoding="utf-8")
    print(f"[OK] Exportado rubros: {out_rubros}")

    # 6) Empresas atendidas: detectar nuevas y enriquecer
    emp_oe_path = INPUTS_DIR / "EMPRESAS (OE).csv"
    df_emp_oe = leer_csv_relax(emp_oe_path, sep=",")
    df_emp_oe = normalizar_columnas(df_emp_oe)

    df_nuevas = df_empresas.merge(df_emp_oe[["cuit", "rubro"]], on="cuit", how="left")
    df_nuevas = df_nuevas[df_nuevas["rubro"].isna()].drop(columns="rubro")

    # fechas
    df_emp_oe["fecha de incorporacion del dato"] = pd.to_datetime(
        df_emp_oe["fecha de incorporacion del dato"], format="%d/%m/%Y", errors="coerce"
    )
    df_emp_oe["fecha de incorporacion del dato"] = df_emp_oe["fecha de incorporacion del dato"].dt.strftime("%d/%m/%y")
    df_emp_oe["mes"] = pd.to_datetime(df_emp_oe["fecha de incorporacion del dato"], format="%d/%m/%y", errors="coerce").dt.strftime("%m/%y")

    now = datetime.now()
    df_nuevas["fecha de incorporacion del dato"] = now.strftime("%d/%m/%y")
    df_nuevas["mes"] = now.strftime("%m/%y")

    # rubro / rubro agrupado
    df_nuevas = df_nuevas.merge(df_rubros[["cuit", "rubro", "rubro agrupado"]], on="cuit", how="left")

    # tamaño por dotación
    bins = [-1, 5, 15, 80, float("inf")]
    labels = ["Micro", "Pequeña", "Mediana", "Grande"]
    df_nuevas["tamaño"] = pd.cut(df_nuevas["dotación"], bins=bins, labels=labels)

    # 7) Geocodificación de nuevas
    from pathlib import Path
    from codigos.direccion_empresas import procesar_direcciones

    df_empresas_atendidas_nuevas, df_direcciones_empresas_hist = procesar_direcciones(
        df_empresas_atendidas_nuevas=df_empresas_atendidas_nuevas,
        df_empresas_atendidas_hist=df_empresas_atendidas,
        inputs_dir=Path("inputs"),
        outputs_dir=Path("outputs"),
    )

    # Merge final con la base original:
    df_empresas_atendidas = df_empresas_atendidas.merge(
        df_direcciones_empresas_hist[["cuit", "geo", "dir", "zona (delegacion municipal)"]],
        on="cuit", how="left", suffixes=("", "_nueva")
    )
    for col in ["geo", "dir", "zona (delegacion municipal)"]:
        nueva = f"{col}_nueva"
        df_empresas_atendidas[col] = df_empresas_atendidas[nueva].combine_first(df_empresas_atendidas[col])
        df_empresas_atendidas.drop(columns=[nueva], inplace=True)
    # 8) Concatenar y exportar completo
    df_empresas_atendidas_completo = pd.concat([df_emp_oe, df_nuevas], ignore_index=True)
    out_emp = INPUTS_DIR / "empresas_atendidas.csv"
    df_empresas_atendidas_completo.to_csv(out_emp, index=False, encoding="utf-8")
    print(f"[OK] Exportado empresas atendidas: {out_emp}")

if __name__ == "__main__":
    main()