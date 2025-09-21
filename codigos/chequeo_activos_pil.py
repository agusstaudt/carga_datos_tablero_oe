# chequeo_activos_pil.py

# ======================== Config & utilidades ========================

load_dotenv()

INPUTS_DIR = Path(os.getenv("INPUTS_DIR", "inputs"))
INPUTS_DIR.mkdir(parents=True, exist_ok=True)

BASE_CHEQUEO = INPUTS_DIR / "base_pil_chequeo_activos.csv"

def today_parts():
    hoy = datetime.today()
    yyyy_mm = hoy.strftime("%Y-%m")
    return hoy, yyyy_mm

def masked(s):
    s = str(s)
    return s[:2] + "…" + s[-2:] if len(s) > 4 else s

# ======================== Carga y preproceso ========================

# 1) Cargar base
df_empresas = pd.read_csv(BASE_CHEQUEO)
# Asegurar tipos
df_empresas["mes"] = pd.to_datetime(df_empresas["mes"], errors="coerce")

# 2) Mantener solo quienes siguen activos (mes + 12 >= primer día del mes actual)
hoy, yyyy_mm = today_parts()
fecha_corte = datetime(hoy.year, hoy.month, 1)
df_empresas["fecha de finalizacion"] = df_empresas["mes"] + pd.DateOffset(months=12)
df_empresas_filtrado = (
    df_empresas.loc[df_empresas["fecha de finalizacion"] >= fecha_corte]
    .reset_index(drop=True)
)

# ======================== Selenium: login y scraping ========================

PORTAL_CUIT = os.getenv("PORTALEMPLEO_CUIT")
PORTAL_PASS = os.getenv("PORTALEMPLEO_PASSWORD")
if not PORTAL_CUIT or not PORTAL_PASS:
    raise RuntimeError("Faltan PORTALEMPLEO_CUIT / PORTALEMPLEO_PASSWORD en .env")

def entrarPagina(driver: webdriver.Chrome):
    """Inicia sesión y navega hasta el formulario con input#cuil."""
    try:
        # Ir al sitio
        driver.get("https://gestionempleo.trabajo.gob.ar/")

        # Botón de acceso (si aparece)
        try:
            WebDriverWait(driver, 3).until(
                EC.element_to_be_clickable((By.XPATH, '//*[@id="headSite"]/div/a[1]/div[2]'))
            ).click()
        except TimeoutException:
            pass  # a veces no aparece

        # Posibles advertencias SSL (solo si las hubiera)
        try:
            WebDriverWait(driver, 2).until(
                EC.element_to_be_clickable((By.XPATH, '//*[@id="details-button"]'))
            ).click()
            WebDriverWait(driver, 2).until(
                EC.element_to_be_clickable((By.XPATH, '//*[@id="proceed-link"]'))
            ).click()
        except TimeoutException:
            pass

        # Login
        WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.XPATH, '//*[@id="content__login_Cuit"]'))
        ).send_keys(PORTAL_CUIT)
        WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.XPATH, '//*[@id="content__login_Password"]'))
        ).send_keys(PORTAL_PASS)
        WebDriverWait(driver, 10).until(
            EC.element_to_be_clickable((By.XPATH, '//*[@id="content__login_LoginButton"]'))
        ).click()

        # Navegar al formulario con input CUIL
        while True:
            # Menú “Consultas”
            WebDriverWait(driver, 10).until(
                EC.element_to_be_clickable((By.XPATH, '//*[@id="sf-menu-sitio"]/li[3]/a'))
            ).click()
            WebDriverWait(driver, 10).until(
                EC.element_to_be_clickable((By.XPATH, '//*[@id="sf-menu-sitio"]/li[3]/ul/li/a'))
            ).click()

            try:
                WebDriverWait(driver, 5).until(
                    EC.presence_of_element_located((By.XPATH, '//form[@id="ingreso"]//input[@id="cuil"]'))
                )
                print("Formulario encontrado ✅")
                break
            except TimeoutException:
                print("Formulario NO encontrado, reintentando…")
                driver.get('https://gestion.emple.gob.ar/#')

    except TimeoutException as e:
        raise RuntimeError(f"Timeout al iniciar sesión: {e}")

# Driver (podés activar headless con env HEADLESS=1)
options = webdriver.ChromeOptions()
if os.getenv("HEADLESS", "0") == "1":
    options.add_argument("--headless=new")
options.add_argument("--window-size=1280,900")
service = Service()
driver = webdriver.Chrome(service=service, options=options)

try:
    entrarPagina(driver)

    # --- Scraping por CUIL ---
    cuil_list = df_empresas_filtrado["cuil"].tolist()
    datos_totales = []       # filas correctas
    cuils_a_revisar = []     # CUIL con error
    titulos = None

    c_tot = len(cuil_list)
    for i, cuil in enumerate(cuil_list, start=1):
        print(f"Iteración {i}/{c_tot} – CUIL {masked(cuil)}")
        try:
            # Ingresar CUIL
            tb = WebDriverWait(driver, 10).until(
                EC.presence_of_element_located((By.XPATH, '//*[@id="cuil"]'))
            )
            tb.clear()
            time.sleep(0.3)
            tb.send_keys(str(cuil))

            # Buscar
            WebDriverWait(driver, 10).until(
                EC.element_to_be_clickable((By.XPATH, '//*[@id="ingreso"]/table/tbody/tr[11]/td/a[1]'))
            ).click()

            # Esperar la tabla con “Plan de …”
            try:
                tabla = WebDriverWait(driver, 5).until(
                    EC.presence_of_element_located((By.XPATH, '//tbody[tr/td/b[contains(text(), "Plan de")]]'))
                )

                if titulos is None:
                    columnas = tabla.find_elements(By.XPATH, './/tr[1]/td/b')
                    titulos = [c.get_attribute('innerText').replace("\n", " ").strip()
                               for c in columnas if c.text.strip()]
                    titulos.insert(0, "CUIL")

                primera_fila = tabla.find_elements(By.XPATH, './/tr[2]/td')
                datos = [celda.text.strip() for celda in primera_fila]
                datos = [d for d in datos if d]   # limpiar vacíos
                datos.insert(0, cuil)
                datos_totales.append(datos)

            except TimeoutException:
                # ¿Mensaje “no registra movimientos”?
                try:
                    driver.find_element(By.XPATH, '//font[b[contains(text(), "El Beneficiario no Registra movimientos")]]')
                    err = "no registra movimientos"
                    print(f"CUIL {masked(cuil)}: no registra movimientos.")
                except NoSuchElementException:
                    err = "otro error desconocido"
                    print(f"CUIL {masked(cuil)}: error desconocido.")
                cuils_a_revisar.append({"CUIL": cuil, "Tipo_Error": err})

            # Volver
            driver.back()

        except Exception as e:
            print(f"Error general con CUIL {masked(cuil)}: {e}")
            cuils_a_revisar.append({"CUIL": cuil, "Tipo_Error": "otro error desconocido"})
            try:
                driver.back()
            except Exception:
                pass

finally:
    driver.quit()

# ======================== Postprocesado ========================

# DataFrame final (si no hubo filas, evitar crash)
if datos_totales and titulos:
    df_final = pd.DataFrame(datos_totales, columns=titulos)
else:
    df_final = pd.DataFrame(columns=["CUIL", "Período Liquidado", "Concepto Liquidado"])  # mínimas

df_errores = pd.DataFrame(cuils_a_revisar)

# Filtrar por período liquidado (mes actual) y conceptos PIL
hoy, yyyy_mm = today_parts()
mes_act = yyyy_mm                # 'YYYY-MM'
mes_ant = (hoy - relativedelta(months=1)).strftime('%Y-%m')

# Ojo: acá las columnas todavía tienen mayúsculas/acentos
df_final_filtrado = df_final[
    (df_final.get('Período Liquidado', pd.Series(dtype=str)) == mes_act) &
    (df_final.get('Concepto Liquidado', pd.Series(dtype=str)).isin([
        'FOMENTAR - PIL',
        'PIL VOLVER AL TRABAJO',
        'PRESTACION PIL PRIVADO Resol. 625 - DESOCUPADOS'
    ]))
].copy()

# eliminar duplicados por CUIL
if 'CUIL' in df_final_filtrado.columns:
    df_final_filtrado = df_final_filtrado[~df_final_filtrado['CUIL'].duplicated()].reset_index(drop=True)

# Bajas = mes anterior con mismos conceptos
df_final_bajas = df_final[
    (df_final.get('Período Liquidado', pd.Series(dtype=str)) == mes_ant) &
    (df_final.get('Concepto Liquidado', pd.Series(dtype=str)).isin([
        'FOMENTAR - PIL',
        'PIL VOLVER AL TRABAJO',
        'PRESTACION PIL PRIVADO Resol. 625 - DESOCUPADOS'
    ]))
].copy().reset_index(drop=True)
df_final_bajas['mes'] = mes_act

# Exportar bajas
df_final_bajas.to_csv(INPUTS_DIR / f"inactivosPIL_{mes_act}.csv", index=False)

# ======================== Unión con df_empresas_filtrado ========================

# Normalizar nombres y tipos para merge
df_final_filtrado.columns = df_final_filtrado.columns.str.lower().str.strip()
df_empresas_filtrado = df_empresas_filtrado.copy()

# renombrar si viene como "código cuit"
if 'código cuit' in df_final_filtrado.columns and 'cuit' not in df_final_filtrado.columns:
    df_final_filtrado.rename(columns={'código cuit': 'cuit'}, inplace=True)

# Homogeneizar cuil/cuit como Int64 (permitiendo NaN)
for v in ['cuil', 'cuit']:
    if v in df_empresas_filtrado.columns:
        df_empresas_filtrado[v] = pd.to_numeric(df_empresas_filtrado[v], errors='coerce').astype('Int64')
    if v in df_final_filtrado.columns:
        df_final_filtrado[v] = pd.to_numeric(df_final_filtrado[v], errors='coerce').astype('Int64')

# Merge especial (conservar “right_only” si son del mes objetivo)
target = f"{mes_act}-01"
cols_on = [c for c in ['cuil', 'cuit'] if c in df_final_filtrado.columns and c in df_empresas_filtrado.columns]

tmp = df_final_filtrado.merge(
    df_empresas_filtrado,
    on=cols_on,
    how='outer',
    indicator=True
)

mask = (tmp['_merge'] != 'right_only') | (
    (tmp['_merge'] == 'right_only') & (tmp.get('mes').astype(str) == target)
)

df_final_filtrado = tmp.loc[mask].drop(columns=['_merge']).copy()

# Quitar filas sin duración (si no matcheó cuil/cuit no corresponde incluir)
if 'duración' in df_final_filtrado.columns:
    df_final_filtrado = df_final_filtrado[df_final_filtrado['duración'].notna()].copy()

# ======================== Exportes finales ========================

df_final_filtrado.to_csv(INPUTS_DIR / f"activosPIL_{mes_act}.csv", index=False)
df_errores.to_csv(INPUTS_DIR / f"erroresCUIL_PIL_{mes_act}.csv", index=False)

print("Listo ✔  Archivos generados:")
print(f" - {INPUTS_DIR / f'activosPIL_{mes_act}.csv'}")
print(f" - {INPUTS_DIR / f'inactivosPIL_{mes_act}.csv'}")
print(f" - {INPUTS_DIR / f'erroresCUIL_PIL_{mes_act}.csv'}")