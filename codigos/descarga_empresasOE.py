###### Script para descarga de archivos esenciales desde el portal empleo
try:
    import keyring  # opcional
except ImportError:
    keyring = None

# --------- Credenciales seguras ----------
CUIT = os.getenv("PORTALEMPLEO_CUIT")
PASSWORD = os.getenv("PORTALEMPLEO_PASSWORD")

# Intentar cargar de keyring si no hay env (opcional)
if not CUIT and keyring:
    CUIT = keyring.get_password("portal_empleo", "CUIT")
if not PASSWORD and keyring:
    PASSWORD = keyring.get_password("portal_empleo", "PASSWORD")

# Último fallback: prompt interactivo (no se guarda)
if not CUIT:
    CUIT = input("CUIT: ").strip()
if not PASSWORD:
    PASSWORD = getpass("Contraseña: ").strip()

if not CUIT or not PASSWORD:
    print("Faltan credenciales. Configure PORTALEMPLEO_CUIT y PORTALEMPLEO_PASSWORD.", file=sys.stderr)
    sys.exit(1)

# --------- Descargas configurables ----------
download_dir = Path(os.getenv("DOWNLOAD_DIR", "downloads")).resolve()
download_dir.mkdir(parents=True, exist_ok=True)

# --------- Configurar Chrome ----------
service = Service()  # Selenium Manager resolverá el driver
options = webdriver.ChromeOptions()
prefs = {
    "download.default_directory": str(download_dir),
    "download.prompt_for_download": False,
    "download.directory_upgrade": True,
    "safebrowsing.enabled": True
}
options.add_experimental_option("prefs", prefs)
# Opcional: headless
# options.add_argument("--headless=new")

driver = webdriver.Chrome(service=service, options=options)
wait = WebDriverWait(driver, 20)

try:
    driver.get("https://oficinas.portalempleo.gob.ar/Home")

    # Login
    wait.until(EC.presence_of_element_located((By.ID, "content__login_Cuit"))).send_keys(CUIT)
    driver.find_element(By.ID, "content__login_Password").send_keys(PASSWORD, Keys.RETURN)

    # Gestión de la Oficina
    wait.until(EC.element_to_be_clickable(
        (By.XPATH, "//a[contains(@class,'ut-grid') and contains(@href,'/Estadisticas')]"))
    ).click()

    # Empresas registradas
    wait.until(EC.element_to_be_clickable(
        (By.XPATH, "//a[contains(@href,'/Estadisticas/Empresas')]"))
    ).click()
    wait.until(EC.element_to_be_clickable((By.ID, "descargarEmpresas"))).click()

    # Personas registradas
    driver.back()
    wait.until(EC.element_to_be_clickable(
        (By.XPATH, "//a[contains(@href,'/Estadisticas/Personas')]"))
    ).click()
    wait.until(EC.element_to_be_clickable((By.ID, "descargarPersonas"))).click()

    # Proyectos EPT
    driver.back()
    wait.until(EC.element_to_be_clickable(
        (By.XPATH, "//a[contains(@href,'/Estadisticas/Programa/EPT')]"))
    ).click()
    wait.until(EC.element_to_be_clickable((By.ID, "descargarProyectos"))).click()

finally:
    driver.quit()

# --------- Mover archivos descargados a inputs/ (si querés mantener tu flujo) ----------
inputs_dir = Path("inputs").resolve()
inputs_dir.mkdir(parents=True, exist_ok=True)

destinos = {
    "Personas registradas.csv": inputs_dir / "Personas registradas.csv",
    "Empresas Registradas.csv": inputs_dir / "Empresas Registradas.csv",
    "Proyectos EPT generados.csv": inputs_dir / "Proyectos EPT generados.csv",
}

for nombre, destino in destinos.items():
    origen = download_dir / nombre
    if origen.exists():
        shutil.move(str(origen), str(destino))
        print(f"Movido: {nombre} -> {destino}")
    else:
        print(f"No encontrado: {nombre}")