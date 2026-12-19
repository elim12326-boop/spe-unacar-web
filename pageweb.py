import hmac
import os
import random
import re
import secrets
import shutil
import time
import unicodedata
import urllib.parse
import sqlite3
from functools import wraps
from io import BytesIO
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, flash, send_file, send_from_directory, jsonify, session, abort
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename
import openpyxl
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Font, PatternFill, Alignment
from PIL import Image as PILImage, ImageOps
from dotenv import load_dotenv
from google import genai
from google.genai import types

# 1. Cargar las variables del archivo .env en memoria
load_dotenv(override=True)

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
app.secret_key = os.environ.get("SECRET_KEY", "SPE_UNACAR_SECURE_WEB_KEY_2026")
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = bool(os.environ.get("RENDER") or os.environ.get("FORCE_HTTPS"))
app.config['MAX_CONTENT_LENGTH'] = 32 * 1024 * 1024
app.permanent_session_lifetime = timedelta(hours=8)

# Configuración de acceso al panel de administración (Patriarca / Superadmin desde .env)
ADMIN_DEFAULT_USER = "admin"
ADMIN_DEFAULT_PASS = "SPE2026admin"
_LOGIN_ATTEMPTS = {}

def _obtener_config_admin():
    usuario = (os.environ.get("ADMIN_USERNAME") or ADMIN_DEFAULT_USER).strip()
    pass_hash = (os.environ.get("ADMIN_PASSWORD_HASH") or "").strip()
    pass_plain = (os.environ.get("ADMIN_PASSWORD") or "").strip()
    usando_default = not pass_hash and not pass_plain
    if usando_default:
        pass_plain = ADMIN_DEFAULT_PASS
    return usuario, pass_hash, pass_plain, usando_default

def _verificar_credenciales_admin(usuario_in, password_in):
    """Valida primero al administrador principal (Patriarca) en .env y luego a los admins en SQLite."""
    usuario_limpio = (usuario_in or "").strip()
    if not usuario_limpio or not password_in:
        return False, False, ""

    # 1. Verificar Patriarca (Superadmin protegido desde .env)
    usuario_cfg, pass_hash, pass_plain, _ = _obtener_config_admin()
    user_ok = hmac.compare_digest(usuario_limpio, usuario_cfg)
    if user_ok:
        if pass_hash:
            pass_ok = check_password_hash(pass_hash, password_in)
        else:
            pass_ok = hmac.compare_digest(password_in, pass_plain)
        if pass_ok:
            return True, True, usuario_cfg
        return False, False, ""

    # 2. Verificar administradores secundarios activos en SQLite
    conn = get_db_connection()
    try:
        row = conn.execute(
            'SELECT username, password_hash, activo FROM admin_users WHERE LOWER(username) = LOWER(?)',
            (usuario_limpio,)
        ).fetchone()
    finally:
        conn.close()

    if row and row['activo'] == 1 and check_password_hash(row['password_hash'], password_in):
        return True, False, row['username']
    return False, False, ""

def _cliente_ip():
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.remote_addr or "local"

def _login_bloqueado(ip):
    ahora = time.time()
    recientes = [t for t in _LOGIN_ATTEMPTS.get(ip, []) if ahora - t < 300]
    _LOGIN_ATTEMPTS[ip] = recientes
    return len(recientes) >= 5

def _registrar_fallo_login(ip):
    ahora = time.time()
    recientes = [t for t in _LOGIN_ATTEMPTS.get(ip, []) if ahora - t < 300]
    recientes.append(ahora)
    _LOGIN_ATTEMPTS[ip] = recientes

def _limpiar_fallos_login(ip):
    _LOGIN_ATTEMPTS.pop(ip, None)

def _get_csrf_token():
    token = session.get("admin_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["admin_csrf"] = token
    return token

def _validar_csrf():
    esperado = session.get("admin_csrf") or ""
    recibido = request.form.get("csrf_token", "")
    return bool(esperado) and hmac.compare_digest(esperado, recibido)

ADMIN_PERMISOS_KEYS = (
    'perm_socios_agregar',
    'perm_socios_modificar',
    'perm_socios_eliminar',
    'perm_locales_agregar',
    'perm_locales_modificar',
    'perm_locales_eliminar',
    'perm_solicitudes',
    'perm_exportar_excel',
)

def _permisos_completos():
    return {k: True for k in ADMIN_PERMISOS_KEYS}

def _leer_permisos_form(form_data):
    return {k: (1 if form_data.get(k) == '1' else 0) for k in ADMIN_PERMISOS_KEYS}

def _obtener_permisos_actuales():
    """Devuelve el diccionario booleano de permisos del administrador en sesión."""
    if session.get("admin_is_superadmin"):
        return _permisos_completos()
    permisos = {k: False for k in ADMIN_PERMISOS_KEYS}
    username = session.get("admin_user", "")
    if not username:
        return permisos
    conn = get_db_connection()
    try:
        cols = ", ".join(ADMIN_PERMISOS_KEYS)
        row = conn.execute(
            f'SELECT {cols} FROM admin_users WHERE username = ? AND activo = 1',
            (username,)
        ).fetchone()
        if row:
            for k in ADMIN_PERMISOS_KEYS:
                permisos[k] = bool(row[k])
    finally:
        conn.close()
    return permisos

def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("admin_logged_in"):
            next_url = request.full_path if request.query_string else request.path
            return redirect(url_for("admin_login", next=next_url))
        # Si es administrador secundario, verificar que siga existiendo y activo
        if not session.get("admin_is_superadmin"):
            conn = get_db_connection()
            try:
                row = conn.execute(
                    'SELECT activo FROM admin_users WHERE username = ?',
                    (session.get("admin_user", ""),)
                ).fetchone()
            finally:
                conn.close()
            if not row or row['activo'] != 1:
                session.clear()
                flash("Tu cuenta de administrador fue desactivada o eliminada.", "danger")
                return redirect(url_for("admin_login"))
        return fn(*args, **kwargs)
    return wrapper

def _verificar_credenciales_comercio(usuario_in, password_in):
    """Valida credenciales de un dueño de comercio registrado en comercio_users."""
    usuario_limpio = (usuario_in or "").strip()
    if not usuario_limpio or not password_in:
        return None
    conn = get_db_connection()
    try:
        row = conn.execute(
            '''
            SELECT cu.id, cu.local_id, cu.username, cu.password_hash, cu.activo, l.nombre AS local_nombre
            FROM comercio_users cu
            JOIN locales l ON l.id = cu.local_id
            WHERE LOWER(cu.username) = LOWER(?)
            ''',
            (usuario_limpio,)
        ).fetchone()
    finally:
        conn.close()
    if row and row['activo'] == 1 and check_password_hash(row['password_hash'], password_in):
        return dict(row)
    return None

def _get_comercio_csrf():
    token = session.get("comercio_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["comercio_csrf"] = token
    return token

def _validar_comercio_csrf():
    esperado = session.get("comercio_csrf") or ""
    recibido = request.form.get("csrf_token", "")
    return bool(esperado) and hmac.compare_digest(esperado, recibido)

def comercio_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("comercio_logged_in") or not session.get("comercio_local_id"):
            return redirect(url_for("comercio_login"))
        conn = get_db_connection()
        try:
            row = conn.execute(
                '''
                SELECT cu.activo, l.id AS local_exists
                FROM comercio_users cu
                JOIN locales l ON l.id = cu.local_id
                WHERE cu.local_id = ? AND cu.username = ?
                ''',
                (session.get("comercio_local_id"), session.get("comercio_user", ""))
            ).fetchone()
        finally:
            conn.close()
        if not row or row['activo'] != 1:
            session.pop("comercio_logged_in", None)
            session.pop("comercio_local_id", None)
            session.pop("comercio_user", None)
            flash("Tu cuenta de comercio fue desactivada o eliminada.", "danger")
            return redirect(url_for("comercio_login"))
        return fn(*args, **kwargs)
    return wrapper

def _guardar_datos_local(conn, form_data, files_data, target_local_id=None):
    """Guarda o actualiza un comercio completo (usado tanto por /admin como por /comercio/panel)."""
    nombre = form_data.get('nombre_local', '').strip()
    descuento = form_data.get('descuento', '').strip()
    categoria = form_data.get('categoria', '').strip()
    direccion = form_data.get('direccion', '').strip()
    descripcion = form_data.get('descripcion', '').strip()
    telefono = form_data.get('telefono', '').strip()
    facebook = form_data.get('facebook', '').strip()
    instagram = form_data.get('instagram', '').strip()
    tiktok = form_data.get('tiktok', '').strip()
    mapa_raw = form_data.get('mapa_url', '').strip()
    mapa_url = procesar_url_mapa(mapa_raw, direccion)

    condiciones = form_data.get('condiciones', '').strip() or CONDICIONES_DEFAULT
    titulo_especiales = form_data.get('titulo_especiales', '').strip() or "Especiales para Estudiantes"
    horarios = form_data.get('horarios', '').strip()
    rango_precio = form_data.get('rango_precio', '').strip()
    servicios_extra = form_data.get('servicios_extra', '').strip()
    enlace_citas = form_data.get('enlace_citas', '').strip()

    foto_portada = files_data.get('foto_portada')
    foto_perfil = files_data.get('foto_perfil')
    archivo_menu_file = files_data.get('archivo_menu')
    archivos_galeria = files_data.getlist('fotos_galeria')

    filename_portada = None
    filename_perfil = None
    filename_menu = None
    safe_name = secure_filename(nombre.lower()) or "local"
    ts = int(time.time())

    if foto_portada and foto_portada.filename != '':
        ext = os.path.splitext(foto_portada.filename)[1].lower()
        filename_portada = secure_filename(f"portada_{safe_name}_{ts}{ext}")
        foto_portada.save(os.path.join(app.config['UPLOAD_FOLDER'], filename_portada))

    if foto_perfil and foto_perfil.filename != '':
        ext = os.path.splitext(foto_perfil.filename)[1].lower()
        filename_perfil = secure_filename(f"perfil_{safe_name}_{ts}{ext}")
        foto_perfil.save(os.path.join(app.config['UPLOAD_FOLDER'], filename_perfil))

    if archivo_menu_file and archivo_menu_file.filename != '':
        ext = os.path.splitext(archivo_menu_file.filename)[1].lower()
        filename_menu = secure_filename(f"menu_{safe_name}_{ts}{ext}")
        archivo_menu_file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename_menu))

    fecha_actual_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    if target_local_id is not None:
        existente = conn.execute(
            'SELECT foto_portada, foto_perfil, archivo_menu, fecha_registro FROM locales WHERE id = ?',
            (target_local_id,)
        ).fetchone()
        if existente:
            for key, new_val in (('foto_portada', filename_portada), ('foto_perfil', filename_perfil), ('archivo_menu', filename_menu)):
                if new_val and existente[key] and existente[key] != new_val:
                    old_path = os.path.join(app.config['UPLOAD_FOLDER'], existente[key])
                    if os.path.exists(old_path):
                        os.remove(old_path)
            if not filename_portada:
                filename_portada = existente['foto_portada']
            if not filename_perfil:
                filename_perfil = existente['foto_perfil']
            if not filename_menu:
                filename_menu = existente['archivo_menu']
            fecha_reg = existente['fecha_registro'] if existente['fecha_registro'] else fecha_actual_str
        else:
            fecha_reg = fecha_actual_str

        conn.execute('''
            UPDATE locales
            SET nombre=?, descuento=?, categoria=?, direccion=?, descripcion=?, foto_portada=?, foto_perfil=?,
                telefono=?, facebook=?, instagram=?, tiktok=?, mapa_url=?, condiciones=?, titulo_especiales=?,
                horarios=?, rango_precio=?, servicios_extra=?, archivo_menu=?, enlace_citas=?, fecha_registro=?
            WHERE id=?
        ''', (
            nombre, descuento, categoria, direccion, descripcion, filename_portada, filename_perfil,
            telefono, facebook, instagram, tiktok, mapa_url, condiciones, titulo_especiales,
            horarios, rango_precio, servicios_extra, filename_menu, enlace_citas, fecha_reg, target_local_id
        ))
    else:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO locales (
                nombre, descuento, categoria, direccion, descripcion, foto_portada, foto_perfil,
                telefono, facebook, instagram, tiktok, mapa_url, condiciones, titulo_especiales,
                horarios, rango_precio, servicios_extra, archivo_menu, enlace_citas, fecha_registro
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            nombre, descuento, categoria, direccion, descripcion, filename_portada, filename_perfil,
            telefono, facebook, instagram, tiktok, mapa_url, condiciones, titulo_especiales,
            horarios, rango_precio, servicios_extra, filename_menu, enlace_citas, fecha_actual_str
        ))
        target_local_id = cursor.lastrowid

    for idx, g_file in enumerate(archivos_galeria):
        if g_file and g_file.filename != '':
            g_filename = secure_filename(f"galeria_{target_local_id}_{ts}_{idx}_{g_file.filename}")
            g_file.save(os.path.join(app.config['UPLOAD_FOLDER'], g_filename))
            conn.execute('INSERT INTO fotos_locales (local_id, foto) VALUES (?, ?)', (target_local_id, g_filename))

    esp_titulos = form_data.getlist('esp_titulo[]')
    esp_descs = form_data.getlist('esp_desc[]')
    esp_precios = form_data.getlist('esp_precio[]')
    esp_terminos = form_data.getlist('esp_terminos[]')
    esp_fotos = files_data.getlist('esp_foto[]')
    esp_existentes = form_data.getlist('esp_foto_existente[]')

    conn.execute('DELETE FROM especiales_locales WHERE local_id = ?', (target_local_id,))

    for i in range(len(esp_titulos)):
        titulo_i = esp_titulos[i].strip()
        if titulo_i:
            desc_i = esp_descs[i].strip() if i < len(esp_descs) else ""
            precio_i = esp_precios[i].strip() if i < len(esp_precios) else ""
            terminos_i = esp_terminos[i].strip() if i < len(esp_terminos) else ""

            foto_esp_name = esp_existentes[i] if i < len(esp_existentes) else ""
            if i < len(esp_fotos) and esp_fotos[i] and esp_fotos[i].filename != '':
                f_esp = esp_fotos[i]
                foto_esp_name = secure_filename(f"esp_{target_local_id}_{ts}_{i}_{f_esp.filename}")
                f_esp.save(os.path.join(app.config['UPLOAD_FOLDER'], foto_esp_name))

            conn.execute('''
                INSERT INTO especiales_locales (local_id, titulo, descripcion, precio, foto, terminos)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (target_local_id, titulo_i, desc_i, precio_i, foto_esp_name, terminos_i))

    return target_local_id, nombre

# Cliente dinámico, reutilizable y con timeout seguro de Gemini
_GEMINI_CLIENT_CACHE = {"api_key": None, "vertexai": None, "client": None}

def get_gemini_client():
    api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if not api_key:
        return None
    use_vertex = os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "").strip().lower() in ("1", "true", "yes")
    if (
        _GEMINI_CLIENT_CACHE["client"] is not None
        and _GEMINI_CLIENT_CACHE["api_key"] == api_key
        and _GEMINI_CLIENT_CACHE["vertexai"] == use_vertex
    ):
        return _GEMINI_CLIENT_CACHE["client"]
    try:
        kwargs = {
            "api_key": api_key,
            "http_options": types.HttpOptions(timeout=20000)
        }
        if use_vertex:
            kwargs["vertexai"] = True
        client = genai.Client(**kwargs)
        _GEMINI_CLIENT_CACHE["api_key"] = api_key
        _GEMINI_CLIENT_CACHE["vertexai"] = use_vertex
        _GEMINI_CLIENT_CACHE["client"] = client
        return client
    except Exception as e:
        app.logger.warning(f"[ERROR INICIALIZANDO CLIENTE GEMINI]: {e}")
        return None

# Rutas absolutas basadas en el directorio del proyecto (y soporte para Disco Persistente en Render vía DATA_DIR)
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DATA_DIR = (os.environ.get("DATA_DIR") or "").strip()
STATIC_FOTOS_DIR = os.path.join(BASE_DIR, 'static', 'fotos')
os.makedirs(STATIC_FOTOS_DIR, exist_ok=True)

if DATA_DIR:
    os.makedirs(DATA_DIR, exist_ok=True)
    DB_NAME = os.path.join(DATA_DIR, 'spe_database.db')
    UPLOAD_FOLDER = os.path.join(DATA_DIR, 'fotos_comercios')
    UPLOADS_DIR = os.path.join(DATA_DIR, 'uploads')

    # Si es el primer arranque con disco persistente vacío, copiar BD y fotos iniciales del repositorio
    repo_db = os.path.join(BASE_DIR, 'spe_database.db')
    if not os.path.exists(DB_NAME) and os.path.exists(repo_db):
        shutil.copy2(repo_db, DB_NAME)

    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    for fname in os.listdir(STATIC_FOTOS_DIR):
        src_f = os.path.join(STATIC_FOTOS_DIR, fname)
        dst_f = os.path.join(UPLOAD_FOLDER, fname)
        if os.path.isfile(src_f) and not os.path.exists(dst_f):
            shutil.copy2(src_f, dst_f)
else:
    UPLOAD_FOLDER = STATIC_FOTOS_DIR
    DB_NAME = os.path.join(BASE_DIR, 'spe_database.db')
    UPLOADS_DIR = os.path.join(BASE_DIR, "uploads")

app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

FOTOS_FOLDER = os.path.join(UPLOADS_DIR, "fotos")
CREDENCIALES_FOLDER = os.path.join(UPLOADS_DIR, "credenciales")

os.makedirs(FOTOS_FOLDER, exist_ok=True)
os.makedirs(CREDENCIALES_FOLDER, exist_ok=True)

@app.route('/static/fotos/<path:filename>')
def servir_foto_comercio(filename):
    """Sirve fotos de comercios desde el disco persistente (Render) con respaldo en static/fotos."""
    safe_name = os.path.basename(filename)
    if safe_name != filename:
        abort(404)
    if os.path.isfile(os.path.join(UPLOAD_FOLDER, safe_name)):
        return send_from_directory(UPLOAD_FOLDER, safe_name)
    if os.path.isfile(os.path.join(STATIC_FOTOS_DIR, safe_name)):
        return send_from_directory(STATIC_FOTOS_DIR, safe_name)
    abort(404)

@app.route('/healthz')
def healthz():
    """Health check ligero para Render."""
    return jsonify({"status": "ok"}), 200

@app.route('/aviso-privacidad')
def aviso_privacidad():
    return render_template('legal.html', seccion='privacidad', titulo_pagina='Aviso de Privacidad')

@app.route('/terminos')
def terminos_condiciones():
    return render_template('legal.html', seccion='terminos', titulo_pagina='Términos y Condiciones')

@app.route('/cookies')
def politica_cookies():
    return render_template('legal.html', seccion='cookies', titulo_pagina='Política de Cookies')

ALLOWED_IMG_EXTENSIONS = {"png", "jpg", "jpeg"}
ALLOWED_DOC_EXTENSIONS = {"png", "jpg", "jpeg", "pdf"}

# Catálogo oficial UNACAR
CATALOGO_CARRERAS = {
    # Facultad de Química (Filas 2 a 4)
    "Ingeniería Petrolera": ("Facultad de Química", "Fac_Química"),
    "Ingeniería Química": ("Facultad de Química", "Fac_Química"),
    "Ingeniería Geológica": ("Facultad de Química", "Fac_Química"),

    # Facultad de Ingeniería (Filas 5 a 10)
    "Ingeniería Mecánica": ("Facultad de Ingeniería", "Fac_Ingeniería"),
    "Ingeniería Mecatrónica": ("Facultad de Ingeniería", "Fac_Ingeniería"),
    "Ingeniería Civil": ("Facultad de Ingeniería", "Fac_Ingeniería"),
    "Ingeniería Geofísica": ("Facultad de Ingeniería", "Fac_Ingeniería"),
    "Ingeniería en Energía": ("Facultad de Ingeniería", "Fac_Ingeniería"),
    "Licenciatura en Arquitectura Sustentable": ("Facultad de Ingeniería", "Fac_Ingeniería"),

    # Facultad de Ciencias de la Información (Filas 11 a 14)
    "Ingeniería en Sistemas Computacionales": ("Facultad de Ciencias de la Información", "Fac_Informática"),
    "Ingeniería en Computación": ("Facultad de Ciencias de la Información", "Fac_Informática"),
    "Ingeniería en Diseño Multimedia": ("Facultad de Ciencias de la Información", "Fac_Informática"),
    "Ingeniería en Tecnologías de Cómputo y Comunica": ("Facultad de Ciencias de la Información", "Fac_Informática"),
    "Ingeniería en Tecnologías de Cómputo y Comunicaciones": ("Facultad de Ciencias de la Información", "Fac_Informática"),

    # Facultad de Ciencias de la Salud (Filas 15 a 20)
    "Licenciatura en Medicina": ("Facultad de Ciencias de la Salud", "Fac_Salud"),
    "Licenciatura en Enfermería": ("Facultad de Ciencias de la Salud", "Fac_Salud"),
    "Licenciatura en Nutrición": ("Facultad de Ciencias de la Salud", "Fac_Salud"),
    "Licenciatura en Fisioterapia": ("Facultad de Ciencias de la Salud", "Fac_Salud"),
    "Licenciatura en Psicología Clínica": ("Facultad de Ciencias de la Salud", "Fac_Salud"),
    "Licenciatura en Educación Física y Deporte": ("Facultad de Ciencias de la Salud", "Fac_Salud"),

    # Facultad de Ciencias Naturales (Fila 21)
    "Licenciatura en Biología Marina": ("Facultad de Ciencias Naturales", "Fac_CienciasNaturales"),

    # Facultad de Ciencias Económicas y Administrativas (Filas 22 a 26)
    "Licenciatura en Administración de Empresas": ("Facultad de Ciencias Económicas y Administrativas", "Fac_CEA"),
    "Licenciatura en Contaduría": ("Facultad de Ciencias Económicas y Administrativas", "Fac_CEA"),
    "Licenciatura en Negocios Internacionales": ("Facultad de Ciencias Económicas y Administrativas", "Fac_CEA"),
    "Licenciatura en Mercadotecnia": ("Facultad de Ciencias Económicas y Administrativas", "Fac_CEA"),
    "Licenciatura en Administración Turística": ("Facultad de Ciencias Económicas y Administrativas", "Fac_CEA"),

    # Facultad de Derecho (Filas 27 y 28)
    "Licenciatura en Derecho": ("Facultad de Derecho", "Fac_Derecho"),
    "Licenciatura en Criminología y Criminalística": ("Facultad de Derecho", "Fac_Derecho"),

    # Facultad de Ciencias Educativas (Filas 29 a 31)
    "Licenciatura en Educación": ("Facultad de Ciencias Educativas", "Fac_Educación"),
    "Licenciatura en Lengua Inglesa": ("Facultad de Ciencias Educativas", "Fac_Educación"),
    "Licenciatura en Comunicación y Gestión Cultural": ("Facultad de Ciencias Educativas", "Fac_Educación")
}

CONDICIONES_DEFAULT = """✔ Válido al presentar tu membresía física de SPE vigente.
✔ Aplica de forma presencial en el establecimiento participante.
✔ No acumulable con otras promociones o descuentos vigentes."""

def get_db_connection():
    conn = sqlite3.connect(DB_NAME, timeout=20.0)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    return conn

def init_db():
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        
        # 1. Tabla de Socios Activos
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS socios (
                id TEXT PRIMARY KEY,
                nombre TEXT,
                carrera TEXT,
                estatus TEXT,
                vigencia TEXT,
                foto TEXT
            )
        ''')
        
        # 2. Tabla de Solicitudes de Credencial Web
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS solicitudes_credencial (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha_registro TEXT,
                nombre TEXT,
                matricula TEXT UNIQUE,
                correo TEXT,
                telefono TEXT,
                carrera TEXT,
                facultad TEXT,
                semestre TEXT,
                foto_rostro TEXT,
                credencial_inst TEXT,
                origen TEXT DEFAULT 'Web',
                estatus TEXT DEFAULT 'Pendiente de Validación',
                notas TEXT DEFAULT ''
            )
        ''')

        # 3. Tabla de Locales y Convenios
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS locales (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nombre TEXT,
                descuento TEXT,
                categoria TEXT,
                direccion TEXT,
                descripcion TEXT,
                foto TEXT,
                foto_portada TEXT,
                foto_perfil TEXT,
                telefono TEXT,
                facebook TEXT,
                instagram TEXT,
                tiktok TEXT,
                mapa_url TEXT,
                condiciones TEXT,
                titulo_especiales TEXT,
                horarios TEXT,
                rango_precio TEXT,
                servicios_extra TEXT,
                archivo_menu TEXT,
                enlace_citas TEXT,
                fecha_registro TEXT
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS fotos_locales (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                local_id INTEGER,
                foto TEXT,
                FOREIGN KEY (local_id) REFERENCES locales (id) ON DELETE CASCADE
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS especiales_locales (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                local_id INTEGER,
                titulo TEXT,
                descripcion TEXT,
                precio TEXT,
                foto TEXT,
                terminos TEXT,
                FOREIGN KEY (local_id) REFERENCES locales (id) ON DELETE CASCADE
            )
        ''')

        # 4. Tabla de Administradores Secundarios (gestionados únicamente por el Patriarca)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS admin_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                nombre TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                activo INTEGER DEFAULT 1,
                creado_por TEXT,
                fecha_registro TEXT,
                perm_socios_agregar INTEGER DEFAULT 0,
                perm_socios_modificar INTEGER DEFAULT 0,
                perm_socios_eliminar INTEGER DEFAULT 0,
                perm_locales_agregar INTEGER DEFAULT 0,
                perm_locales_modificar INTEGER DEFAULT 0,
                perm_locales_eliminar INTEGER DEFAULT 0,
                perm_solicitudes INTEGER DEFAULT 1,
                perm_exportar_excel INTEGER DEFAULT 0
            )
        ''')

        for col_perm, col_def in (
            ('perm_socios_agregar', 'INTEGER DEFAULT 0'),
            ('perm_socios_modificar', 'INTEGER DEFAULT 0'),
            ('perm_socios_eliminar', 'INTEGER DEFAULT 0'),
            ('perm_locales_agregar', 'INTEGER DEFAULT 0'),
            ('perm_locales_modificar', 'INTEGER DEFAULT 0'),
            ('perm_locales_eliminar', 'INTEGER DEFAULT 0'),
            ('perm_solicitudes', 'INTEGER DEFAULT 1'),
            ('perm_exportar_excel', 'INTEGER DEFAULT 0'),
        ):
            try:
                cursor.execute(f'ALTER TABLE admin_users ADD COLUMN {col_perm} {col_def}')
            except sqlite3.OperationalError:
                pass

        # 5. Tabla de Usuarios de Comercios (cada dueño controla únicamente su propio local)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS comercio_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                local_id INTEGER UNIQUE NOT NULL,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                activo INTEGER DEFAULT 1,
                fecha_registro TEXT,
                FOREIGN KEY (local_id) REFERENCES locales (id) ON DELETE CASCADE
            )
        ''')

        # 6. Tabla de Visitas a Perfiles de Comercios (analítica para dashboard de cada comercio)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS visitas_locales (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                local_id INTEGER NOT NULL,
                fecha TEXT NOT NULL,
                dia TEXT NOT NULL,
                FOREIGN KEY (local_id) REFERENCES locales (id) ON DELETE CASCADE
            )
        ''')

        # 7. Tabla de Comentarios y Reseñas de Estudiantes por Comercio
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS comentarios_locales (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                local_id INTEGER NOT NULL,
                autor TEXT NOT NULL,
                calificacion INTEGER DEFAULT 5,
                comentario TEXT NOT NULL,
                respuesta_local TEXT DEFAULT '',
                fecha_respuesta TEXT DEFAULT '',
                visible INTEGER DEFAULT 1,
                fecha TEXT NOT NULL,
                FOREIGN KEY (local_id) REFERENCES locales (id) ON DELETE CASCADE
            )
        ''')

        # 8. Tabla de Solicitudes de Reimpresión de Membresía SPE ($70 MXN)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS solicitudes_reimpresion (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha_registro TEXT NOT NULL,
                matricula TEXT NOT NULL,
                nombre TEXT NOT NULL,
                telefono TEXT,
                correo TEXT,
                carrera TEXT,
                motivo TEXT,
                foto_nueva TEXT,
                costo TEXT DEFAULT '$70 MXN',
                estatus TEXT DEFAULT 'PENDIENTE',
                notas TEXT DEFAULT ''
            )
        ''')

        columnas_nuevas = [
            ('foto', 'TEXT'),
            ('foto_portada', 'TEXT'),
            ('foto_perfil', 'TEXT'),
            ('telefono', 'TEXT'),
            ('facebook', 'TEXT'),
            ('instagram', 'TEXT'),
            ('tiktok', 'TEXT'),
            ('mapa_url', 'TEXT'),
            ('condiciones', 'TEXT'),
            ('titulo_especiales', 'TEXT'),
            ('horarios', 'TEXT'),
            ('rango_precio', 'TEXT'),
            ('servicios_extra', 'TEXT'),
            ('archivo_menu', 'TEXT'),
            ('enlace_citas', 'TEXT'),
            ('fecha_registro', 'TEXT')
        ]
        for col_nombre, col_tipo in columnas_nuevas:
            try:
                cursor.execute(f'ALTER TABLE locales ADD COLUMN {col_nombre} {col_tipo}')
            except sqlite3.OperationalError:
                pass

        try:
            cursor.execute('ALTER TABLE especiales_locales ADD COLUMN terminos TEXT')
        except sqlite3.OperationalError:
            pass

        conn.commit()
    finally:
        conn.close()

init_db()

def archivo_permitido(filename, extensiones):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in extensiones

def registrar_solicitud_db(datos, nombre_archivo_foto, nombre_archivo_cred):
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        existente = cursor.execute('SELECT id FROM solicitudes_credencial WHERE matricula = ?', (datos["matricula"],)).fetchone()
        if existente:
            return False, f"La matrícula {datos['matricula']} ya se encuentra registrada en la base de datos."

        facultad, _ = CATALOGO_CARRERAS[datos["carrera"]]
        fecha_actual = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        cursor.execute('''
            INSERT INTO solicitudes_credencial (
                fecha_registro, nombre, matricula, correo, telefono,
                carrera, facultad, semestre, foto_rostro, credencial_inst,
                origen, estatus, notas
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            fecha_actual, datos["nombre"], datos["matricula"], datos["correo"],
            datos["telefono"], datos["carrera"], facultad, datos["semestre"],
            nombre_archivo_foto, nombre_archivo_cred, 'Web', 'Pendiente de Validación', ''
        ))
        conn.commit()
        return True, "¡Tu solicitud ha sido registrada con éxito en el sistema!"
    except Exception as e:
        print(f"[ERROR REGISTRO SOLICITUD]: {e}", flush=True)
        return False, "El sistema de registro no se encuentra disponible en este momento. Por favor, intenta en otro momento."
    finally:
        conn.close()

def procesar_url_mapa(mapa_input, direccion=""):
    if not mapa_input or mapa_input.strip() == "":
        query = direccion if direccion else "Ciudad del Carmen Campeche"
        return f"https://maps.google.com/maps?q={urllib.parse.quote(query)}&t=&z=15&ie=UTF8&iwloc=&output=embed"

    mapa_input = mapa_input.strip()

    match_src = re.search(r'src=["\']([^"\']+)["\']', mapa_input)
    if match_src:
        return match_src.group(1)

    if "/maps/embed" in mapa_input or "output=embed" in mapa_input:
        return mapa_input

    if "maps.app.goo.gl" in mapa_input or "google.com/maps" in mapa_input or "maps.google.com" in mapa_input:
        query = direccion if direccion else mapa_input
    else:
        query = mapa_input

    return f"https://maps.google.com/maps?q={urllib.parse.quote(query)}&t=&z=15&ie=UTF8&iwloc=&output=embed"

@app.route('/')
def inicio():
    conn = get_db_connection()
    try:
        cat_rows = conn.execute(
            '''
            SELECT DISTINCT TRIM(categoria) AS categoria
            FROM locales
            WHERE categoria IS NOT NULL AND TRIM(categoria) != ''
            ORDER BY categoria ASC
            LIMIT 8
            '''
        ).fetchall()
        categorias_home = [r['categoria'] for r in cat_rows]

        locales_destacados = conn.execute(
            '''
            SELECT l.id, l.nombre, l.categoria, l.descuento, l.direccion,
                   l.foto_portada, l.foto_perfil, l.foto,
                   ROUND(AVG(CASE WHEN c.visible = 1 THEN COALESCE(c.calificacion, 5) END), 1) AS promedio_cal,
                   COUNT(CASE WHEN c.visible = 1 THEN 1 END) AS total_resenas
            FROM locales l
            LEFT JOIN comentarios_locales c ON c.local_id = l.id
            GROUP BY l.id
            ORDER BY COALESCE(promedio_cal, 0) DESC, total_resenas DESC, l.id DESC
            LIMIT 6
            '''
        ).fetchall()
    finally:
        conn.close()

    return render_template(
        'index.html',
        categorias_home=categorias_home,
        locales_destacados=locales_destacados
    )

@app.route('/directorio')
def directorio():
    categoria_filtro = request.args.get('categoria', '')
    busqueda = request.args.get('q', '')

    conn = get_db_connection()
    try:
        query = 'SELECT * FROM locales WHERE 1=1'
        params = []

        if categoria_filtro:
            query += ' AND categoria = ?'
            params.append(categoria_filtro)
        if busqueda:
            query += ' AND (nombre LIKE ? OR descripcion LIKE ?)'
            params.append(f'%{busqueda}%')
            params.append(f'%{busqueda}%')

        rows = conn.execute(query, params).fetchall()
        cat_rows = conn.execute('SELECT DISTINCT categoria FROM locales WHERE categoria IS NOT NULL AND categoria != ""').fetchall()
        categorias = [row['categoria'] for row in cat_rows]
        rating_rows = conn.execute(
            '''
            SELECT local_id, ROUND(AVG(calificacion), 1) AS promedio, COUNT(*) AS total
            FROM comentarios_locales
            WHERE visible = 1
            GROUP BY local_id
            '''
        ).fetchall()
        rating_map = {r['local_id']: {'promedio': r['promedio'], 'total': r['total']} for r in rating_rows}
    finally:
        conn.close()

    limite_nuevo = datetime.now() - timedelta(days=30)
    locales = []
    for r in rows:
        d = dict(r)
        es_nuevo = False
        f_str = d.get('fecha_registro')
        if f_str:
            try:
                f_dt = datetime.strptime(f_str[:10], '%Y-%m-%d')
                if f_dt >= limite_nuevo:
                    es_nuevo = True
            except Exception:
                pass
        else:
            es_nuevo = True
        d['es_nuevo'] = es_nuevo
        rat = rating_map.get(d['id'])
        d['promedio_calificacion'] = rat['promedio'] if rat else 0
        d['total_comentarios'] = rat['total'] if rat else 0
        locales.append(d)

    return render_template('directorio.html', locales=locales, categorias=categorias, selected_categoria=categoria_filtro, search_query=busqueda)

@app.route('/perfil/<int:local_id>')
def perfil(local_id):
    conn = get_db_connection()
    try:
        local = conn.execute('SELECT * FROM locales WHERE id = ?', (local_id,)).fetchone()
        
        if local is None:
            return redirect(url_for('directorio'))

        # Registrar visita (deduplicada 5 minutos por sesión/local para evitar conteos inflados)
        ahora_ts = time.time()
        vistas = session.get('vistas_locales_ts')
        if not isinstance(vistas, dict):
            vistas = {}
        key_local = str(local_id)
        if ahora_ts - float(vistas.get(key_local, 0)) > 300:
            ahora_dt = datetime.now()
            conn.execute(
                'INSERT INTO visitas_locales (local_id, fecha, dia) VALUES (?, ?, ?)',
                (local_id, ahora_dt.strftime('%Y-%m-%d %H:%M:%S'), ahora_dt.strftime('%Y-%m-%d'))
            )
            conn.commit()
            vistas[key_local] = ahora_ts
            session['vistas_locales_ts'] = vistas

        fotos_galeria = conn.execute('SELECT foto FROM fotos_locales WHERE local_id = ?', (local_id,)).fetchall()
        especiales = conn.execute('SELECT * FROM especiales_locales WHERE local_id = ?', (local_id,)).fetchall()

        # Estadísticas reales sobre TODAS las opiniones visibles (escalable a miles de reseñas)
        dist_rows = conn.execute(
            '''
            SELECT COALESCE(calificacion, 5) AS cal, COUNT(*) AS cnt
            FROM comentarios_locales
            WHERE local_id = ? AND visible = 1
            GROUP BY COALESCE(calificacion, 5)
            ''',
            (local_id,)
        ).fetchall()

        # Carga inicial ligera: solo la primera página (5 opiniones)
        comentarios = conn.execute(
            'SELECT * FROM comentarios_locales WHERE local_id = ? AND visible = 1 ORDER BY id DESC LIMIT 5',
            (local_id,)
        ).fetchall()
        
        locales_similares = conn.execute(
            'SELECT * FROM locales WHERE categoria = ? AND id != ? LIMIT 3',
            (local['categoria'], local_id)
        ).fetchall()
    finally:
        conn.close()

    conteo_por_est = {5: 0, 4: 0, 3: 0, 2: 0, 1: 0}
    for r in dist_rows:
        est_k = max(1, min(5, int(r['cal'] or 5)))
        conteo_por_est[est_k] += int(r['cnt'] or 0)

    total_comentarios = sum(conteo_por_est.values())
    suma_estrellas = sum(est * cnt for est, cnt in conteo_por_est.items())
    promedio_calificacion = round(suma_estrellas / total_comentarios, 1) if total_comentarios > 0 else 0
    distribucion_estrellas = []
    for est in (5, 4, 3, 2, 1):
        cnt = conteo_por_est[est]
        pct = int(round((cnt / total_comentarios) * 100)) if total_comentarios > 0 else 0
        distribucion_estrellas.append({'estrellas': est, 'conteo': cnt, 'pct': pct})

    total_paginas_comentarios = max(1, (total_comentarios + 4) // 5) if total_comentarios > 0 else 1

    condiciones_texto = local['condiciones'] if local['condiciones'] and local['condiciones'].strip() != '' else CONDICIONES_DEFAULT
    condiciones_lista = [linea.strip() for linea in condiciones_texto.split('\n') if linea.strip() != '']

    servicios_lista = []
    if local['servicios_extra']:
        servicios_lista = [s.strip() for s in local['servicios_extra'].split(',') if s.strip()]

    nombre_local = (local['nombre'] or '').strip()
    mensaje_wpp = f"¡Hola! Vi su convenio de {nombre_local} en la plataforma Membresía SPE y me gustaría más información..."
    telefono_limpio = re.sub(r'\D', '', local['telefono'] or '')
    wpp_url = f"https://wa.me/{telefono_limpio}?text={urllib.parse.quote(mensaje_wpp)}" if telefono_limpio else "#"

    if local['direccion']:
        maps_direct_url = f"https://www.google.com/maps/search/?api=1&query={urllib.parse.quote(local['direccion'])}"
    else:
        maps_direct_url = local['mapa_url'] if local['mapa_url'] else "#"

    return render_template('perfil.html', 
                           local=local, 
                           fotos_galeria=fotos_galeria, 
                           especiales=especiales, 
                           condiciones_lista=condiciones_lista, 
                           servicios_lista=servicios_lista, 
                           wpp_url=wpp_url, 
                           maps_direct_url=maps_direct_url, 
                           locales_similares=locales_similares,
                           comentarios=comentarios,
                           total_comentarios=total_comentarios,
                           total_paginas_comentarios=total_paginas_comentarios,
                           promedio_calificacion=promedio_calificacion,
                           distribucion_estrellas=distribucion_estrellas)

@app.route('/api/locales/<int:local_id>/comentarios', methods=['GET'])
def api_comentarios_local(local_id):
    """API paginada de opiniones de un local para soportar cientos o miles de reseñas sin alargar la página."""
    try:
        page = max(1, int(request.args.get('page', 1)))
    except ValueError:
        page = 1
    try:
        per_page = max(1, min(20, int(request.args.get('per_page', 5))))
    except ValueError:
        per_page = 5

    estrellas_raw = (request.args.get('estrellas') or 'all').strip().lower()
    estrellas_filtro = None
    if estrellas_raw.isdigit():
        val_e = int(estrellas_raw)
        if 1 <= val_e <= 5:
            estrellas_filtro = val_e

    orden = (request.args.get('orden') or 'recientes').strip().lower()
    if orden == 'mejor':
        order_sql = 'COALESCE(calificacion, 5) DESC, id DESC'
    elif orden == 'menor':
        order_sql = 'COALESCE(calificacion, 5) ASC, id DESC'
    else:
        order_sql = 'id DESC'

    where_sql = 'local_id = ? AND visible = 1'
    params = [local_id]
    if estrellas_filtro is not None:
        where_sql += ' AND COALESCE(calificacion, 5) = ?'
        params.append(estrellas_filtro)

    conn = get_db_connection()
    try:
        local_row = conn.execute('SELECT nombre FROM locales WHERE id = ?', (local_id,)).fetchone()
        if not local_row:
            return jsonify({'error': 'Comercio no encontrado'}), 404

        total_filtrados = conn.execute(
            f'SELECT COUNT(*) FROM comentarios_locales WHERE {where_sql}',
            params
        ).fetchone()[0]

        total_paginas = max(1, (total_filtrados + per_page - 1) // per_page) if total_filtrados > 0 else 1
        if page > total_paginas:
            page = total_paginas
        offset = (page - 1) * per_page

        rows = conn.execute(
            f'''
            SELECT id, autor, COALESCE(calificacion, 5) AS calificacion, comentario,
                   fecha, respuesta_local
            FROM comentarios_locales
            WHERE {where_sql}
            ORDER BY {order_sql}
            LIMIT ? OFFSET ?
            ''',
            params + [per_page, offset]
        ).fetchall()
    finally:
        conn.close()

    items = [
        {
            'id': r['id'],
            'autor': r['autor'] or 'Estudiante',
            'calificacion': max(1, min(5, int(r['calificacion'] or 5))),
            'comentario': r['comentario'] or '',
            'fecha': r['fecha'] or '',
            'respuesta_local': r['respuesta_local'] or ''
        }
        for r in rows
    ]

    inicio = offset + 1 if total_filtrados > 0 else 0
    fin = min(offset + len(items), total_filtrados)

    return jsonify({
        'local_nombre': local_row['nombre'] or '',
        'comentarios': items,
        'page': page,
        'per_page': per_page,
        'total_filtrados': total_filtrados,
        'total_paginas': total_paginas,
        'inicio': inicio,
        'fin': fin,
        'has_prev': page > 1,
        'has_next': page < total_paginas
    })

_MOD_LEET_MAP = str.maketrans({
    '0': 'o', '1': 'i', '3': 'e', '4': 'a', '5': 's', '7': 't',
    '@': 'a', '$': 's', '€': 'e', '!': 'i', '|': 'i',
})

_MOD_PALABRAS_PROHIBIDAS = (
    # Groserías, obscenidades e insultos (ES / MX)
    'puto', 'puta', 'putos', 'putas', 'putazo', 'putazos', 'putiza', 'putada', 'putear',
    'pendejo', 'pendeja', 'pendejos', 'pendejas', 'pendejada', 'pendejadas',
    'cabron', 'cabrona', 'cabrones', 'cabronas',
    'chingar', 'chinga', 'chingada', 'chingado', 'chingados', 'chingon', 'chingona',
    'chingues', 'chingatumadre', 'chingas', 'chinguen', 'chingadera',
    'verga', 'vergas', 'vergazo', 'vergazos', 'verguenza', 'valeverga', 'alaverga', 'alv',
    'culero', 'culera', 'culeros', 'culeras', 'culo', 'culos',
    'coger', 'cojer', 'mamada', 'mamadas', 'mamon', 'mamona', 'mamones', 'mamar',
    'mierda', 'mierdas', 'mierdero',
    'joto', 'jotos', 'maricon', 'maricones', 'marica', 'maricas',
    'pinche', 'pinches', 'huevon', 'huevona', 'huevones', 'webon', 'wevon',
    'ojete', 'ojetes', 'estupido', 'estupida', 'estupidos', 'estupidas',
    'idiota', 'idiotas', 'imbecil', 'imbeciles', 'tarado', 'tarada', 'tarados',
    'baboso', 'babosa', 'babosos', 'malparido', 'malparida',
    'hijodeputa', 'hijueputa', 'hdp', 'ctm', 'ptm', 'vrg',
    'perra', 'perras', 'zorra', 'zorras', 'prostituta', 'prostitutas', 'ramera',
    'nalgas', 'pene', 'vagina', 'porno', 'pornografia', 'follar', 'follada', 'masturbar', 'orgasmo',
    # Insultos / obscenidades (EN)
    'fuck', 'fucking', 'fucker', 'motherfucker', 'shit', 'bullshit', 'bitch', 'bitches',
    'asshole', 'bastard', 'dick', 'cock', 'pussy', 'whore', 'slut', 'cunt', 'stfu', 'wtf',
    # Racismo, discriminación racial y discurso de odio
    'nigga', 'niggas', 'nigger', 'niggers', 'beaner', 'beaners', 'spic', 'spics',
    'wetback', 'chink', 'gook', 'kike', 'faggot', 'fag', 'retard', 'retarded',
    'naco', 'naca', 'nacos', 'nacas', 'prieto', 'prieta', 'prietos', 'prietas',
    'sudaca', 'sudacas', 'mongolico', 'mongolica', 'retrasado', 'retrasada', 'subnormal',
)

# Excluir "verguenza" de la lista prohibida (es palabra normal en español)
_MOD_PALABRAS_PROHIBIDAS = tuple(p for p in _MOD_PALABRAS_PROHIBIDAS if p != 'verguenza')

_MOD_FRASES_PROHIBIDAS = (
    'hijo de puta', 'hija de puta', 'hijos de puta', 'chinga tu madre', 'chinga a tu madre',
    'chingue a su madre', 'vete a la verga', 'a la verga', 'me vale verga', 'vale verga',
    'negro de mierda', 'negros de mierda', 'pinche negro', 'pinches negros', 'maldito negro',
    'malditos negros', 'indio de mierda', 'indios de mierda', 'pinche indio', 'pinches indios',
    'indio pata rajada', 'pata rajada', 'color carton', 'piel carton', 'color humilde',
    'raza inferior', 'raza de mierda', 'basura humana', 'escoria humana',
    'fuera los negros', 'fuera los indios', 'fuera los extranjeros', 'muerte a los',
    'maten a los', 'odio a los negros', 'odio a los indios', 'odio a los judios',
    'odio a los chinos', 'odio a los extranjeros', 'odio a los gays', 'malditos inmigrantes',
    'malditos extranjeros', 'cholo de mierda', 'pinche cholo', 'mugroso indio',
)

_MOD_REGEX_PALABRAS = re.compile(
    r'\b(?:' + '|'.join(re.escape(p) for p in _MOD_PALABRAS_PROHIBIDAS) + r')\b',
    re.IGNORECASE
)
_MOD_REGEX_FRASES = re.compile(
    r'\b(?:' + '|'.join(re.escape(f) for f in _MOD_FRASES_PROHIBIDAS) + r')\b',
    re.IGNORECASE
)

def _normalizar_para_moderacion(texto):
    """Genera variantes normalizadas (sin acentos, sin leetspeak, sin letras estiradas ni separadas)."""
    if not texto:
        return []
    nfd = unicodedata.normalize("NFD", str(texto).lower())
    sin_acentos = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    sin_leet = sin_acentos.translate(_MOD_LEET_MAP)

    # 0. Variante solo letras sin dígitos (detecta "Puto123", "Naco99", etc.)
    solo_letras = re.sub(r'[^a-z]+', ' ', sin_acentos).strip()
    solo_letras = re.sub(r'\s+', ' ', solo_letras)

    # 1. Texto normal separado por espacios (con conversión leetspeak)
    limpio = re.sub(r'[^a-z0-9]+', ' ', sin_leet).strip()
    limpio = re.sub(r'\s+', ' ', limpio)

    # 2. Colapsar letras repetidas (ej. "pendejooo" -> "pendejo", "puuuuto" -> "puto")
    colapsado_3 = re.sub(r'([a-z])\1{2,}', r'\1', limpio)
    colapsado_2 = re.sub(r'([a-z])\1+', r'\1', limpio)

    # 3. Detectar evasión con letras separadas (ej. "p.u.t.o", "p u t o", "n-i-g-g-a")
    def _unir_deletreo(match):
        return re.sub(r'[^a-z]+', '', match.group(0))

    deletreo = re.sub(r'(?<![a-z])(?:[a-z][^a-z0-9]+){2,}[a-z](?![a-z])', _unir_deletreo, sin_leet)
    deletreo = re.sub(r'[^a-z0-9]+', ' ', deletreo).strip()
    deletreo = re.sub(r'\s+', ' ', deletreo)

    return [solo_letras, limpio, colapsado_3, colapsado_2, deletreo]

def _moderacion_ia_semantica(texto):
    """Capa 2: Verificación semántica rápida con Gemini para detectar racismo/ofensas sutiles."""
    client = get_gemini_client()
    if not client:
        return True
    prompt = (
        "Eres un moderador estricto de reseñas de comercios universitarios.\n"
        "Evalúa si el siguiente texto contiene: lenguaje obsceno, groserías, insultos personales, "
        "contenido sexual explícito, acoso, racismo, discriminación racial/étnica, xenofobia o discurso de odio.\n"
        "IMPORTANTE: Las críticas respetuosas sobre un negocio (ej. servicio lento, precios altos, mala comida) "
        "son válidas y deben ser APROBADO.\n"
        "Responde ÚNICAMENTE con una sola palabra exacta: APROBADO o BLOQUEADO.\n\n"
        f"Texto a evaluar:\n\"\"\"{texto[:700]}\"\"\""
    )
    try:
        resp = client.models.generate_content(
            model='gemini-3.5-flash-lite',
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.0,
                max_output_tokens=16,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True)
            )
        )
        salida = (resp.text or "").strip().upper()
        if "BLOQUEADO" in salida:
            return False
    except Exception as e:
        app.logger.warning(f"[MODERACION IA]: No disponible ({e}); usando filtro local.")
    return True

def moderar_comentario_texto(autor, comentario):
    """
    Valida al instante que autor y comentario estén libres de lenguaje obsceno, grosero o racista.
    Devuelve (permitido: bool, motivo: str).
    """
    combinado = f"{autor or ''} {comentario or ''}".strip()
    if not combinado:
        return True, ""

    # Capa 1: filtro instantáneo determinista (0 ms, siempre activo)
    for variante in _normalizar_para_moderacion(combinado):
        if _MOD_REGEX_FRASES.search(variante) or _MOD_REGEX_PALABRAS.search(variante):
            return False, (
                "Tu comentario fue bloqueado al instante por contener lenguaje obsceno, "
                "grosero, racista o discriminatorio. Por favor mantén un trato respetuoso."
            )

    # Capa 2: verificación semántica con IA para ofensas o racismo implícito
    if not _moderacion_ia_semantica(combinado):
        return False, (
            "Tu comentario fue bloqueado por nuestro sistema de moderación por contener "
            "expresiones ofensivas, racistas o irrespetuosas. Por favor modifícalo e intenta de nuevo."
        )

    return True, ""

@app.route('/perfil/<int:local_id>/comentar', methods=['POST'])
def comentar_local(local_id):
    autor = request.form.get('autor', '').strip()[:80]
    comentario = request.form.get('comentario', '').strip()[:600]
    cal_raw = request.form.get('calificacion', '5').strip()
    try:
        calificacion = max(1, min(5, int(cal_raw)))
    except ValueError:
        calificacion = 5

    if not autor or not comentario:
        flash("Por favor escribe tu nombre y un comentario antes de enviar.", "warning")
        return redirect(url_for('perfil', local_id=local_id) + '#comentarios')

    # Moderación instantánea (obscenidades, groserías, racismo o discriminación)
    permitido, motivo_bloqueo = moderar_comentario_texto(autor, comentario)
    if not permitido:
        flash(motivo_bloqueo, "danger")
        return redirect(url_for('perfil', local_id=local_id) + '#comentarios')

    # Anti-spam básico: 20 segundos entre comentarios en la misma sesión
    ultimo_ts = float(session.get('ultimo_comentario_ts', 0))
    if time.time() - ultimo_ts < 20:
        flash("Espera unos segundos antes de publicar otro comentario.", "warning")
        return redirect(url_for('perfil', local_id=local_id) + '#comentarios')

    conn = get_db_connection()
    try:
        existe = conn.execute('SELECT id FROM locales WHERE id = ?', (local_id,)).fetchone()
        if not existe:
            return redirect(url_for('directorio'))
        conn.execute(
            '''
            INSERT INTO comentarios_locales (local_id, autor, calificacion, comentario, visible, fecha)
            VALUES (?, ?, ?, ?, 1, ?)
            ''',
            (local_id, autor, calificacion, comentario, datetime.now().strftime('%Y-%m-%d %H:%M'))
        )
        conn.commit()
    finally:
        conn.close()

    session['ultimo_comentario_ts'] = time.time()
    flash("¡Gracias! Tu comentario se publicó correctamente.", "success")
    return redirect(url_for('perfil', local_id=local_id) + '#comentarios')

@app.route('/credencial', methods=['GET', 'POST'])
def credencial():
    if request.method == 'POST':
        nombre = request.form.get('nombre', '').strip().title()
        matricula = request.form.get('matricula', '').strip().replace(' ', '')
        correo = request.form.get('correo', '').strip().lower().replace(' ', '')
        telefono = request.form.get('telefono', '').strip()
        carrera = request.form.get('carrera', '').strip()
        semestre = request.form.get('semestre', '').strip()

        if not (nombre and matricula and correo and telefono and carrera and semestre):
            flash("Por favor completa todos los campos obligatorios.", "warning")
            return redirect(url_for('credencial'))

        if request.form.get('acepto_privacidad') != '1':
            flash("Debes aceptar el aviso de privacidad para continuar con tu solicitud.", "warning")
            return redirect(url_for('credencial'))

        if carrera not in CATALOGO_CARRERAS:
            flash("La carrera seleccionada no es válida.", "danger")
            return redirect(url_for('credencial'))

        archivo_foto = request.files.get('foto')
        archivo_credencial = request.files.get('credencial')

        if not archivo_foto or not archivo_credencial or not archivo_foto.filename or not archivo_credencial.filename:
            flash("Ambos archivos (Foto y Credencial) son obligatorios.", "warning")
            return redirect(url_for('credencial'))

        if not archivo_permitido(archivo_foto.filename, ALLOWED_IMG_EXTENSIONS):
            flash("Formato de foto no válido. Solo se admiten JPG, JPEG o PNG.", "danger")
            return redirect(url_for('credencial'))

        if not archivo_permitido(archivo_credencial.filename, ALLOWED_DOC_EXTENSIONS):
            flash("Formato de credencial no válido. Solo se admiten JPG, PNG o PDF.", "danger")
            return redirect(url_for('credencial'))

        safe_matricula = secure_filename(matricula)
        if not safe_matricula:
            flash("La matrícula ingresada contiene caracteres no válidos.", "danger")
            return redirect(url_for('credencial'))

        timestamp = int(time.time())
        ext_foto = archivo_foto.filename.rsplit(".", 1)[1].lower()
        nombre_archivo_foto = f"foto_{safe_matricula}_{timestamp}.{ext_foto}"
        ruta_guardada_foto = os.path.join(FOTOS_FOLDER, nombre_archivo_foto)

        ext_cred = archivo_credencial.filename.rsplit(".", 1)[1].lower()
        nombre_archivo_cred = f"credencial_{safe_matricula}_{timestamp}.{ext_cred}"
        ruta_guardada_cred = os.path.join(CREDENCIALES_FOLDER, nombre_archivo_cred)

        archivo_foto.save(ruta_guardada_foto)
        archivo_credencial.save(ruta_guardada_cred)

        datos_alumno = {
            "nombre": nombre,
            "matricula": matricula,
            "correo": correo,
            "telefono": telefono,
            "carrera": carrera,
            "semestre": semestre
        }

        exito = False
        try:
            exito, mensaje = registrar_solicitud_db(datos_alumno, nombre_archivo_foto, nombre_archivo_cred)
            if exito:
                session['ultima_solicitud_spe'] = {
                    'nombre': nombre,
                    'matricula': matricula,
                    'carrera': carrera,
                    'fecha': datetime.now().strftime('%d/%m/%Y %H:%M')
                }
                flash(mensaje, "success")
            else:
                tipo_alerta = "warning" if "ya se encuentra registrada" in mensaje else "danger"
                flash(mensaje, tipo_alerta)
        except Exception:
            flash("El sistema de registro no se encuentra disponible en este momento. Por favor, intenta en otro momento.", "danger")
        finally:
            if not exito:
                for ruta in (ruta_guardada_foto, ruta_guardada_cred):
                    if os.path.exists(ruta):
                        try:
                            os.remove(ruta)
                        except OSError:
                            pass

        return redirect(url_for('credencial'))

    confirmacion_solicitud = session.pop('ultima_solicitud_spe', None)
    confirmacion_reimpresion = session.pop('ultima_reimpresion_spe', None)
    conn = get_db_connection()
    try:
        total_locales = conn.execute('SELECT COUNT(*) FROM locales').fetchone()[0]
    finally:
        conn.close()

    return render_template(
        'credencial.html',
        total_locales=total_locales,
        confirmacion_solicitud=confirmacion_solicitud,
        confirmacion_reimpresion=confirmacion_reimpresion
    )

@app.route('/credencial/reimpresion', methods=['POST'])
def solicitar_reimpresion():
    """Registra una solicitud de reimpresión de Membresía SPE por extravío o daño ($70 MXN)."""
    matricula = request.form.get('matricula', '').strip().replace(' ', '')
    nombre = request.form.get('nombre', '').strip().title()
    telefono = request.form.get('telefono', '').strip()
    motivo = request.form.get('motivo', 'Extravío').strip()[:80]

    if not (matricula and nombre and telefono):
        flash("Por favor completa tu matrícula, nombre y teléfono para solicitar la reimpresión.", "warning")
        return redirect(url_for('credencial') + '#reimpresion')

    if request.form.get('acepto_costo_reimpresion') != '1':
        flash("Debes confirmar que conoces el costo de reimpresión ($70 MXN) para continuar.", "warning")
        return redirect(url_for('credencial') + '#reimpresion')

    safe_matricula = secure_filename(matricula)
    if not safe_matricula:
        flash("La matrícula ingresada contiene caracteres no válidos.", "danger")
        return redirect(url_for('credencial') + '#reimpresion')

    # Validar foto nueva opcional
    archivo_foto = request.files.get('foto_nueva')
    nombre_foto_nueva = ''
    ruta_foto_nueva = ''
    if archivo_foto and archivo_foto.filename:
        if not archivo_permitido(archivo_foto.filename, ALLOWED_IMG_EXTENSIONS):
            flash("Formato de foto no válido. Solo se admiten JPG, JPEG o PNG.", "danger")
            return redirect(url_for('credencial') + '#reimpresion')

    conn = get_db_connection()
    try:
        socio = conn.execute(
            "SELECT id, nombre, carrera FROM socios WHERE LOWER(REPLACE(id, ' ', '')) = LOWER(?) LIMIT 1",
            (matricula,)
        ).fetchone()
        solicitud_prev = conn.execute(
            "SELECT matricula, nombre, correo, carrera FROM solicitudes_credencial WHERE LOWER(REPLACE(matricula, ' ', '')) = LOWER(?) ORDER BY id DESC LIMIT 1",
            (matricula,)
        ).fetchone()

        if not socio and not solicitud_prev:
            flash("No encontramos una Membresía SPE previa con esa matrícula. Si es tu primera vez, usa la pestaña 'Solicitar'.", "warning")
            return redirect(url_for('credencial') + '#reimpresion')

        pendiente = conn.execute(
            "SELECT id FROM solicitudes_reimpresion WHERE LOWER(REPLACE(matricula, ' ', '')) = LOWER(?) AND UPPER(estatus) IN ('PENDIENTE', 'EN IMPRESION') LIMIT 1",
            (matricula,)
        ).fetchone()
        if pendiente:
            flash("Ya tienes una solicitud de reimpresión en proceso para esta matrícula. Revisa tu avance en 'Estatus'.", "warning")
            return redirect(url_for('credencial') + '#reimpresion')

        if archivo_foto and archivo_foto.filename:
            ext_f = archivo_foto.filename.rsplit(".", 1)[1].lower()
            nombre_foto_nueva = f"reimp_{safe_matricula}_{int(time.time())}.{ext_f}"
            ruta_foto_nueva = os.path.join(FOTOS_FOLDER, nombre_foto_nueva)
            archivo_foto.save(ruta_foto_nueva)

        carrera_final = (socio['carrera'] if socio else '') or (solicitud_prev['carrera'] if solicitud_prev else '')
        correo_final = solicitud_prev['correo'] if solicitud_prev else ''
        fecha_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        conn.execute(
            '''
            INSERT INTO solicitudes_reimpresion (
                fecha_registro, matricula, nombre, telefono, correo, carrera,
                motivo, foto_nueva, costo, estatus
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, '$70 MXN', 'PENDIENTE')
            ''',
            (fecha_str, matricula, nombre, telefono, correo_final, carrera_final, motivo, nombre_foto_nueva)
        )
        conn.commit()
    except Exception:
        if ruta_foto_nueva and os.path.exists(ruta_foto_nueva):
            try:
                os.remove(ruta_foto_nueva)
            except OSError:
                pass
        flash("No se pudo registrar la reimpresión en este momento. Intenta nuevamente.", "danger")
        return redirect(url_for('credencial') + '#reimpresion')
    finally:
        conn.close()

    session['ultima_reimpresion_spe'] = {
        'nombre': nombre,
        'matricula': matricula,
        'motivo': motivo,
        'costo': '$70 MXN',
        'fecha': datetime.now().strftime('%d/%m/%Y %H:%M')
    }
    flash("¡Solicitud de reimpresión registrada! Costo: $70 MXN.", "success")
    return redirect(url_for('credencial') + '#reimpresion')

def _enmascarar_nombre_publico(nombre):
    """Muestra primer nombre + iniciales de apellidos para proteger privacidad en consultas públicas."""
    partes = [p for p in str(nombre or '').strip().split() if p]
    if not partes:
        return "Estudiante SPE"
    if len(partes) == 1:
        return partes[0]
    iniciales = " ".join(f"{p[0].upper()}." for p in partes[1:])
    return f"{partes[0]} {iniciales}"

@app.route('/api/membresia/estatus', methods=['GET'])
def api_membresia_estatus():
    """Consulta rápida y segura del estatus de una Membresía SPE o solicitud por matrícula."""
    matricula = request.args.get('matricula', '').strip().replace(' ', '')
    if not matricula or len(matricula) < 3 or len(matricula) > 30:
        return jsonify({
            'encontrado': False,
            'estado_tipo': 'invalido',
            'mensaje': 'Ingresa una matrícula válida (al menos 3 caracteres).'
        }), 400

    conn = get_db_connection()
    try:
        socio = conn.execute(
            '''
            SELECT id, nombre, carrera, estatus, vigencia
            FROM socios
            WHERE LOWER(REPLACE(id, ' ', '')) = LOWER(?)
            LIMIT 1
            ''',
            (matricula,)
        ).fetchone()

        solicitud = conn.execute(
            '''
            SELECT nombre, matricula, carrera, semestre, estatus, fecha_registro
            FROM solicitudes_credencial
            WHERE LOWER(REPLACE(matricula, ' ', '')) = LOWER(?)
            ORDER BY id DESC
            LIMIT 1
            ''',
            (matricula,)
        ).fetchone()

        reimpresion = conn.execute(
            '''
            SELECT estatus, motivo, costo, fecha_registro
            FROM solicitudes_reimpresion
            WHERE LOWER(REPLACE(matricula, ' ', '')) = LOWER(?)
            ORDER BY id DESC
            LIMIT 1
            ''',
            (matricula,)
        ).fetchone()
    finally:
        conn.close()

    reimp_nota = ""
    if reimpresion:
        reimp_est = (reimpresion['estatus'] or 'PENDIENTE').strip().upper()
        reimp_nota = f" · Reimpresión ({reimpresion['costo'] or '$70 MXN'}): {reimp_est}"

    if socio:
        est_upper = (socio['estatus'] or 'ACTIVO').strip().upper()
        es_activo = (est_upper == 'ACTIVO')
        msg_base = (
            '¡Tu Membresía SPE está ACTIVA! Puedes disfrutar de todos los descuentos en comercios participantes.'
            if es_activo
            else 'Tu Membresía SPE aparece como INACTIVA. Acércate al capítulo SPE UNACAR para renovarla.'
        )
        if reimp_nota:
            msg_base += f" Además tienes una solicitud de reimpresión en estatus: {(reimpresion['estatus'] or 'PENDIENTE').upper()} ({reimpresion['costo'] or '$70 MXN'})."
        return jsonify({
            'encontrado': True,
            'estado_tipo': 'socio_activo' if es_activo else 'socio_inactivo',
            'estatus': est_upper,
            'matricula': socio['id'],
            'nombre': _enmascarar_nombre_publico(socio['nombre']),
            'carrera': socio['carrera'] or '',
            'vigencia': (socio['vigencia'] or 'Vigente') + reimp_nota,
            'mensaje': msg_base
        })

    if solicitud:
        est_sol = (solicitud['estatus'] or 'PENDIENTE').strip().upper()
        mensajes_sol = {
            'PENDIENTE': 'Recibimos tu solicitud y está en revisión por el equipo SPE UNACAR.',
            'APROBADA': 'Tu solicitud fue aprobada y está en proceso de activación / impresión.',
            'EN IMPRESION': 'Tu credencial física SPE está en proceso de impresión.',
            'LISTA': '¡Tu credencial SPE ya está lista para entrega! Comunícate con el capítulo SPE.',
            'ENTREGADA': 'Tu credencial fue marcada como entregada.',
            'RECHAZADA': 'Hubo un problema con los documentos de tu solicitud. Contacta al capítulo SPE UNACAR.'
        }
        msg_sol = mensajes_sol.get(est_sol, f'Tu solicitud se encuentra en estatus: {est_sol}.')
        if reimp_nota:
            msg_sol += f" Reimpresión en estatus: {(reimpresion['estatus'] or 'PENDIENTE').upper()} ({reimpresion['costo'] or '$70 MXN'})."
        return jsonify({
            'encontrado': True,
            'estado_tipo': 'solicitud',
            'estatus': est_sol,
            'matricula': solicitud['matricula'],
            'nombre': _enmascarar_nombre_publico(solicitud['nombre']),
            'carrera': solicitud['carrera'] or '',
            'fecha_registro': (solicitud['fecha_registro'] or '') + reimp_nota,
            'mensaje': msg_sol
        })

    return jsonify({
        'encontrado': False,
        'estado_tipo': 'no_encontrado',
        'matricula': matricula,
        'mensaje': 'No encontramos ninguna solicitud ni membresía registrada con esa matrícula. Puedes solicitarla ahora mismo.'
    })

@app.route('/validar')
def validar_socio():
    socio_id = request.args.get('id', '').strip()
    socio = None
    if socio_id:
        conn = get_db_connection()
        try:
            socio = conn.execute('SELECT * FROM socios WHERE id = ?', (socio_id,)).fetchone()
        finally:
            conn.close()
    return render_template('validar.html', socio=socio)

@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if session.get("admin_logged_in"):
        return redirect(url_for("admin"))

    next_url = request.args.get("next") or request.form.get("next") or ""
    if not next_url.startswith("/admin") or next_url.startswith("//"):
        next_url = url_for("admin")

    if request.method == 'POST':
        ip = _cliente_ip()
        if _login_bloqueado(ip):
            flash("Demasiados intentos fallidos. Espera 5 minutos antes de volver a intentar.", "danger")
            return render_template('admin_login.html', next_url=next_url), 429

        usuario = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        valido, es_superadmin, usuario_canonico = _verificar_credenciales_admin(usuario, password)
        if valido:
            _limpiar_fallos_login(ip)
            session.clear()
            session.permanent = True
            session["admin_logged_in"] = True
            session["admin_user"] = usuario_canonico
            session["admin_is_superadmin"] = es_superadmin
            session["admin_csrf"] = secrets.token_urlsafe(32)
            rol_msg = " (Administrador Principal)" if es_superadmin else ""
            flash(f"Sesión iniciada correctamente como {usuario_canonico}{rol_msg}.", "success")
            return redirect(next_url)

        # Si el usuario corresponde a un dueño de comercio, redirigir a su portal propio
        comercio_acc = _verificar_credenciales_comercio(usuario, password)
        if comercio_acc:
            _limpiar_fallos_login(ip)
            session.clear()
            session.permanent = True
            session["comercio_logged_in"] = True
            session["comercio_user"] = comercio_acc["username"]
            session["comercio_local_id"] = comercio_acc["local_id"]
            session["comercio_csrf"] = secrets.token_urlsafe(32)
            flash(f"Bienvenido al panel de {comercio_acc['local_nombre']}.", "success")
            return redirect(url_for("comercio_panel"))

        _registrar_fallo_login(ip)
        flash("Usuario o contraseña incorrectos.", "danger")
        return render_template('admin_login.html', next_url=next_url, username=usuario), 401

    return render_template('admin_login.html', next_url=next_url)

@app.route('/comercio/login', methods=['GET', 'POST'])
def comercio_login():
    if session.get("comercio_logged_in") and session.get("comercio_local_id"):
        return redirect(url_for("comercio_panel"))

    if request.method == 'POST':
        ip = _cliente_ip()
        if _login_bloqueado(ip):
            flash("Demasiados intentos fallidos. Espera 5 minutos antes de volver a intentar.", "danger")
            return render_template('comercio_login.html'), 429

        usuario = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        comercio_acc = _verificar_credenciales_comercio(usuario, password)
        if comercio_acc:
            _limpiar_fallos_login(ip)
            session.clear()
            session.permanent = True
            session["comercio_logged_in"] = True
            session["comercio_user"] = comercio_acc["username"]
            session["comercio_local_id"] = comercio_acc["local_id"]
            session["comercio_csrf"] = secrets.token_urlsafe(32)
            flash(f"Bienvenido al panel de {comercio_acc['local_nombre']}.", "success")
            return redirect(url_for("comercio_panel"))

        _registrar_fallo_login(ip)
        flash("Usuario o contraseña de comercio incorrectos.", "danger")
        return render_template('comercio_login.html', username=usuario), 401

    return render_template('comercio_login.html')

@app.route('/comercio/logout', methods=['POST'])
@comercio_required
def comercio_logout():
    if not _validar_comercio_csrf():
        flash("Solicitud inválida. Intenta cerrar sesión nuevamente.", "danger")
        return redirect(url_for("comercio_panel"))
    session.clear()
    flash("Has cerrado sesión correctamente.", "success")
    return redirect(url_for("comercio_login"))

@app.route('/comercio/panel', methods=['GET', 'POST'])
@comercio_required
def comercio_panel():
    """Portal exclusivo para que un comercio edite SOLO su propio perfil, vea visitas y responda comentarios."""
    local_id = int(session["comercio_local_id"])
    conn = get_db_connection()
    try:
        if request.method == 'POST':
            if not _validar_comercio_csrf():
                flash("Token de seguridad inválido. Recarga la página e intenta de nuevo.", "danger")
                return redirect(url_for('comercio_panel'))

            action = request.form.get('action')

            if action == 'guardar_mi_local':
                _, nombre = _guardar_datos_local(conn, request.form, request.files, target_local_id=local_id)
                conn.commit()
                invalidar_cache_asistente()
                flash(f"Los cambios de '{nombre}' se guardaron y ya son visibles en el directorio.", "success")
                return redirect(url_for('comercio_panel', tab='tab-editar'))

            elif action == 'responder_comentario':
                com_id = request.form.get('comentario_id', '').strip()
                respuesta = request.form.get('respuesta_local', '').strip()[:500]
                if respuesta:
                    permitido_resp, motivo_resp = moderar_comentario_texto("Comercio", respuesta)
                    if not permitido_resp:
                        flash(motivo_resp, "danger")
                        return redirect(url_for('comercio_panel', tab='tab-comentarios'))
                if com_id.isdigit():
                    conn.execute(
                        '''
                        UPDATE comentarios_locales
                        SET respuesta_local = ?, fecha_respuesta = ?
                        WHERE id = ? AND local_id = ?
                        ''',
                        (respuesta, datetime.now().strftime('%Y-%m-%d %H:%M') if respuesta else '', int(com_id), local_id)
                    )
                    conn.commit()
                    flash("Respuesta guardada en el comentario.", "success")
                return redirect(url_for('comercio_panel', tab='tab-comentarios'))

            elif action == 'toggle_comentario':
                com_id = request.form.get('comentario_id', '').strip()
                if com_id.isdigit():
                    row = conn.execute(
                        'SELECT visible FROM comentarios_locales WHERE id = ? AND local_id = ?',
                        (int(com_id), local_id)
                    ).fetchone()
                    if row:
                        nuevo_vis = 0 if row['visible'] == 1 else 1
                        conn.execute(
                            'UPDATE comentarios_locales SET visible = ? WHERE id = ? AND local_id = ?',
                            (nuevo_vis, int(com_id), local_id)
                        )
                        conn.commit()
                        flash("Comentario visible en tu perfil." if nuevo_vis == 1 else "Comentario ocultado de tu perfil público.", "success")
                return redirect(url_for('comercio_panel', tab='tab-comentarios'))

            return redirect(url_for('comercio_panel'))

        local = conn.execute('SELECT * FROM locales WHERE id = ?', (local_id,)).fetchone()
        if not local:
            session.clear()
            flash("El comercio asociado a tu cuenta ya no existe.", "danger")
            return redirect(url_for('comercio_login'))

        especiales = [
            dict(r) for r in conn.execute(
                'SELECT titulo, descripcion, precio, foto, terminos FROM especiales_locales WHERE local_id = ?',
                (local_id,)
            ).fetchall()
        ]
        fotos_galeria = conn.execute('SELECT foto FROM fotos_locales WHERE local_id = ?', (local_id,)).fetchall()
        comentarios = conn.execute(
            'SELECT * FROM comentarios_locales WHERE local_id = ? ORDER BY id DESC',
            (local_id,)
        ).fetchall()

        hoy_str = datetime.now().strftime('%Y-%m-%d')
        hace_7_str = (datetime.now() - timedelta(days=6)).strftime('%Y-%m-%d')

        visitas_total = conn.execute('SELECT COUNT(*) FROM visitas_locales WHERE local_id = ?', (local_id,)).fetchone()[0]
        visitas_hoy = conn.execute('SELECT COUNT(*) FROM visitas_locales WHERE local_id = ? AND dia = ?', (local_id, hoy_str)).fetchone()[0]
        visitas_7d = conn.execute('SELECT COUNT(*) FROM visitas_locales WHERE local_id = ? AND dia >= ?', (local_id, hace_7_str)).fetchone()[0]

        rows_por_dia = conn.execute(
            'SELECT dia, COUNT(*) AS total FROM visitas_locales WHERE local_id = ? AND dia >= ? GROUP BY dia',
            (local_id, hace_7_str)
        ).fetchall()
        mapa_dias = {r['dia']: r['total'] for r in rows_por_dia}
    finally:
        conn.close()

    # Serie de últimos 7 días para gráfica de barras
    serie_7d = []
    max_dia = 1
    for offset in range(6, -1, -1):
        d_obj = datetime.now() - timedelta(days=offset)
        d_iso = d_obj.strftime('%Y-%m-%d')
        cnt = mapa_dias.get(d_iso, 0)
        if cnt > max_dia:
            max_dia = cnt
        serie_7d.append({'dia': d_obj.strftime('%d/%m'), 'total': cnt})
    for item in serie_7d:
        item['pct'] = int(round((item['total'] / max_dia) * 100)) if max_dia > 0 else 0

    visibles = [c for c in comentarios if c['visible'] == 1]
    promedio_cal = round(sum((c['calificacion'] or 5) for c in visibles) / len(visibles), 1) if visibles else 0

    tabs_validas = {'tab-dashboard', 'tab-editar', 'tab-comentarios'}
    active_tab = request.args.get('tab', 'tab-dashboard')
    if active_tab not in tabs_validas:
        active_tab = 'tab-dashboard'

    return render_template(
        'comercio_panel.html',
        local=local,
        especiales=especiales,
        fotos_galeria=fotos_galeria,
        comentarios=comentarios,
        visitas_total=visitas_total,
        visitas_hoy=visitas_hoy,
        visitas_7d=visitas_7d,
        serie_7d=serie_7d,
        promedio_cal=promedio_cal,
        total_comentarios=len(comentarios),
        condiciones_default=CONDICIONES_DEFAULT,
        csrf_token=_get_comercio_csrf(),
        comercio_user=session.get('comercio_user', ''),
        active_tab=active_tab
    )

@app.route('/admin/logout', methods=['POST'])
@admin_required
def admin_logout():
    if not _validar_csrf():
        flash("Solicitud inválida. Intenta cerrar sesión nuevamente.", "danger")
        return redirect(url_for("admin"))
    session.clear()
    flash("Has cerrado sesión correctamente.", "success")
    return redirect(url_for("admin_login"))

@app.route('/admin/archivo/<tipo>/<path:filename>')
@admin_required
def admin_archivo(tipo, filename):
    """Sirve fotos y credenciales institucionales subidas solo a administradores con permiso de solicitudes."""
    permisos = _obtener_permisos_actuales()
    if not permisos.get('perm_solicitudes'):
        abort(403)
    safe_file = secure_filename(os.path.basename(filename))
    if not safe_file or safe_file != filename:
        abort(404)
    if tipo == 'foto':
        carpeta = FOTOS_FOLDER
    elif tipo == 'credencial':
        carpeta = CREDENCIALES_FOLDER
    else:
        abort(404)
    ruta = os.path.join(carpeta, safe_file)
    if not os.path.isfile(ruta):
        abort(404)
    return send_from_directory(carpeta, safe_file)

@app.route('/admin', methods=['GET', 'POST'])
@admin_required
def admin():
    permisos = _obtener_permisos_actuales()
    conn = get_db_connection()
    try:
        if request.method == 'POST':
            if not _validar_csrf():
                flash("Token de seguridad inválido o expirado. Recarga la página e intenta de nuevo.", "danger")
                return redirect(url_for('admin'))

            action = request.form.get('action')
            target_tab = request.form.get('active_tab', '').strip()

            if action == 'guardar_socio':
                socio_id = request.form.get('id', '').strip()
                nombre = request.form.get('nombre', '').strip()
                carrera = request.form.get('carrera', '').strip()
                estatus = request.form.get('estatus', '').strip()
                vigencia = request.form.get('vigencia', '').strip()
                if not socio_id:
                    flash("El ID / Matrícula del socio es obligatorio.", "warning")
                    return redirect(url_for('admin', tab='tab-socio-form'))

                existente = conn.execute('SELECT foto FROM socios WHERE id = ?', (socio_id,)).fetchone()
                if existente and not permisos['perm_socios_modificar']:
                    flash("No tienes permiso para modificar socios existentes.", "danger")
                    return redirect(url_for('admin', tab='tab-socios-lista'))
                if not existente and not permisos['perm_socios_agregar']:
                    flash("No tienes permiso para agregar nuevos socios.", "danger")
                    return redirect(url_for('admin', tab='tab-socios-lista'))

                foto = request.files.get('foto')
                filename = None

                if foto and foto.filename != '':
                    ext = os.path.splitext(foto.filename)[1].lower()
                    safe_id = secure_filename(socio_id) or "socio"
                    filename = secure_filename(f"{safe_id}_{int(time.time())}{ext}")
                    foto.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))

                if existente:
                    if not filename:
                        filename = existente['foto']
                    elif existente['foto'] and existente['foto'] != filename:
                        old_path = os.path.join(app.config['UPLOAD_FOLDER'], existente['foto'])
                        if os.path.exists(old_path):
                            os.remove(old_path)

                conn.execute('''
                    INSERT INTO socios (id, nombre, carrera, estatus, vigencia, foto)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        nombre=excluded.nombre, carrera=excluded.carrera,
                        estatus=excluded.estatus, vigencia=excluded.vigencia,
                        foto=COALESCE(excluded.foto, socios.foto)
                ''', (socio_id, nombre, carrera, estatus, vigencia, filename))
                conn.commit()
                flash(f"Socio {nombre} ({socio_id}) guardado correctamente.", "success")
                return redirect(url_for('admin', tab='tab-socios-lista'))

            elif action == 'toggle_estatus_socio':
                if not permisos['perm_socios_modificar']:
                    flash("No tienes permiso para modificar el estatus de socios.", "danger")
                    return redirect(url_for('admin', tab='tab-socios-lista'))
                socio_id = request.form.get('socio_id', '').strip()
                if socio_id:
                    row = conn.execute('SELECT nombre, estatus FROM socios WHERE id = ?', (socio_id,)).fetchone()
                    if row:
                        nuevo_estatus = 'INACTIVO' if (row['estatus'] or '').upper() == 'ACTIVO' else 'ACTIVO'
                        conn.execute('UPDATE socios SET estatus = ? WHERE id = ?', (nuevo_estatus, socio_id))
                        conn.commit()
                        flash(f"Socio {row['nombre']} ({socio_id}) ahora está {nuevo_estatus}.", "success")
                return redirect(url_for('admin', tab='tab-socios-lista'))

            elif action == 'eliminar_socio':
                if not permisos['perm_socios_eliminar']:
                    flash("No tienes permiso para eliminar socios.", "danger")
                    return redirect(url_for('admin', tab='tab-socios-lista'))
                socio_id = request.form.get('socio_id', '').strip()
                if socio_id:
                    row = conn.execute('SELECT foto FROM socios WHERE id = ?', (socio_id,)).fetchone()
                    if row and row['foto']:
                        foto_path = os.path.join(app.config['UPLOAD_FOLDER'], row['foto'])
                        if os.path.exists(foto_path):
                            os.remove(foto_path)
                    conn.execute('DELETE FROM socios WHERE id = ?', (socio_id,))
                    conn.commit()
                    flash(f"Socio {socio_id} eliminado.", "success")
                return redirect(url_for('admin', tab='tab-socios-lista'))

            elif action == 'aprobar_solicitud':
                if not permisos['perm_solicitudes']:
                    flash("No tienes permiso para gestionar solicitudes.", "danger")
                    return redirect(url_for('admin'))
                sol_id = request.form.get('solicitud_id', '').strip()
                vigencia_in = request.form.get('vigencia', '').strip()
                notas_in = request.form.get('notas', '').strip()
                if not vigencia_in:
                    vigencia_in = (datetime.now() + timedelta(days=365)).strftime('%d/%m/%Y')

                if sol_id.isdigit():
                    sol = conn.execute('SELECT * FROM solicitudes_credencial WHERE id = ?', (int(sol_id),)).fetchone()
                    if sol:
                        foto_socio = None
                        if sol['foto_rostro']:
                            origen_foto = os.path.join(FOTOS_FOLDER, sol['foto_rostro'])
                            if os.path.isfile(origen_foto):
                                ext = os.path.splitext(sol['foto_rostro'])[1].lower() or '.jpg'
                                safe_mat = secure_filename(sol['matricula']) or f"socio_{sol['id']}"
                                foto_socio = secure_filename(f"socio_{safe_mat}_{int(time.time())}{ext}")
                                destino_foto = os.path.join(app.config['UPLOAD_FOLDER'], foto_socio)
                                shutil.copy2(origen_foto, destino_foto)

                        existente = conn.execute('SELECT foto FROM socios WHERE id = ?', (sol['matricula'],)).fetchone()
                        if existente:
                            if not foto_socio:
                                foto_socio = existente['foto']
                            elif existente['foto'] and existente['foto'] != foto_socio:
                                old_path = os.path.join(app.config['UPLOAD_FOLDER'], existente['foto'])
                                if os.path.exists(old_path):
                                    os.remove(old_path)

                        conn.execute('''
                            INSERT INTO socios (id, nombre, carrera, estatus, vigencia, foto)
                            VALUES (?, ?, ?, 'ACTIVO', ?, ?)
                            ON CONFLICT(id) DO UPDATE SET
                                nombre=excluded.nombre,
                                carrera=excluded.carrera,
                                estatus='ACTIVO',
                                vigencia=excluded.vigencia,
                                foto=COALESCE(excluded.foto, socios.foto)
                        ''', (sol['matricula'], sol['nombre'], sol['carrera'], vigencia_in, foto_socio))

                        conn.execute(
                            'UPDATE solicitudes_credencial SET estatus = ?, notas = ? WHERE id = ?',
                            ('Aprobada', notas_in or f"Activado como socio (vigencia {vigencia_in})", int(sol_id))
                        )
                        conn.commit()
                        flash(f"Solicitud de {sol['nombre']} ({sol['matricula']}) aprobada y activada como socio.", "success")
                return redirect(url_for('admin', tab='tab-solicitudes'))

            elif action == 'rechazar_solicitud':
                if not permisos['perm_solicitudes']:
                    flash("No tienes permiso para gestionar solicitudes.", "danger")
                    return redirect(url_for('admin'))
                sol_id = request.form.get('solicitud_id', '').strip()
                notas_in = request.form.get('notas', '').strip()
                if sol_id.isdigit():
                    conn.execute(
                        'UPDATE solicitudes_credencial SET estatus = ?, notas = ? WHERE id = ?',
                        ('Rechazada', notas_in, int(sol_id))
                    )
                    conn.commit()
                    flash("Solicitud marcada como Rechazada.", "warning")
                return redirect(url_for('admin', tab='tab-solicitudes'))

            elif action == 'pendiente_solicitud':
                if not permisos['perm_solicitudes']:
                    flash("No tienes permiso para gestionar solicitudes.", "danger")
                    return redirect(url_for('admin'))
                sol_id = request.form.get('solicitud_id', '').strip()
                if sol_id.isdigit():
                    conn.execute(
                        'UPDATE solicitudes_credencial SET estatus = ? WHERE id = ?',
                        ('Pendiente de Validación', int(sol_id))
                    )
                    conn.commit()
                    flash("Solicitud devuelta a Pendiente de Validación.", "success")
                return redirect(url_for('admin', tab='tab-solicitudes'))

            elif action == 'guardar_nota_solicitud':
                if not permisos['perm_solicitudes']:
                    flash("No tienes permiso para editar notas de solicitudes.", "danger")
                    return redirect(url_for('admin'))
                sol_id = request.form.get('solicitud_id', '').strip()
                notas_in = request.form.get('notas', '').strip()
                if sol_id.isdigit():
                    conn.execute(
                        'UPDATE solicitudes_credencial SET notas = ? WHERE id = ?',
                        (notas_in, int(sol_id))
                    )
                    conn.commit()
                    flash("Nota de la solicitud actualizada.", "success")
                return redirect(url_for('admin', tab='tab-solicitudes'))

            elif action == 'eliminar_solicitud':
                if not (permisos['perm_solicitudes'] and permisos['perm_socios_eliminar']):
                    flash("No tienes permiso para eliminar solicitudes.", "danger")
                    return redirect(url_for('admin', tab='tab-solicitudes'))
                sol_id = request.form.get('solicitud_id', '').strip()
                if sol_id.isdigit():
                    sol = conn.execute(
                        'SELECT foto_rostro, credencial_inst FROM solicitudes_credencial WHERE id = ?',
                        (int(sol_id),)
                    ).fetchone()
                    if sol:
                        if sol['foto_rostro']:
                            p_foto = os.path.join(FOTOS_FOLDER, sol['foto_rostro'])
                            if os.path.exists(p_foto):
                                os.remove(p_foto)
                        if sol['credencial_inst']:
                            p_cred = os.path.join(CREDENCIALES_FOLDER, sol['credencial_inst'])
                            if os.path.exists(p_cred):
                                os.remove(p_cred)
                    conn.execute('DELETE FROM solicitudes_credencial WHERE id = ?', (int(sol_id),))
                    conn.commit()
                    flash("Solicitud eliminada correctamente.", "success")
                return redirect(url_for('admin', tab='tab-solicitudes'))

            elif action == 'guardar_local':
                local_id = request.form.get('local_id', '').strip()
                if local_id.isdigit() and not permisos['perm_locales_modificar']:
                    flash("No tienes permiso para modificar comercios existentes.", "danger")
                    return redirect(url_for('admin', tab='tab-locales-lista'))
                if not local_id.isdigit() and not permisos['perm_locales_agregar']:
                    flash("No tienes permiso para agregar nuevos comercios.", "danger")
                    return redirect(url_for('admin', tab='tab-locales-lista'))

                target_local_id, nombre = _guardar_datos_local(
                    conn,
                    request.form,
                    request.files,
                    target_local_id=int(local_id) if local_id.isdigit() else None
                )

                # Crear o actualizar usuario exclusivo del comercio si fue solicitado
                msg_extra = ""
                if request.form.get('habilitar_usuario_comercio') == '1':
                    com_user = request.form.get('comercio_username', '').strip()
                    com_pass = request.form.get('comercio_password', '')
                    com_activo = 1 if request.form.get('comercio_activo', '1') == '1' else 0
                    patriarca_user, _, _, _ = _obtener_config_admin()

                    if com_user:
                        if not re.match(r'^[A-Za-z0-9._-]{3,30}$', com_user):
                            flash("El usuario del comercio debe tener 3-30 caracteres (letras, números, ., _, -). El comercio sí se guardó.", "warning")
                        elif com_user.lower() == patriarca_user.lower():
                            flash("El usuario del comercio no puede coincidir con el administrador principal.", "warning")
                        else:
                            choca_admin = conn.execute(
                                'SELECT id FROM admin_users WHERE LOWER(username) = LOWER(?)',
                                (com_user,)
                            ).fetchone()
                            choca_otro = conn.execute(
                                'SELECT id FROM comercio_users WHERE LOWER(username) = LOWER(?) AND local_id != ?',
                                (com_user, target_local_id)
                            ).fetchone()
                            if choca_admin or choca_otro:
                                flash(f"El usuario '{com_user}' ya está en uso. El comercio se guardó, elige otro usuario.", "warning")
                            else:
                                cuenta_actual = conn.execute(
                                    'SELECT id FROM comercio_users WHERE local_id = ?',
                                    (target_local_id,)
                                ).fetchone()
                                if cuenta_actual:
                                    if com_pass:
                                        if len(com_pass) < 6:
                                            flash("La contraseña del comercio debe tener mínimo 6 caracteres.", "warning")
                                        else:
                                            conn.execute(
                                                'UPDATE comercio_users SET username = ?, password_hash = ?, activo = ? WHERE local_id = ?',
                                                (com_user, generate_password_hash(com_pass), com_activo, target_local_id)
                                            )
                                            msg_extra = f" | Acceso de comercio actualizado (usuario: {com_user})."
                                    else:
                                        conn.execute(
                                            'UPDATE comercio_users SET username = ?, activo = ? WHERE local_id = ?',
                                            (com_user, com_activo, target_local_id)
                                        )
                                        msg_extra = f" | Usuario de comercio actualizado ({com_user})."
                                else:
                                    if len(com_pass) < 6:
                                        flash("Para crear el acceso del comercio ingresa una contraseña de al menos 6 caracteres. El comercio sí se guardó.", "warning")
                                    else:
                                        conn.execute(
                                            '''
                                            INSERT INTO comercio_users (local_id, username, password_hash, activo, fecha_registro)
                                            VALUES (?, ?, ?, ?, ?)
                                            ''',
                                            (target_local_id, com_user, generate_password_hash(com_pass), com_activo, datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
                                        )
                                        msg_extra = f" | Acceso creado → Usuario: {com_user} (entra en /comercio/login)."

                conn.commit()
                invalidar_cache_asistente()
                flash(f"Comercio '{nombre}' guardado correctamente.{msg_extra}", "success")
                return redirect(url_for('admin', tab='tab-locales-lista'))

            elif action == 'eliminar_local':
                if not permisos['perm_locales_eliminar']:
                    flash("No tienes permiso para eliminar comercios.", "danger")
                    return redirect(url_for('admin', tab='tab-locales-lista'))
                local_id = request.form.get('local_id', '').strip()
                if local_id.isdigit():
                    row = conn.execute('SELECT foto_portada, foto_perfil, archivo_menu FROM locales WHERE id = ?', (local_id,)).fetchone()
                    if row:
                        for img_key in ['foto_portada', 'foto_perfil', 'archivo_menu']:
                            if row[img_key]:
                                f_path = os.path.join(app.config['UPLOAD_FOLDER'], row[img_key])
                                if os.path.exists(f_path):
                                    os.remove(f_path)
                    
                    g_rows = conn.execute('SELECT foto FROM fotos_locales WHERE local_id = ?', (local_id,)).fetchall()
                    for g in g_rows:
                        if g['foto']:
                            f_path = os.path.join(app.config['UPLOAD_FOLDER'], g['foto'])
                            if os.path.exists(f_path):
                                os.remove(f_path)

                    e_rows = conn.execute('SELECT foto FROM especiales_locales WHERE local_id = ?', (local_id,)).fetchall()
                    for e in e_rows:
                        if e['foto']:
                            f_path = os.path.join(app.config['UPLOAD_FOLDER'], e['foto'])
                            if os.path.exists(f_path):
                                os.remove(f_path)

                    conn.execute('DELETE FROM fotos_locales WHERE local_id = ?', (local_id,))
                    conn.execute('DELETE FROM especiales_locales WHERE local_id = ?', (local_id,))
                    conn.execute('DELETE FROM locales WHERE id = ?', (local_id,))
                    conn.commit()
                    invalidar_cache_asistente()
                    flash("Comercio eliminado correctamente.", "success")
                return redirect(url_for('admin', tab='tab-locales-lista'))

            elif action in ('crear_admin', 'editar_permisos_admin', 'toggle_admin', 'cambiar_password_admin', 'eliminar_admin'):
                if not session.get("admin_is_superadmin"):
                    flash("Acceso denegado: solo el administrador principal puede gestionar administradores.", "danger")
                    return redirect(url_for('admin'))

                patriarca_user, _, _, _ = _obtener_config_admin()

                if action == 'crear_admin':
                    nuevo_user = request.form.get('new_username', '').strip()
                    nuevo_nombre = request.form.get('new_nombre', '').strip() or nuevo_user
                    nuevo_pass = request.form.get('new_password', '')
                    perms_in = _leer_permisos_form(request.form)

                    if not re.match(r'^[A-Za-z0-9._-]{3,30}$', nuevo_user):
                        flash("El usuario debe tener entre 3 y 30 caracteres (solo letras, números, punto, guion o guion bajo).", "warning")
                        return redirect(url_for('admin', tab='tab-admins'))
                    if len(nuevo_pass) < 6:
                        flash("La contraseña del nuevo administrador debe tener al menos 6 caracteres.", "warning")
                        return redirect(url_for('admin', tab='tab-admins'))
                    if nuevo_user.lower() == patriarca_user.lower():
                        flash("No puedes crear un administrador con el mismo usuario que el administrador principal.", "danger")
                        return redirect(url_for('admin', tab='tab-admins'))

                    existente = conn.execute(
                        'SELECT id FROM admin_users WHERE LOWER(username) = LOWER(?)',
                        (nuevo_user,)
                    ).fetchone()
                    if existente:
                        flash(f"El usuario '{nuevo_user}' ya existe.", "warning")
                        return redirect(url_for('admin', tab='tab-admins'))

                    conn.execute('''
                        INSERT INTO admin_users (
                            username, nombre, password_hash, activo, creado_por, fecha_registro,
                            perm_socios_agregar, perm_socios_modificar, perm_socios_eliminar,
                            perm_locales_agregar, perm_locales_modificar, perm_locales_eliminar,
                            perm_solicitudes, perm_exportar_excel
                        )
                        VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ''', (
                        nuevo_user,
                        nuevo_nombre,
                        generate_password_hash(nuevo_pass),
                        session.get('admin_user', patriarca_user),
                        datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                        perms_in['perm_socios_agregar'],
                        perms_in['perm_socios_modificar'],
                        perms_in['perm_socios_eliminar'],
                        perms_in['perm_locales_agregar'],
                        perms_in['perm_locales_modificar'],
                        perms_in['perm_locales_eliminar'],
                        perms_in['perm_solicitudes'],
                        perms_in['perm_exportar_excel']
                    ))
                    conn.commit()
                    flash(f"Administrador '{nuevo_user}' creado con los permisos seleccionados.", "success")
                    return redirect(url_for('admin', tab='tab-admins'))

                elif action == 'editar_permisos_admin':
                    adm_id = request.form.get('admin_id', '').strip()
                    perms_in = _leer_permisos_form(request.form)
                    if adm_id.isdigit():
                        row = conn.execute('SELECT username FROM admin_users WHERE id = ?', (int(adm_id),)).fetchone()
                        if row:
                            conn.execute('''
                                UPDATE admin_users SET
                                    perm_socios_agregar=?, perm_socios_modificar=?, perm_socios_eliminar=?,
                                    perm_locales_agregar=?, perm_locales_modificar=?, perm_locales_eliminar=?,
                                    perm_solicitudes=?, perm_exportar_excel=?
                                WHERE id=?
                            ''', (
                                perms_in['perm_socios_agregar'],
                                perms_in['perm_socios_modificar'],
                                perms_in['perm_socios_eliminar'],
                                perms_in['perm_locales_agregar'],
                                perms_in['perm_locales_modificar'],
                                perms_in['perm_locales_eliminar'],
                                perms_in['perm_solicitudes'],
                                perms_in['perm_exportar_excel'],
                                int(adm_id)
                            ))
                            conn.commit()
                            flash(f"Permisos actualizados para '{row['username']}'.", "success")
                    return redirect(url_for('admin', tab='tab-admins'))

                elif action == 'toggle_admin':
                    adm_id = request.form.get('admin_id', '').strip()
                    if adm_id.isdigit():
                        row = conn.execute('SELECT username, activo FROM admin_users WHERE id = ?', (int(adm_id),)).fetchone()
                        if row:
                            nuevo_estado = 0 if row['activo'] == 1 else 1
                            conn.execute('UPDATE admin_users SET activo = ? WHERE id = ?', (nuevo_estado, int(adm_id)))
                            conn.commit()
                            etiqueta = "ACTIVADO" if nuevo_estado == 1 else "DESACTIVADO"
                            flash(f"Administrador '{row['username']}' {etiqueta}.", "success")
                    return redirect(url_for('admin', tab='tab-admins'))

                elif action == 'cambiar_password_admin':
                    adm_id = request.form.get('admin_id', '').strip()
                    nueva_clave = request.form.get('new_password', '')
                    if len(nueva_clave) < 6:
                        flash("La nueva contraseña debe tener al menos 6 caracteres.", "warning")
                        return redirect(url_for('admin', tab='tab-admins'))
                    if adm_id.isdigit():
                        row = conn.execute('SELECT username FROM admin_users WHERE id = ?', (int(adm_id),)).fetchone()
                        if row:
                            conn.execute(
                                'UPDATE admin_users SET password_hash = ? WHERE id = ?',
                                (generate_password_hash(nueva_clave), int(adm_id))
                            )
                            conn.commit()
                            flash(f"Contraseña actualizada para '{row['username']}'.", "success")
                    return redirect(url_for('admin', tab='tab-admins'))

                elif action == 'eliminar_admin':
                    adm_id = request.form.get('admin_id', '').strip()
                    if adm_id.isdigit():
                        row = conn.execute('SELECT username FROM admin_users WHERE id = ?', (int(adm_id),)).fetchone()
                        if row:
                            if row['username'].lower() == patriarca_user.lower():
                                flash("El administrador principal no puede ser eliminado.", "danger")
                            else:
                                conn.execute('DELETE FROM admin_users WHERE id = ?', (int(adm_id),))
                                conn.commit()
                                flash(f"Administrador '{row['username']}' eliminado permanentemente.", "success")
                    return redirect(url_for('admin', tab='tab-admins'))

            elif action in ('actualizar_reimpresion', 'eliminar_reimpresion'):
                if not permisos['perm_solicitudes']:
                    flash("No tienes permiso para gestionar solicitudes de reimpresión.", "danger")
                    return redirect(url_for('admin'))
                reimp_id = request.form.get('reimpresion_id', '').strip()
                if reimp_id.isdigit():
                    if action == 'actualizar_reimpresion':
                        nuevo_est = request.form.get('estatus_reimpresion', 'PENDIENTE').strip().upper()
                        if nuevo_est in ('PENDIENTE', 'EN IMPRESION', 'LISTA PARA ENTREGA', 'ENTREGADA', 'CANCELADA'):
                            conn.execute(
                                'UPDATE solicitudes_reimpresion SET estatus = ? WHERE id = ?',
                                (nuevo_est, int(reimp_id))
                            )
                            conn.commit()
                            flash(f"Estatus de reimpresión actualizado a '{nuevo_est}'.", "success")
                    elif action == 'eliminar_reimpresion':
                        row_r = conn.execute('SELECT foto_nueva FROM solicitudes_reimpresion WHERE id = ?', (int(reimp_id),)).fetchone()
                        conn.execute('DELETE FROM solicitudes_reimpresion WHERE id = ?', (int(reimp_id),))
                        conn.commit()
                        if row_r and row_r['foto_nueva']:
                            p_foto = os.path.join(FOTOS_FOLDER, os.path.basename(row_r['foto_nueva']))
                            if os.path.isfile(p_foto):
                                try:
                                    os.remove(p_foto)
                                except OSError:
                                    pass
                        flash("Solicitud de reimpresión eliminada.", "success")
                return redirect(url_for('admin', tab='tab-solicitudes'))

            return redirect(url_for('admin', tab=target_tab or 'tab-solicitudes'))

        is_superadmin = bool(session.get("admin_is_superadmin"))
        solicitudes = (
            conn.execute('SELECT * FROM solicitudes_credencial ORDER BY id DESC').fetchall()
            if permisos['perm_solicitudes'] else []
        )
        reimpresiones = (
            conn.execute('SELECT * FROM solicitudes_reimpresion ORDER BY id DESC').fetchall()
            if permisos['perm_solicitudes'] else []
        )
        socios = conn.execute('SELECT * FROM socios ORDER BY id ASC').fetchall()
        locales = conn.execute('SELECT * FROM locales ORDER BY id DESC').fetchall()
        admin_users = (
            conn.execute('''
                SELECT id, username, nombre, activo, creado_por, fecha_registro,
                       perm_socios_agregar, perm_socios_modificar, perm_socios_eliminar,
                       perm_locales_agregar, perm_locales_modificar, perm_locales_eliminar,
                       perm_solicitudes, perm_exportar_excel
                FROM admin_users ORDER BY id ASC
            ''').fetchall()
            if is_superadmin else []
        )

        especiales_map = {}
        for l in locales:
            rows = conn.execute('SELECT titulo, descripcion, precio, foto, terminos FROM especiales_locales WHERE local_id = ?', (l['id'],)).fetchall()
            especiales_map[l['id']] = [dict(r) for r in rows]

        comercios_users_map = {
            r['local_id']: {'username': r['username'], 'activo': r['activo']}
            for r in conn.execute('SELECT local_id, username, activo FROM comercio_users').fetchall()
        }
        visitas_map = {
            r['local_id']: r['total']
            for r in conn.execute('SELECT local_id, COUNT(*) AS total FROM visitas_locales GROUP BY local_id').fetchall()
        }
        comentarios_map = {
            r['local_id']: r['total']
            for r in conn.execute('SELECT local_id, COUNT(*) AS total FROM comentarios_locales GROUP BY local_id').fetchall()
        }
    finally:
        conn.close()

    pendientes_count = sum(1 for s in solicitudes if (s['estatus'] or '') == 'Pendiente de Validación')
    aprobadas_count = sum(1 for s in solicitudes if (s['estatus'] or '') == 'Aprobada')
    rechazadas_count = sum(1 for s in solicitudes if (s['estatus'] or '') == 'Rechazada')
    socios_activos_count = sum(1 for s in socios if (s['estatus'] or '').upper() == 'ACTIVO')
    socios_inactivos_count = len(socios) - socios_activos_count
    categorias_activas_count = len({(l['categoria'] or '').strip() for l in locales if (l['categoria'] or '').strip()})

    stats = {
        'solicitudes_total': len(solicitudes),
        'pendientes': pendientes_count,
        'aprobadas': aprobadas_count,
        'rechazadas': rechazadas_count,
        'socios_total': len(socios),
        'socios_activos': socios_activos_count,
        'socios_inactivos': socios_inactivos_count,
        'locales_total': len(locales),
        'categorias_total': categorias_activas_count
    }

    patriarca_user, _, _, usando_clave_default = _obtener_config_admin()
    vigencia_default = (datetime.now() + timedelta(days=365)).strftime('%d/%m/%Y')
    tabs_validas = {'tab-socios-lista', 'tab-locales-lista'}
    if permisos['perm_solicitudes']:
        tabs_validas.add('tab-solicitudes')
    if permisos['perm_socios_agregar'] or permisos['perm_socios_modificar']:
        tabs_validas.add('tab-socio-form')
    if permisos['perm_locales_agregar'] or permisos['perm_locales_modificar']:
        tabs_validas.add('tab-local-form')
    if is_superadmin:
        tabs_validas.add('tab-admins')

    default_tab = 'tab-solicitudes' if permisos['perm_solicitudes'] else 'tab-socios-lista'
    active_tab = request.args.get('tab', default_tab)
    if active_tab not in tabs_validas:
        active_tab = default_tab

    return render_template(
        'admin.html',
        solicitudes=solicitudes,
        reimpresiones=reimpresiones,
        pendientes_count=pendientes_count,
        stats=stats,
        socios=socios,
        locales=locales,
        especiales_map=especiales_map,
        condiciones_default=CONDICIONES_DEFAULT,
        csrf_token=_get_csrf_token(),
        usando_clave_default=usando_clave_default,
        vigencia_default=vigencia_default,
        active_tab=active_tab,
        admin_user=session.get('admin_user', 'admin'),
        is_superadmin=is_superadmin,
        patriarca_user=patriarca_user,
        admin_users=admin_users,
        permisos=permisos,
        carreras_catalogo=sorted(CATALOGO_CARRERAS.keys()),
        comercios_users_map=comercios_users_map,
        visitas_map=visitas_map,
        comentarios_map=comentarios_map
    )

def _preparar_imagen_excel(ruta_archivo, max_w=140, max_h=108):
    """Convierte y redimensiona una imagen (respetando orientación EXIF) para incrustarla en Excel."""
    if not ruta_archivo or not os.path.isfile(ruta_archivo):
        return None
    ext = os.path.splitext(ruta_archivo)[1].lower()
    if ext not in ('.jpg', '.jpeg', '.png', '.webp'):
        return None
    try:
        with PILImage.open(ruta_archivo) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode in ('RGBA', 'LA', 'P'):
                fondo = PILImage.new('RGB', im.size, (255, 255, 255))
                im_rgba = im.convert('RGBA')
                fondo.paste(im_rgba, mask=im_rgba.split()[-1])
                im = fondo
            else:
                im = im.convert('RGB')
            im.thumbnail((max_w, max_h), PILImage.Resampling.LANCZOS)
            buf = BytesIO()
            im.save(buf, format='PNG')
            buf.seek(0)
            xl_img = XLImage(buf)
            xl_img.width = im.width
            xl_img.height = im.height
            return xl_img
    except Exception as e:
        app.logger.warning(f"[EXCEL IMG]: No se pudo incrustar {ruta_archivo}: {e}")
        return None

@app.route('/admin/exportar_excel')
@admin_required
def exportar_excel():
    permisos = _obtener_permisos_actuales()
    if not permisos.get('perm_exportar_excel'):
        flash("No tienes permiso para descargar el archivo Excel.", "danger")
        return redirect(url_for('admin'))
    conn = get_db_connection()
    try:
        solicitudes = conn.execute('SELECT * FROM solicitudes_credencial ORDER BY id ASC').fetchall()
        reimpresiones = conn.execute('SELECT * FROM solicitudes_reimpresion ORDER BY id ASC').fetchall()
    finally:
        conn.close()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "BD_General"

    encabezados = [
        "ID", "Fecha Registro", "Nombre Completo", "Matrícula / ID",
        "Correo Universitario", "Teléfono", "Carrera", "Facultad Asignada",
        "Semestre", "Foto Rostro", "Credencial Inst", "Origen", "Estatus Credencial", "Notas"
    ]
    ws.append(encabezados)
    ws.row_dimensions[1].height = 26

    header_fill = PatternFill(start_color="003366", end_color="003366", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    cell_align = Alignment(vertical="center", wrap_text=True)

    for col_num in range(1, len(encabezados) + 1):
        cell = ws.cell(row=1, column=col_num)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for row_idx, s in enumerate(solicitudes, start=2):
        foto_name = (s["foto_rostro"] or "").strip()
        cred_name = (s["credencial_inst"] or "").strip()

        ruta_foto = os.path.join(FOTOS_FOLDER, os.path.basename(foto_name)) if foto_name else ""
        ruta_cred = os.path.join(CREDENCIALES_FOLDER, os.path.basename(cred_name)) if cred_name else ""

        img_foto = _preparar_imagen_excel(ruta_foto, max_w=130, max_h=108)
        img_cred = _preparar_imagen_excel(ruta_cred, max_w=145, max_h=108)

        texto_foto = "" if img_foto else (foto_name or "Sin foto")
        if img_cred:
            texto_cred = ""
        elif cred_name.lower().endswith(".pdf"):
            texto_cred = f"PDF: {cred_name}"
        else:
            texto_cred = cred_name or "Sin archivo"

        ws.append([
            s["id"], s["fecha_registro"], s["nombre"], s["matricula"],
            s["correo"], s["telefono"], s["carrera"], s["facultad"],
            s["semestre"], texto_foto, texto_cred,
            s["origen"], s["estatus"], s["notas"]
        ])

        for col_i in range(1, len(encabezados) + 1):
            ws.cell(row=row_idx, column=col_i).alignment = cell_align

        if img_foto:
            ws.add_image(img_foto, f"J{row_idx}")
        if img_cred:
            ws.add_image(img_cred, f"K{row_idx}")
        if img_foto or img_cred:
            ws.row_dimensions[row_idx].height = 90

    for col in ws.columns:
        col_letter = openpyxl.utils.get_column_letter(col[0].column)
        if col_letter == 'J':
            ws.column_dimensions[col_letter].width = 22
        elif col_letter == 'K':
            ws.column_dimensions[col_letter].width = 25
        else:
            max_len = max(len(str(cell.value or '')) for cell in col)
            ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 48)

    # Hoja 2: Solicitudes de Reimpresión ($70 MXN) con foto nueva incrustada si existe
    ws_reimp = wb.create_sheet(title="Reimpresiones")
    enc_reimp = ["ID", "Fecha Registro", "Matrícula", "Nombre", "Teléfono", "Carrera", "Motivo", "Costo", "Foto Nueva", "Estatus"]
    ws_reimp.append(enc_reimp)
    ws_reimp.row_dimensions[1].height = 26
    for col_num in range(1, len(enc_reimp) + 1):
        cell = ws_reimp.cell(row=1, column=col_num)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for r_idx, r in enumerate(reimpresiones, start=2):
        fn = (r["foto_nueva"] or "").strip()
        ruta_fn = os.path.join(FOTOS_FOLDER, os.path.basename(fn)) if fn else ""
        img_fn = _preparar_imagen_excel(ruta_fn, max_w=130, max_h=108)
        ws_reimp.append([
            r["id"], r["fecha_registro"], r["matricula"], r["nombre"],
            r["telefono"], r["carrera"], r["motivo"], r["costo"] or "$70 MXN",
            "" if img_fn else ("Conservar anterior" if not fn else fn),
            r["estatus"]
        ])
        for col_i in range(1, len(enc_reimp) + 1):
            ws_reimp.cell(row=r_idx, column=col_i).alignment = cell_align
        if img_fn:
            ws_reimp.add_image(img_fn, f"I{r_idx}")
            ws_reimp.row_dimensions[r_idx].height = 90

    for col in ws_reimp.columns:
        col_letter = openpyxl.utils.get_column_letter(col[0].column)
        if col_letter == 'I':
            ws_reimp.column_dimensions[col_letter].width = 22
        else:
            max_len = max(len(str(cell.value or '')) for cell in col)
            ws_reimp.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 40)

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    wb.close()

    fecha_descarga = datetime.now().strftime("%Y%m%d_%H%M")
    return send_file(
        output,
        as_attachment=True,
        download_name=f"Reporte_Solicitudes_SPE_{fecha_descarga}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

# Caché en memoria sincronizada automáticamente con el archivo SQLite (mtime)
_CACHE_COMERCIOS = {"datos": None, "mtime": None}
_CACHE_INSTRUCCIONES = {"texto": None, "mtime": None}

def invalidar_cache_asistente():
    """Fuerza la recarga inmediata de comercios en el asistente tras cambios en /admin."""
    _CACHE_COMERCIOS["datos"] = None
    _CACHE_COMERCIOS["mtime"] = None
    _CACHE_INSTRUCCIONES["texto"] = None
    _CACHE_INSTRUCCIONES["mtime"] = None

def _obtener_db_mtime():
    try:
        return os.path.getmtime(DB_NAME)
    except OSError:
        return None

def _limpiar_resumen(texto, max_len=280):
    if not texto:
        return ""
    limpio = re.sub(r'\s+', ' ', str(texto)).strip()
    if len(limpio) > max_len:
        return limpio[:max_len - 1].rstrip() + "…"
    return limpio

def _normalizar_busqueda(texto):
    if not texto:
        return ""
    nfd = unicodedata.normalize("NFD", str(texto).lower())
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")

def obtener_datos_comercios():
    """Obtiene comercios y sus especiales desde SQLite, recargando al instante si la BD cambió."""
    mtime_actual = _obtener_db_mtime()
    if _CACHE_COMERCIOS["datos"] is not None and _CACHE_COMERCIOS["mtime"] == mtime_actual:
        return _CACHE_COMERCIOS["datos"]

    conn = None
    try:
        conn = get_db_connection()
        locales = conn.execute(
            """
            SELECT id, nombre, categoria, descuento, direccion, horarios, telefono,
                   rango_precio, servicios_extra, condiciones, enlace_citas, descripcion,
                   fecha_registro
            FROM locales
            ORDER BY id ASC
            """
        ).fetchall()
        especiales = conn.execute(
            "SELECT local_id, titulo, descripcion, precio, terminos FROM especiales_locales ORDER BY id ASC"
        ).fetchall()

        esp_por_local = {}
        for e in especiales:
            esp_por_local.setdefault(e["local_id"], []).append(dict(e))

        limite_nuevo = datetime.now() - timedelta(days=30)
        resultado = []
        for l in locales:
            item = dict(l)
            item["especiales"] = esp_por_local.get(l["id"], [])
            f_str = item.get("fecha_registro")
            es_nuevo = False
            if f_str:
                try:
                    es_nuevo = datetime.strptime(f_str[:10], '%Y-%m-%d') >= limite_nuevo
                except Exception:
                    es_nuevo = False
            else:
                es_nuevo = True
            item["es_nuevo"] = es_nuevo
            resultado.append(item)

        _CACHE_COMERCIOS["datos"] = resultado
        _CACHE_COMERCIOS["mtime"] = mtime_actual
        return resultado
    except Exception as e:
        app.logger.warning(f"[AVISO ASISTENTE DB]: {e}")
        return []
    finally:
        if conn is not None:
            conn.close()

def obtener_categorias_resumen(locales=None):
    """Agrupa y cuenta los comercios por categoría activa en SQLite."""
    locales = locales if locales is not None else obtener_datos_comercios()
    conteo = {}
    for l in locales:
        cat = (l.get("categoria") or "").strip()
        if not cat:
            cat = "Otros Servicios"
        conteo[cat] = conteo.get(cat, 0) + 1
    return [{"nombre": k, "total": v} for k, v in sorted(conteo.items(), key=lambda x: _normalizar_busqueda(x[0]))]

def seleccionar_locales_azar(locales_lista, cantidad=2, excluir_ids=None):
    """Elige hasta `cantidad` locales al azar priorizando los que aún no se han mostrado."""
    if not locales_lista:
        return [], 0
    excluir_set = {str(x) for x in (excluir_ids or [])}
    no_vistos = [l for l in locales_lista if str(l["id"]) not in excluir_set]
    vistos = [l for l in locales_lista if str(l["id"]) in excluir_set]

    elegidos = []
    if len(no_vistos) >= cantidad:
        elegidos = random.sample(no_vistos, cantidad)
    else:
        elegidos = list(no_vistos)
        faltan = cantidad - len(elegidos)
        if faltan > 0 and vistos:
            elegidos.extend(random.sample(vistos, min(faltan, len(vistos))))
        random.shuffle(elegidos)
    return elegidos, len(locales_lista)

def _formatear_resumen_local_corto(local):
    nombre = (local.get("nombre") or "Comercio").strip()
    descuento = local.get("descuento") or "Consultar en local"
    direccion = _limpiar_resumen(local.get("direccion"), 110) or "Ubicación en perfil"
    horario = _limpiar_resumen(local.get("horarios"), 80) or "Horario por confirmar"
    extra = f" · {_limpiar_resumen(local.get('servicios_extra'), 60)}" if local.get("servicios_extra") else ""
    return (
        f"- **{nombre}** — Descuento: **{descuento}**.\n"
        f"  Ubicación: {direccion}. Horario: {horario}{extra}. "
        f"[Ver perfil de {nombre}](/perfil/{local['id']})"
    )

def _chips_categorias(categorias):
    chips = []
    for c in categorias:
        etiqueta = f"🏷️ {c['nombre']} ({c['total']})"
        chips.append({
            "label": etiqueta,
            "accion": "categoria",
            "categoria": c["nombre"],
            "texto": f"Recomiéndame opciones en {c['nombre']}"
        })
    return chips

def _chips_generales(contexto=None):
    contexto = contexto or {}
    chips = [
        {"label": "🏷️ Explorar categorías", "accion": "listar_categorias", "texto": "Ver categorías disponibles"},
        {"label": "🆕 Convenios nuevos", "accion": "nuevos", "texto": "¿Qué comercios nuevos hay?"},
        {"label": "🪪 Tramitar credencial", "texto": "¿Cómo tramito mi credencial SPE y qué requisitos necesito?"},
        {"label": "❓ ¿Cómo funciona?", "texto": "¿Cómo funciona Membresía SPE y la validación con QR?"}
    ]
    local_nombre = (contexto.get("local_nombre") or "").strip()
    if local_nombre:
        chips.insert(0, {"label": f"ℹ️ Info de {local_nombre}", "texto": f"¿Qué descuento, horario y dirección tiene {local_nombre}?"})
    return chips[:4]

def _formatear_bloque_comercio_prompt(l):
    nombre = (l.get("nombre") or "Sin nombre").strip()
    etiqueta_nuevo = ", NUEVO" if l.get("es_nuevo") else ""
    partes = [
        f"- **{nombre}** (ID: {l['id']}, Perfil: /perfil/{l['id']}, Categoría: {l.get('categoria') or 'General'}{etiqueta_nuevo})",
        f"Descuento: {l.get('descuento') or 'Consultar en local'}",
        f"Ubicación: {_limpiar_resumen(l.get('direccion'), 150) or 'No especificada'}",
        f"Horario: {_limpiar_resumen(l.get('horarios'), 100) or 'No especificado'}",
        f"Teléfono/WhatsApp: {l.get('telefono') or 'No especificado'}"
    ]
    if l.get("rango_precio"):
        partes.append(f"Rango de precio: {l['rango_precio']}")
    if l.get("servicios_extra"):
        partes.append(f"Servicios extra: {_limpiar_resumen(l['servicios_extra'], 100)}")
    if l.get("condiciones"):
        partes.append(f"Condiciones: {_limpiar_resumen(l['condiciones'], 180)}")
    if l.get("descripcion"):
        partes.append(f"Detalles: {_limpiar_resumen(l['descripcion'], 220)}")

    bloque = " | ".join(partes)
    especiales_l = l.get("especiales") or []
    if especiales_l:
        esp_txt = "; ".join(
            f"{e.get('titulo', 'Promoción')} ({e.get('precio') or 'consultar'}): {_limpiar_resumen(e.get('descripcion'), 80)}"
            for e in especiales_l[:4]
        )
        bloque += f"\n  Promociones especiales: {esp_txt}"
    return bloque

def _seleccionar_comercios_para_prompt(locales, mensaje="", contexto=None, limite=25):
    """Mantiene el prompt ligero y escalable incluso cuando haya cientos de locales en la BD."""
    if len(locales) <= limite:
        return locales

    contexto = contexto or {}
    q = _normalizar_busqueda(mensaje)
    palabras = [w for w in re.findall(r'[a-z0-9]+', q) if len(w) >= 3]
    local_id_ctx = contexto.get("local_id")

    priorizados = []
    puntuados = []
    for l in locales:
        if local_id_ctx is not None and str(l["id"]) == str(local_id_ctx):
            priorizados.append(l)
            continue
        blob = _normalizar_busqueda(
            f"{l.get('nombre', '')} {l.get('categoria', '')} {l.get('descripcion', '')} "
            f"{l.get('servicios_extra', '')} {l.get('rango_precio', '')} {l.get('direccion', '')}"
        )
        score = sum(1 for w in palabras if w in blob)
        if score > 0:
            puntuados.append((score, l))

    puntuados.sort(key=lambda x: x[0], reverse=True)
    elegidos = list(priorizados)
    ids_elegidos = {l["id"] for l in elegidos}

    for _, l in puntuados[:15]:
        if l["id"] not in ids_elegidos:
            elegidos.append(l)
            ids_elegidos.add(l["id"])

    restantes = [l for l in locales if l["id"] not in ids_elegidos]
    cupo = max(0, limite - len(elegidos))
    if cupo > 0 and restantes:
        elegidos.extend(random.sample(restantes, min(cupo, len(restantes))))
    return elegidos

def obtener_instrucciones_asistente(mensaje="", contexto=None):
    """Construye el prompt actualizado al instante con el estado real de SQLite."""
    locales = obtener_datos_comercios()
    mtime_actual = _obtener_db_mtime()

    # Si el catálogo es pequeño (<= 25) podemos cachear el prompt completo mientras la BD no cambie
    puede_cachear = len(locales) <= 25
    if puede_cachear and _CACHE_INSTRUCCIONES["texto"] and _CACHE_INSTRUCCIONES["mtime"] == mtime_actual:
        return _CACHE_INSTRUCCIONES["texto"]

    categorias = obtener_categorias_resumen(locales)
    resumen_cats = ", ".join(f"{c['nombre']} ({c['total']})" for c in categorias) if categorias else "Sin categorías registradas"
    facultades = sorted({fac for fac, _ in CATALOGO_CARRERAS.values()})
    resumen_facultades = ", ".join(facultades)

    locales_muestra = _seleccionar_comercios_para_prompt(locales, mensaje=mensaje, contexto=contexto, limite=25)
    if locales_muestra:
        lista_comercios = "\n".join(_formatear_bloque_comercio_prompt(l) for l in locales_muestra)
    else:
        lista_comercios = "Actualmente se están actualizando los convenios en el sistema."

    nota_escala = ""
    if len(locales) > len(locales_muestra):
        nota_escala = f"\n(Nota: hay {len(locales)} comercios totales en el directorio; arriba se muestran los más relevantes para esta consulta.)"

    prompt = f"""
Eres el Asistente Virtual Oficial de SPE Student Chapter UNACAR (Universidad Autónoma del Carmen) en Ciudad del Carmen, Campeche.
Tu labor es orientar a los estudiantes con dudas sobre la plataforma Membresía SPE, sus convenios activos y la credencial de membresía.

ESTADO ACTUAL DE LA PLATAFORMA (ACTUALIZADO EN TIEMPO REAL):
- Total de comercios afiliados: {len(locales)}
- Categorías activas actualmente: {resumen_cats}
- Facultades UNACAR participantes ({len(facultades)} facultades, {len(CATALOGO_CARRERAS)} programas): {resumen_facultades}

INFORMACIÓN GENERAL DE LA PLATAFORMA (Membresía SPE):
1. Propósito: Conectar a la comunidad estudiantil de la UNACAR con descuentos exclusivos en comercios locales mediante la credencial física oficial de SPE.
2. Rutas principales de la web (enlázalas con Markdown [Texto](/ruta)):
   - Inicio: /
   - Directorio de convenios: /directorio (se puede filtrar por categoría en /directorio?categoria=Nombre)
   - Trámite de membresía / credencial: /credencial
   - Validación de membresía por QR: /validar
   - Perfil de cada comercio: /perfil/<ID>
3. Trámite de membresía ([Solicitar credencial](/credencial)):
   - Requisitos: Comprobante o credencial institucional UNACAR vigente (JPG, PNG o PDF), fotografía de rostro reciente (JPG, JPEG o PNG) y correo universitario activo (@mail.unacar.mx).
   - Datos solicitados: Nombre completo, matrícula, correo universitario, número de teléfono, carrera y semestre.
   - Estatus inicial: Al enviar el formulario, la solicitud queda en revisión ("Pendiente de Validación") para su validación y entrega de la credencial física.
4. Uso de beneficios y validación QR:
   - Presenta tu credencial física oficial de SPE vigente antes de pagar o pedir la cuenta en el local participante.
   - Los establecimientos pueden escanear el código QR de la credencial para verificar el estatus ACTIVO y vigencia del socio en /validar.
   - Por defecto, los descuentos aplican de forma presencial y no son acumulables con otras promociones (salvo que un comercio indique otra condición).

COMERCIOS DISPONIBLES EN CONTEXTO:
{lista_comercios}{nota_escala}

REGLAS ESTRICTAS PARA TUS RESPUESTAS:
- Responde siempre en español con tono amable, claro, conciso y universitario.
- Mantén continuidad con los mensajes previos y con el comercio que el usuario esté visitando actualmente (si se indica en el contexto).
- **REGLA ANTI-SATURACIÓN (MUY IMPORTANTE):**
  - Si el usuario pide recomendaciones generales o pregunta qué comercios hay sin especificar categoría, NO lances todos los locales: muestra primero las **categorías disponibles** y pregúntale cuál prefiere explorar.
  - Cuando recomiendes comercios (de una categoría, por servicio, por precio o por convenios nuevos), muestra como **MÁXIMO 2 comercios** elegidos al azar en un mismo mensaje (sin mencionar al usuario que fueron elegidos al azar ni hablar de saturar el chat). Si hay más opciones disponibles, invítalo a pedir "otras 2 opciones" o a abrir [Explorar directorio](/directorio).
- Cuando menciones un comercio registrado, incluye su descuento, ubicación/horario (si están disponibles) y un enlace directo a su perfil: [Ver perfil de Nombre](/perfil/ID).
- Puedes responder preguntas sobre: categorías, comercios por nombre/zona/servicios (Wi-Fi, climatizado, etc.)/rango de precio/mayor descuento, convenios nuevos, promociones especiales, cómo funciona la plataforma, validación por QR, requisitos de la credencial y facultades/carreras UNACAR.
- Si un comercio no tiene horario registrado, dilo con honestidad y sugiere consultar por WhatsApp o en su perfil.
- Nunca inventes negocios, descuentos, precios ni políticas que no existan en la información proporcionada.
- Si te hacen preguntas totalmente ajenas a SPE UNACAR, responde brevemente que solo ayudas con temas de Membresía SPE UNACAR y ofrece explorar categorías o tramitar la credencial.
- Usa viñetas limpias y **negritas** en los datos clave; no uses tablas Markdown complejas.
"""
    if puede_cachear:
        _CACHE_INSTRUCCIONES["texto"] = prompt
        _CACHE_INSTRUCCIONES["mtime"] = mtime_actual
    return prompt

def _formatear_detalle_local(local):
    nombre = (local.get("nombre") or "Comercio").strip()
    lineas = [
        f"Aquí tienes la información de **{nombre}** ({local.get('categoria') or 'General'}):",
        f"- **Descuento:** {local.get('descuento') or 'Consultar en local'}",
        f"- **Dirección:** {_limpiar_resumen(local.get('direccion'), 180) or 'No especificada'}",
        f"- **Horario:** {_limpiar_resumen(local.get('horarios'), 120) or 'No especificado (consulta por WhatsApp)'}",
        f"- **Teléfono / WhatsApp:** {local.get('telefono') or 'No especificado'}"
    ]
    if local.get("rango_precio"):
        lineas.append(f"- **Rango de precio:** {local['rango_precio']}")
    if local.get("servicios_extra"):
        lineas.append(f"- **Servicios:** {_limpiar_resumen(local.get('servicios_extra'), 120)}")
    lineas.append(f"\n[Ver perfil de {nombre}](/perfil/{local['id']})")
    return "\n".join(lineas)

def _manejar_accion_guiada(accion, categoria_req="", excluir_ids=None, contexto=None):
    """Atiende acciones guiadas directamente con datos en vivo de SQLite (máx. 2 locales al azar)."""
    locales = obtener_datos_comercios()
    categorias = obtener_categorias_resumen(locales)

    if accion == "listar_categorias":
        if not categorias:
            return {
                "respuesta": "Actualmente estamos actualizando los convenios en el directorio. Vuelve pronto o revisa [Explorar directorio](/directorio).",
                "sugerencias": _chips_generales(contexto),
                "fuente": "guiado"
            }
        lineas = [
            f"Actualmente tenemos **{len(locales)} comercios** en **{len(categorias)} categorías**:"
        ]
        for c in categorias:
            etiqueta_num = "comercio" if c["total"] == 1 else "comercios"
            lineas.append(f"- **{c['nombre']}** ({c['total']} {etiqueta_num})")
        lineas.append("\nTambién puedes ver el catálogo completo en [Explorar directorio](/directorio).")
        return {
            "respuesta": "\n".join(lineas),
            "sugerencias": _chips_categorias(categorias),
            "fuente": "guiado"
        }

    if accion == "categoria":
        cat_norm = _normalizar_busqueda(categoria_req)
        locales_cat = [
            l for l in locales
            if _normalizar_busqueda(l.get("categoria") or "Otros Servicios") == cat_norm
        ]
        if not locales_cat and cat_norm:
            locales_cat = [
                l for l in locales
                if cat_norm in _normalizar_busqueda(l.get("categoria") or "")
            ]

        if not locales_cat:
            return {
                "respuesta": "No encontré comercios en esa categoría en este momento. Elige una de las categorías activas:",
                "sugerencias": _chips_categorias(categorias),
                "fuente": "guiado"
            }

        cat_real = (locales_cat[0].get("categoria") or categoria_req or "General").strip()
        elegidos, total_cat = seleccionar_locales_azar(locales_cat, cantidad=2, excluir_ids=excluir_ids)
        mostrados_ids = [l["id"] for l in elegidos]

        if total_cat > len(elegidos):
            intro = f"Aquí tienes **2 opciones** en **{cat_real}** (de {total_cat} disponibles):"
        elif len(elegidos) == 1:
            intro = f"En **{cat_real}** actualmente contamos con esta opción:"
        else:
            intro = f"En **{cat_real}** estas son las **2 opciones disponibles**:"

        cuerpo = "\n".join(_formatear_resumen_local_corto(l) for l in elegidos)
        dir_url = f"/directorio?categoria={urllib.parse.quote(cat_real)}"
        pie = f"\n\nRecuerda presentar tu **credencial física SPE vigente** antes de pagar. [Ver todos en {cat_real}]({dir_url})"

        chips = []
        if total_cat > len(elegidos):
            chips.append({
                "label": "🔄 Ver otras 2 opciones",
                "accion": "categoria",
                "categoria": cat_real,
                "texto": f"Muéstrame otras 2 opciones en {cat_real}",
                "rotar": True
            })
        chips.append({"label": "🏷️ Otra categoría", "accion": "listar_categorias", "texto": "Ver categorías disponibles"})
        chips.append({"label": "📂 Abrir en directorio", "url": dir_url})

        return {
            "respuesta": f"{intro}\n{cuerpo}{pie}",
            "sugerencias": chips,
            "mostrados_ids": mostrados_ids,
            "categoria_actual": cat_real,
            "fuente": "guiado"
        }

    if accion == "nuevos":
        nuevos = [l for l in locales if l.get("es_nuevo")]
        elegidos, total_nuevos = seleccionar_locales_azar(nuevos or locales, cantidad=2, excluir_ids=excluir_ids)
        if not elegidos:
            return {
                "respuesta": "Aún no hay convenios registrados. Pronto agregaremos nuevos comercios.",
                "sugerencias": _chips_generales(contexto),
                "fuente": "guiado"
            }
        mostrados_ids = [l["id"] for l in elegidos]
        intro = (
            f"Aquí tienes **{len(elegidos)} convenios recientes** (de {total_nuevos} nuevos este mes):"
            if nuevos
            else f"Aquí tienes **{len(elegidos)} opciones destacadas** del directorio:"
        )
        cuerpo = "\n".join(_formatear_resumen_local_corto(l) for l in elegidos)
        chips = []
        if total_nuevos > len(elegidos):
            chips.append({"label": "🔄 Ver otros 2 nuevos", "accion": "nuevos", "texto": "Muéstrame otros 2 convenios nuevos", "rotar": True})
        chips.append({"label": "🏷️ Explorar categorías", "accion": "listar_categorias", "texto": "Ver categorías disponibles"})
        chips.append({"label": "🪪 Tramitar credencial", "texto": "¿Cómo tramito mi credencial SPE?"})
        return {
            "respuesta": f"{intro}\n{cuerpo}\n\nTambién puedes ver todo en [Explorar directorio](/directorio).",
            "sugerencias": chips,
            "mostrados_ids": mostrados_ids,
            "fuente": "guiado"
        }

    return None

def _es_intencion_explorar_categorias(mensaje):
    """Detecta preguntas generales de exploración para guiar primero por categorías."""
    q = _normalizar_busqueda(mensaje)
    patrones_directos = (
        "ver categorias", "que categorias", "cuales categorias", "categorias disponibles",
        "recomiendame un lugar", "recomiendame un local", "recomiendame algo",
        "que comercios hay", "que locales hay", "que negocios hay",
        "que descuentos hay", "que comercios tienen descuento", "ver comercios", "mostrar locales"
    )
    return any(p in q for p in patrones_directos)

def respuesta_fallback_local(mensaje, contexto=None):
    """Fallback local basado en SQLite si Gemini no está disponible o alcanza límite de cuota."""
    q = _normalizar_busqueda(mensaje)
    locales = obtener_datos_comercios()
    categorias = obtener_categorias_resumen(locales)
    contexto = contexto or {}

    if any(p in q for p in ("credencial", "membresia", "tramit", "registr", "requisit", "solicitar", "inscrib")):
        return (
            "Para tramitar tu **membresía SPE UNACAR** necesitas:\n"
            "- **Credencial o comprobante institucional UNACAR vigente** (JPG, PNG o PDF).\n"
            "- **Fotografía de rostro reciente** (JPG, JPEG o PNG).\n"
            "- **Correo universitario activo** (`@mail.unacar.mx`), matrícula, teléfono, carrera y semestre.\n\n"
            "Puedes iniciar tu registro aquí: [Solicitar credencial](/credencial)",
            _chips_generales(contexto)
        )

    if any(p in q for p in ("como funciona", "validar", "qr", "facultad", "carrera")):
        facultades = sorted({fac for fac, _ in CATALOGO_CARRERAS.values()})
        return (
            "Así funciona **Membresía SPE UNACAR**:\n"
            "- **1. Solicita tu credencial** en [Formulario de membresía](/credencial) (aplica para las "
            f"**{len(facultades)} facultades** de la UNACAR).\n"
            "- **2. Explora convenios** por categoría en [Explorar directorio](/directorio).\n"
            "- **3. Presenta tu credencial física SPE vigente** antes de pagar; el local puede verificar tu código QR en `/validar`.",
            _chips_generales(contexto)
        )

    local_actual = None
    local_id_ctx = contexto.get("local_id")
    if local_id_ctx is not None:
        for l in locales:
            if str(l["id"]) == str(local_id_ctx):
                local_actual = l
                break

    if local_actual and any(p in q for p in ("este local", "aqui", "horario", "direccion", "ubicacion", "descuento", "telefono", "whatsapp", "promocion")):
        return _formatear_detalle_local(local_actual), _chips_generales(contexto)

    palabras = [w for w in re.findall(r'[a-z0-9]+', q) if len(w) >= 3]
    coincidencias = []
    for l in locales:
        nombre_norm = _normalizar_busqueda(l.get('nombre', ''))
        blob = _normalizar_busqueda(
            f"{l.get('nombre', '')} {l.get('categoria', '')} {l.get('descripcion', '')} "
            f"{l.get('servicios_extra', '')} {l.get('rango_precio', '')} {l.get('direccion', '')}"
        )
        score = sum(3 if w in nombre_norm else (1 if w in blob else 0) for w in palabras)
        if score > 0:
            coincidencias.append((score, l))

    coincidencias.sort(key=lambda x: x[0], reverse=True)

    if len(coincidencias) == 1 or (len(coincidencias) > 1 and coincidencias[0][0] >= coincidencias[1][0] + 2):
        return _formatear_detalle_local(coincidencias[0][1]), _chips_generales(contexto)

    if coincidencias:
        candidatos = [l for _, l in coincidencias]
        elegidos, total_m = seleccionar_locales_azar(candidatos, cantidad=2)
        cuerpo = "\n".join(_formatear_resumen_local_corto(l) for l in elegidos)
        extra_nota = f" (mostrando 2 de {total_m} coincidencias)" if total_m > 2 else ""
        return (
            f"Estos comercios coinciden con tu búsqueda{extra_nota}:\n{cuerpo}\n\n"
            "También puedes ver todos en [Explorar directorio](/directorio).",
            _chips_categorias(categorias) if categorias else _chips_generales(contexto)
        )

    guiado = _manejar_accion_guiada("listar_categorias", contexto=contexto)
    return guiado["respuesta"], guiado["sugerencias"]

@app.route('/api/chat/opciones', methods=['GET'])
def api_chat_opciones():
    """Devuelve categorías activas y estadísticas en tiempo real para el widget del chat."""
    locales = obtener_datos_comercios()
    categorias = obtener_categorias_resumen(locales)
    return jsonify({
        "total_locales": len(locales),
        "categorias": categorias
    })

@app.route('/api/chat', methods=['POST'])
def api_chat():
    """Ruta con guía por categorías (máx. 2 locales al azar), memoria multi-turno y auto-actualización desde SQLite."""
    datos = request.get_json(silent=True) or {}
    accion = str(datos.get('accion') or '').strip().lower()
    categoria_req = str(datos.get('categoria') or '').strip()
    excluir_ids = datos.get('excluir_ids') if isinstance(datos.get('excluir_ids'), list) else []
    contexto = datos.get('contexto') if isinstance(datos.get('contexto'), dict) else {}
    historial_raw = datos.get('historial') if isinstance(datos.get('historial'), list) else []

    mensaje_raw = datos.get('mensaje')
    mensaje = str(mensaje_raw).strip() if mensaje_raw is not None else ''

    # 1. Acciones guiadas explícitas (categorías -> máx. 2 locales al azar)
    if accion in ('listar_categorias', 'categoria', 'nuevos'):
        resultado_guiado = _manejar_accion_guiada(
            accion=accion,
            categoria_req=categoria_req,
            excluir_ids=excluir_ids,
            contexto=contexto
        )
        if resultado_guiado:
            return jsonify(resultado_guiado)

    if not mensaje:
        return jsonify({'error': 'El mensaje está vacío'}), 400

    if len(mensaje) > 600:
        mensaje = mensaje[:600]

    # 2. Si el usuario pregunta en texto libre por categorías o recomendaciones generales, guiar por categorías
    if _es_intencion_explorar_categorias(mensaje):
        resultado_guiado = _manejar_accion_guiada('listar_categorias', contexto=contexto)
        if resultado_guiado:
            return jsonify(resultado_guiado)

    # 3. Consulta libre inteligente con Gemini usando datos en vivo de SQLite
    locales = obtener_datos_comercios()
    categorias = obtener_categorias_resumen(locales)

    client = get_gemini_client()
    if not client:
        app.logger.warning("[AVISO]: No se detectó GEMINI_API_KEY o GOOGLE_API_KEY. Usando respuesta local.")
        resp_txt, chips = respuesta_fallback_local(mensaje, contexto)
        return jsonify({'respuesta': resp_txt, 'sugerencias': chips, 'fuente': 'local'})

    instrucciones = obtener_instrucciones_asistente(mensaje=mensaje, contexto=contexto)

    contents = []
    for item in historial_raw[-8:]:
        if not isinstance(item, dict):
            continue
        rol = item.get('role')
        texto_h = str(item.get('text') or '').strip()
        if rol in ('user', 'model') and texto_h:
            contents.append(
                types.Content(
                    role=rol,
                    parts=[types.Part.from_text(text=texto_h[:800])]
                )
            )

    mensaje_con_contexto = mensaje
    local_nombre = str(contexto.get('local_nombre') or '').strip()
    local_id = contexto.get('local_id')
    ruta_actual = str(contexto.get('ruta') or '').strip()
    if local_nombre and local_id is not None:
        mensaje_con_contexto = f"[Contexto: el usuario está viendo el perfil de '{local_nombre}' (/perfil/{local_id})]\n{mensaje}"
    elif ruta_actual:
        mensaje_con_contexto = f"[Contexto: el usuario está en la página {ruta_actual}]\n{mensaje}"

    contents.append(
        types.Content(
            role='user',
            parts=[types.Part.from_text(text=mensaje_con_contexto)]
        )
    )

    modelo_env = (os.environ.get("GEMINI_MODEL") or "").strip()
    modelos_disponibles = ['gemini-3.5-flash-lite', 'gemini-flash-lite-latest', 'gemini-3.5-flash']
    if modelo_env and modelo_env not in modelos_disponibles:
        modelos_disponibles.insert(0, modelo_env)

    for modelo in modelos_disponibles:
        for intento in range(2):
            try:
                respuesta_ia = client.models.generate_content(
                    model=modelo,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        system_instruction=instrucciones,
                        temperature=0.35,
                        max_output_tokens=1500,
                        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True)
                    )
                )
                if respuesta_ia and respuesta_ia.text:
                    texto_out = respuesta_ia.text.strip()
                    # Si Gemini mencionó categorías, ofrecer los chips de categorías; si no, chips generales
                    chips_out = (
                        _chips_categorias(categorias)
                        if ("categor" in _normalizar_busqueda(texto_out) and categorias)
                        else _chips_generales(contexto)
                    )
                    return jsonify({
                        'respuesta': texto_out,
                        'sugerencias': chips_out,
                        'fuente': 'gemini',
                        'modelo': modelo
                    })
            except Exception as e:
                error_str = str(e)
                app.logger.warning(f"[AVISO IA - {modelo} - Intento {intento+1}]: {error_str}")
                if '404' in error_str or 'NOT_FOUND' in error_str:
                    break
                if 'API_KEY_INVALID' in error_str or '401' in error_str or '403' in error_str:
                    resp_txt, chips = respuesta_fallback_local(mensaje, contexto)
                    return jsonify({'respuesta': resp_txt, 'sugerencias': chips, 'fuente': 'local'})
                if intento == 0:
                    time.sleep(0.6)
                continue

    resp_txt, chips = respuesta_fallback_local(mensaje, contexto)
    return jsonify({'respuesta': resp_txt, 'sugerencias': chips, 'fuente': 'local'})

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    debug_mode = os.environ.get('FLASK_DEBUG', '1') == '1' and not os.environ.get('RENDER')
    app.run(host='0.0.0.0', port=port, debug=debug_mode)