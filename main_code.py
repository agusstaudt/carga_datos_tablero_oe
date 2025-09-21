#%% librerias
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from dateutil import parser
from dateutil.relativedelta import relativedelta
import calendar, os, shutil, sys
from dotenv import load_dotenv
from pathlib import Path
from getpass import getpass
from __future__ import annotations
from typing import Tuple, Optional
import requests

# geolocalizacion
from shapely import wkt
from shapely.geometry import Point 
import geopandas as gpd
import re

# para scraping 
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException
from webdriver_manager.chrome import ChromeDriverManager
import time

# acceso a google drive
from pydrive.auth import GoogleAuth
from pydrive.drive import GoogleDrive
import gspread
from oauth2client.service_account import ServiceAccountCredentials
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
import json

# cargar sql
import pymysql
from pymysql.constants import CLIENT

# direcciones de google maps
import requests
# geoplot
import folium
#%% Establecer locale en español para que reconozca nombres de meses en español
import locale
locale.setlocale(locale.LC_TIME, 'es_ES.UTF-8')  # macOS/Linux
# locale.setlocale(locale.LC_TIME, 'Spanish_Spain.1252')  # Windows

###################################### Descarga de bases ################################
#%% descarga de bases del portal empleo
with open("codigos/descarga_empresasOE.py") as f:
    exec(f.read())

#%% descarga de bases armadas por damian y del area empresas
with open("codigos/descarga_archivosgSheets.py") as f:
    exec(f.read())

################################### Scraping y procesamiento de empresas registradas en el portal empleo ##
#%% descarga de bases del portal empleo
with open("codigos/empresasRegistradas.py") as f:
    exec(f.read())

'''
La metodología de creacion de base empresas registradas toma la base original realizada por damian
y las nuevas empresas de la base portal empleo le asigna la fecha en que se realizo la consulta.
Esto genera un problema en el procesamiento offline, ya que siempre las empresas nuevas, que no 
coincidan con la base de damián van a tener el mes de la consulta. Este problema no impacta en la 
base final de sql ya que, los cuit que ya están cargados mantienen el mes del momento de la cosulta,
y solo las empresas realmente nuevas serán cargadas con su correspondiente mes de consulta.
'''
#%% carga de empresas registradas al sql
with open("codigos/carga_sql_empresas_registradas.py") as f:
    exec(f.read())

###################################### PIL ################################
#%% Codigo de procesamiento de base de registros en entrenamiento
with open("codigos/procesamiento_empresas_pil.py") as f:
    exec(f.read())

#%% Codigo de chequeo de activos en el portal empleo
with open("codigos/chequeo_activos_pil.py") as f:
    exec(f.read())

#%% Codigo de generacion final de base
with open("codigos/baseFinalPIL.py") as f:
    exec(f.read())

#%% Carga de datos en sql
with open("codigos/carga_sql_pil.py") as f:
    exec(f.read())
