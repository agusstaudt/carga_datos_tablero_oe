# codigos/direccion_empresas.py
load_dotenv()

# ------------------ Utilidades ------------------
def extraer_direccion(sucursal: str) -> str:
    if not isinstance(sucursal, str):
        return ""
    sin_prefijo = sucursal.replace("MISIONES - POSADAS - ", "")
    partes = [p.strip() for p in sin_prefijo.split("-")]
    if len(partes) == 1:
        return partes[0]
    elif len(partes) == 2:
        return " ".join(partes)
    else:
        return f"{partes[0]} {partes[-1]}"

def geo_a_punto(geo: str) -> Optional[Point]:
    if isinstance(geo, str) and "," in geo:
        lat, lon = map(float, geo.split(","))
        return Point(lon, lat)  # (lon, lat)
    return None

# ------------------ Geocoding ------------------
GOOGLE_API_KEY = os.getenv("MAPS_API_KEY")  # opcional; si no hay, usamos Nominatim
NOMINATIM_URL = os.getenv("NOMINATIM_URL", "https://nominatim.openstreetmap.org/search")
USER_AGENT = os.getenv("GEOCODE_USER_AGENT", "Posadas-OGD-Geocoder/1.0 (contacto@example.com)")
GEOCODE_DELAY = float(os.getenv("GEOCODE_DELAY_SEC", "1.0"))

def _geocode_google(address: str) -> Tuple[Optional[float], Optional[float]]:
    base_url = "https://maps.googleapis.com/maps/api/geocode/json"
    r = requests.get(base_url, params={"address": address, "key": GOOGLE_API_KEY, "region": "ar"}, timeout=20)
    r.raise_for_status()
    data = r.json()
    if data.get("status") != "OK" or not data.get("results"):
        return None, None
    loc = data["results"][0]["geometry"]["location"]
    return float(loc["lat"]), float(loc["lng"])

def _geocode_nominatim(address: str) -> Tuple[Optional[float], Optional[float]]:
    headers = {"User-Agent": USER_AGENT}
    r = requests.get(NOMINATIM_URL, params={"q": address, "format": "json", "limit": 1}, headers=headers, timeout=20)
    r.raise_for_status()
    data = r.json()
    if not data:
        return None, None
    return float(data[0]["lat"]), float(data[0]["lon"])

def get_coordinates(address: str) -> Tuple[Optional[float], Optional[float]]:
    if GOOGLE_API_KEY:
        return _geocode_google(address)
    # fallback a Nominatim
    return _geocode_nominatim(address)

# ------------------ Pipeline principal ------------------
def procesar_direcciones(
    df_empresas_atendidas_nuevas: pd.DataFrame,
    df_empresas_atendidas_hist: pd.DataFrame,
    inputs_dir: Path = Path("inputs"),
    outputs_dir: Path = Path("outputs"),
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Devuelve:
      - df_empresas_atendidas_nuevas (con dir/geo y delegaciones)
      - df_empresas_atendidas_hist   (históricas completadas y con delegaciones)
    """
    outputs_dir.mkdir(parents=True, exist_ok=True)

    # 1) Construir columna 'dir' desde 'nombre de sucursal'
    df_empresas_atendidas_nuevas = df_empresas_atendidas_nuevas.copy()
    df_empresas_atendidas_nuevas["dir"] = df_empresas_atendidas_nuevas["nombre de sucursal"].apply(extraer_direccion)

    # 2) Geocodificar donde 'dir' no esté vacío
    mask_not_empty = df_empresas_atendidas_nuevas["dir"].astype(str).str.strip() != ""
    df_notna = df_empresas_atendidas_nuevas[mask_not_empty].copy()

    lat_list, lon_list = [], []
    for i, d in enumerate(df_notna["dir"].tolist(), start=1):
        address = f"{d}, Posadas, Misiones"
        lat, lon = get_coordinates(address)
        # INFO moderado
        print(f"[GEOCODE] ({i}/{mask_not_empty.sum()}) {d} -> {lat}, {lon}")
        lat_list.append(lat if lat is not None else np.nan)
        lon_list.append(lon if lon is not None else np.nan)

    df_notna["lat"] = lat_list
    df_notna["lon"] = lon_list
    df_notna["geo"] = df_notna["lat"].astype(str) + ", " + df_notna["lon"].astype(str)

    # reintegrar al DF principal
    df_empresas_atendidas_nuevas = df_empresas_atendidas_nuevas.merge(
        df_notna[["cuit", "geo", "dir"]],
        on="cuit",
        how="left",
        suffixes=("", "_geo")
    )
    # si ya tenía 'dir', priorizamos la geocodificada no nula
    df_empresas_atendidas_nuevas["dir"] = df_empresas_atendidas_nuevas["dir_geo"].combine_first(df_empresas_atendidas_nuevas["dir"])
    df_empresas_atendidas_nuevas["geo"] = df_empresas_atendidas_nuevas["geo"]
    df_empresas_atendidas_nuevas.drop(columns=[c for c in ["dir_geo"] if c in df_empresas_atendidas_nuevas.columns], inplace=True)

    # 3) Habilitaciones: completar donde no se pudo geocodificar
    df_na = df_empresas_atendidas_nuevas[df_empresas_atendidas_nuevas["geo"].isna()].copy()
    if not df_na.empty:
        habil_path = inputs_dir / "BASE COMPLETA HABILITACIONES.csv"
        if habil_path.exists():
            df_hab = pd.read_csv(habil_path)
            df_hab_cuits = df_hab[df_hab["CUIT"].astype(str).isin(df_na["cuit"].astype(str))].reset_index(drop=True)
            if not df_hab_cuits.empty:
                cols = ["Fecha de Inicio", "Fecha renovacion", "NOMBRE o Razón Social",
                        "Nombre Fantasia", "CUIT", "Mail", "Teléfono", "Domicilio",
                        "Con o Sin Local", "BAJA", "Geolocalización", "Vigente?"]
                df_hab_cuits = df_hab_cuits[[c for c in cols if c in df_hab_cuits.columns]]
                df_hab_cuits = df_hab_cuits[~df_hab_cuits["Geolocalización"].isna()]
                df_hab_cuits.columns = df_hab_cuits.columns.str.lower()
                # quedarnos con el último por cuit (si hay duplicados)
                if "fecha renovacion" in df_hab_cuits.columns:
                    meses_es_en = {'ene':'jan','feb':'feb','mar':'mar','abr':'apr','may':'may','jun':'jun',
                                   'jul':'jul','ago':'aug','sep':'sep','oct':'oct','nov':'nov','dic':'dec'}
                    s = df_hab_cuits["fecha renovacion"].astype(str)
                    for esp, eng in meses_es_en.items():
                        s = s.str.replace(f"-{esp}-", f"-{eng}-", regex=False)
                    df_hab_cuits["fecha renovacion"] = pd.to_datetime(s, format="%d-%b-%y", dayfirst=True, errors="coerce")
                    df_hab_cuits = df_hab_cuits.sort_values(["cuit", "fecha renovacion"], ascending=False)
                    df_hab_cuits = df_hab_cuits[~df_hab_cuits["cuit"].duplicated()]

                df_hab_cuits = df_hab_cuits[["cuit", "domicilio", "geolocalización"]].rename(
                    columns={"domicilio": "dir", "geolocalización": "geo"}
                )
                # merge para completar faltantes
                df_empresas_atendidas_nuevas = df_empresas_atendidas_nuevas.merge(
                    df_hab_cuits, on="cuit", how="left", suffixes=("", "_hab")
                )
                for col in ["dir", "geo"]:
                    df_empresas_atendidas_nuevas[col] = df_empresas_atendidas_nuevas[f"{col}_hab"].combine_first(
                        df_empresas_atendidas_nuevas[col]
                    )
                    if f"{col}_hab" in df_empresas_atendidas_nuevas.columns:
                        df_empresas_atendidas_nuevas.drop(columns=[f"{col}_hab"], inplace=True)

    # 4) Mapas (opcional) y unión con delegaciones
    deleg_path = inputs_dir / "DELEGACIONES_MUNICIPALES_POSADAS_20250.csv"
    if deleg_path.exists():
        df_empresas_atendidas_nuevas["geometry"] = df_empresas_atendidas_nuevas["geo"].apply(geo_a_punto)
        gdf_emp = gpd.GeoDataFrame(df_empresas_atendidas_nuevas, geometry="geometry", crs="EPSG:4326")

        df_deleg = pd.read_csv(deleg_path)
        df_deleg["geometry"] = df_deleg["geometry"].apply(wkt.loads)
        gdf_deleg = gpd.GeoDataFrame(df_deleg, geometry="geometry", crs="EPSG:5348").to_crs(gdf_emp.crs)
        gdf_deleg = gdf_deleg[["geometry", "Text"]].rename(columns={"Text": "zona (delegacion municipal)"})
        gdf_deleg["zona (delegacion municipal)"] = (
            gdf_deleg["zona (delegacion municipal)"]
            .str.replace(r"\bdelegacion\b", "", case=False, regex=True)
            .str.strip()
            .str.title()
        )
        gdf_join = gpd.sjoin(gdf_emp, gdf_deleg, how="left", predicate="intersects")
        df_empresas_atendidas_nuevas = gdf_join.drop(columns=["geometry", "index_right"]).copy()

        # Mapa rápido (opcional)
        x = df_empresas_atendidas_nuevas.dropna(subset=["geo"]).copy()
        if not x.empty:
            latlon = x["geo"].str.split(", ", expand=True).astype(float)
            lat_mean, lon_mean = latlon[0].mean(), latlon[1].mean()
            mapa = folium.Map(location=[lat_mean, lon_mean], zoom_start=12)
            for _, row in x.iterrows():
                try:
                    lat, lon = map(float, str(row["geo"]).split(", "))
                    folium.Marker(
                        location=[lat, lon],
                        popup=f"CUIT: {row.get('cuit','')}<br>Dirección: {row.get('dir','')}",
                        icon=folium.Icon(color="blue", icon="building")
                    ).add_to(mapa)
                except Exception:
                    pass
            outputs_dir.mkdir(parents=True, exist_ok=True)
            mapa.save(str(outputs_dir / "mapa_empresas.html"))

    # 5) Históricas sin geo: repetir lógica mínima (solo para completar)
    df_hist = df_empresas_atendidas_hist.copy()
    df_hist["dir"] = df_hist["nombre de sucursal"].apply(extraer_direccion)
    mask_hist = df_hist["geo"].isna() & (df_hist["dir"].astype(str).str.strip() != "")
    if mask_hist.any():
        lat_list, lon_list = [], []
        dirs = df_hist.loc[mask_hist, "dir"].tolist()
        for i, d in enumerate(dirs, start=1):
            address = f"{d}, Posadas, Misiones"
            lat, lon = get_coordinates(address)
            print(f"[GEOCODE-HIST] ({i}/{len(dirs)}) {d} -> {lat}, {lon}")
            lat_list.append(lat if lat is not None else np.nan)
            lon_list.append(lon if lon is not None else np.nan)
        df_hist.loc[mask_hist, "lat"] = lat_list
        df_hist.loc[mask_hist, "lon"] = lon_list
        df_hist.loc[mask_hist, "geo"] = df_hist.loc[mask_hist, "lat"].astype(str) + ", " + df_hist.loc[mask_hist, "lon"].astype(str)
        df_hist.drop(columns=[c for c in ["lat", "lon"] if c in df_hist.columns], inplace=True)

        # delegaciones para hist
        if deleg_path.exists():
            df_hist["geometry"] = df_hist["geo"].apply(geo_a_punto)
            gdf_hist = gpd.GeoDataFrame(df_hist, geometry="geometry", crs="EPSG:4326")
            gdf_join_hist = gpd.sjoin(gdf_hist, gdf_deleg, how="left", predicate="intersects")
            df_hist = gdf_join_hist.drop(columns=["geometry", "index_right", "zona (delegacion municipal)_left"], errors="ignore")
            if "zona (delegacion municipal)_right" in df_hist.columns:
                df_hist.rename(columns={"zona (delegacion municipal)_right": "zona (delegacion municipal)"}, inplace=True)

        # mapa histórico (opcional)
        xh = df_hist.dropna(subset=["geo"]).copy()
        if not xh.empty:
            latlon = xh["geo"].str.split(", ", expand=True).astype(float)
            lat_mean, lon_mean = latlon[0].mean(), latlon[1].mean()
            mh = folium.Map(location=[lat_mean, lon_mean], zoom_start=12)
            for _, row in xh.iterrows():
                try:
                    lat, lon = map(float, str(row["geo"]).split(", "))
                    folium.Marker(
                        location=[lat, lon],
                        popup=f"CUIT: {row.get('cuit','')}<br>Dirección: {row.get('dir','')}",
                        icon=folium.Icon(color="blue", icon="building")
                    ).add_to(mh)
                except Exception:
                    pass
            mh.save(str(outputs_dir / "mapa_empresas_historicas.html"))

    return df_empresas_atendidas_nuevas, df_hist