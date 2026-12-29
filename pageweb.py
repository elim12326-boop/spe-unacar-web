import calendar
import hashlib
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
import zipfile
from functools import wraps
from io import BytesIO
from datetime import date, datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, flash, send_file, send_from_directory, jsonify, session, abort
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename
import openpyxl
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Font, PatternFill, Alignment
try:
    from PIL import Image as PILImage, ImageOps
    HAS_PIL = hasattr(PILImage, "Image")
except ImportError:
    PILImage = None
    ImageOps = None
    HAS_PIL = False
from dotenv import load_dotenv
from google import genai
from google.genai import types

# 1. Cargar las variables del archivo .env en memoria
load_dotenv(override=True)

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
_env_secret_key = (os.environ.get("SECRET_KEY") or "").strip()
if _env_secret_key:
    app.secret_key = _env_secret_key
elif os.environ.get("RENDER"):
    # Respaldo determinista si SECRET_KEY no fue definida en Render: evita romper sesiones/CSRF entre reinicios o workers
    _seed_parts = [
        (os.environ.get("RENDER_SERVICE_ID") or "").strip(),
        (os.environ.get("RENDER_EXTERNAL_HOSTNAME") or "").strip(),
        (os.environ.get("ADMIN_PASSWORD_HASH") or "").strip(),
        (os.environ.get("ADMIN_PASSWORD") or "").strip(),
        (os.environ.get("ADMIN_USERNAME") or "").strip(),
    ]
    if any(_seed_parts):
        _seed_raw = "|".join(_seed_parts) + "|SPE_UNACAR_RENDER_SESSION_V1"
        app.secret_key = hashlib.sha256(_seed_raw.encode("utf-8")).hexdigest()
    else:
        app.secret_key = secrets.token_hex(32)
else:
    app.secret_key = "SPE_UNACAR_LOCAL_DEV_KEY_2026"
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = bool(os.environ.get("RENDER") or os.environ.get("FORCE_HTTPS"))
app.config['MAX_CONTENT_LENGTH'] = 150 * 1024 * 1024
app.config['TEMPLATES_AUTO_RELOAD'] = not bool(os.environ.get("RENDER"))
app.permanent_session_lifetime = timedelta(hours=8)

@app.before_request
def _proteger_origen_api():
    """Protección CSRF por verificación de Origin/Referer en endpoints mutables de /api/."""
    if request.method in ('POST', 'PUT', 'DELETE', 'PATCH') and request.path.startswith('/api/'):
        if request.path == '/api/chat':
            return None
        origin = request.headers.get('Origin') or ''
        referer = request.headers.get('Referer') or ''
        source = origin or referer
        if not source:
            return jsonify({"error": "Solicitud rechazada por política de seguridad (Origin requerido)."}), 403
        parsed = urllib.parse.urlparse(source)
        if parsed.netloc and parsed.netloc.lower() != (request.host or '').lower():
            return jsonify({"error": "Solicitud rechazada: origen no autorizado."}), 403
    return None

@app.after_request
def _agregar_cabeceras_seguridad(response):
    """Cabeceras HTTP defensivas y no-caché para paneles administrativos y APIs."""
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    response.headers.setdefault('Permissions-Policy', 'geolocation=(), microphone=(), camera=()')
    if request.path.startswith(('/admin', '/comercio', '/api/')):
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, private'
        response.headers['Pragma'] = 'no-cache'
    elif request.path.startswith('/static/fotos/'):
        response.headers.setdefault('Cache-Control', 'public, max-age=604800')
    # Compresión Gzip transparente para HTML/JSON/CSS/JS > 1 KB (acelera carga en Render)
    try:
        if (
            not response.direct_passthrough
            and response.status_code == 200
            and 'gzip' in (request.headers.get('Accept-Encoding') or '').lower()
            and 'Content-Encoding' not in response.headers
            and (response.mimetype or '') in ('text/html', 'application/json', 'text/css', 'application/javascript', 'text/javascript')
        ):
            raw_body = response.get_data()
            if len(raw_body) > 1024:
                import gzip
                compressed = gzip.compress(raw_body, compresslevel=6)
                response.set_data(compressed)
                response.headers['Content-Encoding'] = 'gzip'
                response.headers['Content-Length'] = str(len(compressed))
                response.headers.add('Vary', 'Accept-Encoding')
    except Exception:
        pass
    return response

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
        # En producción (Render) nunca permitir la contraseña por defecto
        pass_plain = "" if os.environ.get("RENDER") else ADMIN_DEFAULT_PASS
    return usuario, pass_hash, pass_plain, usando_default

_USERNAME_VALIDO_RE = re.compile(r'^[A-Za-zÁÉÍÓÚáéíóúÑñÜü0-9._-]{3,30}$')

def _usuario_es_valido(usuario):
    return bool(_USERNAME_VALIDO_RE.match((usuario or "").strip()))

def _usuario_existe_en_tabla(conn, tabla, usuario, excluir_local_id=None):
    """Compara nombres de usuario con casefold Unicode (soporta ñ/Ñ y acentos en SQLite)."""
    objetivo = (usuario or "").strip().casefold()
    if not objetivo:
        return False
    if tabla == 'comercio_users' and excluir_local_id is not None:
        rows = conn.execute('SELECT username FROM comercio_users WHERE local_id != ?', (excluir_local_id,)).fetchall()
    elif tabla == 'comercio_users':
        rows = conn.execute('SELECT username FROM comercio_users').fetchall()
    else:
        rows = conn.execute('SELECT username FROM admin_users').fetchall()
    return any((r['username'] or '').strip().casefold() == objetivo for r in rows)

def _verificar_credenciales_admin(usuario_in, password_in):
    """Valida primero al administrador principal (Patriarca) en .env y luego a los admins en SQLite."""
    usuario_limpio = (usuario_in or "").strip()
    if not usuario_limpio or not password_in:
        return False, False, ""

    # 1. Verificar Patriarca (Superadmin protegido desde .env)
    usuario_cfg, pass_hash, pass_plain, _ = _obtener_config_admin()
    user_ok = hmac.compare_digest(usuario_limpio.encode('utf-8'), usuario_cfg.encode('utf-8'))
    if user_ok:
        if pass_hash:
            pass_ok = check_password_hash(pass_hash, password_in)
        elif pass_plain:
            pass_ok = hmac.compare_digest(password_in.encode('utf-8'), pass_plain.encode('utf-8'))
        else:
            pass_ok = False
        if pass_ok:
            return True, True, usuario_cfg
        return False, False, ""

    # 2. Verificar administradores secundarios activos en SQLite (soporte Unicode ñ/acentos)
    objetivo = usuario_limpio.casefold()
    conn = get_db_connection()
    try:
        rows = conn.execute('SELECT username, password_hash, activo FROM admin_users').fetchall()
    finally:
        conn.close()
    row = next((r for r in rows if (r['username'] or '').strip().casefold() == objetivo), None)

    if row and row['activo'] == 1 and check_password_hash(row['password_hash'], password_in):
        return True, False, row['username']
    return False, False, ""

def _cliente_ip():
    # ProxyFix(x_for=1) ya resuelve la IP real del cliente en Render sin confiar en X-Forwarded-For falsificado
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

_CHAT_AI_ATTEMPTS = {}

def _chat_ia_limite_excedido(ip, max_req=20, ventana_seg=300):
    """Límite suave por IP para proteger la cuota de Gemini sin afectar a estudiantes normales."""
    ahora = time.time()
    if len(_CHAT_AI_ATTEMPTS) > 500:
        expiradas = [k for k, v in _CHAT_AI_ATTEMPTS.items() if not v or (ahora - v[-1]) >= ventana_seg]
        for k in expiradas:
            _CHAT_AI_ATTEMPTS.pop(k, None)
    recientes = [t for t in _CHAT_AI_ATTEMPTS.get(ip, []) if ahora - t < ventana_seg]
    if len(recientes) >= max_req:
        _CHAT_AI_ATTEMPTS[ip] = recientes
        return True
    recientes.append(ahora)
    _CHAT_AI_ATTEMPTS[ip] = recientes
    return False

def _get_csrf_token():
    token = session.get("admin_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["admin_csrf"] = token
    return token

def _validar_csrf():
    esperado = session.get("admin_csrf") or ""
    recibido = request.form.get("csrf_token", "")
    return bool(esperado) and hmac.compare_digest(esperado.encode('utf-8'), recibido.encode('utf-8'))

def _get_public_csrf_token():
    token = session.get("public_csrf")
    if not token:
        token = secrets.token_urlsafe(24)
        session["public_csrf"] = token
    return token

def _validar_public_csrf():
    esperado = session.get("public_csrf") or ""
    recibido = request.form.get("csrf_token", "")
    return bool(esperado) and hmac.compare_digest(esperado.encode('utf-8'), recibido.encode('utf-8'))

ADMIN_PERMISOS_KEYS = (
    'perm_socios_agregar',
    'perm_socios_modificar',
    'perm_socios_eliminar',
    'perm_locales_agregar',
    'perm_locales_modificar',
    'perm_locales_eliminar',
    'perm_solicitudes',
    'perm_exportar_excel',
    'perm_portal_editar',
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
    """Valida credenciales de un dueño de comercio registrado en comercio_users (soporte Unicode ñ/acentos)."""
    usuario_limpio = (usuario_in or "").strip()
    if not usuario_limpio or not password_in:
        return None
    objetivo = usuario_limpio.casefold()
    conn = get_db_connection()
    try:
        rows = conn.execute(
            '''
            SELECT cu.id, cu.local_id, cu.username, cu.password_hash, cu.activo, l.nombre AS local_nombre
            FROM comercio_users cu
            JOIN locales l ON l.id = cu.local_id
            '''
        ).fetchall()
    finally:
        conn.close()
    row = next((r for r in rows if (r['username'] or '').strip().casefold() == objetivo), None)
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
    return bool(esperado) and hmac.compare_digest(esperado.encode('utf-8'), recibido.encode('utf-8'))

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

def _guardar_imagen_optimizada(file_obj, carpeta, base_name, ext):
    """Optimiza imágenes JPG/PNG/WebP (máx. 1600px, WebP q=82) con Pillow; si no está disponible (Android), guarda directo."""
    os.makedirs(carpeta, exist_ok=True)
    ext_l = (ext or '').lower()
    if HAS_PIL and ext_l in ('.jpg', '.jpeg', '.png', '.webp'):
        try:
            raw = file_obj.read()
            if raw:
                with PILImage.open(BytesIO(raw)) as im:
                    im = ImageOps.exif_transpose(im)
                    if max(im.size) > 1600:
                        im.thumbnail((1600, 1600), PILImage.Resampling.LANCZOS)
                    if im.mode not in ('RGB', 'RGBA'):
                        im = im.convert('RGBA' if 'A' in im.mode else 'RGB')
                    out_name = secure_filename(f"{base_name}.webp")
                    im.save(os.path.join(carpeta, out_name), format='WEBP', quality=88, method=4)
                    return out_name
        except Exception:
            try:
                file_obj.seek(0)
            except Exception:
                pass
    out_name = secure_filename(f"{base_name}{ext_l}")
    file_obj.save(os.path.join(carpeta, out_name))
    return out_name


def _guardar_archivo_solicitud(file_obj, carpeta, base_name, ext, permitir_pdf=False, max_bytes=10 * 1024 * 1024):
    """
    Valida y guarda archivos subidos en /credencial y /credencial/reimpresion:
    - Limita tamaño individual (máx. 10 MB) para proteger el disco de Render.
    - Para PDFs: verifica firma real %PDF-.
    - Para imágenes: valida integridad, corrige orientación EXIF y optimiza a JPEG HD (máx. 1600px, q=90)
      para conservar nitidez en credenciales 600 DPI y compatibilidad universal con Excel/Windows.
    Devuelve (nombre_archivo, mensaje_error).
    """
    os.makedirs(carpeta, exist_ok=True)
    ext_l = (ext or '').lower()
    if not ext_l.startswith('.'):
        ext_l = f'.{ext_l}'
    try:
        raw = file_obj.read(max_bytes + 1)
    except Exception:
        return None, "No se pudo leer el archivo subido. Intenta seleccionarlo nuevamente."
    if not raw:
        return None, "El archivo seleccionado está vacío."
    if len(raw) > max_bytes:
        return None, "El archivo supera el tamaño máximo permitido (10 MB). Por favor selecciona uno más ligero."

    if ext_l == '.pdf':
        if not permitir_pdf:
            return None, "No se admiten archivos PDF en este campo."
        if not raw.lstrip().startswith(b'%PDF-'):
            return None, "El archivo PDF seleccionado no es válido o está dañado."
        out_name = secure_filename(f"{base_name}.pdf")
        with open(os.path.join(carpeta, out_name), 'wb') as f_out:
            f_out.write(raw)
        return out_name, None

    if HAS_PIL:
        try:
            with PILImage.open(BytesIO(raw)) as im:
                im = ImageOps.exif_transpose(im)
                if max(im.size) > 1600:
                    im.thumbnail((1600, 1600), PILImage.Resampling.LANCZOS)
                if im.mode in ('RGBA', 'LA', 'P'):
                    fondo = PILImage.new('RGB', im.size, (255, 255, 255))
                    im_rgba = im.convert('RGBA')
                    fondo.paste(im_rgba, mask=im_rgba.split()[-1])
                    im = fondo
                elif im.mode != 'RGB':
                    im = im.convert('RGB')
                out_name = secure_filename(f"{base_name}.jpg")
                im.save(
                    os.path.join(carpeta, out_name),
                    format='JPEG',
                    quality=90,
                    subsampling=0,
                    optimize=True,
                )
                return out_name, None
        except Exception:
            return None, "La imagen seleccionada está dañada o no es un archivo JPG/PNG válido."

    # Entorno sin Pillow (Android offline): validar firma binaria real de imagen
    es_jpeg = raw.startswith(b'\xff\xd8\xff')
    es_png = raw.startswith(b'\x89PNG\r\n\x1a\n')
    es_webp = len(raw) >= 12 and raw[:4] == b'RIFF' and raw[8:12] == b'WEBP'
    if not (es_jpeg or es_png or es_webp):
        return None, "La imagen seleccionada está dañada o no es un archivo JPG/PNG válido."
    out_name = secure_filename(f"{base_name}{ext_l}")
    with open(os.path.join(carpeta, out_name), 'wb') as f_out:
        f_out.write(raw)
    return out_name, None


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

    _img_exts = ('.jpg', '.jpeg', '.png', '.webp', '.gif')
    _menu_exts = _img_exts + ('.pdf',)

    if foto_portada and foto_portada.filename != '':
        ext = os.path.splitext(foto_portada.filename)[1].lower()
        if ext in _img_exts:
            filename_portada = _guardar_imagen_optimizada(foto_portada, app.config['UPLOAD_FOLDER'], f"portada_{safe_name}_{ts}_{secrets.token_hex(2)}", ext)

    if foto_perfil and foto_perfil.filename != '':
        ext = os.path.splitext(foto_perfil.filename)[1].lower()
        if ext in _img_exts:
            filename_perfil = _guardar_imagen_optimizada(foto_perfil, app.config['UPLOAD_FOLDER'], f"perfil_{safe_name}_{ts}_{secrets.token_hex(2)}", ext)

    if archivo_menu_file and archivo_menu_file.filename != '':
        ext = os.path.splitext(archivo_menu_file.filename)[1].lower()
        if ext in _menu_exts:
            filename_menu = _guardar_imagen_optimizada(archivo_menu_file, app.config['UPLOAD_FOLDER'], f"menu_{safe_name}_{ts}_{secrets.token_hex(2)}", ext)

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
                horarios=?, rango_precio=?, servicios_extra=?, archivo_menu=?, enlace_citas=?, fecha_registro=?, updated_at=?
            WHERE id=?
        ''', (
            nombre, descuento, categoria, direccion, descripcion, filename_portada, filename_perfil,
            telefono, facebook, instagram, tiktok, mapa_url, condiciones, titulo_especiales,
            horarios, rango_precio, servicios_extra, filename_menu, enlace_citas, fecha_reg, fecha_actual_str, target_local_id
        ))
    else:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO locales (
                nombre, descuento, categoria, direccion, descripcion, foto_portada, foto_perfil,
                telefono, facebook, instagram, tiktok, mapa_url, condiciones, titulo_especiales,
                horarios, rango_precio, servicios_extra, archivo_menu, enlace_citas, fecha_registro, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            nombre, descuento, categoria, direccion, descripcion, filename_portada, filename_perfil,
            telefono, facebook, instagram, tiktok, mapa_url, condiciones, titulo_especiales,
            horarios, rango_precio, servicios_extra, filename_menu, enlace_citas, fecha_actual_str, fecha_actual_str
        ))
        target_local_id = cursor.lastrowid
        try:
            conn.execute('DELETE FROM eliminados_log WHERE nombre_norm = ?', (_normalizar_busqueda(nombre),))
        except sqlite3.OperationalError:
            pass

    for idx, g_file in enumerate(archivos_galeria):
        if g_file and g_file.filename != '':
            g_ext = os.path.splitext(g_file.filename)[1].lower()
            if g_ext in _img_exts:
                g_filename = _guardar_imagen_optimizada(g_file, app.config['UPLOAD_FOLDER'], f"galeria_{target_local_id}_{ts}_{idx}_{secrets.token_hex(2)}", g_ext)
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
                e_ext = os.path.splitext(f_esp.filename)[1].lower()
                if e_ext in _img_exts:
                    foto_esp_name = _guardar_imagen_optimizada(f_esp, app.config['UPLOAD_FOLDER'], f"esp_{target_local_id}_{ts}_{i}_{secrets.token_hex(2)}", e_ext)

            conn.execute('''
                INSERT INTO especiales_locales (local_id, titulo, descripcion, precio, foto, terminos)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (target_local_id, titulo_i, desc_i, precio_i, foto_esp_name, terminos_i))

    return target_local_id, nombre

# Cliente dinámico, reutilizable y con timeout seguro de Gemini
_GEMINI_CLIENT_CACHE = {"api_key": None, "vertexai": None, "client": None}

def get_gemini_client():
    if os.environ.get("SPE_OFFLINE_MODE") == "1":
        return None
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
    if not os.path.exists(repo_db):
        repo_db = os.path.join(BASE_DIR, 'seed', 'spe_seed.db')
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
    # Sin disco persistente (Render Free) y sin BD local: arrancar con la BD semilla del repositorio
    _seed_db = os.path.join(BASE_DIR, 'seed', 'spe_seed.db')
    if not os.path.exists(DB_NAME) and os.path.exists(_seed_db):
        shutil.copy2(_seed_db, DB_NAME)

app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

FOTOS_FOLDER = os.path.join(UPLOADS_DIR, "fotos")
CREDENCIALES_FOLDER = os.path.join(UPLOADS_DIR, "credenciales")

os.makedirs(FOTOS_FOLDER, exist_ok=True)
os.makedirs(CREDENCIALES_FOLDER, exist_ok=True)

@app.route('/favicon.ico')
def favicon():
    return send_from_directory(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static'),
        'favicon.ico',
        mimetype='image/x-icon',
    )


@app.route('/robots.txt')
def robots_txt():
    base_url = (os.environ.get('PUBLIC_SITE_URL') or request.url_root).rstrip('/')
    body = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /admin\n"
        "Disallow: /login\n"
        "Disallow: /comercio\n"
        "Disallow: /validar\n"
        "Disallow: /api/\n"
        f"Sitemap: {base_url}/sitemap.xml\n"
    )
    return app.response_class(body, mimetype='text/plain; charset=utf-8')


@app.route('/sitemap.xml')
def sitemap_xml():
    base_url = (os.environ.get('PUBLIC_SITE_URL') or request.url_root).rstrip('/')
    urls = [
        f"{base_url}/",
        f"{base_url}/nosotros.html",
        f"{base_url}/actividades.html",
        f"{base_url}/unete.html",
        f"{base_url}/convenios",
        f"{base_url}/directorio",
        f"{base_url}/credencial",
    ]
    conn = get_db_connection()
    try:
        for r in conn.execute('SELECT id FROM locales ORDER BY id ASC').fetchall():
            urls.append(f"{base_url}/perfil/{r['id']}")
    finally:
        conn.close()
    items = "\n".join(f"  <url><loc>{u}</loc></url>" for u in urls)
    xml = f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{items}\n</urlset>\n'
    return app.response_class(xml, mimetype='application/xml; charset=utf-8')


def _generar_qr_bytes(target_url):
    """Genera código QR oficial SPE (#051B36 sobre blanco) en PNG de alta resolución (o SVG si PIL no está disponible)."""
    import qrcode
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=12, border=3)
    qr.add_data(target_url)
    qr.make(fit=True)
    try:
        img = qr.make_image(fill_color="#051B36", back_color="white").convert("RGB")
        buf = BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue(), "png", "image/png"
    except Exception:
        import qrcode.image.svg
        img_svg = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
        buf = BytesIO()
        img_svg.save(buf)
        return buf.getvalue(), "svg", "image/svg+xml"


@app.template_filter('whatsapp_aviso')
def _whatsapp_aviso_filter(telefono, mensaje=""):
    """Construye enlace wa.me/52... con mensaje prellenado listo para avisar por WhatsApp."""
    digs = re.sub(r'\D+', '', str(telefono or ''))
    if len(digs) < 10:
        return ""
    if len(digs) == 10:
        digs = "52" + digs
    if mensaje:
        return f"https://wa.me/{digs}?text={urllib.parse.quote(str(mensaje))}"
    return f"https://wa.me/{digs}"


@app.route('/comercio/<int:local_id>/qr')
def descargar_qr_comercio(local_id):
    """Genera y descarga el código QR oficial del comercio apuntando a su perfil público en Render."""
    conn = get_db_connection()
    try:
        loc = conn.execute('SELECT id, nombre FROM locales WHERE id = ?', (local_id,)).fetchone()
    finally:
        conn.close()
    if not loc:
        abort(404)
    public_base = (os.environ.get('PUBLIC_SITE_URL') or 'https://spe-unacar-web.onrender.com').rstrip('/')
    target_url = f"{public_base}/perfil/{local_id}"
    safe_nom = secure_filename(loc['nombre'] or f'comercio_{local_id}') or f'comercio_{local_id}'
    try:
        raw, ext, mime = _generar_qr_bytes(target_url)
        return send_file(BytesIO(raw), mimetype=mime, as_attachment=True, download_name=f"QR_{safe_nom}_SPE.{ext}")
    except Exception as exc:
        abort(500, description=f"No se pudo generar el QR: {exc}")


@app.route('/admin/socio/<path:socio_id>/qr')
@admin_required
def descargar_qr_socio(socio_id):
    """Genera y descarga el código QR oficial de un socio (apuntando siempre a /validar en el portal público)."""
    sid_norm = re.sub(r'\s+', '', (socio_id or '').strip()).upper()
    conn = get_db_connection()
    try:
        socio = conn.execute("SELECT id, nombre FROM socios WHERE UPPER(REPLACE(id, ' ', '')) = ?", (sid_norm,)).fetchone()
    finally:
        conn.close()
    if not socio:
        abort(404)
    public_base = (os.environ.get('PUBLIC_SITE_URL') or 'https://spe-unacar-web.onrender.com').rstrip('/')
    target_url = f"{public_base}/validar?id={urllib.parse.quote(socio['id'])}"
    safe_id = secure_filename(socio['id']) or 'socio'
    safe_nom = secure_filename((socio['nombre'] or '')[:32]) or 'SPE'
    try:
        raw, ext, mime = _generar_qr_bytes(target_url)
        return send_file(BytesIO(raw), mimetype=mime, as_attachment=True, download_name=f"QR_{safe_id}_{safe_nom}.{ext}")
    except Exception as exc:
        abort(500, description=f"No se pudo generar el QR del socio: {exc}")


@app.route('/admin/socios/qrs-zip')
@admin_required
def descargar_qrs_socios_zip():
    """Empaqueta en un .zip todos los códigos QR de socios activos (o todos si ?solo_activos=0) listos para imprenta."""
    permisos = _obtener_permisos_actuales()
    if not (session.get("admin_is_superadmin") or permisos.get('perm_exportar_excel')):
        flash("No tienes permiso para descargar el paquete masivo de QRs.", "danger")
        return redirect(url_for('admin', tab='tab-socios-lista'))
    solo_activos = request.args.get('solo_activos', '1').strip() != '0'
    conn = get_db_connection()
    try:
        socios_rows = conn.execute('SELECT id, nombre, carrera, estatus, vigencia FROM socios ORDER BY id ASC').fetchall()
    finally:
        conn.close()
    elegibles = [s for s in socios_rows if (not solo_activos) or (s['estatus'] or '').upper() == 'ACTIVO']
    if not elegibles:
        flash("No hay socios activos para generar el paquete de códigos QR.", "warning")
        return redirect(url_for('admin', tab='tab-socios-lista'))

    public_base = (os.environ.get('PUBLIC_SITE_URL') or 'https://spe-unacar-web.onrender.com').rstrip('/')
    buf = BytesIO()
    indice_lineas = ["MATRICULA\tNOMBRE\tESTATUS\tVIGENCIA\tURL_VALIDACION"]
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for s in elegibles:
            url_val = f"{public_base}/validar?id={urllib.parse.quote(s['id'])}"
            raw, ext, _ = _generar_qr_bytes(url_val)
            safe_id = secure_filename(s['id']) or 'socio'
            safe_nom = secure_filename((s['nombre'] or '')[:32]) or 'SPE'
            zf.writestr(f"QR_{safe_id}_{safe_nom}.{ext}", raw)
            indice_lineas.append(f"{s['id']}\t{s['nombre'] or ''}\t{s['estatus'] or ''}\t{s['vigencia'] or ''}\t{url_val}")
        zf.writestr("INDICE_QRS_SPE.txt", "\r\n".join(indice_lineas).encode('utf-8'))
    buf.seek(0)
    _registrar_auditoria("Descargar QRs Socios ZIP", f"Generó {len(elegibles)} código(s) QR para imprenta")
    ts = datetime.now().strftime('%Y%m%d_%H%M')
    return send_file(
        buf,
        mimetype='application/zip',
        as_attachment=True,
        download_name=f"QRs_Socios_SPE_UNACAR_{ts}.zip"
    )

@app.route('/static/fotos/<path:filename>')
def servir_foto_comercio(filename):
    """Sirve fotos de comercios y subidas del portal desde disco persistente (Render) con respaldo en static/fotos."""
    safe_name = os.path.basename(filename)
    if safe_name == filename and os.path.isfile(os.path.join(UPLOAD_FOLDER, safe_name)):
        return send_from_directory(UPLOAD_FOLDER, safe_name)
    if filename.startswith('uploads/'):
        rel_upload = os.path.basename(filename)
        if rel_upload == filename[len('uploads/'):] and os.path.isfile(os.path.join(str(_PORTAL_UPLOADS_DIR), rel_upload)):
            return send_from_directory(str(_PORTAL_UPLOADS_DIR), rel_upload)
    return send_from_directory(STATIC_FOTOS_DIR, filename)

@app.route('/static/data/site-content.json')
def servir_portal_content_json():
    """Sirve el JSON del editor visual desde DATA_DIR (Render) o static/data local."""
    _portal_ensure_storage()
    return send_from_directory(str(_PORTAL_CONTENT_FILE.parent), _PORTAL_CONTENT_FILE.name)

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

# Catálogo amplio y organizado de categorías de comercios y servicios (41 opciones en 8 sectores)
CATALOGO_CATEGORIAS_COMERCIO = [
    ("Alimentos y Bebidas", [
        "Restaurantes / Snacks",
        "Alimentos / Cafetería",
        "Comida Rápida / Antojitos",
        "Mariscos / Parrilla / Carnes",
        "Postres / Panadería / Heladería",
        "Bebidas / Jugos / Smoothies",
        "Comida Saludable / Fit / Meal Prep",
    ]),
    ("Educación y Papelería", [
        "Papelería / Copias / Impresión",
        "Librería / Material Didáctico",
        "Servicios Escolares / Cursos",
        "Idiomas / Asesorías / Tutorías",
        "Diseño Gráfico / Imprenta / Bordados",
        "Uniformes / Equipo de Seguridad Industrial (EPP)",
    ]),
    ("Tecnología y Electrónica", [
        "Tecnología / Reparación / Celulares",
        "Cómputo / Accesorios / Soporte Técnico",
        "Fotografía / Video / Producción Audiovisual",
    ]),
    ("Moda, Regalos y Compras", [
        "Ropa / Accesorios / Moda",
        "Calzado / Zapatería / Tenis",
        "Joyería / Relojería / Regalos",
        "Florería / Detalles / Eventos",
        "Abarrotes / Minisúper / Tienda Local",
    ]),
    ("Salud, Belleza y Bienestar", [
        "Salud / Belleza / Barbería",
        "Uñas / Spa / Estética / Maquillaje",
        "Gimnasios / CrossFit / Deportes",
        "Consultorios Médicos / Enfermería",
        "Odontología / Dentistas",
        "Ópticas / Salud Visual",
        "Psicología / Nutrición / Fisioterapia",
        "Farmacias / Laboratorios Clínicos",
    ]),
    ("Movilidad, Autos y Viajes", [
        "Talleres Mecánicos / Refacciones / Llanteras",
        "Autolavado / Estética Automotriz",
        "Transporte / Motos / Bicicletas",
        "Agencias de Viajes / Hoteles / Hospedaje",
    ]),
    ("Hogar, Mascotas y Servicios Generales", [
        "Lavandería / Tintorería",
        "Vivienda / Rentas Estudiantiles / Cuartos",
        "Veterinaria / Pet Shop / Estética Canina",
        "Mantenimiento / Ferretería / Hogar",
        "Servicios Profesionales / Contables / Legales",
    ]),
    ("Entretenimiento y Otros", [
        "Entretenimiento / Ocio",
        "Eventos / Banquetes / Salones / Música",
        "Otros Servicios",
    ]),
]

CATALOGO_CATEGORIAS_LISTA = [
    cat for _, items in CATALOGO_CATEGORIAS_COMERCIO for cat in items
]

@app.context_processor
def _inyectar_catalogos_globales():
    return {
        "categorias_comercio_grupos": CATALOGO_CATEGORIAS_COMERCIO,
        "categorias_comercio_lista": CATALOGO_CATEGORIAS_LISTA,
    }

CONDICIONES_DEFAULT = """✔ Válido al presentar tu membresía física de SPE vigente.
✔ Aplica de forma presencial en el establecimiento participante.
✔ No acumulable con otras promociones o descuentos vigentes."""

def get_db_connection():
    conn = sqlite3.connect(DB_NAME, timeout=25.0)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    conn.execute('PRAGMA busy_timeout = 25000')
    return conn

def init_db():
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        
        # 1. Tabla de Socios Activos (con campos completos compatibles 1:1 con BD_General del Excel)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS socios (
                id TEXT PRIMARY KEY,
                nombre TEXT,
                carrera TEXT,
                estatus TEXT,
                vigencia TEXT,
                foto TEXT,
                updated_at TEXT DEFAULT '',
                correo TEXT DEFAULT '',
                telefono TEXT DEFAULT '',
                semestre TEXT DEFAULT '',
                origen TEXT DEFAULT 'Manual',
                notas TEXT DEFAULT '',
                idspe TEXT DEFAULT '',
                cargo_rol TEXT DEFAULT 'MEMBER',
                fecha_registro TEXT DEFAULT ''
            )
        ''')
        for col_s, col_s_def in (
            ('updated_at', "TEXT DEFAULT ''"),
            ('correo', "TEXT DEFAULT ''"),
            ('telefono', "TEXT DEFAULT ''"),
            ('semestre', "TEXT DEFAULT ''"),
            ('origen', "TEXT DEFAULT 'Manual'"),
            ('notas', "TEXT DEFAULT ''"),
            ('idspe', "TEXT DEFAULT ''"),
            ('cargo_rol', "TEXT DEFAULT 'MEMBER'"),
            ('fecha_registro', "TEXT DEFAULT ''"),
        ):
            try:
                cursor.execute(f"ALTER TABLE socios ADD COLUMN {col_s} {col_s_def}")
            except sqlite3.OperationalError:
                pass
        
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
                perm_exportar_excel INTEGER DEFAULT 0,
                perm_portal_editar INTEGER DEFAULT 0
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
            ('perm_portal_editar', 'INTEGER DEFAULT 0'),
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

        # 7. Tabla de Bitácora de Actividad (Audit Log visible únicamente para el Patriarca)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha TEXT NOT NULL,
                usuario TEXT NOT NULL,
                rol TEXT NOT NULL,
                accion TEXT NOT NULL,
                detalle TEXT NOT NULL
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
            ('fecha_registro', 'TEXT'),
            ('updated_at', 'TEXT')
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

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS eliminados_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nombre_norm TEXT UNIQUE NOT NULL,
                eliminado_en TEXT NOT NULL
            )
        ''')

        # Índices secundarios para mantener consultas rápidas al escalar socios, visitas, reseñas y auditoría
        indices_sql = (
            'CREATE INDEX IF NOT EXISTS idx_fotos_locales_local_id ON fotos_locales(local_id)',
            'CREATE INDEX IF NOT EXISTS idx_especiales_locales_local_id ON especiales_locales(local_id)',
            'CREATE INDEX IF NOT EXISTS idx_comentarios_locales_local_vis ON comentarios_locales(local_id, visible)',
            'CREATE INDEX IF NOT EXISTS idx_visitas_locales_local_dia ON visitas_locales(local_id, dia)',
            'CREATE INDEX IF NOT EXISTS idx_solicitudes_cred_mat ON solicitudes_credencial(matricula)',
            'CREATE INDEX IF NOT EXISTS idx_solicitudes_reimp_mat_est ON solicitudes_reimpresion(matricula, estatus)',
            'CREATE INDEX IF NOT EXISTS idx_audit_log_fecha ON audit_log(fecha)',
            'CREATE INDEX IF NOT EXISTS idx_comercio_users_local ON comercio_users(local_id)',
        )
        for idx_stmt in indices_sql:
            try:
                cursor.execute(idx_stmt)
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
    archivos_viejos = []
    try:
        mat_norm = re.sub(r'\s+', '', str(datos.get("matricula") or "")).upper()
        existente = cursor.execute(
            '''
            SELECT id, estatus, foto_rostro, credencial_inst
            FROM solicitudes_credencial
            WHERE UPPER(REPLACE(matricula, ' ', '')) = ?
            ORDER BY id DESC LIMIT 1
            ''',
            (mat_norm,)
        ).fetchone()
        facultad, _ = CATALOGO_CARRERAS[datos["carrera"]]
        fecha_actual = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if existente:
            est_prev = (existente["estatus"] or "").strip().lower()
            if est_prev in ("documento rechazado", "rechazada", "rechazado"):
                if existente["foto_rostro"] and existente["foto_rostro"] != nombre_archivo_foto:
                    archivos_viejos.append(os.path.join(FOTOS_FOLDER, os.path.basename(existente["foto_rostro"])))
                if existente["credencial_inst"] and existente["credencial_inst"] != nombre_archivo_cred:
                    archivos_viejos.append(os.path.join(CREDENCIALES_FOLDER, os.path.basename(existente["credencial_inst"])))
                cursor.execute('''
                    UPDATE solicitudes_credencial
                    SET fecha_registro = ?, nombre = ?, matricula = ?, correo = ?, telefono = ?,
                        carrera = ?, facultad = ?, semestre = ?, foto_rostro = ?, credencial_inst = ?,
                        origen = 'Web', estatus = 'Pendiente de Validación', notas = ''
                    WHERE id = ?
                ''', (
                    fecha_actual, datos["nombre"], datos["matricula"], datos["correo"],
                    datos["telefono"], datos["carrera"], facultad, datos["semestre"],
                    nombre_archivo_foto, nombre_archivo_cred, existente["id"]
                ))
                conn.commit()
                for ruta_old in archivos_viejos:
                    if os.path.isfile(ruta_old):
                        try:
                            os.remove(ruta_old)
                        except OSError:
                            pass
                return True, "¡Tu solicitud corregida ha sido reenviada con éxito y está nuevamente en revisión!"
            return False, f"La matrícula {datos['matricula']} ya se encuentra registrada en la base de datos."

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

_GOOGLE_MAPS_HOSTS_SEGUROS = {
    'google.com', 'www.google.com', 'maps.google.com',
    'google.com.mx', 'www.google.com.mx',
}

def _es_url_google_maps_embed_segura(url):
    """Valida que una URL de iframe provenga estrictamente de Google Maps sobre HTTP(S)."""
    try:
        parsed = urllib.parse.urlparse((url or '').strip())
        scheme = (parsed.scheme or '').lower()
        host = (parsed.hostname or '').lower()
        path = (parsed.path or '').lower()
        if scheme not in ('http', 'https'):
            return False
        if host not in _GOOGLE_MAPS_HOSTS_SEGUROS:
            return False
        if not path.startswith('/maps'):
            return False
        return True
    except Exception:
        return False

def procesar_url_mapa(mapa_input, direccion=""):
    if not mapa_input or mapa_input.strip() == "":
        query = direccion if direccion else "Ciudad del Carmen Campeche"
        return f"https://maps.google.com/maps?q={urllib.parse.quote(query)}&t=&z=15&ie=UTF8&iwloc=&output=embed"

    mapa_input = mapa_input.strip()

    match_src = re.search(r'src=["\']([^"\']+)["\']', mapa_input)
    if match_src:
        cand = match_src.group(1).strip()
        if _es_url_google_maps_embed_segura(cand):
            return cand.replace('http://', 'https://', 1) if cand.lower().startswith('http://') else cand
        query = direccion if direccion else "Ciudad del Carmen Campeche"
        return f"https://maps.google.com/maps?q={urllib.parse.quote(query)}&t=&z=15&ie=UTF8&iwloc=&output=embed"

    if "/maps/embed" in mapa_input or "output=embed" in mapa_input:
        if _es_url_google_maps_embed_segura(mapa_input):
            return mapa_input.replace('http://', 'https://', 1) if mapa_input.lower().startswith('http://') else mapa_input
        query = direccion if direccion else "Ciudad del Carmen Campeche"
        return f"https://maps.google.com/maps?q={urllib.parse.quote(query)}&t=&z=15&ie=UTF8&iwloc=&output=embed"

    # Si el enlace de Google Maps incluye coordenadas exactas (@lat,lng), usarlas directamente
    match_coords = re.search(r'@(-?\d+\.\d+),(-?\d+\.\d+)', mapa_input)
    if match_coords:
        coords = f"{match_coords.group(1)},{match_coords.group(2)}"
        return f"https://maps.google.com/maps?q={coords}&t=&z=16&ie=UTF8&iwloc=&output=embed"

    if "maps.app.goo.gl" in mapa_input or "google.com/maps" in mapa_input or "maps.google.com" in mapa_input:
        query = direccion if direccion else mapa_input
    else:
        query = mapa_input

    return f"https://maps.google.com/maps?q={urllib.parse.quote(query)}&t=&z=15&ie=UTF8&iwloc=&output=embed"


@app.template_filter('social_url')
def _filtro_social_url(valor, red='web'):
    """Normaliza links de redes sociales o sitios web sin romper si omiten https:// o pegan www./@."""
    s = re.sub(r'[\r\n\t]+', '', (valor or '').strip())
    if not s:
        return ''
    low = s.lower()
    if low.startswith(('javascript:', 'data:', 'vbscript:', 'file:', 'about:')):
        return ''
    if low.startswith('http://') or low.startswith('https://'):
        return s
    if low.startswith('www.') or any(dom in low for dom in ('facebook.com', 'fb.com', 'instagram.com', 'tiktok.com', 'wa.me', 'youtu.be', 'youtube.com', '.com/', '.mx/', '.org/')):
        return 'https://' + s.lstrip('/')
    handle = s.lstrip('@').strip().lstrip('/')
    if red == 'facebook':
        return f'https://facebook.com/{handle}'
    if red == 'instagram':
        return f'https://instagram.com/{handle}'
    if red == 'tiktok':
        return f'https://tiktok.com/@{handle}'
    return 'https://' + s.lstrip('/')

@app.route('/')
@app.route('/index.html')
def inicio():
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)), 'index.html')

@app.route('/<any("nosotros.html","actividades.html","unete.html","directorio.html","equipo.html"):page_name>')
def portal_pages(page_name):
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)), page_name)

@app.route('/manifest.json')
def pwa_manifest():
    return send_from_directory(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static'),
        'manifest.json',
        mimetype='application/manifest+json'
    )

def _registrar_auditoria(accion, detalle=""):
    """Registra eventos clave en audit_log sin interrumpir el flujo principal."""
    try:
        if session.get("admin_logged_in"):
            usuario = session.get("admin_user") or "admin"
            rol = "Patriarca" if session.get("admin_is_superadmin") else "Admin"
        elif session.get("comercio_logged_in"):
            usuario = session.get("comercio_user") or "comercio"
            rol = "Comercio"
        else:
            usuario = "sistema"
            rol = "Sistema"
        conn = get_db_connection()
        try:
            conn.execute(
                'INSERT INTO audit_log (fecha, usuario, rol, accion, detalle) VALUES (?, ?, ?, ?, ?)',
                (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), usuario, rol, str(accion)[:80], str(detalle)[:260])
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass

@app.route('/admin.html')
def redirect_old_admin_html():
    return redirect(url_for('admin'))

@app.route('/convenios')
def convenios_inicio():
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
            ORDER BY RANDOM()
            LIMIT 3
            '''
        ).fetchall()
    finally:
        conn.close()

    resp = app.make_response(render_template(
        'index.html',
        categorias_home=categorias_home,
        locales_destacados=locales_destacados
    ))
    resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate'
    return resp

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
                           distribucion_estrellas=distribucion_estrellas,
                           public_csrf_token=_get_public_csrf_token())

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

def _obtener_modelos_gemini():
    """Cascada priorizada de modelos Gemini estables (respeta GEMINI_MODEL si está configurado en entorno)."""
    modelo_env = (os.environ.get("GEMINI_MODEL") or "").strip()
    modelos = [
        'gemini-2.5-flash-lite',
        'gemini-2.5-flash',
        'gemini-flash-lite-latest',
    ]
    if modelo_env and modelo_env not in modelos:
        modelos.insert(0, modelo_env)
    return modelos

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
    for modelo in _obtener_modelos_gemini():
        try:
            resp = client.models.generate_content(
                model=modelo,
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
            return True
        except Exception as e:
            err_s = str(e)
            app.logger.warning(f"[MODERACION IA - {modelo}]: No disponible ({err_s}); intentando respaldo.")
            if 'API_KEY_INVALID' in err_s or '401' in err_s or '403' in err_s:
                break
            continue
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
    if not _validar_public_csrf():
        flash("Tu sesión de formulario expiró o la solicitud no es válida. Recarga la página e intenta publicar tu opinión de nuevo.", "warning")
        return redirect(url_for('perfil', local_id=local_id) + '#comentarios')

    # Solo el Patriarca (o estudiantes sin sesión de gestión) pueden publicar recomendaciones;
    # se bloquea para dueños de comercios y administradores secundarios creados por el Patriarca.
    if session.get('comercio_logged_in') or (session.get('admin_logged_in') and not session.get('admin_is_superadmin')):
        flash("La opción de publicar recomendaciones no está disponible para cuentas de comercio ni administradores secundarios.", "warning")
        return redirect(url_for('perfil', local_id=local_id))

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
        nombre_archivo_foto, err_foto = _guardar_archivo_solicitud(
            archivo_foto, FOTOS_FOLDER, f"foto_{safe_matricula}_{timestamp}", ext_foto, permitir_pdf=False
        )
        if err_foto:
            flash(f"Foto de rostro: {err_foto}", "danger")
            return redirect(url_for('credencial'))
        ruta_guardada_foto = os.path.join(FOTOS_FOLDER, nombre_archivo_foto)

        ext_cred = archivo_credencial.filename.rsplit(".", 1)[1].lower()
        nombre_archivo_cred, err_cred = _guardar_archivo_solicitud(
            archivo_credencial, CREDENCIALES_FOLDER, f"credencial_{safe_matricula}_{timestamp}", ext_cred, permitir_pdf=True
        )
        if err_cred:
            try:
                if os.path.exists(ruta_guardada_foto):
                    os.remove(ruta_guardada_foto)
            except OSError:
                pass
            flash(f"Credencial institucional: {err_cred}", "danger")
            return redirect(url_for('credencial'))
        ruta_guardada_cred = os.path.join(CREDENCIALES_FOLDER, nombre_archivo_cred)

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
            nombre_foto_nueva, err_f_reimp = _guardar_archivo_solicitud(
                archivo_foto, FOTOS_FOLDER, f"reimp_{safe_matricula}_{int(time.time())}", ext_f, permitir_pdf=False
            )
            if err_f_reimp:
                flash(f"Foto nueva: {err_f_reimp}", "danger")
                return redirect(url_for('credencial') + '#reimpresion')
            ruta_foto_nueva = os.path.join(FOTOS_FOLDER, nombre_foto_nueva)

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

_MESES_VIGENCIA_MAP = {
    'ene': 1, 'enero': 1, 'jan': 1, 'january': 1,
    'feb': 2, 'febrero': 2, 'february': 2,
    'mar': 3, 'marzo': 3, 'march': 3,
    'abr': 4, 'abril': 4, 'apr': 4, 'april': 4,
    'may': 5, 'mayo': 5,
    'jun': 6, 'junio': 6, 'june': 6,
    'jul': 7, 'julio': 7, 'july': 7,
    'ago': 8, 'agosto': 8, 'aug': 8, 'august': 8,
    'sep': 9, 'sept': 9, 'septiembre': 9, 'september': 9,
    'oct': 10, 'octubre': 10, 'october': 10,
    'nov': 11, 'noviembre': 11, 'november': 11,
    'dic': 12, 'diciembre': 12, 'dec': 12, 'december': 12,
}


def _parsear_fecha_vigencia(texto):
    """Convierte vigencias (DD/MM/YYYY, YYYY-MM-DD, DD-MM-YY, DIC 2026, 12/2026, 2026) a datetime.date o None."""
    if not texto:
        return None
    s = re.sub(r'\s+', ' ', str(texto).strip())
    if not s:
        return None
    # 1. ISO YYYY-MM-DD o YYYY/MM/DD
    m = re.match(r'^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$', s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return date(y, mo, d)
        except ValueError:
            return None
    # 2. DD/MM/YYYY, DD-MM-YYYY, DD/MM/YY
    m = re.match(r'^(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{2,4})$', s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        try:
            return date(y, mo, d)
        except ValueError:
            return None
    # 3. MM/YYYY o MM-YYYY
    m = re.match(r'^(\d{1,2})\s*[-/.]\s*(\d{4})$', s)
    if m:
        mo, y = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12:
            return date(y, mo, calendar.monthrange(y, mo)[1])
    # 4. MES YYYY (ej. DIC 2026, Diciembre 2026, JUN/2027)
    s_norm = _normalizar_busqueda(s)
    m = re.match(r'^([a-z]+)\s*[-/. ]+\s*(\d{2,4})$', s_norm)
    if m and m.group(1) in _MESES_VIGENCIA_MAP:
        mo = _MESES_VIGENCIA_MAP[m.group(1)]
        y = int(m.group(2))
        if y < 100:
            y += 2000
        return date(y, mo, calendar.monthrange(y, mo)[1])
    # 5. Año solo YYYY
    m = re.match(r'^(\d{4})$', s)
    if m:
        return date(int(m.group(1)), 12, 31)
    return None


def _normalizar_vigencia_input(texto):
    """Normaliza una fecha ingresada (ej. YYYY-MM-DD o 5-6-2027) a DD/MM/YYYY manteniendo textos válidos."""
    s = re.sub(r'\s+', ' ', (texto or '').strip())
    if not s:
        return ''
    m_iso = re.match(r'^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$', s)
    if m_iso:
        try:
            dt = date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            return dt.strftime('%d/%m/%Y')
        except ValueError:
            return s
    m_dmy = re.match(r'^(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{2,4})$', s)
    if m_dmy:
        d, mo, y = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        if y < 100:
            y += 2000
        try:
            return date(y, mo, d).strftime('%d/%m/%Y')
        except ValueError:
            return s
    return s


def _socio_esta_vencido(vigencia_str, hoy=None):
    """Devuelve True si la vigencia del socio es una fecha válida estrictamente anterior a hoy."""
    dt = _parsear_fecha_vigencia(vigencia_str)
    if not dt:
        return False
    ref = hoy or date.today()
    return dt < ref


def _coincide_filtro_socio_masivo(socio_row, filtro_tipo, valor_filtro, hoy=None):
    """Evalúa si un socio cumple con el filtro masivo seleccionado (exacta, fecha límite, vencidos, texto/mes/año o estatus)."""
    ref_hoy = hoy or date.today()
    vig_raw = (socio_row['vigencia'] or '').strip()
    vig_dt = _parsear_fecha_vigencia(vig_raw)
    est_up = (socio_row['estatus'] or '').strip().upper()
    val = (valor_filtro or '').strip()

    if filtro_tipo == 'todos':
        return True
    if filtro_tipo == 'activos':
        return est_up == 'ACTIVO'
    if filtro_tipo == 'inactivos':
        return est_up != 'ACTIVO'
    if filtro_tipo == 'vencidos':
        return bool(vig_dt and vig_dt < ref_hoy)
    if filtro_tipo == 'hasta_fecha':
        lim_dt = _parsear_fecha_vigencia(val)
        return bool(vig_dt and lim_dt and vig_dt <= lim_dt)
    if filtro_tipo == 'exacta':
        if not val:
            return False
        if _normalizar_busqueda(vig_raw) == _normalizar_busqueda(val):
            return True
        val_dt = _parsear_fecha_vigencia(val)
        return bool(vig_dt and val_dt and vig_dt == val_dt)

    # Modo 'texto' (compatible con año, mes+año como 'DIC 2026', fecha en cualquier formato o subcadena)
    if not val:
        return False
    v_norm = _normalizar_busqueda(val)
    s_norm = _normalizar_busqueda(vig_raw)
    if v_norm in s_norm:
        return True
    # Verificar si el filtro es Mes + Año (ej. DIC 2026 o 12/2026) -> coincide con cualquier día de ese mes/año
    m_my = re.match(r'^([a-z]+)\s*[-/. ]+\s*(\d{2,4})$', v_norm)
    if m_my and m_my.group(1) in _MESES_VIGENCIA_MAP and vig_dt:
        mo_f = _MESES_VIGENCIA_MAP[m_my.group(1)]
        y_f = int(m_my.group(2)) + (2000 if int(m_my.group(2)) < 100 else 0)
        return vig_dt.year == y_f and vig_dt.month == mo_f
    m_num_my = re.match(r'^(\d{1,2})\s*[-/.]\s*(\d{4})$', val)
    if m_num_my and vig_dt:
        return vig_dt.year == int(m_num_my.group(2)) and vig_dt.month == int(m_num_my.group(1))
    # Comparación por fecha exacta parseada (ej. 2026-12-31 == 31/12/2026 == 31-12-26)
    val_dt = _parsear_fecha_vigencia(val)
    if vig_dt and val_dt and vig_dt == val_dt:
        return True
    return False


@app.route('/validar')
def validar_socio():
    socio_id = re.sub(r'\s+', '', request.args.get('id', '').strip()).upper()
    socio = None
    vigencia_vencida = False
    if socio_id:
        conn = get_db_connection()
        try:
            socio = conn.execute("SELECT * FROM socios WHERE UPPER(REPLACE(id, ' ', '')) = ?", (socio_id,)).fetchone()
        finally:
            conn.close()
        if socio:
            vigencia_vencida = _socio_esta_vencido(socio['vigencia'])
    return render_template('validar.html', socio=socio, vigencia_vencida=vigencia_vencida)

@app.route('/login', methods=['GET', 'POST'])
@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if session.get("admin_logged_in"):
        return redirect(url_for("admin"))
    if session.get("comercio_logged_in") and session.get("comercio_local_id"):
        return redirect(url_for("comercio_panel"))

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
    # Acceso unificado: tanto comercios como administradores ingresan por la misma pantalla
    return redirect(url_for("admin_login"))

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
                if not request.form.get('nombre_local', '').strip() or not request.form.get('descuento', '').strip() or not request.form.get('direccion', '').strip():
                    flash("Nombre del local, Descuento y Dirección son obligatorios.", "warning")
                    return redirect(url_for('comercio_panel', tab='tab-editar'))
                _, nombre = _guardar_datos_local(conn, request.form, request.files, target_local_id=local_id)
                conn.commit()
                invalidar_cache_asistente()
                _registrar_auditoria("Edición por Comercio", f"Dueño '{session.get('comercio_user')}' actualizó '{nombre}' (#{local_id})")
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
                socio_id = re.sub(r'\s+', '', request.form.get('id', '').strip()).upper()
                nombre = request.form.get('nombre', '').strip()
                carrera = request.form.get('carrera', '').strip()
                estatus = request.form.get('estatus', '').strip() or 'ACTIVO'
                vigencia = _normalizar_vigencia_input(request.form.get('vigencia', '').strip())
                correo_s = request.form.get('correo', '').strip().lower()
                telefono_s = request.form.get('telefono', '').strip()
                semestre_s = request.form.get('semestre', '').strip()
                idspe_s = re.sub(r'\s+', '', request.form.get('idspe', '').strip()).upper() or socio_id
                cargo_rol_s = request.form.get('cargo_rol', '').strip().upper() or 'MEMBER'
                modo_edicion = request.form.get('modo_edicion', '0').strip()
                if not socio_id or not nombre or not carrera:
                    flash("Matrícula, Nombre completo y Carrera son obligatorios.", "warning")
                    return redirect(url_for('admin', tab='tab-socio-form'))

                existente = conn.execute('SELECT nombre, foto FROM socios WHERE UPPER(id) = ?', (socio_id,)).fetchone()
                if existente and modo_edicion != '1':
                    flash(f"Ya existe un socio con la matrícula {socio_id} ({existente['nombre']}). Búscalo en la lista de Socios y presiona «Editar» para modificarlo.", "warning")
                    return redirect(url_for('admin', tab='tab-socio-form'))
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
                    if ext not in ('.jpg', '.jpeg', '.png', '.webp'):
                        flash("La foto del socio debe ser una imagen JPG, PNG o WebP.", "warning")
                        return redirect(url_for('admin', tab='tab-socio-form'))
                    safe_id = secure_filename(socio_id) or "socio"
                    filename = _guardar_imagen_optimizada(foto, app.config['UPLOAD_FOLDER'], f"socio_{safe_id}_{int(time.time())}_{secrets.token_hex(2)}", ext)

                if existente:
                    if not filename:
                        filename = existente['foto']
                    elif existente['foto'] and existente['foto'] != filename:
                        old_path = os.path.join(app.config['UPLOAD_FOLDER'], existente['foto'])
                        if os.path.exists(old_path):
                            os.remove(old_path)

                ahora_socio = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                conn.execute('''
                    INSERT INTO socios (
                        id, nombre, carrera, estatus, vigencia, foto, updated_at,
                        correo, telefono, semestre, origen, idspe, cargo_rol, fecha_registro
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Manual', ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        nombre=excluded.nombre, carrera=excluded.carrera,
                        estatus=excluded.estatus, vigencia=excluded.vigencia,
                        foto=COALESCE(excluded.foto, socios.foto),
                        updated_at=excluded.updated_at,
                        correo=excluded.correo,
                        telefono=excluded.telefono,
                        semestre=excluded.semestre,
                        idspe=excluded.idspe,
                        cargo_rol=excluded.cargo_rol
                ''', (socio_id, nombre, carrera, estatus, vigencia, filename, ahora_socio,
                      correo_s, telefono_s, semestre_s, idspe_s, cargo_rol_s, ahora_socio))
                conn.commit()
                _registrar_auditoria("Editar socio" if existente else "Registrar socio", f"{nombre} ({socio_id}) · {estatus}")
                flash(f"Socio {nombre} ({socio_id}) guardado correctamente.", "success")
                return redirect(url_for('admin', tab='tab-socio-form'))

            elif action == 'importar_socios_masivo':
                if not session.get("admin_is_superadmin"):
                    flash("Solo el administrador principal puede importar socios masivamente.", "danger")
                    return redirect(url_for('admin', tab='tab-socios-lista'))
                archivo = request.files.get('archivo_socios')
                if not archivo or not archivo.filename:
                    flash("Selecciona un archivo Excel (.xlsx / .xlsm) o CSV válido.", "warning")
                    return redirect(url_for('admin', tab='tab-socios-lista'))
                ext_s = os.path.splitext(archivo.filename)[1].lower()
                if ext_s not in ('.csv', '.xlsx', '.xlsm'):
                    flash("Formato no soportado. Usa un archivo Excel (.xlsx / .xlsm) o CSV (.csv).", "warning")
                    return redirect(url_for('admin', tab='tab-socios-lista'))
                filas = []
                imagenes_por_celda = {}
                hoja_usada = ""
                try:
                    raw_bytes = archivo.read()
                    if not raw_bytes:
                        flash("El archivo seleccionado está vacío (0 bytes).", "warning")
                        return redirect(url_for('admin', tab='tab-socios-lista'))
                    if ext_s in ('.xlsx', '.xlsm') and raw_bytes[:8] == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1':
                        flash(
                            "Este archivo está en formato antiguo (.xls) o protegido con contraseña de apertura. "
                            "Ábrelo en Excel, guárdalo sin contraseña como 'Libro de Excel (.xlsx)' y vuelve a importarlo.",
                            "warning",
                        )
                        return redirect(url_for('admin', tab='tab-socios-lista'))
                    if ext_s == '.csv':
                        import csv
                        try:
                            text_csv = raw_bytes.decode('utf-8-sig')
                        except UnicodeDecodeError:
                            text_csv = raw_bytes.decode('latin-1')
                        sample_line = text_csv.splitlines()[0] if text_csv.splitlines() else ''
                        delim = '\t' if sample_line.count('\t') > max(sample_line.count(','), sample_line.count(';')) else (';' if sample_line.count(';') > sample_line.count(',') else ',')
                        reader = csv.reader(text_csv.splitlines(), delimiter=delim)
                        for idx_csv, r in enumerate(reader, start=1):
                            row_vals = [_celda_excel_a_texto(c) for c in r]
                            if any(row_vals):
                                filas.append((idx_csv, row_vals))
                    else:
                        from openpyxl import load_workbook
                        wb_in = None
                        try:
                            wb_in = load_workbook(BytesIO(raw_bytes), read_only=True, data_only=True)
                        except Exception:
                            wb_in = load_workbook(BytesIO(raw_bytes), data_only=True)

                        def _leer_filas_hoja(ws_obj, max_vacias=5000):
                            res_f = []
                            vacias = 0
                            for r_num_i, r_v in enumerate(ws_obj.iter_rows(values_only=True), start=1):
                                row_vals_i = [_celda_excel_a_texto(c) for c in r_v]
                                if any(row_vals_i):
                                    res_f.append((r_num_i, row_vals_i))
                                    vacias = 0
                                else:
                                    vacias += 1
                                    if vacias >= max_vacias and res_f:
                                        break
                            return res_f

                        sheet_map = {name.strip().lower(): name for name in wb_in.sheetnames}
                        hojas_omitir_baja = {
                            'dashboard', 'guia_uso', 'panel_captura', 'vista_qrs',
                            'catálogo_unacar', 'catalogo_unacar', 'bitacora', 'comercios', 'reimpresiones'
                        }
                        orden_hojas = []
                        for pref in ('socios', 'bd_general'):
                            if pref in sheet_map:
                                orden_hojas.append(sheet_map[pref])
                        for nm in wb_in.sheetnames:
                            if nm not in orden_hojas and nm.strip().lower() not in hojas_omitir_baja:
                                orden_hojas.append(nm)
                        for nm in wb_in.sheetnames:
                            if nm not in orden_hojas:
                                orden_hojas.append(nm)

                        mejor_hoja = None
                        mejor_filas = []
                        fallback_hoja = None
                        fallback_filas = []
                        for nm in orden_hojas:
                            try:
                                cand_filas = _leer_filas_hoja(wb_in[nm])
                            except Exception:
                                continue
                            if not cand_filas:
                                continue
                            if fallback_hoja is None:
                                fallback_hoja, fallback_filas = nm, cand_filas
                            h_idx_c, _ = _detectar_encabezado_socios(cand_filas)
                            if h_idx_c is not None and len(cand_filas) > h_idx_c + 1:
                                mejor_hoja, mejor_filas = nm, cand_filas
                                break
                            if mejor_hoja is None and h_idx_c is not None:
                                mejor_hoja, mejor_filas = nm, cand_filas

                        if mejor_hoja is not None:
                            hoja_usada = mejor_hoja
                            filas = mejor_filas
                        elif fallback_hoja is not None:
                            hoja_usada = fallback_hoja
                            filas = fallback_filas
                        wb_in.close()

                        if hoja_usada:
                            imagenes_por_celda = _extraer_imagenes_xlsx_zip(raw_bytes, hoja_usada)
                except zipfile.BadZipFile:
                    flash("El archivo no es un Excel (.xlsx / .xlsm) válido o está dañado/encriptado.", "danger")
                    return redirect(url_for('admin', tab='tab-socios-lista'))
                except Exception as exc:
                    flash(f"No se pudo leer el archivo: {exc}", "danger")
                    return redirect(url_for('admin', tab='tab-socios-lista'))

                if not filas:
                    flash("El archivo no contiene registros de socios para importar.", "warning")
                    return redirect(url_for('admin', tab='tab-socios-lista'))

                # Detección inteligente de fila de encabezado (soporta Fila 1 BD_General/Socios, Fila 2 Fac_*, Fila 3 Lista_Entrega, etc.)
                hdr_idx, col_map = _detectar_encabezado_socios(filas)
                tiene_encabezado = (hdr_idx is not None)
                if tiene_encabezado:
                    col_mat = col_map['mat']
                    col_nom = col_map['nom']
                    col_car = col_map['car']
                    col_est = col_map['est']
                    col_vig = col_map['vig']
                    col_cor = col_map['cor']
                    col_tel = col_map['tel']
                    col_sem = col_map['sem']
                    col_ori = col_map['ori']
                    col_not = col_map['not']
                    col_idspe = col_map['idspe']
                    col_rol = col_map['rol']
                    col_freg = col_map['freg']
                    col_foto = col_map['foto']
                    filas_datos = filas[hdr_idx + 1:]
                else:
                    # Sin encabezados reconocibles: solo aceptar si parece un CSV/lista simple (2..6 cols, sin banner ni hoja ajena)
                    primera_no_vacia = [c for c in filas[0][1] if c.strip()]
                    primera_txt = _normalizar_busqueda(" ".join(primera_no_vacia))
                    if len(primera_no_vacia) < 2 or any(w in primera_txt for w in ('comercio', 'dashboard', 'padron', 'bitacora', 'guia de uso')):
                        flash(
                            f"No se encontraron columnas de Matrícula y Nombre en la hoja '{hoja_usada or 'activa'}'. "
                            "Asegúrate de subir un Excel de Socios, BD_General, Fac_* o Lista de Entrega válido.",
                            "warning",
                        )
                        return redirect(url_for('admin', tab='tab-socios-lista'))
                    col_mat = col_nom = col_car = col_est = col_vig = col_cor = col_tel = None
                    col_sem = col_ori = col_not = col_idspe = col_rol = col_freg = col_foto = None
                    filas_datos = filas

                nuevos_s, actualizados_s = 0, 0
                vig_def = (datetime.now() + timedelta(days=365)).strftime('%d/%m/%Y')
                for r_num, row_vals in filas_datos:
                    if len(row_vals) < 2:
                        continue
                    def _gv(idx_c):
                        return row_vals[idx_c].strip() if (idx_c is not None and idx_c < len(row_vals)) else ''

                    if tiene_encabezado:
                        raw_mat = _gv(col_mat)
                        snombre = _gv(col_nom)
                        scarrera = _gv(col_car)
                        raw_est = _gv(col_est)
                        raw_vig = _gv(col_vig)
                        scorreo = _gv(col_cor)
                        stelefono = _gv(col_tel)
                        ssemestre = _gv(col_sem)
                        sorigen = _gv(col_ori)
                        snotas = _gv(col_not)
                        sidspe = re.sub(r'\s+', '', _gv(col_idspe)).upper()
                        srol = _gv(col_rol).upper()
                        sfreg = _gv(col_freg)
                    else:
                        raw_mat = row_vals[0]
                        snombre = row_vals[1] if len(row_vals) > 1 else ''
                        scarrera = (row_vals[2] if len(row_vals) > 2 else '')
                        c3 = row_vals[3] if len(row_vals) > 3 else ''
                        c4 = row_vals[4] if len(row_vals) > 4 else ''
                        if c3.upper() in ('ACTIVO', 'INACTIVO'):
                            raw_est, raw_vig = c3, c4
                        else:
                            raw_vig, raw_est = c3, c4
                        scorreo = stelefono = ssemestre = sorigen = snotas = sidspe = srol = sfreg = ''

                    sid = re.sub(r'\s+', '', raw_mat).upper()
                    snombre = snombre.strip()
                    scarrera_raw = scarrera.strip()
                    if scarrera_raw == "Ingeniería en Tecnologías de Cómputo y Comunica":
                        scarrera_raw = "Ingeniería en Tecnologías de Cómputo y Comunicaciones"
                    scarrera = scarrera_raw or 'UNACAR'
                    raw_vig_clean = raw_vig.strip()
                    svig = raw_vig_clean or vig_def
                    est_up = raw_est.strip().upper()
                    es_rechazo_explicito = any(tok in est_up for tok in ('INACTIV', 'RECHAZ', 'BAJA', 'VENCID', 'CANCEL', 'SUSPEND'))
                    es_pendiente = ('PENDIENT' in est_up)
                    if es_rechazo_explicito or es_pendiente:
                        sest = 'INACTIVO'
                    else:
                        sest = 'ACTIVO'

                    if not sid or not snombre:
                        continue

                    ex_s = conn.execute(
                        'SELECT id, foto, estatus, carrera, vigencia, correo, telefono, semestre, origen, notas, idspe, cargo_rol, fecha_registro FROM socios WHERE UPPER(id) = ?',
                        (sid,)
                    ).fetchone()
                    nueva_foto_excel = None
                    raw_img = None
                    if col_foto is not None and (r_num, col_foto) in imagenes_por_celda:
                        raw_img = imagenes_por_celda[(r_num, col_foto)]
                    elif col_foto is None:
                        for (ir, ic), ib in imagenes_por_celda.items():
                            if ir == r_num:
                                raw_img = ib
                                break
                    if raw_img and len(raw_img) >= 16 and (raw_img[:2] == b'\xff\xd8' or raw_img[:4] in (b'\x89PNG', b'RIFF', b'GIF8')):
                        try:
                            os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
                            img_ext = '.png' if raw_img[:4] == b'\x89PNG' else ('.webp' if raw_img[:4] == b'RIFF' else ('.gif' if raw_img[:4] == b'GIF8' else '.jpg'))
                            safe_id = secure_filename(sid) or "socio"
                            fname_img = f"socio_{safe_id}_{int(time.time())}_{secrets.token_hex(2)}{img_ext}"
                            dst_img = os.path.join(app.config['UPLOAD_FOLDER'], fname_img)
                            with open(dst_img, 'wb') as f_out:
                                f_out.write(raw_img)
                            nueva_foto_excel = fname_img
                        except Exception:
                            nueva_foto_excel = None

                    ahora_imp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                    svig = _normalizar_vigencia_input(svig)
                    if ex_s:
                        # No degradar accidentalmente un socio ya ACTIVO si en Excel solo estaba Pendiente de Validación
                        est_actual_s = (ex_s['estatus'] or '').strip().upper()
                        sest_final = 'ACTIVO' if (est_actual_s == 'ACTIVO' and es_pendiente and not es_rechazo_explicito) else sest
                        carrera_fin = scarrera_raw or (ex_s['carrera'] or 'UNACAR')
                        vig_fin = _normalizar_vigencia_input(raw_vig_clean) if raw_vig_clean else (ex_s['vigencia'] or svig)
                        foto_fin = nueva_foto_excel or ex_s['foto']
                        if nueva_foto_excel and ex_s['foto'] and ex_s['foto'] != nueva_foto_excel:
                            try:
                                old_f_p = os.path.join(app.config['UPLOAD_FOLDER'], ex_s['foto'])
                                if os.path.isfile(old_f_p):
                                    os.remove(old_f_p)
                            except OSError:
                                pass
                        conn.execute(
                            '''UPDATE socios SET
                               nombre = ?, carrera = ?, estatus = ?, vigencia = ?, foto = ?, updated_at = ?,
                               correo = COALESCE(NULLIF(?, ''), correo),
                               telefono = COALESCE(NULLIF(?, ''), telefono),
                               semestre = COALESCE(NULLIF(?, ''), semestre),
                               origen = COALESCE(NULLIF(?, ''), origen),
                               notas = COALESCE(NULLIF(?, ''), notas),
                               idspe = COALESCE(NULLIF(?, ''), idspe),
                               cargo_rol = COALESCE(NULLIF(?, ''), cargo_rol),
                               fecha_registro = COALESCE(NULLIF(?, ''), fecha_registro)
                               WHERE id = ?''',
                            (snombre, carrera_fin, sest_final, vig_fin, foto_fin, ahora_imp,
                             scorreo, stelefono, ssemestre, sorigen, snotas, sidspe, srol, sfreg, ex_s['id'])
                        )
                        actualizados_s += 1
                    else:
                        conn.execute(
                            '''INSERT INTO socios
                               (id, nombre, carrera, estatus, vigencia, foto, updated_at,
                                correo, telefono, semestre, origen, notas, idspe, cargo_rol, fecha_registro)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                            (sid, snombre, scarrera, sest, svig, nueva_foto_excel, ahora_imp,
                             scorreo, stelefono, ssemestre, sorigen or 'Excel', snotas,
                             sidspe or sid, srol or 'MEMBER', sfreg or ahora_imp)
                        )
                        nuevos_s += 1
                conn.commit()
                origen_lbl = f"{secure_filename(archivo.filename)}" + (f" (hoja '{hoja_usada}')" if hoja_usada else "")
                _registrar_auditoria("Importar Socios Masivo", f"Importó {nuevos_s} nuevo(s) y {actualizados_s} actualizado(s) desde {origen_lbl}")
                flash(f"✓ Importación completada desde {origen_lbl}: {nuevos_s} socio(s) nuevo(s) y {actualizados_s} actualizado(s).", "success")
                return redirect(url_for('admin', tab='tab-socios-lista'))

            elif action == 'accion_masiva_socios':
                if not session.get("admin_is_superadmin"):
                    flash("Solo el administrador principal puede ejecutar renovaciones o cierres masivos.", "danger")
                    return redirect(url_for('admin', tab='tab-socios-lista'))
                filtro_tipo = request.form.get('filtro_tipo', '').strip().lower() or 'texto'
                if filtro_tipo not in ('exacta', 'hasta_fecha', 'vencidos', 'texto', 'todos', 'activos', 'inactivos'):
                    filtro_tipo = 'texto'
                vig_origen = request.form.get('vigencia_origen', '').strip()
                fecha_limite = request.form.get('fecha_limite', '').strip()
                texto_filtro = request.form.get('texto_filtro', '').strip()
                if filtro_tipo == 'hasta_fecha':
                    valor_filtro = fecha_limite or vig_origen
                elif filtro_tipo == 'texto':
                    valor_filtro = texto_filtro or vig_origen
                else:
                    valor_filtro = vig_origen

                modo = request.form.get('modo_masivo', '').strip().lower()
                nueva_vig = _normalizar_vigencia_input(request.form.get('nueva_vigencia', '').strip())

                if filtro_tipo in ('exacta', 'hasta_fecha', 'texto') and not valor_filtro:
                    flash("Selecciona o escribe un valor de vigencia/fecha para aplicar la acción masiva.", "warning")
                    return redirect(url_for('admin', tab='tab-socios-lista'))
                if filtro_tipo == 'hasta_fecha' and not _parsear_fecha_vigencia(valor_filtro):
                    flash(f"La fecha límite '{valor_filtro}' no tiene un formato válido (usa DD/MM/AAAA o el selector de fecha).", "warning")
                    return redirect(url_for('admin', tab='tab-socios-lista'))
                if modo not in ('desactivar', 'activar', 'renovar', 'solo_vigencia'):
                    flash("Selecciona una acción masiva válida.", "warning")
                    return redirect(url_for('admin', tab='tab-socios-lista'))
                if modo in ('renovar', 'solo_vigencia') and not nueva_vig:
                    flash("Escribe o selecciona la nueva vigencia para actualizar a los socios.", "warning")
                    return redirect(url_for('admin', tab='tab-socios-lista'))

                todos_socios = conn.execute('SELECT id, nombre, estatus, vigencia FROM socios').fetchall()
                hoy_ref = date.today()
                coinciden = [s for s in todos_socios if _coincide_filtro_socio_masivo(s, filtro_tipo, valor_filtro, hoy=hoy_ref)]

                etiquetas_filtro = {
                    'exacta': f"vigencia '{valor_filtro}'",
                    'hasta_fecha': f"vigencia ≤ '{_normalizar_vigencia_input(valor_filtro)}'",
                    'vencidos': f"vencidos antes de {hoy_ref.strftime('%d/%m/%Y')}",
                    'texto': f"filtro '{valor_filtro}'",
                    'todos': "todos los socios",
                    'activos': "todos los socios ACTIVOS",
                    'inactivos': "todos los socios INACTIVOS",
                }
                desc_filtro = etiquetas_filtro.get(filtro_tipo, valor_filtro)

                if not coinciden:
                    vigs_disp = sorted({(s['vigencia'] or '').strip() for s in todos_socios if (s['vigencia'] or '').strip()})
                    sug = f" Vigencias registradas: {', '.join(vigs_disp[:6])}." if vigs_disp else ""
                    flash(f"Ningún socio coincidió con {desc_filtro}.{sug}", "warning")
                    return redirect(url_for('admin', tab='tab-socios-lista'))

                ahora_masivo = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                modificados = 0
                for sc in coinciden:
                    est_cur = (sc['estatus'] or '').strip().upper()
                    vig_cur = (sc['vigencia'] or '').strip()
                    if modo == 'desactivar':
                        if est_cur != 'INACTIVO':
                            conn.execute("UPDATE socios SET estatus = 'INACTIVO', updated_at = ? WHERE id = ?", (ahora_masivo, sc['id']))
                            modificados += 1
                    elif modo == 'activar':
                        if est_cur != 'ACTIVO':
                            conn.execute("UPDATE socios SET estatus = 'ACTIVO', updated_at = ? WHERE id = ?", (ahora_masivo, sc['id']))
                            modificados += 1
                    elif modo == 'renovar':
                        if est_cur != 'ACTIVO' or vig_cur != nueva_vig:
                            conn.execute("UPDATE socios SET vigencia = ?, estatus = 'ACTIVO', updated_at = ? WHERE id = ?", (nueva_vig, ahora_masivo, sc['id']))
                            modificados += 1
                    elif modo == 'solo_vigencia':
                        if vig_cur != nueva_vig:
                            conn.execute("UPDATE socios SET vigencia = ?, updated_at = ? WHERE id = ?", (nueva_vig, ahora_masivo, sc['id']))
                            modificados += 1
                conn.commit()

                sin_cambio = len(coinciden) - modificados
                extra_sc = f" ({sin_cambio} ya estaban en ese estado)" if sin_cambio > 0 else ""
                if modo == 'desactivar':
                    _registrar_auditoria("Baja Masiva Socios", f"Desactivó {modificados}/{len(coinciden)} socio(s) con {desc_filtro}")
                    flash(f"✓ Se pasaron a INACTIVO {modificados} socio(s) con {desc_filtro}{extra_sc}.", "success" if modificados else "warning")
                elif modo == 'activar':
                    _registrar_auditoria("Activación Masiva Socios", f"Activó {modificados}/{len(coinciden)} socio(s) con {desc_filtro}")
                    flash(f"✓ Se pasaron a ACTIVO {modificados} socio(s) con {desc_filtro}{extra_sc}.", "success" if modificados else "warning")
                elif modo == 'renovar':
                    _registrar_auditoria("Renovación Masiva Socios", f"Renovó {modificados}/{len(coinciden)} socio(s) ({desc_filtro}) → '{nueva_vig}' (ACTIVO)")
                    flash(f"✓ Se renovaron {modificados} socio(s) ({desc_filtro}) → '{nueva_vig}' (ACTIVO){extra_sc}.", "success" if modificados else "warning")
                elif modo == 'solo_vigencia':
                    _registrar_auditoria("Cambio Masivo Vigencia", f"Actualizó vigencia de {modificados}/{len(coinciden)} socio(s) ({desc_filtro}) → '{nueva_vig}'")
                    flash(f"✓ Se actualizó la vigencia de {modificados} socio(s) ({desc_filtro}) → '{nueva_vig}' conservando su estatus{extra_sc}.", "success" if modificados else "warning")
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
                        conn.execute(
                            'UPDATE socios SET estatus = ?, updated_at = ? WHERE id = ?',
                            (nuevo_estatus, datetime.now().strftime('%Y-%m-%d %H:%M:%S'), socio_id)
                        )
                        conn.commit()
                        _registrar_auditoria("Cambiar estatus socio", f"{row['nombre']} ({socio_id}) → {nuevo_estatus}")
                        flash(f"Socio {row['nombre']} ({socio_id}) ahora está {nuevo_estatus}.", "success")
                return redirect(url_for('admin', tab='tab-socios-lista'))

            elif action == 'eliminar_socio':
                if not permisos['perm_socios_eliminar']:
                    flash("No tienes permiso para eliminar socios.", "danger")
                    return redirect(url_for('admin', tab='tab-socios-lista'))
                socio_id = request.form.get('socio_id', '').strip()
                if socio_id:
                    row = conn.execute('SELECT nombre, foto FROM socios WHERE id = ?', (socio_id,)).fetchone()
                    if row and row['foto']:
                        foto_path = os.path.join(app.config['UPLOAD_FOLDER'], row['foto'])
                        if os.path.exists(foto_path):
                            os.remove(foto_path)
                    conn.execute('DELETE FROM socios WHERE id = ?', (socio_id,))
                    conn.commit()
                    _registrar_auditoria("Eliminar socio", f"{row['nombre'] if row else ''} ({socio_id})")
                    flash(f"Socio {socio_id} eliminado.", "success")
                return redirect(url_for('admin', tab='tab-socios-lista'))

            elif action == 'aprobar_solicitud':
                if not permisos['perm_solicitudes']:
                    flash("No tienes permiso para gestionar solicitudes.", "danger")
                    return redirect(url_for('admin'))
                sol_id = request.form.get('solicitud_id', '').strip()
                vigencia_in = _normalizar_vigencia_input(request.form.get('vigencia', '').strip())
                notas_in = request.form.get('notas', '').strip()
                if not vigencia_in:
                    vigencia_in = (datetime.now() + timedelta(days=365)).strftime('%d/%m/%Y')

                if sol_id.isdigit():
                    res_ap = _aprobar_una_solicitud(conn, int(sol_id), vigencia_in, notas_in)
                    if res_ap:
                        conn.commit()
                        _registrar_auditoria("Aprobar Solicitud", f"{res_ap['nombre']} ({res_ap['matricula']}) · Vigencia {vigencia_in}")
                        flash(f"Solicitud de {res_ap['nombre']} ({res_ap['matricula']}) aprobada y activada como socio.", "success")
                return redirect(url_for('admin', tab='tab-solicitudes'))

            elif action == 'aprobar_solicitudes_masivo':
                if not permisos['perm_solicitudes']:
                    flash("No tienes permiso para gestionar solicitudes.", "danger")
                    return redirect(url_for('admin'))
                raw_ids = request.form.getlist('solicitud_ids[]')
                vigencia_in = _normalizar_vigencia_input(request.form.get('vigencia_masiva', '').strip())
                if not vigencia_in:
                    vigencia_in = (datetime.now() + timedelta(days=365)).strftime('%d/%m/%Y')
                ids_validos = [int(x) for x in raw_ids if str(x).strip().isdigit()]
                if not ids_validos:
                    flash("Selecciona al menos una solicitud para aprobar en lote.", "warning")
                    return redirect(url_for('admin', tab='tab-solicitudes'))
                aprobados = []
                for sid_int in ids_validos:
                    res_ap = _aprobar_una_solicitud(conn, sid_int, vigencia_in, '')
                    if res_ap:
                        aprobados.append(res_ap)
                conn.commit()
                if aprobados:
                    _registrar_auditoria(
                        "Aprobación Masiva Solicitudes",
                        f"Aprobó {len(aprobados)} solicitud(es) con vigencia {vigencia_in}"
                    )
                    flash(f"✓ Se aprobaron y activaron {len(aprobados)} solicitud(es) como socios SPE (vigencia {vigencia_in}).", "success")
                else:
                    flash("No se encontraron solicitudes válidas para aprobar.", "warning")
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
                        if not _usuario_es_valido(com_user):
                            flash("El usuario del comercio debe tener 3-30 caracteres (letras incluyendo ñ/acentos, números, ., _, -). El comercio sí se guardó.", "warning")
                        elif com_user.casefold() == patriarca_user.casefold():
                            flash("El usuario del comercio no puede coincidir con el administrador principal.", "warning")
                        else:
                            choca_admin = _usuario_existe_en_tabla(conn, 'admin_users', com_user)
                            choca_otro = _usuario_existe_en_tabla(conn, 'comercio_users', com_user, excluir_local_id=target_local_id)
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
                                        msg_extra = f" | Acceso creado → Usuario: {com_user} (entra en /login o /admin/login)."

                conn.commit()
                invalidar_cache_asistente()
                _registrar_auditoria("Guardar Comercio", f"Comercio '{nombre}' (#{target_local_id})")
                flash(f"Comercio '{nombre}' guardado correctamente.{msg_extra}", "success")
                return redirect(url_for('admin', tab='tab-local-form'))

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

                    row_del = conn.execute('SELECT nombre FROM locales WHERE id = ?', (local_id,)).fetchone()
                    if row_del and row_del['nombre']:
                        conn.execute(
                            'INSERT OR REPLACE INTO eliminados_log (nombre_norm, eliminado_en) VALUES (?, ?)',
                            (_normalizar_busqueda(row_del['nombre']), datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
                        )
                    conn.execute('DELETE FROM fotos_locales WHERE local_id = ?', (local_id,))
                    conn.execute('DELETE FROM especiales_locales WHERE local_id = ?', (local_id,))
                    conn.execute('DELETE FROM comercio_users WHERE local_id = ?', (local_id,))
                    conn.execute('DELETE FROM comentarios_locales WHERE local_id = ?', (local_id,))
                    conn.execute('DELETE FROM visitas_locales WHERE local_id = ?', (local_id,))
                    conn.execute('DELETE FROM locales WHERE id = ?', (local_id,))
                    conn.commit()
                    invalidar_cache_asistente()
                    _registrar_auditoria("Eliminar Comercio", f"Eliminó '{row_del['nombre'] if row_del else local_id}' (#{local_id})")
                    flash("Comercio eliminado correctamente.", "success")
                return_tab = request.form.get('return_tab', '').strip()
                dest_tab = return_tab if return_tab in ('tab-locales-lista', 'tab-local-form') else 'tab-locales-lista'
                return redirect(url_for('admin', tab=dest_tab))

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

                    if not _usuario_es_valido(nuevo_user):
                        flash("El usuario debe tener entre 3 y 30 caracteres (letras incluyendo ñ/acentos, números, punto, guion o guion bajo).", "warning")
                        return redirect(url_for('admin', tab='tab-admins'))
                    if len(nuevo_pass) < 8 or nuevo_pass.casefold() == nuevo_user.casefold():
                        flash("La contraseña del nuevo administrador debe tener al menos 8 caracteres y ser distinta al usuario.", "warning")
                        return redirect(url_for('admin', tab='tab-admins'))
                    if nuevo_user.casefold() == patriarca_user.casefold():
                        flash("No puedes crear un administrador con el mismo usuario que el administrador principal.", "danger")
                        return redirect(url_for('admin', tab='tab-admins'))

                    if _usuario_existe_en_tabla(conn, 'admin_users', nuevo_user) or _usuario_existe_en_tabla(conn, 'comercio_users', nuevo_user):
                        flash(f"El usuario '{nuevo_user}' ya está en uso.", "warning")
                        return redirect(url_for('admin', tab='tab-admins'))

                    conn.execute('''
                        INSERT INTO admin_users (
                            username, nombre, password_hash, activo, creado_por, fecha_registro,
                            perm_socios_agregar, perm_socios_modificar, perm_socios_eliminar,
                            perm_locales_agregar, perm_locales_modificar, perm_locales_eliminar,
                            perm_solicitudes, perm_exportar_excel, perm_portal_editar
                        )
                        VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        perms_in['perm_exportar_excel'],
                        perms_in['perm_portal_editar']
                    ))
                    conn.commit()
                    _registrar_auditoria("Crear Administrador", f"Creó la cuenta '{nuevo_user}' ({nuevo_nombre})")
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
                                    perm_solicitudes=?, perm_exportar_excel=?, perm_portal_editar=?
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
                                perms_in['perm_portal_editar'],
                                int(adm_id)
                            ))
                            conn.commit()
                            _registrar_auditoria("Actualizar Permisos", f"Actualizó permisos del administrador '{row['username']}'")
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
                            _registrar_auditoria("Estado Administrador", f"Administrador '{row['username']}' {etiqueta}")
                            flash(f"Administrador '{row['username']}' {etiqueta}.", "success")
                    return redirect(url_for('admin', tab='tab-admins'))

                elif action == 'cambiar_password_admin':
                    adm_id = request.form.get('admin_id', '').strip()
                    nueva_clave = request.form.get('new_password', '')
                    if len(nueva_clave) < 8:
                        flash("La nueva contraseña debe tener al menos 8 caracteres.", "warning")
                        return redirect(url_for('admin', tab='tab-admins'))
                    if adm_id.isdigit():
                        row = conn.execute('SELECT username FROM admin_users WHERE id = ?', (int(adm_id),)).fetchone()
                        if row:
                            if nueva_clave.lower() == row['username'].lower():
                                flash("La contraseña no puede ser igual al nombre de usuario.", "warning")
                                return redirect(url_for('admin', tab='tab-admins'))
                            conn.execute(
                                'UPDATE admin_users SET password_hash = ? WHERE id = ?',
                                (generate_password_hash(nueva_clave), int(adm_id))
                            )
                            conn.commit()
                            _registrar_auditoria("Cambiar Contraseña Admin", f"Actualizó contraseña de '{row['username']}'")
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
                                _registrar_auditoria("Eliminar Administrador", f"Eliminó permanentemente a '{row['username']}'")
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
                       perm_solicitudes, perm_exportar_excel, perm_portal_editar
                FROM admin_users ORDER BY id ASC
            ''').fetchall()
            if is_superadmin else []
        )
        audit_logs = (
            conn.execute('SELECT id, fecha, usuario, rol, accion, detalle FROM audit_log ORDER BY id DESC LIMIT 150').fetchall()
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
    hoy_ref = date.today()
    vigencia_default = (datetime.now() + timedelta(days=365)).strftime('%d/%m/%Y')
    vigencias_conteo = {}
    socios_vencidos_ids = set()
    socios_vigencia_iso = {}
    for s in socios:
        v_str = (s['vigencia'] or '').strip()
        v_dt = _parsear_fecha_vigencia(v_str)
        socios_vigencia_iso[s['id']] = v_dt.strftime('%Y-%m-%d') if v_dt else ''
        if v_dt and v_dt < hoy_ref:
            socios_vencidos_ids.add(s['id'])
        if v_str:
            bucket = vigencias_conteo.setdefault(v_str, {'vigencia': v_str, 'total': 0, 'activos': 0, 'inactivos': 0, 'vencida': bool(v_dt and v_dt < hoy_ref)})
            bucket['total'] += 1
            if (s['estatus'] or '').upper() == 'ACTIVO':
                bucket['activos'] += 1
            else:
                bucket['inactivos'] += 1
    vigencias_resumen = sorted(vigencias_conteo.values(), key=lambda x: (_parsear_fecha_vigencia(x['vigencia']) or date(9999, 12, 31), x['vigencia']))
    tabs_validas = {'tab-socios-lista', 'tab-locales-lista'}
    if permisos['perm_solicitudes']:
        tabs_validas.add('tab-solicitudes')
    if permisos['perm_socios_agregar'] or permisos['perm_socios_modificar']:
        tabs_validas.add('tab-socio-form')
    if permisos['perm_locales_agregar'] or permisos['perm_locales_modificar']:
        tabs_validas.add('tab-local-form')
    if is_superadmin:
        tabs_validas.add('tab-admins')
        tabs_validas.add('tab-portal-editor')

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
        vigencias_resumen=vigencias_resumen,
        socios_vencidos_ids=socios_vencidos_ids,
        socios_vigencia_iso=socios_vigencia_iso,
        hoy_iso=hoy_ref.strftime('%Y-%m-%d'),
        active_tab=active_tab,
        admin_user=session.get('admin_user', 'admin'),
        is_superadmin=is_superadmin,
        patriarca_user=patriarca_user,
        admin_users=admin_users,
        permisos=permisos,
        carreras_catalogo=sorted(CATALOGO_CARRERAS.keys()),
        comercios_users_map=comercios_users_map,
        visitas_map=visitas_map,
        comentarios_map=comentarios_map,
        audit_logs=audit_logs,
        estado_respaldo=_estado_respaldo_offline()
    )


def _aprobar_una_solicitud(conn, sol_id_int, vigencia_in, notas_in=''):
    """Aprueba una solicitud individual, copia su fotografía y activa/actualiza al socio en SQLite."""
    sol = conn.execute('SELECT * FROM solicitudes_credencial WHERE id = ?', (sol_id_int,)).fetchone()
    if not sol:
        return None
    mat_norm = re.sub(r'\s+', '', (sol['matricula'] or '').strip()).upper()
    if not mat_norm:
        return None
    foto_socio = None
    if sol['foto_rostro']:
        origen_foto = os.path.join(FOTOS_FOLDER, sol['foto_rostro'])
        if os.path.isfile(origen_foto):
            ext = os.path.splitext(sol['foto_rostro'])[1].lower() or '.jpg'
            safe_mat = secure_filename(mat_norm) or f"socio_{sol['id']}"
            foto_socio = secure_filename(f"socio_{safe_mat}_{int(time.time())}_{secrets.token_hex(2)}{ext}")
            destino_foto = os.path.join(app.config['UPLOAD_FOLDER'], foto_socio)
            shutil.copy2(origen_foto, destino_foto)

    existente = conn.execute('SELECT foto FROM socios WHERE UPPER(id) = ?', (mat_norm,)).fetchone()
    if existente:
        if not foto_socio:
            foto_socio = existente['foto']
        elif existente['foto'] and existente['foto'] != foto_socio:
            old_path = os.path.join(app.config['UPLOAD_FOLDER'], existente['foto'])
            if os.path.exists(old_path):
                os.remove(old_path)

    ahora_ap = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    vig_norm = _normalizar_vigencia_input(vigencia_in) or (datetime.now() + timedelta(days=365)).strftime('%d/%m/%Y')
    conn.execute('''
        INSERT INTO socios (
            id, nombre, carrera, estatus, vigencia, foto, updated_at,
            correo, telefono, semestre, origen, notas, idspe, cargo_rol, fecha_registro
        )
        VALUES (?, ?, ?, 'ACTIVO', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'MEMBER', ?)
        ON CONFLICT(id) DO UPDATE SET
            nombre=excluded.nombre,
            carrera=excluded.carrera,
            estatus='ACTIVO',
            vigencia=excluded.vigencia,
            foto=COALESCE(excluded.foto, socios.foto),
            updated_at=excluded.updated_at,
            correo=COALESCE(NULLIF(excluded.correo, ''), socios.correo),
            telefono=COALESCE(NULLIF(excluded.telefono, ''), socios.telefono),
            semestre=COALESCE(NULLIF(excluded.semestre, ''), socios.semestre),
            origen=COALESCE(NULLIF(excluded.origen, ''), socios.origen),
            notas=COALESCE(NULLIF(excluded.notas, ''), socios.notas),
            fecha_registro=COALESCE(NULLIF(excluded.fecha_registro, ''), socios.fecha_registro)
    ''', (
        mat_norm, sol['nombre'], sol['carrera'], vig_norm, foto_socio, ahora_ap,
        sol['correo'] or '', sol['telefono'] or '', sol['semestre'] or '',
        sol['origen'] or 'Web', notas_in or sol['notas'] or '', mat_norm,
        sol['fecha_registro'] or ahora_ap
    ))

    conn.execute(
        'UPDATE solicitudes_credencial SET estatus = ?, notas = ? WHERE id = ?',
        ('Aprobada', notas_in or f"Activado como socio (vigencia {vig_norm})", sol_id_int)
    )
    return {'matricula': mat_norm, 'nombre': sol['nombre']}


def _ruta_marca_respaldo():
    base_dir = DATA_DIR if DATA_DIR else BASE_DIR
    return os.path.join(base_dir, '.last_backup_ts')


def _marcar_ultimo_respaldo_zip():
    try:
        marca = _ruta_marca_respaldo()
        os.makedirs(os.path.dirname(marca), exist_ok=True)
        with open(marca, 'w', encoding='utf-8') as f:
            f.write(f"{time.time():.3f}|{datetime.now().strftime('%d/%m/%Y %H:%M')}")
    except Exception:
        pass


def _estado_respaldo_offline():
    """Detecta si existen cambios en BD o portal posteriores a la última descarga de Respaldo (.zip) en modo offline."""
    es_offline = os.environ.get('SPE_OFFLINE_MODE') == '1'
    if not es_offline:
        return {'es_offline': False, 'pendiente': False, 'ultimo_txt': ''}
    ultimo_ts = 0.0
    ultimo_txt = ''
    marca = _ruta_marca_respaldo()
    if os.path.isfile(marca):
        try:
            raw = open(marca, 'r', encoding='utf-8').read().strip()
            parts = raw.split('|', 1)
            ultimo_ts = float(parts[0])
            ultimo_txt = parts[1] if len(parts) > 1 else ''
        except Exception:
            ultimo_ts = 0.0
    max_mtime = 0.0
    for p in (DB_NAME, str(_PORTAL_CONTENT_FILE)):
        try:
            if os.path.isfile(p):
                max_mtime = max(max_mtime, os.path.getmtime(p))
        except OSError:
            pass
    pendiente = bool(max_mtime > 0 and (ultimo_ts <= 0 or max_mtime > ultimo_ts + 2.0))
    return {'es_offline': True, 'pendiente': pendiente, 'ultimo_txt': ultimo_txt}

@app.route('/admin/respaldo-completo')
@admin_required
def descargar_respaldo_completo():
    if not session.get("admin_is_superadmin"):
        flash("Solo el Patriarca puede descargar el respaldo completo del sistema.", "danger")
        return redirect(url_for('admin'))
    _portal_ensure_storage()
    import tempfile
    buf = BytesIO()
    ts = datetime.now().strftime('%Y%m%d_%H%M')
    tmp_db = None
    try:
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            if os.path.isfile(DB_NAME):
                with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as tf:
                    tmp_db = tf.name
                src_db = sqlite3.connect(DB_NAME)
                dst_db = sqlite3.connect(tmp_db)
                try:
                    src_db.backup(dst_db)
                finally:
                    dst_db.close()
                    src_db.close()
                zf.write(tmp_db, arcname='spe_database.db')
            if _PORTAL_CONTENT_FILE.is_file():
                zf.write(str(_PORTAL_CONTENT_FILE), arcname='static/data/site-content.json')
            # Recolectar archivos referenciados para omitir fotos huérfanas auto-generadas
            usados_upload = set()
            if os.path.isfile(DB_NAME):
                c_ref = sqlite3.connect(DB_NAME)
                try:
                    for q in (
                        "SELECT foto_portada, foto_perfil, foto, archivo_menu FROM locales",
                        "SELECT foto FROM fotos_locales",
                        "SELECT foto FROM especiales_locales",
                        "SELECT foto FROM socios",
                    ):
                        try:
                            for row in c_ref.execute(q).fetchall():
                                for val in row:
                                    if val:
                                        usados_upload.add(os.path.basename(str(val)))
                        except sqlite3.OperationalError:
                            pass
                finally:
                    c_ref.close()
            if _PORTAL_CONTENT_FILE.is_file():
                try:
                    raw_sc = _PORTAL_CONTENT_FILE.read_text(encoding='utf-8')
                    for m_img in re.findall(r'static/fotos/([^"\'\s<>]+)', raw_sc):
                        usados_upload.add(os.path.basename(m_img))
                except Exception:
                    pass
            _auto_prefixes = ('portada_', 'perfil_', 'galeria_', 'esp_', 'menu_', 'socio_')
            if os.path.isdir(UPLOAD_FOLDER):
                for fname in os.listdir(UPLOAD_FOLDER):
                    fpath = os.path.join(UPLOAD_FOLDER, fname)
                    if os.path.isfile(fpath):
                        if fname.startswith(_auto_prefixes) and fname not in usados_upload:
                            continue
                        zf.write(fpath, arcname=f'static/fotos/{fname}')
            if _PORTAL_UPLOADS_DIR.is_dir():
                for pfile in _PORTAL_UPLOADS_DIR.iterdir():
                    if pfile.is_file():
                        zf.write(str(pfile), arcname=f'static/fotos/uploads/{pfile.name}')
            if os.path.isdir(FOTOS_FOLDER):
                for fname in os.listdir(FOTOS_FOLDER):
                    fpath = os.path.join(FOTOS_FOLDER, fname)
                    if os.path.isfile(fpath):
                        zf.write(fpath, arcname=f'uploads/fotos/{fname}')
            if os.path.isdir(CREDENCIALES_FOLDER):
                for fname in os.listdir(CREDENCIALES_FOLDER):
                    fpath = os.path.join(CREDENCIALES_FOLDER, fname)
                    if os.path.isfile(fpath):
                        zf.write(fpath, arcname=f'uploads/credenciales/{fname}')
    finally:
        if tmp_db and os.path.exists(tmp_db):
            try:
                os.remove(tmp_db)
            except OSError:
                pass
    buf.seek(0)
    _registrar_auditoria("Respaldo completo", f"Descarga de Respaldo_SPE_UNACAR_{ts}.zip")
    _marcar_ultimo_respaldo_zip()
    return send_file(
        buf,
        mimetype='application/zip',
        as_attachment=True,
        download_name=f'Respaldo_SPE_UNACAR_{ts}.zip'
    )


@app.route('/admin/exportar-bitacora-excel')
@admin_required
def exportar_bitacora_excel():
    """Exporta la bitácora completa de auditoría en formato Excel oficial SPE UNACAR (.xlsx)."""
    if not session.get("admin_is_superadmin"):
        flash("Solo el administrador principal puede exportar la bitácora.", "danger")
        return redirect(url_for('admin'))
    conn = get_db_connection()
    try:
        logs_rows = conn.execute(
            'SELECT id, fecha, usuario, rol, accion, detalle FROM audit_log ORDER BY id DESC LIMIT 2000'
        ).fetchall()
    finally:
        conn.close()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Bitacora"
    enc_log = ["ID", "Fecha y Hora", "Usuario", "Rol", "Acción", "Detalle"]
    cell_align = Alignment(vertical="center", wrap_text=True)
    ws.append(enc_log)
    for idx_l, lg in enumerate(logs_rows, start=2):
        ws.append([
            lg["id"],
            _sanitizar_celda_excel(lg["fecha"]),
            _sanitizar_celda_excel(lg["usuario"]),
            _sanitizar_celda_excel(lg["rol"]),
            _sanitizar_celda_excel(lg["accion"]),
            _sanitizar_celda_excel(lg["detalle"]),
        ])
        for col_i in range(1, len(enc_log) + 1):
            ws.cell(row=idx_l, column=col_i).alignment = cell_align
    _estilizar_hoja_spe(ws, enc_log, text_cols={'B'})

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    wb.close()
    ts = datetime.now().strftime("%Y%m%d_%H%M")
    return send_file(
        output,
        as_attachment=True,
        download_name=f"Bitacora_SPE_UNACAR_{ts}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

@app.route('/admin/importar-respaldo', methods=['POST'])
@admin_required
def importar_respaldo_completo():
    if not session.get("admin_is_superadmin"):
        flash("Solo el Patriarca puede importar un respaldo completo.", "danger")
        return redirect(url_for('admin'))
    if not _validar_csrf():
        flash("Token de seguridad inválido. Recarga e intenta de nuevo.", "danger")
        return redirect(url_for('admin'))
    archivo = request.files.get('archivo_respaldo')
    if not archivo or not archivo.filename or not archivo.filename.lower().endswith('.zip'):
        flash("Selecciona un archivo de respaldo válido (.zip).", "warning")
        return redirect(url_for('admin'))
    _portal_ensure_storage()
    importados = 0
    try:
        with zipfile.ZipFile(archivo.stream, 'r') as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name = info.filename.replace("\\", "/").lstrip("/")
                if ".." in name:
                    continue
                if name in ('spe_database.db', 'seed/spe_seed.db'):
                    with zf.open(info) as src, open(DB_NAME, 'wb') as out:
                        out.write(src.read())
                    importados += 1
                elif name in ('site-content.json', 'static/data/site-content.json'):
                    with zf.open(info) as src, open(str(_PORTAL_CONTENT_FILE), 'wb') as out:
                        out.write(src.read())
                    importados += 1
                elif name.startswith('static/fotos/uploads/'):
                    fname = secure_filename(os.path.basename(name))
                    if fname:
                        with zf.open(info) as src, open(str(_PORTAL_UPLOADS_DIR / fname), 'wb') as out:
                            out.write(src.read())
                        importados += 1
                elif name.startswith('static/fotos/'):
                    rel = name[len('static/fotos/'):]
                    if '/' not in rel:
                        fname = secure_filename(rel)
                        if fname:
                            with zf.open(info) as src, open(os.path.join(UPLOAD_FOLDER, fname), 'wb') as out:
                                out.write(src.read())
                            importados += 1
                elif name.startswith('uploads/fotos/'):
                    fname = secure_filename(os.path.basename(name))
                    if fname:
                        os.makedirs(FOTOS_FOLDER, exist_ok=True)
                        with zf.open(info) as src, open(os.path.join(FOTOS_FOLDER, fname), 'wb') as out:
                            out.write(src.read())
                        importados += 1
                elif name.startswith('uploads/credenciales/'):
                    fname = secure_filename(os.path.basename(name))
                    if fname:
                        os.makedirs(CREDENCIALES_FOLDER, exist_ok=True)
                        with zf.open(info) as src, open(os.path.join(CREDENCIALES_FOLDER, fname), 'wb') as out:
                            out.write(src.read())
                        importados += 1
        _registrar_auditoria("Importar respaldo", f"Importó {importados} archivo(s) desde {secure_filename(archivo.filename)}")
        flash(f"✓ Respaldo importado correctamente ({importados} archivos actualizados).", "success")
    except Exception as exc:
        flash(f"No se pudo importar el respaldo: {exc}", "danger")
    return redirect(url_for('admin'))


def _procesar_merge_zip(zip_bytes, aplicar=False):
    """Analiza (aplicar=False) o fusiona (aplicar=True) un paquete .zip sin sobrescribir el trabajo más reciente."""
    import tempfile
    _portal_ensure_storage()
    resumen = {
        "comercios_nuevos": [],
        "comercios_actualizados": [],
        "cuentas_comercio": 0,
        "socios_nuevos": 0,
        "socios_actualizados": 0,
        "portal_textos": [],
        "portal_cuadros": 0,
        "portal_actividades": 0,
        "fotos_nuevas": 0,
    }
    cols_local = (
        'categoria', 'descuento', 'direccion', 'descripcion', 'condiciones',
        'horarios', 'telefono', 'facebook', 'instagram', 'tiktok',
        'enlace_citas', 'mapa_url', 'rango_precio', 'servicios_extra', 'foto_portada', 'foto_perfil', 'foto',
        'archivo_menu', 'titulo_especiales', 'updated_at'
    )

    with zipfile.ZipFile(BytesIO(zip_bytes), 'r') as zf:
        names = [info.filename.replace("\\", "/").lstrip("/") for info in zf.infolist() if not info.is_dir()]

        # 1. Fotos nuevas (portal, comercios y solicitudes)
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/").lstrip("/")
            if ".." in name:
                continue
            if name.startswith('static/fotos/uploads/'):
                fname = secure_filename(os.path.basename(name))
                if fname:
                    dst = _PORTAL_UPLOADS_DIR / fname
                    if not dst.exists():
                        resumen["fotos_nuevas"] += 1
                        if aplicar:
                            with zf.open(info) as src, open(str(dst), 'wb') as out:
                                out.write(src.read())
            elif name.startswith('static/fotos/'):
                rel = name[len('static/fotos/'):]
                if '/' not in rel:
                    fname = secure_filename(rel)
                    if fname:
                        dst = os.path.join(UPLOAD_FOLDER, fname)
                        if not os.path.exists(dst):
                            resumen["fotos_nuevas"] += 1
                            if aplicar:
                                with zf.open(info) as src, open(dst, 'wb') as out:
                                    out.write(src.read())
            elif name.startswith('uploads/fotos/'):
                fname = secure_filename(os.path.basename(name))
                if fname:
                    os.makedirs(FOTOS_FOLDER, exist_ok=True)
                    dst = os.path.join(FOTOS_FOLDER, fname)
                    if not os.path.exists(dst):
                        resumen["fotos_nuevas"] += 1
                        if aplicar:
                            with zf.open(info) as src, open(dst, 'wb') as out:
                                out.write(src.read())
            elif name.startswith('uploads/credenciales/'):
                fname = secure_filename(os.path.basename(name))
                if fname:
                    os.makedirs(CREDENCIALES_FOLDER, exist_ok=True)
                    dst = os.path.join(CREDENCIALES_FOLDER, fname)
                    if not os.path.exists(dst):
                        resumen["fotos_nuevas"] += 1
                        if aplicar:
                            with zf.open(info) as src, open(dst, 'wb') as out:
                                out.write(src.read())

        # 2. Portal SPE (site-content.json) con protección field_timestamps
        json_entry = next((n for n in names if n in ('static/data/site-content.json', 'site-content.json')), None)
        if json_entry:
            inc = _portal_json.loads(zf.read(json_entry).decode('utf-8'))
            cur = _portal_json.loads(_PORTAL_CONTENT_FILE.read_text(encoding='utf-8'))
            for sec in ('texts', 'images', 'galleries', 'links', 'custom_items', 'field_timestamps'):
                cur.setdefault(sec, {})
            cur.setdefault('custom_activities', [])
            cur.setdefault('hidden_activities', [])
            inc_ts_map = inc.get('field_timestamps') if isinstance(inc.get('field_timestamps'), dict) else {}
            cur_ts_map = cur['field_timestamps']

            def _inc_es_mas_viejo(ts_key):
                c_ts = str(cur_ts_map.get(ts_key) or '').strip()
                i_ts = str(inc_ts_map.get(ts_key) or '').strip()
                return bool(c_ts and (not i_ts or i_ts < c_ts))

            for k, v in (inc.get('texts') or {}).items():
                if isinstance(k, str) and isinstance(v, str) and cur['texts'].get(k) != v:
                    ts_k = f"texts::{k}"
                    if _inc_es_mas_viejo(ts_k):
                        continue
                    resumen["portal_textos"].append({"clave": k, "nuevo": v[:80]})
                    if aplicar:
                        cur['texts'][k] = v
                        if inc_ts_map.get(ts_k):
                            cur_ts_map[ts_k] = inc_ts_map[ts_k]

            for k, v in (inc.get('images') or {}).items():
                if v and cur['images'].get(k) != v:
                    ts_k = f"images::{k}"
                    if _inc_es_mas_viejo(ts_k):
                        continue
                    resumen["portal_textos"].append({"clave": f"imagen:{k}", "nuevo": str(v)[:80]})
                    if aplicar:
                        cur['images'][k] = v
                        if inc_ts_map.get(ts_k):
                            cur_ts_map[ts_k] = inc_ts_map[ts_k]

            for k, v in (inc.get('links') or {}).items():
                ts_k = f"links::{k}"
                if _inc_es_mas_viejo(ts_k):
                    continue
                norm_val = None
                if isinstance(v, dict):
                    lbl = str(v.get('label', '')).strip()
                    href = str(v.get('href', '')).strip()
                    if lbl and href:
                        href_n = _filtro_social_url(href, 'web') if not href.startswith(('mailto:', 'tel:', '/', '#')) else href
                        norm_val = {"label": lbl, "href": href_n}
                elif isinstance(v, str) and v.strip():
                    s_v = v.strip()
                    norm_val = _filtro_social_url(s_v, 'web') if not s_v.startswith(('mailto:', 'tel:', '/', '#')) else s_v
                if norm_val and cur['links'].get(k) != norm_val:
                    resumen["portal_textos"].append({"clave": f"enlace:{k}", "nuevo": str(norm_val)[:80]})
                    if aplicar:
                        cur['links'][k] = norm_val
                        if inc_ts_map.get(ts_k):
                            cur_ts_map[ts_k] = inc_ts_map[ts_k]

            for k, v in (inc.get('galleries') or {}).items():
                if isinstance(v, list):
                    cur_g = cur['galleries'].get(k) if isinstance(cur['galleries'].get(k), list) else []
                    cur_srcs = {x.get('src') if isinstance(x, dict) else x for x in cur_g}
                    nuevas_g = [item for item in v if item and (item.get('src') if isinstance(item, dict) else item) not in cur_srcs]
                    if nuevas_g:
                        resumen["portal_textos"].append({"clave": f"galeria:{k}", "nuevo": f"+{len(nuevas_g)} foto(s)"})
                        if aplicar:
                            cur['galleries'][k] = cur_g + nuevas_g

            for list_key, items in (inc.get('custom_items') or {}).items():
                if not isinstance(items, list):
                    continue
                cur_list = cur['custom_items'].get(list_key) or []
                cur_by_id = {x.get('id'): x for x in cur_list if isinstance(x, dict) and x.get('id')}
                for item in items:
                    if not isinstance(item, dict) or not item.get('id'):
                        continue
                    if item['id'] not in cur_by_id:
                        resumen["portal_cuadros"] += 1
                        if aplicar:
                            cur_list.append(item)
                    elif cur_by_id[item['id']] != item and not _inc_es_mas_viejo(f"custom_items::{list_key}"):
                        resumen["portal_cuadros"] += 1
                        if aplicar:
                            cur_by_id[item['id']].update(item)
                if aplicar:
                    cur['custom_items'][list_key] = cur_list

            cur_act_by_id = {a.get('id'): a for a in cur['custom_activities'] if isinstance(a, dict) and a.get('id')}
            for act in (inc.get('custom_activities') or []):
                if not isinstance(act, dict) or not act.get('id'):
                    continue
                if act['id'] not in cur_act_by_id:
                    resumen["portal_actividades"] += 1
                    if aplicar:
                        cur['custom_activities'].append(act)
                elif cur_act_by_id[act['id']] != act and not _inc_es_mas_viejo(f"act::{act['id']}"):
                    resumen["portal_actividades"] += 1
                    if aplicar:
                        cur_act_by_id[act['id']].update(act)

            for hid in (inc.get('hidden_activities') or []):
                if hid not in cur['hidden_activities']:
                    if aplicar:
                        cur['hidden_activities'].append(hid)

            if aplicar:
                tmp_json = _PORTAL_CONTENT_FILE.with_suffix(".tmp")
                tmp_json.write_text(_portal_json.dumps(cur, ensure_ascii=False, indent=2), encoding='utf-8')
                os.replace(tmp_json, _PORTAL_CONTENT_FILE)

        # 3. Comercios (locales + fotos_locales + especiales_locales + comercio_users + eliminados_log + socios)
        db_entry = next((n for n in names if n in ('spe_database.db', 'seed/spe_seed.db')), None)
        if db_entry:
            with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as tf:
                tf.write(zf.read(db_entry))
                tmp_db_path = tf.name
            try:
                src_conn = sqlite3.connect(tmp_db_path)
                src_conn.row_factory = sqlite3.Row
                dst_conn = get_db_connection()
                try:
                    existing_rows = dst_conn.execute('SELECT * FROM locales').fetchall()
                    existing_by_name = {
                        _normalizar_busqueda(r['nombre']): dict(r)
                        for r in existing_rows if r['nombre']
                    }
                    existing_by_id = {r['id']: dict(r) for r in existing_rows}
                    try:
                        eliminados_map = {
                            r['nombre_norm']: (r['eliminado_en'] or '')
                            for r in dst_conn.execute('SELECT nombre_norm, eliminado_en FROM eliminados_log').fetchall()
                        }
                    except sqlite3.OperationalError:
                        eliminados_map = {}

                    # Sincronizar eliminados_log entrante (guardar registro de bajas más recientes)
                    try:
                        for er in src_conn.execute('SELECT nombre_norm, eliminado_en FROM eliminados_log').fetchall():
                            nn, et = er['nombre_norm'], er['eliminado_en'] or ''
                            if nn and (nn not in eliminados_map or et > eliminados_map[nn]):
                                eliminados_map[nn] = et
                                if aplicar:
                                    dst_conn.execute('INSERT OR REPLACE INTO eliminados_log (nombre_norm, eliminado_en) VALUES (?, ?)', (nn, et))
                    except sqlite3.OperationalError:
                        pass

                    id_map_locales = {}
                    src_locales = src_conn.execute('SELECT * FROM locales').fetchall()
                    for sl in src_locales:
                        sl_d = dict(sl)
                        norm = _normalizar_busqueda(sl_d.get('nombre', ''))
                        if not norm:
                            continue
                        src_fotos = src_conn.execute('SELECT foto FROM fotos_locales WHERE local_id = ?', (sl_d['id'],)).fetchall()
                        src_esps = src_conn.execute('SELECT titulo, descripcion, precio, foto, terminos FROM especiales_locales WHERE local_id = ?', (sl_d['id'],)).fetchall()

                        ex = existing_by_name.get(norm)
                        if ex is None and sl_d.get('id') in existing_by_id:
                            cand = existing_by_id[sl_d['id']]
                            for fp in ('foto_portada', 'foto_perfil', 'foto', 'direccion', 'telefono'):
                                v1 = (sl_d.get(fp) or '').strip()
                                v2 = (cand.get(fp) or '').strip()
                                if v1 and v2 and _normalizar_busqueda(v1) == _normalizar_busqueda(v2):
                                    ex = cand
                                    break

                        if ex is None:
                            elim_ts = eliminados_map.get(norm, '')
                            src_ts = (sl_d.get('updated_at') or sl_d.get('fecha_registro') or '').strip()
                            if elim_ts and (not src_ts or src_ts <= elim_ts):
                                continue
                            resumen["comercios_nuevos"].append({
                                "nombre": sl_d.get('nombre', ''),
                                "categoria": sl_d.get('categoria', ''),
                                "descuento": sl_d.get('descuento', ''),
                                "fotos": len(src_fotos),
                                "especiales": len(src_esps),
                            })
                            if aplicar:
                                cols_ins = ['nombre'] + [c for c in cols_local if c in sl_d]
                                vals_ins = [sl_d.get(c) for c in cols_ins]
                                placeholders = ', '.join('?' for _ in cols_ins)
                                cur_ins = dst_conn.cursor()
                                cur_ins.execute(
                                    f"INSERT INTO locales ({', '.join(cols_ins)}) VALUES ({placeholders})",
                                    vals_ins
                                )
                                new_id = cur_ins.lastrowid
                                id_map_locales[sl_d['id']] = new_id
                                for frow in src_fotos:
                                    dst_conn.execute('INSERT INTO fotos_locales (local_id, foto) VALUES (?, ?)', (new_id, frow['foto']))
                                for erow in src_esps:
                                    dst_conn.execute(
                                        'INSERT INTO especiales_locales (local_id, titulo, descripcion, precio, foto, terminos) VALUES (?, ?, ?, ?, ?, ?)',
                                        (new_id, erow['titulo'], erow['descripcion'], erow['precio'], erow['foto'], erow['terminos'])
                                    )
                            else:
                                id_map_locales[sl_d['id']] = -1
                        else:
                            id_map_locales[sl_d['id']] = ex['id']
                            cambios = []
                            updates = {}
                            src_upd = (sl_d.get('updated_at') or '').strip()
                            ex_upd = (ex.get('updated_at') or '').strip()
                            # Si destino tiene fecha y origen viene sin fecha (semilla sin editar) O es más viejo, NO sobrescribir
                            zip_es_mas_viejo = bool(ex_upd and (not src_upd or src_upd < ex_upd))
                            if not zip_es_mas_viejo:
                                for c in ('nombre',) + cols_local:
                                    if c == 'updated_at':
                                        continue
                                    if c in sl_d and (sl_d.get(c) or '') != (ex.get(c) or '') and (sl_d.get(c) or '') != '':
                                        cambios.append(f"{c}")
                                        updates[c] = sl_d.get(c)
                                if updates and src_upd:
                                    updates['updated_at'] = src_upd

                            ex_fotos = {r['foto'] for r in dst_conn.execute('SELECT foto FROM fotos_locales WHERE local_id = ?', (ex['id'],)).fetchall()}
                            nuevas_fotos = [f['foto'] for f in src_fotos if f['foto'] and f['foto'] not in ex_fotos]
                            if nuevas_fotos:
                                cambios.append(f"+{len(nuevas_fotos)} foto(s) galería")

                            ex_esps_rows = dst_conn.execute('SELECT id, titulo, descripcion, precio, foto, terminos FROM especiales_locales WHERE local_id = ?', (ex['id'],)).fetchall()
                            ex_esps_by_title = {_normalizar_busqueda(r['titulo']): dict(r) for r in ex_esps_rows if r['titulo']}
                            nuevos_esps = []
                            esps_editados = []
                            for e in src_esps:
                                t_norm = _normalizar_busqueda(e['titulo'] or '')
                                if not t_norm:
                                    continue
                                if t_norm not in ex_esps_by_title:
                                    nuevos_esps.append(e)
                                elif not zip_es_mas_viejo:
                                    cur_e = ex_esps_by_title[t_norm]
                                    if (
                                        (e['descripcion'] or '') != (cur_e.get('descripcion') or '') or
                                        (e['precio'] or '') != (cur_e.get('precio') or '') or
                                        ((e['foto'] or '') and (e['foto'] or '') != (cur_e.get('foto') or '')) or
                                        (e['terminos'] or '') != (cur_e.get('terminos') or '')
                                    ):
                                        esps_editados.append((cur_e['id'], e))
                            if nuevos_esps:
                                cambios.append(f"+{len(nuevos_esps)} especial(es)")
                            if esps_editados:
                                cambios.append(f"~{len(esps_editados)} especial(es)")

                            if cambios:
                                resumen["comercios_actualizados"].append({
                                    "nombre": sl_d.get('nombre', ''),
                                    "cambios": cambios[:6],
                                })
                                if aplicar:
                                    if updates:
                                        set_sql = ', '.join(f"{k} = ?" for k in updates.keys())
                                        dst_conn.execute(
                                            f"UPDATE locales SET {set_sql} WHERE id = ?",
                                            list(updates.values()) + [ex['id']]
                                        )
                                    for nf in nuevas_fotos:
                                        dst_conn.execute('INSERT INTO fotos_locales (local_id, foto) VALUES (?, ?)', (ex['id'], nf))
                                    for ne in nuevos_esps:
                                        dst_conn.execute(
                                            'INSERT INTO especiales_locales (local_id, titulo, descripcion, precio, foto, terminos) VALUES (?, ?, ?, ?, ?, ?)',
                                            (ex['id'], ne['titulo'], ne['descripcion'], ne['precio'], ne['foto'], ne['terminos'])
                                        )
                                    for eid, ee in esps_editados:
                                        dst_conn.execute(
                                            'UPDATE especiales_locales SET descripcion = ?, precio = ?, foto = COALESCE(NULLIF(?, ""), foto), terminos = ? WHERE id = ?',
                                            (ee['descripcion'], ee['precio'], ee['foto'] or '', ee['terminos'], eid)
                                        )

                    # 4. Cuentas de acceso de comercios (comercio_users)
                    try:
                        src_cusers = src_conn.execute('SELECT local_id, username, password_hash, activo, fecha_registro FROM comercio_users').fetchall()
                        ex_admin_users = {r['username'].lower() for r in dst_conn.execute('SELECT username FROM admin_users').fetchall() if r['username']}
                        ex_cu_by_local = {r['local_id']: dict(r) for r in dst_conn.execute('SELECT * FROM comercio_users').fetchall()}
                        ex_cu_usernames = {r['username'].lower(): r['local_id'] for r in ex_cu_by_local.values() if r.get('username')}
                        for cu in src_cusers:
                            dst_lid = id_map_locales.get(cu['local_id'])
                            uname = (cu['username'] or '').strip()
                            if not dst_lid or not uname or uname.lower() in ex_admin_users:
                                continue
                            owner_local = ex_cu_usernames.get(uname.lower())
                            if owner_local is not None and owner_local != dst_lid:
                                continue
                            if dst_lid not in ex_cu_by_local:
                                resumen["cuentas_comercio"] += 1
                                if aplicar and dst_lid > 0:
                                    dst_conn.execute(
                                        'INSERT OR IGNORE INTO comercio_users (local_id, username, password_hash, activo, fecha_registro) VALUES (?, ?, ?, ?, ?)',
                                        (dst_lid, uname, cu['password_hash'], cu['activo'], cu['fecha_registro'])
                                    )
                    except sqlite3.OperationalError:
                        pass

                    # 5. Socios (sin borrar los existentes, respetando updated_at y campos extendidos BD_General)
                    try:
                        src_cols_s = {r[1] for r in src_conn.execute('PRAGMA table_info(socios)').fetchall()}
                        extra_s_cols = ('updated_at', 'correo', 'telefono', 'semestre', 'origen', 'notas', 'idspe', 'cargo_rol', 'fecha_registro')
                        sel_parts = ['id', 'nombre', 'carrera', 'estatus', 'vigencia', 'foto'] + [
                            (c if c in src_cols_s else f"'' AS {c}") for c in extra_s_cols
                        ]
                        src_socios = src_conn.execute(f"SELECT {', '.join(sel_parts)} FROM socios").fetchall()
                        ex_socios = {
                            re.sub(r'\s+', '', (r['id'] or '')).upper(): dict(r)
                            for r in dst_conn.execute('SELECT * FROM socios').fetchall()
                        }
                        cmp_s_cols = ('nombre', 'carrera', 'estatus', 'vigencia', 'foto', 'correo', 'telefono', 'semestre', 'notas', 'idspe', 'cargo_rol')
                        for ss in src_socios:
                            sid = re.sub(r'\s+', '', (ss['id'] or '')).upper()
                            if not sid:
                                continue
                            src_s_upd = (ss['updated_at'] or '').strip()
                            if sid not in ex_socios:
                                resumen["socios_nuevos"] += 1
                                if aplicar:
                                    dst_conn.execute(
                                        '''INSERT OR IGNORE INTO socios
                                           (id, nombre, carrera, estatus, vigencia, foto, updated_at,
                                            correo, telefono, semestre, origen, notas, idspe, cargo_rol, fecha_registro)
                                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                                        (sid, ss['nombre'], ss['carrera'], ss['estatus'], ss['vigencia'], ss['foto'], src_s_upd,
                                         ss['correo'] or '', ss['telefono'] or '', ss['semestre'] or '',
                                         ss['origen'] or 'Manual', ss['notas'] or '', ss['idspe'] or sid,
                                         ss['cargo_rol'] or 'MEMBER', ss['fecha_registro'] or '')
                                    )
                            else:
                                cur_s = ex_socios[sid]
                                ex_s_upd = (cur_s.get('updated_at') or '').strip()
                                socio_zip_viejo = bool(ex_s_upd and (not src_s_upd or src_s_upd < ex_s_upd))
                                if not socio_zip_viejo and any((ss[k] or '') and (ss[k] or '') != (cur_s.get(k) or '') for k in cmp_s_cols):
                                    resumen["socios_actualizados"] += 1
                                    if aplicar:
                                        dst_conn.execute(
                                            '''UPDATE socios SET
                                               nombre = ?, carrera = ?, estatus = ?, vigencia = ?,
                                               foto = COALESCE(NULLIF(?, ''), foto),
                                               updated_at = COALESCE(NULLIF(?, ''), updated_at),
                                               correo = COALESCE(NULLIF(?, ''), correo),
                                               telefono = COALESCE(NULLIF(?, ''), telefono),
                                               semestre = COALESCE(NULLIF(?, ''), semestre),
                                               origen = COALESCE(NULLIF(?, ''), origen),
                                               notas = COALESCE(NULLIF(?, ''), notas),
                                               idspe = COALESCE(NULLIF(?, ''), idspe),
                                               cargo_rol = COALESCE(NULLIF(?, ''), cargo_rol),
                                               fecha_registro = COALESCE(NULLIF(?, ''), fecha_registro)
                                               WHERE id = ?''',
                                            (ss['nombre'] or cur_s['nombre'], ss['carrera'] or cur_s['carrera'],
                                             ss['estatus'] or cur_s['estatus'], ss['vigencia'] or cur_s['vigencia'],
                                             ss['foto'] or '', src_s_upd, ss['correo'] or '', ss['telefono'] or '',
                                             ss['semestre'] or '', ss['origen'] or '', ss['notas'] or '',
                                             ss['idspe'] or '', ss['cargo_rol'] or '', ss['fecha_registro'] or '', cur_s['id'])
                                        )
                    except sqlite3.OperationalError:
                        pass
                    if aplicar:
                        dst_conn.commit()
                finally:
                    dst_conn.close()
                    src_conn.close()
            finally:
                try:
                    os.remove(tmp_db_path)
                except OSError:
                    pass

    return resumen


@app.route('/api/admin/merge-preview', methods=['POST'])
def api_admin_merge_preview():
    if not (session.get("admin_logged_in") and session.get("admin_is_superadmin")):
        return jsonify({"error": "Solo el Patriarca puede cargar actualizaciones."}), 401
    archivo = request.files.get('archivo_zip')
    if not archivo or not archivo.filename or not archivo.filename.lower().endswith('.zip'):
        return jsonify({"error": "Selecciona un archivo .zip válido."}), 400
    try:
        resumen = _procesar_merge_zip(archivo.read(), aplicar=False)
        return jsonify({"ok": True, "resumen": resumen})
    except Exception as exc:
        return jsonify({"error": f"No se pudo analizar el paquete: {exc}"}), 400


def _crear_respaldo_auto_pre_merge():
    """Guarda automáticamente un respaldo previo a cada fusión (conserva los últimos 5)."""
    try:
        backup_dir = os.path.join(DATA_DIR, 'backups')
        os.makedirs(backup_dir, exist_ok=True)
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        out_zip = os.path.join(backup_dir, f'auto_pre_merge_{ts}.zip')
        import tempfile
        tmp_db = None
        try:
            with zipfile.ZipFile(out_zip, 'w', zipfile.ZIP_DEFLATED) as zf:
                if os.path.isfile(DB_NAME):
                    with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as tf:
                        tmp_db = tf.name
                    s_db = sqlite3.connect(DB_NAME)
                    d_db = sqlite3.connect(tmp_db)
                    try:
                        s_db.backup(d_db)
                    finally:
                        d_db.close()
                        s_db.close()
                    zf.write(tmp_db, arcname='spe_database.db')
                if _PORTAL_CONTENT_FILE.is_file():
                    zf.write(str(_PORTAL_CONTENT_FILE), arcname='static/data/site-content.json')
        finally:
            if tmp_db and os.path.exists(tmp_db):
                try:
                    os.remove(tmp_db)
                except OSError:
                    pass
        # Conservar solo los 5 respaldos automáticos más recientes
        previos = sorted(
            [os.path.join(backup_dir, f) for f in os.listdir(backup_dir) if f.startswith('auto_pre_merge_') and f.endswith('.zip')]
        )
        for viejo in previos[:-5]:
            try:
                os.remove(viejo)
            except OSError:
                pass
    except Exception as exc:
        app.logger.warning("No se pudo crear respaldo automático pre-merge: %s", exc)


@app.route('/admin/plantilla-socios-csv')
@admin_required
def descargar_plantilla_socios_csv():
    if not session.get("admin_is_superadmin"):
        flash("Solo el administrador principal puede descargar la plantilla.", "danger")
        return redirect(url_for('admin', tab='tab-socios-lista'))
    contenido = "\ufeffmatricula,nombre,carrera,vigencia,estatus\r\n210627,Ana María López Pérez,Ingeniería Petrolera,DIC 2026,ACTIVO\r\n"
    return send_file(
        BytesIO(contenido.encode('utf-8')),
        mimetype='text/csv; charset=utf-8',
        as_attachment=True,
        download_name='Plantilla_Socios_SPE_UNACAR.csv'
    )


@app.route('/admin/plantilla-socios-excel')
@admin_required
def descargar_plantilla_socios_excel():
    if not session.get("admin_is_superadmin"):
        flash("Solo el administrador principal puede descargar la plantilla Excel.", "danger")
        return redirect(url_for('admin', tab='tab-socios-lista'))
    vig_ejemplo = (datetime.now() + timedelta(days=365)).strftime('%d/%m/%Y')
    ejemplo = [{
        "id": "210627",
        "fecha_registro": datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        "nombre": "Ana María López Pérez",
        "correo": "210627@mail.unacar.mx",
        "telefono": "9381234567",
        "carrera": "Ingeniería Petrolera",
        "semestre": "5to",
        "estatus": "ACTIVO",
        "origen": "Manual",
        "notas": "",
        "idspe": "210627",
        "cargo_rol": "MEMBER",
        "vigencia": vig_ejemplo,
        "foto": "",
    }]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "BD_General"
    _llenar_hoja_socios_spe(ws, ejemplo, sin_fotos=True)
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    wb.close()
    return send_file(
        output,
        as_attachment=True,
        download_name="Plantilla_Socios_SPE_UNACAR.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


@app.route('/admin/exportar-socios-excel')
@admin_required
def exportar_socios_excel():
    permisos = _obtener_permisos_actuales()
    if not permisos.get('perm_exportar_excel'):
        flash("No tienes permiso para descargar el Excel de socios.", "danger")
        return redirect(url_for('admin', tab='tab-socios-lista'))
    conn = get_db_connection()
    try:
        socios_rows = conn.execute('SELECT * FROM socios ORDER BY id ASC').fetchall()
        sols_rows = conn.execute('SELECT * FROM solicitudes_credencial ORDER BY id ASC').fetchall()
    finally:
        conn.close()

    sols_por_mat = {
        re.sub(r'\s+', '', str(sr['matricula'] or '')).upper(): sr
        for sr in sols_rows if sr['matricula']
    }
    sin_fotos = request.args.get('sin_fotos', '').strip() == '1'
    calidad_forzada = request.args.get('calidad', '').strip().lower()
    max_store_s, jpeg_q_s = _resolver_calidad_excel(len(socios_rows), calidad_forzada)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "BD_General"
    _llenar_hoja_socios_spe(
        ws, socios_rows, sin_fotos=sin_fotos, solicitudes_map=sols_por_mat,
        max_store=max_store_s, jpeg_quality=jpeg_q_s, img_cache={},
    )

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    wb.close()

    _registrar_auditoria("Exportar Socios Excel", f"Descargó Excel de Socios ({len(socios_rows)} registrados)")
    fecha_descarga = datetime.now().strftime("%Y%m%d_%H%M")
    return send_file(
        output,
        as_attachment=True,
        download_name=f"Socios_SPE_UNACAR_{fecha_descarga}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


@app.route('/api/admin/auto-backups', methods=['GET'])
def api_admin_auto_backups():
    if not (session.get("admin_logged_in") and session.get("admin_is_superadmin")):
        return jsonify({"error": "Acceso denegado"}), 401
    backup_dir = os.path.join(DATA_DIR, 'backups')
    items = []
    if os.path.isdir(backup_dir):
        for fname in sorted(os.listdir(backup_dir), reverse=True):
            if re.match(r'^auto_pre_merge_\d{8}_\d{6}\.zip$', fname):
                fpath = os.path.join(backup_dir, fname)
                if os.path.isfile(fpath):
                    ts_raw = fname.replace('auto_pre_merge_', '').replace('.zip', '')
                    fecha_leg = f"{ts_raw[6:8]}/{ts_raw[4:6]}/{ts_raw[0:4]} {ts_raw[9:11]}:{ts_raw[11:13]}:{ts_raw[13:15]}"
                    items.append({"filename": fname, "fecha": fecha_leg, "kb": max(1, os.path.getsize(fpath) // 1024)})
    return jsonify({"ok": True, "backups": items})


@app.route('/api/admin/auto-backups/restore', methods=['POST'])
def api_admin_auto_backup_restore():
    if not (session.get("admin_logged_in") and session.get("admin_is_superadmin")):
        return jsonify({"error": "Acceso denegado"}), 401
    data = request.get_json(silent=True) or {}
    fname = str(data.get("filename", "")).strip()
    if not re.match(r'^auto_pre_merge_\d{8}_\d{6}\.zip$', fname):
        return jsonify({"error": "Nombre de copia inválido."}), 400
    fpath = os.path.join(DATA_DIR, 'backups', fname)
    if not os.path.isfile(fpath):
        return jsonify({"error": "La copia de respaldo ya no existe."}), 404
    _portal_ensure_storage()
    restaurados = 0
    with zipfile.ZipFile(fpath, 'r') as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/").lstrip("/")
            if name == 'spe_database.db':
                with zf.open(info) as src, open(DB_NAME, 'wb') as out:
                    out.write(src.read())
                restaurados += 1
            elif name in ('static/data/site-content.json', 'site-content.json'):
                with zf.open(info) as src, open(str(_PORTAL_CONTENT_FILE), 'wb') as out:
                    out.write(src.read())
                restaurados += 1
    invalidar_cache_asistente()
    _registrar_auditoria("Restaurar Auto-Respaldo", f"Restauró {fname} ({restaurados} archivo(s))")
    return jsonify({"ok": True, "restaurados": restaurados})


@app.route('/api/admin/salud-directorio', methods=['GET'])
def api_admin_salud_directorio():
    if not (session.get("admin_logged_in") and session.get("admin_is_superadmin")):
        return jsonify({"error": "Acceso denegado"}), 401
    conn = get_db_connection()
    try:
        locales = conn.execute('SELECT id, nombre, foto_portada, foto_perfil, telefono, archivo_menu FROM locales ORDER BY nombre ASC').fetchall()
        socios_activos = conn.execute("SELECT COUNT(*) FROM socios WHERE UPPER(estatus) = 'ACTIVO'").fetchone()[0]
        gal_rows = conn.execute('SELECT local_id, foto FROM fotos_locales').fetchall()
        esp_rows = conn.execute('SELECT local_id, titulo, foto FROM especiales_locales').fetchall()
    finally:
        conn.close()

    sin_portada, sin_logo, sin_telefono, archivos_faltantes = [], [], [], []
    locales_map = {r['id']: r['nombre'] for r in locales}
    for l in locales:
        item = {"id": l['id'], "nombre": l['nombre']}
        if not (l['foto_portada'] or '').strip():
            sin_portada.append(item)
        elif not os.path.isfile(os.path.join(UPLOAD_FOLDER, os.path.basename(l['foto_portada']))):
            archivos_faltantes.append(f"{l['nombre']} (portada: {l['foto_portada']})")
        if not (l['foto_perfil'] or '').strip():
            sin_logo.append(item)
        elif not os.path.isfile(os.path.join(UPLOAD_FOLDER, os.path.basename(l['foto_perfil']))):
            archivos_faltantes.append(f"{l['nombre']} (logo: {l['foto_perfil']})")
        if not (l['telefono'] or '').strip():
            sin_telefono.append(item)
        if l['archivo_menu'] and not os.path.isfile(os.path.join(UPLOAD_FOLDER, os.path.basename(l['archivo_menu']))):
            archivos_faltantes.append(f"{l['nombre']} (menú: {l['archivo_menu']})")
    for g in gal_rows:
        if g['foto'] and not os.path.isfile(os.path.join(UPLOAD_FOLDER, os.path.basename(g['foto']))):
            archivos_faltantes.append(f"{locales_map.get(g['local_id'], '#' + str(g['local_id']))} (galería: {g['foto']})")
    for e in esp_rows:
        if e['foto'] and not os.path.isfile(os.path.join(UPLOAD_FOLDER, os.path.basename(e['foto']))):
            archivos_faltantes.append(f"{locales_map.get(e['local_id'], '#' + str(e['local_id']))} (especial: {e['foto']})")

    return jsonify({
        "ok": True,
        "total_locales": len(locales),
        "socios_activos": socios_activos,
        "sin_portada": sin_portada,
        "sin_logo": sin_logo,
        "sin_telefono": sin_telefono,
        "archivos_faltantes": archivos_faltantes,
    })


@app.route('/api/admin/merge-apply', methods=['POST'])
def api_admin_merge_apply():
    if not (session.get("admin_logged_in") and session.get("admin_is_superadmin")):
        return jsonify({"error": "Solo el Patriarca puede aplicar actualizaciones."}), 401
    archivo = request.files.get('archivo_zip')
    if not archivo or not archivo.filename or not archivo.filename.lower().endswith('.zip'):
        return jsonify({"error": "Selecciona un archivo .zip válido."}), 400
    try:
        _crear_respaldo_auto_pre_merge()
        resumen = _procesar_merge_zip(archivo.read(), aplicar=True)
        invalidar_cache_asistente()
        _registrar_auditoria(
            "Cargar Actualizaciones",
            f"Fusionó {len(resumen['comercios_nuevos'])} nuevo(s), {len(resumen['comercios_actualizados'])} editado(s), {resumen['cuentas_comercio']} cuenta(s), {resumen['socios_nuevos']} socio(s) nuevo(s), {resumen['fotos_nuevas']} foto(s)"
        )
        return jsonify({"ok": True, "resumen": resumen})
    except Exception as exc:
        return jsonify({"error": f"No se pudo aplicar la actualización: {exc}"}), 400

_EXCEL_ILLEGAL_CHARS_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')


def _sanitizar_celda_excel(valor):
    """Elimina caracteres ilegales XML (evita IllegalCharacterError) y neutraliza inyección de fórmulas Excel."""
    if valor is None:
        return ""
    if isinstance(valor, (int, float)):
        return valor
    texto = _EXCEL_ILLEGAL_CHARS_RE.sub('', str(valor))
    if texto and texto[0] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + texto
    return texto


_EXCEL_ERROR_TOKENS = {
    "#VALUE!", "#REF!", "#N/A", "#NAME?", "#DIV/0!", "#NUM!", "#NULL!", "#GETTING_DATA"
}


def _celda_excel_a_texto(valor):
    """Convierte cualquier celda leída de Excel/CSV (fecha, float entero, texto escapado) en texto limpio."""
    if valor is None:
        return ""
    if isinstance(valor, (datetime, date)):
        return valor.strftime('%d/%m/%Y')
    if isinstance(valor, bool):
        return "ACTIVO" if valor else "INACTIVO"
    if isinstance(valor, float):
        return str(int(valor)) if valor.is_integer() else str(valor).strip()
    if isinstance(valor, int):
        return str(valor)
    texto = str(valor).strip()
    if len(texto) > 1 and texto[0] == "'":
        texto = texto[1:].strip()
    if texto.upper() in _EXCEL_ERROR_TOKENS:
        return ""
    return texto


def _detectar_encabezado_socios(filas_hoja, max_scan=15):
    """
    Busca en las primeras filas no vacías la fila real de encabezados que contenga Matrícula/ID y Nombre.
    Soporta BD_General (Fila 1), Socios (Fila 1), Fac_* (Fila 2), Lista_Entrega (Fila 3) y plantillas con título.
    Devuelve (indice_en_filas, dict_columnas) o (None, None).
    """
    for idx_f, (_, row_vals) in enumerate(filas_hoja[:max_scan]):
        hdr_norm = [_normalizar_busqueda(c) for c in row_vals]
        col_mat = next((i for i, h in enumerate(hdr_norm) if 'matric' in h), None)
        if col_mat is None:
            col_mat = next((i for i, h in enumerate(hdr_norm) if h in ('id', 'id / matricula', 'matricula / id', 'clave')), None)
        col_nom = next((i for i, h in enumerate(hdr_norm) if 'nombre' in h and 'comercio' not in h), None)
        if col_mat is not None and col_nom is not None:
            return idx_f, {
                'mat': col_mat,
                'nom': col_nom,
                'car': next((i for i, h in enumerate(hdr_norm) if 'carrera' in h or 'programa academico' in h), None),
                'est': next((i for i, h in enumerate(hdr_norm) if ('estatus' in h or 'estado' in h) and 'qr' not in h), None),
                'vig': next((i for i, h in enumerate(hdr_norm) if 'vigencia' in h or 'vencimiento' in h), None),
                'cor': next((i for i, h in enumerate(hdr_norm) if 'correo' in h or 'email' in h), None),
                'tel': next((i for i, h in enumerate(hdr_norm) if 'tel' in h or 'whatsapp' in h), None),
                'sem': next((i for i, h in enumerate(hdr_norm) if 'semestre' in h), None),
                'ori': next((i for i, h in enumerate(hdr_norm) if 'origen' in h), None),
                'not': next((i for i, h in enumerate(hdr_norm) if 'nota' in h or 'entrega' in h), None),
                'idspe': next((i for i, h in enumerate(hdr_norm) if 'idspe' in h), None),
                'rol': next((i for i, h in enumerate(hdr_norm) if 'cargo' in h or 'rol' in h), None),
                'freg': next((i for i, h in enumerate(hdr_norm) if 'fecha' in h and 'entrega' not in h), None),
                'foto': next((i for i, h in enumerate(hdr_norm) if 'foto' in h), None),
            }
    return None, None


def _extraer_imagenes_xlsx_zip(raw_bytes, sheet_title):
    """
    Extrae imágenes incrustadas de una hoja .xlsx/.xlsm leyendo directamente el XML del ZIP (sin Pillow ni openpyxl).
    Soporta oneCellAnchor y twoCellAnchor en Windows, Render y Android offline.
    Devuelve {(fila_1idx, col_0idx): bytes_imagen}.
    """
    import posixpath
    import xml.etree.ElementTree as ET

    resultado = {}
    if not raw_bytes or not sheet_title:
        return resultado
    try:
        with zipfile.ZipFile(BytesIO(raw_bytes), 'r') as zf:
            names = set(zf.namelist())
            if 'xl/workbook.xml' not in names or 'xl/_rels/workbook.xml.rels' not in names:
                return resultado

            wb_root = ET.fromstring(zf.read('xl/workbook.xml'))
            wb_rels_root = ET.fromstring(zf.read('xl/_rels/workbook.xml.rels'))
            wb_rels = {
                el.attrib.get('Id', ''): el.attrib.get('Target', '')
                for el in wb_rels_root
                if el.tag.endswith('Relationship')
            }

            sheet_path = None
            for el in wb_root.iter():
                if el.tag.endswith('sheet') and el.attrib.get('name') == sheet_title:
                    rid = next((v for k, v in el.attrib.items() if k.endswith('}id') or k == 'r:id'), '')
                    tgt = wb_rels.get(rid, '')
                    if tgt:
                        sheet_path = tgt.lstrip('/') if tgt.startswith('/') else posixpath.normpath(posixpath.join('xl', tgt))
                    break
            if not sheet_path or sheet_path not in names:
                return resultado

            sh_dir, sh_base = posixpath.split(sheet_path)
            sh_rels_path = posixpath.join(sh_dir, '_rels', f'{sh_base}.rels')
            if sh_rels_path not in names:
                return resultado

            sh_rels_root = ET.fromstring(zf.read(sh_rels_path))
            drawing_paths = []
            for el in sh_rels_root:
                if el.tag.endswith('Relationship') and 'drawing' in (el.attrib.get('Type', '').lower()):
                    tgt = el.attrib.get('Target', '')
                    if tgt:
                        dp = tgt.lstrip('/') if tgt.startswith('/') else posixpath.normpath(posixpath.join(sh_dir, tgt))
                        if dp in names:
                            drawing_paths.append(dp)

            for dp in drawing_paths:
                d_dir, d_base = posixpath.split(dp)
                d_rels_path = posixpath.join(d_dir, '_rels', f'{d_base}.rels')
                if d_rels_path not in names:
                    continue
                d_rels_root = ET.fromstring(zf.read(d_rels_path))
                d_rels = {
                    el.attrib.get('Id', ''): el.attrib.get('Target', '')
                    for el in d_rels_root
                    if el.tag.endswith('Relationship')
                }
                d_root = ET.fromstring(zf.read(dp))
                for anchor in d_root:
                    tag_l = anchor.tag.lower()
                    if not (tag_l.endswith('onecellanchor') or tag_l.endswith('twocellanchor')):
                        continue
                    row_i = col_i = None
                    embed_id = None
                    for child in anchor:
                        if child.tag.lower().endswith('from'):
                            for fc in child:
                                if fc.tag.lower().endswith('row') and fc.text:
                                    row_i = int(fc.text.strip()) + 1
                                elif fc.tag.lower().endswith('col') and fc.text:
                                    col_i = int(fc.text.strip())
                    for desc in anchor.iter():
                        if desc.tag.lower().endswith('blip'):
                            for ak, av in desc.attrib.items():
                                if ak.endswith('}embed') or ak == 'r:embed':
                                    embed_id = av
                                    break
                            if embed_id:
                                break
                    if row_i is not None and col_i is not None and embed_id and embed_id in d_rels:
                        tgt = d_rels[embed_id]
                        media_p = tgt.lstrip('/') if tgt.startswith('/') else posixpath.normpath(posixpath.join(d_dir, tgt))
                        if media_p in names and (row_i, col_i) not in resultado:
                            resultado[(row_i, col_i)] = zf.read(media_p)
    except Exception:
        pass
    return resultado


def _resolver_facultad_carrera(carrera):
    c_clean = (carrera or '').strip()
    if c_clean == "Ingeniería en Tecnologías de Cómputo y Comunica":
        c_clean = "Ingeniería en Tecnologías de Cómputo y Comunicaciones"
    info = CATALOGO_CARRERAS.get(c_clean)
    if isinstance(info, (tuple, list)) and info:
        return str(info[0])
    return str(info) if info else ""


def _estilizar_hoja_spe(ws_obj, headers_list, img_cols=None, text_cols=None):
    """Aplica la estructura visual oficial de SPE UNACAR (encabezado azul marino, filtro, fila fija y anchos limpios)."""
    img_cols = img_cols or {}
    text_cols = text_cols or set()
    header_fill = PatternFill(start_color="003366", end_color="003366", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    ws_obj.row_dimensions[1].height = 28
    ws_obj.freeze_panes = "A2"
    last_col = openpyxl.utils.get_column_letter(len(headers_list))
    ws_obj.auto_filter.ref = f"A1:{last_col}{max(ws_obj.max_row, 1)}"
    for col_num in range(1, len(headers_list) + 1):
        cell = ws_obj.cell(row=1, column=col_num)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for col in ws_obj.columns:
        col_letter = openpyxl.utils.get_column_letter(col[0].column)
        if col_letter in text_cols:
            for c_cell in col[1:]:
                c_cell.number_format = '@'
        if col_letter in img_cols:
            ws_obj.column_dimensions[col_letter].width = img_cols[col_letter]
        else:
            hdr_len = len(str(col[0].value or ''))
            data_max = max((len(str(cell.value or '')) for cell in col[1:]), default=0)
            ws_obj.column_dimensions[col_letter].width = min(max(hdr_len + 7, data_max + 4, 14), 50)


BD_GENERAL_HEADERS_SPE = [
    "ID", "Fecha Registro", "Nombre Completo", "Matrícula / ID",
    "Correo Universitario", "Teléfono", "Carrera", "Semestre",
    "Foto Rostro", "Credencial Inst.", "Facultad Asignada", "Origen",
    "Estatus Credencial", "Fecha de Entrega / Notas",
    "QR Principal (600 DPI)", "QR Directorio (600 DPI)", "QR Estatus (600 DPI)",
    "IDSPE", "Cargo / Rol", "Vigencia"
]


def _get_row_val(row_obj, key, default=""):
    try:
        if isinstance(row_obj, dict):
            val = row_obj.get(key, default)
        elif hasattr(row_obj, "keys") and key in row_obj.keys():
            val = row_obj[key]
        else:
            val = default
        return default if val is None else val
    except Exception:
        return default


def _resolver_calidad_excel(total_filas_img, calidad_param=""):
    """
    Escala adaptativa de resolución para incrustar fotos en Excel sin agotar los 512 MB de RAM en Render:
      - <= 80 filas (o ?calidad=hd): 1200 px, JPEG q=92 (600 DPI nítido para credencial física)
      - 81..200 filas              :  800 px, JPEG q=86
      - > 200 filas                :  500 px, JPEG q=82
    """
    if calidad_param == "hd":
        return 1200, 92
    if calidad_param == "ligero":
        return 500, 82
    if total_filas_img <= 80:
        return 1200, 92
    if total_filas_img <= 200:
        return 800, 86
    return 500, 82


def _llenar_hoja_socios_spe(
    ws_soc, socios_rows, sin_fotos=False, solicitudes_map=None,
    max_store=1200, jpeg_quality=92, img_cache=None,
):
    """Llena y estiliza una hoja con la estructura exacta de 20 columnas (A..T) de BD_General en el Excel maestro."""
    solicitudes_map = solicitudes_map or {}
    if img_cache is None:
        img_cache = {}
    public_base = (os.environ.get('PUBLIC_SITE_URL') or 'https://spe-unacar-web.onrender.com').rstrip('/')
    cell_align = Alignment(vertical="center", wrap_text=True)
    ws_soc.append(BD_GENERAL_HEADERS_SPE)
    for num_consec, sc in enumerate(socios_rows, start=1):
        idx_s = num_consec + 1
        sid = str(_get_row_val(sc, "id", "") or "").strip()
        mat_key = re.sub(r'\s+', '', sid).upper()
        sol_match = solicitudes_map.get(mat_key)

        foto_name = str(_get_row_val(sc, "foto", "") or "").strip()
        ruta_foto = ""
        if foto_name:
            base_f = os.path.basename(foto_name)
            cand_up = os.path.join(UPLOAD_FOLDER, base_f)
            cand_st = os.path.join(STATIC_FOTOS_DIR, base_f)
            ruta_foto = cand_up if os.path.isfile(cand_up) else (cand_st if os.path.isfile(cand_st) else "")
        if not ruta_foto and sol_match and _get_row_val(sol_match, "foto_rostro"):
            cand_sf = os.path.join(FOTOS_FOLDER, os.path.basename(str(sol_match["foto_rostro"])))
            if os.path.isfile(cand_sf):
                ruta_foto = cand_sf
                foto_name = str(sol_match["foto_rostro"])

        cred_name = str(_get_row_val(sol_match, "credencial_inst", "") or "").strip() if sol_match else ""
        ruta_cred = os.path.join(CREDENCIALES_FOLDER, os.path.basename(cred_name)) if cred_name else ""

        img_foto = None if sin_fotos else _preparar_imagen_excel(
            ruta_foto, max_w=120, max_h=102, max_store=max_store, jpeg_quality=jpeg_quality, img_cache=img_cache
        )
        img_cred = None if sin_fotos else _preparar_imagen_excel(
            ruta_cred, max_w=135, max_h=102, max_store=max_store, jpeg_quality=jpeg_quality, img_cache=img_cache
        )
        texto_foto = "" if img_foto else (foto_name or "Sin foto")
        if img_cred:
            texto_cred = ""
        elif cred_name.lower().endswith(".pdf"):
            texto_cred = f"PDF: {cred_name}"
        else:
            texto_cred = cred_name or "Sin archivo"

        carrera_val = str(_get_row_val(sc, "carrera", "") or "").strip()
        fecha_reg = str(_get_row_val(sc, "fecha_registro", "") or _get_row_val(sol_match, "fecha_registro", "") or _get_row_val(sc, "updated_at", "") or "").strip()
        correo_val = str(_get_row_val(sc, "correo", "") or _get_row_val(sol_match, "correo", "") or "").strip()
        tel_val = str(_get_row_val(sc, "telefono", "") or _get_row_val(sol_match, "telefono", "") or "").strip()
        sem_val = str(_get_row_val(sc, "semestre", "") or _get_row_val(sol_match, "semestre", "") or "").strip()
        fac_val = _resolver_facultad_carrera(carrera_val) or str(_get_row_val(sol_match, "facultad", "") or "").strip()
        origen_val = str(_get_row_val(sc, "origen", "") or _get_row_val(sol_match, "origen", "") or "Manual").strip()
        est_val = str(_get_row_val(sc, "estatus", "ACTIVO") or "ACTIVO").strip().upper()
        notas_val = str(_get_row_val(sc, "notas", "") or _get_row_val(sol_match, "notas", "") or "").strip()
        idspe_val = str(_get_row_val(sc, "idspe", "") or sid).strip()
        rol_val = str(_get_row_val(sc, "cargo_rol", "") or "MEMBER").strip().upper()
        vig_val = str(_get_row_val(sc, "vigencia", "") or "").strip()

        ws_soc.append([
            num_consec,
            _sanitizar_celda_excel(fecha_reg),
            _sanitizar_celda_excel(_get_row_val(sc, "nombre", "")),
            _sanitizar_celda_excel(sid),
            _sanitizar_celda_excel(correo_val),
            _sanitizar_celda_excel(tel_val),
            _sanitizar_celda_excel(carrera_val),
            _sanitizar_celda_excel(sem_val),
            _sanitizar_celda_excel(texto_foto),
            _sanitizar_celda_excel(texto_cred),
            _sanitizar_celda_excel(fac_val),
            _sanitizar_celda_excel(origen_val),
            _sanitizar_celda_excel(est_val),
            _sanitizar_celda_excel(notas_val),
            _sanitizar_celda_excel(public_base),
            _sanitizar_celda_excel(f"{public_base}/directorio"),
            _sanitizar_celda_excel(f"{public_base}/validar?id={urllib.parse.quote(sid)}" if sid else ""),
            _sanitizar_celda_excel(idspe_val),
            _sanitizar_celda_excel(rol_val),
            _sanitizar_celda_excel(vig_val),
        ])
        for col_i in range(1, len(BD_GENERAL_HEADERS_SPE) + 1):
            ws_soc.cell(row=idx_s, column=col_i).alignment = cell_align
        if img_foto:
            ws_soc.add_image(img_foto, f"I{idx_s}")
        if img_cred:
            ws_soc.add_image(img_cred, f"J{idx_s}")
        if img_foto or img_cred:
            ws_soc.row_dimensions[idx_s].height = 86
    _estilizar_hoja_spe(ws_soc, BD_GENERAL_HEADERS_SPE, img_cols={'I': 22, 'J': 24}, text_cols={'D', 'F', 'R', 'T'})


def _preparar_imagen_excel(ruta_archivo, max_w=140, max_h=108, max_store=1200, jpeg_quality=92, img_cache=None):
    """
    Incrusta la foto en Excel en alta resolución de impresión (hasta 1200x1200 px, JPEG q=92)
    conservando exactamente el tamaño visual miniatura (max_w x max_h) dentro de la celda,
    con caché por ruta para evitar recomprimir duplicados entre hojas.
    """
    if not HAS_PIL or not ruta_archivo or not os.path.isfile(ruta_archivo):
        return None
    ext = os.path.splitext(ruta_archivo)[1].lower()
    if ext not in ('.jpg', '.jpeg', '.png', '.webp'):
        return None
    try:
        cache_key = (os.path.abspath(ruta_archivo), int(max_store), int(jpeg_quality))
        cached = img_cache.get(cache_key) if isinstance(img_cache, dict) else None
        if cached is not None:
            raw_jpg, orig_w, orig_h = cached
        else:
            with PILImage.open(ruta_archivo) as im:
                im = ImageOps.exif_transpose(im)
                if im.mode in ('RGBA', 'LA', 'P'):
                    fondo = PILImage.new('RGB', im.size, (255, 255, 255))
                    im_rgba = im.convert('RGBA')
                    fondo.paste(im_rgba, mask=im_rgba.split()[-1])
                    im = fondo
                else:
                    im = im.convert('RGB')
                im.thumbnail((max_store, max_store), PILImage.Resampling.LANCZOS)
                orig_w, orig_h = im.size
                tmp_buf = BytesIO()
                im.save(tmp_buf, format='JPEG', quality=jpeg_quality, subsampling=0 if jpeg_quality >= 90 else 2, optimize=True)
                raw_jpg = tmp_buf.getvalue()
            if isinstance(img_cache, dict):
                img_cache[cache_key] = (raw_jpg, orig_w, orig_h)
        escala_celda = min(max_w / max(orig_w, 1), max_h / max(orig_h, 1), 1.0)
        xl_img = XLImage(BytesIO(raw_jpg))
        xl_img.width = max(1, int(round(orig_w * escala_celda)))
        xl_img.height = max(1, int(round(orig_h * escala_celda)))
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
        socios_rows = conn.execute('SELECT * FROM socios ORDER BY id ASC').fetchall()
        locales_rows = conn.execute(
            'SELECT id, nombre, categoria, descuento, telefono, direccion, horarios, rango_precio, fecha_registro FROM locales ORDER BY id ASC'
        ).fetchall()
    finally:
        conn.close()

    sin_fotos = request.args.get('sin_fotos', '').strip() == '1'
    calidad_forzada = request.args.get('calidad', '').strip().lower()
    total_img_filas = len(solicitudes) + len(reimpresiones) + len(socios_rows)
    max_store_exp, jpeg_q_exp = _resolver_calidad_excel(total_img_filas, calidad_forzada)
    img_cache_exp = {}
    public_base = (os.environ.get('PUBLIC_SITE_URL') or 'https://spe-unacar-web.onrender.com').rstrip('/')
    socios_por_mat = {
        re.sub(r'\s+', '', str(sc['id'] or '')).upper(): sc
        for sc in socios_rows if sc['id']
    }
    sols_por_mat = {
        re.sub(r'\s+', '', str(sr['matricula'] or '')).upper(): sr
        for sr in solicitudes if sr['matricula']
    }

    wb = openpyxl.Workbook()
    cell_align = Alignment(vertical="center", wrap_text=True)

    # Hoja 1: Solicitudes de Credencial (estructura exacta 20 columnas A..T de BD_General en Excel maestro)
    ws = wb.active
    ws.title = "BD_General"
    ws.append(BD_GENERAL_HEADERS_SPE)

    for row_idx, s in enumerate(solicitudes, start=2):
        foto_name = (s["foto_rostro"] or "").strip()
        cred_name = (s["credencial_inst"] or "").strip()
        mat_str = str(s["matricula"] or "").strip()
        soc_match = socios_por_mat.get(re.sub(r'\s+', '', mat_str).upper())

        ruta_foto = os.path.join(FOTOS_FOLDER, os.path.basename(foto_name)) if foto_name else ""
        ruta_cred = os.path.join(CREDENCIALES_FOLDER, os.path.basename(cred_name)) if cred_name else ""

        img_foto = None if sin_fotos else _preparar_imagen_excel(
            ruta_foto, max_w=130, max_h=108, max_store=max_store_exp, jpeg_quality=jpeg_q_exp, img_cache=img_cache_exp
        )
        img_cred = None if sin_fotos else _preparar_imagen_excel(
            ruta_cred, max_w=145, max_h=108, max_store=max_store_exp, jpeg_quality=jpeg_q_exp, img_cache=img_cache_exp
        )

        texto_foto = "" if img_foto else (foto_name or "Sin foto")
        if img_cred:
            texto_cred = ""
        elif cred_name.lower().endswith(".pdf"):
            texto_cred = f"PDF: {cred_name}"
        else:
            texto_cred = cred_name or "Sin archivo"

        ws.append([
            s["id"],
            _sanitizar_celda_excel(s["fecha_registro"]),
            _sanitizar_celda_excel(s["nombre"]),
            _sanitizar_celda_excel(mat_str),
            _sanitizar_celda_excel(s["correo"]),
            _sanitizar_celda_excel(str(s["telefono"] or "")),
            _sanitizar_celda_excel(s["carrera"]),
            _sanitizar_celda_excel(s["semestre"]),
            _sanitizar_celda_excel(texto_foto),
            _sanitizar_celda_excel(texto_cred),
            _sanitizar_celda_excel(s["facultad"] or _resolver_facultad_carrera(s["carrera"])),
            _sanitizar_celda_excel(s["origen"] or "Web"),
            _sanitizar_celda_excel(s["estatus"]),
            _sanitizar_celda_excel(s["notas"]),
            _sanitizar_celda_excel(public_base),
            _sanitizar_celda_excel(f"{public_base}/directorio"),
            _sanitizar_celda_excel(f"{public_base}/validar?id={urllib.parse.quote(mat_str)}" if mat_str else ""),
            _sanitizar_celda_excel(_get_row_val(soc_match, "idspe", "") or mat_str),
            _sanitizar_celda_excel(_get_row_val(soc_match, "cargo_rol", "") or "MEMBER"),
            _sanitizar_celda_excel(_get_row_val(soc_match, "vigencia", "")),
        ])
        for col_i in range(1, len(BD_GENERAL_HEADERS_SPE) + 1):
            ws.cell(row=row_idx, column=col_i).alignment = cell_align
        if img_foto:
            ws.add_image(img_foto, f"I{row_idx}")
        if img_cred:
            ws.add_image(img_cred, f"J{row_idx}")
        if img_foto or img_cred:
            ws.row_dimensions[row_idx].height = 90
    _estilizar_hoja_spe(ws, BD_GENERAL_HEADERS_SPE, img_cols={'I': 22, 'J': 25}, text_cols={'D', 'F', 'R', 'T'})

    # Hoja 2: Solicitudes de Reimpresión ($70 MXN)
    ws_reimp = wb.create_sheet(title="Reimpresiones")
    enc_reimp = ["ID", "Fecha Registro", "Matrícula", "Nombre", "Teléfono", "Carrera", "Motivo", "Costo", "Foto Nueva", "Estatus"]
    ws_reimp.append(enc_reimp)

    for r_idx, r in enumerate(reimpresiones, start=2):
        fn = (r["foto_nueva"] or "").strip()
        ruta_fn = os.path.join(FOTOS_FOLDER, os.path.basename(fn)) if fn else ""
        img_fn = None if sin_fotos else _preparar_imagen_excel(
            ruta_fn, max_w=130, max_h=108, max_store=max_store_exp, jpeg_quality=jpeg_q_exp, img_cache=img_cache_exp
        )
        ws_reimp.append([
            r["id"],
            _sanitizar_celda_excel(r["fecha_registro"]),
            _sanitizar_celda_excel(str(r["matricula"] or "")),
            _sanitizar_celda_excel(r["nombre"]),
            _sanitizar_celda_excel(str(r["telefono"] or "")),
            _sanitizar_celda_excel(r["carrera"]),
            _sanitizar_celda_excel(r["motivo"]),
            _sanitizar_celda_excel(r["costo"] or "$70 MXN"),
            _sanitizar_celda_excel("" if img_fn else ("Conservar anterior" if not fn else fn)),
            _sanitizar_celda_excel(r["estatus"]),
        ])
        for col_i in range(1, len(enc_reimp) + 1):
            ws_reimp.cell(row=r_idx, column=col_i).alignment = cell_align
        if img_fn:
            ws_reimp.add_image(img_fn, f"I{r_idx}")
            ws_reimp.row_dimensions[r_idx].height = 90
    _estilizar_hoja_spe(ws_reimp, enc_reimp, img_cols={'I': 22}, text_cols={'C', 'E'})

    # Hoja 3: Padrón de Socios Registrados (estructura exacta 20 columnas A..T de BD_General)
    ws_soc = wb.create_sheet(title="Socios")
    _llenar_hoja_socios_spe(
        ws_soc, socios_rows, sin_fotos=sin_fotos, solicitudes_map=sols_por_mat,
        max_store=max_store_exp, jpeg_quality=jpeg_q_exp, img_cache=img_cache_exp,
    )

    # Hoja 4: Comercios Afiliados
    ws_com = wb.create_sheet(title="Comercios")
    enc_com = ["ID", "Nombre del Comercio", "Categoría", "Descuento SPE", "Teléfono / WhatsApp", "Dirección", "Horarios", "Rango Precio", "Fecha Registro"]
    ws_com.append(enc_com)
    for idx_c, lc in enumerate(locales_rows, start=2):
        ws_com.append([
            lc["id"],
            _sanitizar_celda_excel(lc["nombre"]),
            _sanitizar_celda_excel(lc["categoria"]),
            _sanitizar_celda_excel(lc["descuento"]),
            _sanitizar_celda_excel(str(lc["telefono"] or "")),
            _sanitizar_celda_excel(lc["direccion"]),
            _sanitizar_celda_excel(lc["horarios"]),
            _sanitizar_celda_excel(lc["rango_precio"]),
            _sanitizar_celda_excel(lc["fecha_registro"]),
        ])
        for col_i in range(1, len(enc_com) + 1):
            ws_com.cell(row=idx_c, column=col_i).alignment = cell_align
    _estilizar_hoja_spe(ws_com, enc_com, text_cols={'E'})

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    wb.close()

    _registrar_auditoria(
        "Exportar Excel",
        f"Descargó Excel ({len(solicitudes)} solicitudes, {len(reimpresiones)} reimpresiones, {len(socios_rows)} socios, {len(locales_rows)} comercios)"
    )

    fecha_descarga = datetime.now().strftime("%Y%m%d_%H%M")
    return send_file(
        output,
        as_attachment=True,
        download_name=f"Reporte_SPE_UNACAR_{fecha_descarga}.xlsx",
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

    if _chat_ia_limite_excedido(_cliente_ip()):
        resp_txt, chips = respuesta_fallback_local(mensaje, contexto)
        return jsonify({'respuesta': resp_txt, 'sugerencias': chips, 'fuente': 'local'})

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

    modelos_disponibles = _obtener_modelos_gemini()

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

# =====================================================================
# API del Editor Visual del Portal SPE UNACAR (Acceso exclusivo Patriarca .env)
# =====================================================================
import base64 as _portal_b64
import json as _portal_json
from pathlib import Path as _PortalPath

_PORTAL_BASE_DIR = _PortalPath(__file__).resolve().parent
_PORTAL_DATA_ENV = (os.environ.get("DATA_DIR") or "").strip()
if _PORTAL_DATA_ENV:
    _PORTAL_CONTENT_FILE = _PortalPath(_PORTAL_DATA_ENV) / "portal" / "site-content.json"
    _PORTAL_UPLOADS_DIR = _PortalPath(_PORTAL_DATA_ENV) / "portal" / "uploads"
else:
    _PORTAL_CONTENT_FILE = _PORTAL_BASE_DIR / "static" / "data" / "site-content.json"
    _PORTAL_UPLOADS_DIR = _PORTAL_BASE_DIR / "static" / "fotos" / "uploads"
_PORTAL_MAX_UPLOAD_BYTES = 8 * 1024 * 1024
_PORTAL_ALLOWED_MIMES = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}

def _portal_ensure_storage():
    _PORTAL_CONTENT_FILE.parent.mkdir(parents=True, exist_ok=True)
    _PORTAL_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    if not _PORTAL_CONTENT_FILE.exists():
        repo_seed = _PORTAL_BASE_DIR / "static" / "data" / "site-content.json"
        if repo_seed.exists() and repo_seed.resolve() != _PORTAL_CONTENT_FILE.resolve():
            shutil.copy2(repo_seed, _PORTAL_CONTENT_FILE)
        else:
            _PORTAL_CONTENT_FILE.write_text(
                _portal_json.dumps({"texts": {}, "images": {}, "galleries": {}}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

def _portal_sanitize_filename(name):
    stem = _PortalPath(name).stem
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", stem).strip("_")
    return (cleaned or "imagen")[:48]

def _portal_patriarca_user():
    if not session.get("admin_logged_in"):
        return None
    if session.get("admin_is_superadmin"):
        return session.get("admin_user") or "admin"
    if _obtener_permisos_actuales().get("perm_portal_editar"):
        return session.get("admin_user") or "admin"
    return None

@app.route('/api/me', methods=['GET'])
def portal_api_me():
    user = _portal_patriarca_user()
    return jsonify({
        "authenticated": bool(user),
        "username": user,
        "is_patriarca": bool(session.get("admin_logged_in") and session.get("admin_is_superadmin")),
    })

@app.route('/api/login', methods=['POST'])
def portal_api_login():
    ip = _cliente_ip()
    if _login_bloqueado(ip):
        return jsonify({"error": "Demasiados intentos fallidos. Espera 5 minutos."}), 429

    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    ok, is_superadmin, canonical_user = _verificar_credenciales_admin(username, password)
    if not ok or not is_superadmin:
        _registrar_fallo_login(ip)
        return jsonify({"error": "Acceso exclusivo para el usuario Patriarca (.env). Verifica tus credenciales."}), 401

    _limpiar_fallos_login(ip)
    session.permanent = True
    session["admin_logged_in"] = True
    session["admin_is_superadmin"] = True
    session["admin_user"] = canonical_user
    _get_csrf_token()
    return jsonify({"ok": True, "username": canonical_user, "is_patriarca": True})

@app.route('/api/logout', methods=['POST'])
def portal_api_logout():
    session.pop("admin_logged_in", None)
    session.pop("admin_is_superadmin", None)
    session.pop("admin_user", None)
    session.pop("admin_csrf", None)
    return jsonify({"ok": True})

@app.route('/api/content', methods=['GET', 'PUT'])
def portal_api_content():
    _portal_ensure_storage()
    if request.method == 'GET':
        return jsonify(_portal_json.loads(_PORTAL_CONTENT_FILE.read_text(encoding="utf-8")))
    if not _portal_patriarca_user():
        return jsonify({"error": "Acceso denegado. Inicia sesión como Patriarca para guardar cambios."}), 401
    incoming = request.get_json(silent=True)
    if not isinstance(incoming, dict):
        return jsonify({"error": "Contenido inválido"}), 400
    current = _portal_json.loads(_PORTAL_CONTENT_FILE.read_text(encoding="utf-8"))
    current.setdefault("texts", {})
    current.setdefault("images", {})
    current.setdefault("galleries", {})
    current.setdefault("links", {})
    current.setdefault("custom_items", {})
    current.setdefault("field_timestamps", {})
    current.setdefault("custom_activities", [])
    current.setdefault("hidden_activities", [])
    now_iso = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    reset_page = str(incoming.get("reset_page", "")).strip()
    if reset_page in ("index", "nosotros", "actividades", "directorio", "equipo"):
        prefix = f"{reset_page}::"
        current["texts"] = {k: v for k, v in current["texts"].items() if not k.startswith(prefix)}
        current["images"] = {k: v for k, v in current["images"].items() if not k.startswith(prefix)}
        current["galleries"] = {k: v for k, v in current["galleries"].items() if not k.startswith(prefix)}
        current["custom_items"] = {k: v for k, v in current["custom_items"].items() if not k.startswith(prefix)}
        if reset_page == "actividades":
            current["custom_activities"] = []
            current["hidden_activities"] = []
    else:
        if isinstance(incoming.get("texts"), dict):
            for k, v in incoming["texts"].items():
                if isinstance(k, str) and isinstance(v, str):
                    if current["texts"].get(k) != v:
                        current["field_timestamps"][f"texts::{k}"] = now_iso
                    current["texts"][k] = v
        if isinstance(incoming.get("images"), dict):
            for k, v in incoming["images"].items():
                if isinstance(k, str) and isinstance(v, str):
                    if current["images"].get(k) != v:
                        current["field_timestamps"][f"images::{k}"] = now_iso
                    current["images"][k] = v
        if isinstance(incoming.get("galleries"), dict):
            for k, v in incoming["galleries"].items():
                if isinstance(k, str) and isinstance(v, list):
                    clean_list = [
                        {"src": str(item.get("src", "")), "alt": str(item.get("alt", ""))}
                        for item in v if isinstance(item, dict) and item.get("src")
                    ]
                    if clean_list:
                        current["galleries"][k] = clean_list
        if isinstance(incoming.get("links"), dict):
            for k, v in incoming["links"].items():
                if isinstance(k, str) and isinstance(v, dict):
                    label = str(v.get("label", "")).strip()
                    href = str(v.get("href", "")).strip()
                    if label and href:
                        href_norm = _filtro_social_url(href, 'web') if not href.startswith(('mailto:', 'tel:', '/', '#')) else href
                        new_link = {"label": label, "href": href_norm}
                        if current["links"].get(k) != new_link:
                            current["field_timestamps"][f"links::{k}"] = now_iso
                        current["links"][k] = new_link
        if isinstance(incoming.get("custom_items"), dict):
            for list_key, items in incoming["custom_items"].items():
                if isinstance(list_key, str) and isinstance(items, list):
                    clean_items = []
                    for item in items:
                        if isinstance(item, dict) and item.get("id"):
                            clean_items.append({str(k): str(v) for k, v in item.items() if isinstance(k, str) and v is not None})
                    if current["custom_items"].get(list_key) != clean_items:
                        current["field_timestamps"][f"custom_items::{list_key}"] = now_iso
                    current["custom_items"][list_key] = clean_items
        if isinstance(incoming.get("custom_activities"), list):
            clean_acts = []
            for act in incoming["custom_activities"]:
                if not isinstance(act, dict) or not act.get("id"):
                    continue
                photos = [
                    {"src": str(p.get("src", "")), "alt": str(p.get("alt", ""))}
                    for p in (act.get("photos") or []) if isinstance(p, dict) and p.get("src")
                ]
                act_obj = {
                    "id": str(act.get("id")),
                    "category": str(act.get("category", "formacion")),
                    "badge": str(act.get("badge", "Formación")),
                    "title": str(act.get("title", "Nueva Actividad")),
                    "desc": str(act.get("desc", "")),
                    "allies": str(act.get("allies", "")),
                    "photos": photos or [{"src": "static/fotos/04_Actividades_Realizadas/02_Conferencias_Tecnicas/Conferencias_Tecnicas1.jpeg", "alt": "Actividad SPE"}],
                }
                current["field_timestamps"][f"act::{act_obj['id']}"] = now_iso
                clean_acts.append(act_obj)
            current["custom_activities"] = clean_acts
        if isinstance(incoming.get("hidden_activities"), list):
            current["hidden_activities"] = [int(i) for i in incoming["hidden_activities"] if str(i).isdigit()]

    tmp = _PORTAL_CONTENT_FILE.with_suffix(".tmp")
    tmp.write_text(_portal_json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, _PORTAL_CONTENT_FILE)
    if reset_page:
        _registrar_auditoria("Restablecer Portal", f"Restableció la página '{reset_page}' a su contenido original")
    else:
        secciones = []
        if incoming.get("texts"):
            secciones.append(f"{len(incoming['texts'])} texto(s)")
        if incoming.get("images"):
            secciones.append(f"{len(incoming['images'])} imagen(es)")
        if incoming.get("galleries"):
            secciones.append(f"{len(incoming['galleries'])} galería(s)")
        if incoming.get("links"):
            secciones.append("redes/enlaces")
        if incoming.get("custom_items") is not None:
            secciones.append("cuadros/equipos")
        if incoming.get("custom_activities") is not None:
            secciones.append("actividades")
        _registrar_auditoria("Editar Portal SPE", ", ".join(secciones) or "Cambios guardados en el portal")
    return jsonify({"ok": True, "saved": True})

@app.route('/api/upload', methods=['POST'])
def portal_api_upload():
    if not _portal_patriarca_user():
        return jsonify({"error": "Acceso denegado. Inicia sesión con permiso de edición para subir imágenes."}), 401
    data = request.get_json(silent=True) or {}
    data_url = data.get("dataUrl", "")
    match = re.match(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", str(data_url), re.DOTALL)
    if not match:
        return jsonify({"error": "Formato de imagen no soportado"}), 400
    mime = match.group(1).lower()
    ext = _PORTAL_ALLOWED_MIMES.get(mime)
    if not ext:
        return jsonify({"error": "Solo se permiten imágenes JPG, PNG, WebP o GIF"}), 400
    try:
        raw_bytes = _portal_b64.b64decode(match.group(2), validate=True)
    except Exception:
        return jsonify({"error": "No se pudo decodificar la imagen"}), 400
    if len(raw_bytes) > _PORTAL_MAX_UPLOAD_BYTES:
        return jsonify({"error": "La imagen supera el límite de 8 MB"}), 413
    _portal_ensure_storage()
    safe_base = _portal_sanitize_filename(str(data.get("filename", "foto")))

    # Compresión automática a WebP (máx 1600px, calidad 82) para carga rápida en móvil (respeta GIFs animados)
    final_bytes = raw_bytes
    final_ext = ext
    if HAS_PIL and mime != "image/gif":
        try:
            with PILImage.open(BytesIO(raw_bytes)) as im:
                im = ImageOps.exif_transpose(im)
                im.thumbnail((1600, 1600), PILImage.Resampling.LANCZOS)
                if im.mode not in ("RGB", "RGBA"):
                    im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
                out_buf = BytesIO()
                im.save(out_buf, format="WEBP", quality=82, method=4)
                compressed = out_buf.getvalue()
                if compressed and len(compressed) < len(raw_bytes):
                    final_bytes = compressed
                    final_ext = ".webp"
        except Exception:
            pass

    unique_name = f"{int(time.time())}_{secrets.token_hex(4)}_{safe_base}{final_ext}"
    (_PORTAL_UPLOADS_DIR / unique_name).write_bytes(final_bytes)
    return jsonify({"ok": True, "url": f"static/fotos/uploads/{unique_name}", "compressed": final_ext == ".webp"})

# =====================================================================
# API del Editor Visual de Comercios (/perfil/<id> en vivo)
# =====================================================================
def _can_edit_comercios_visual(local_id=None):
    if session.get("admin_logged_in"):
        permisos = _obtener_permisos_actuales()
        if session.get("admin_is_superadmin") or permisos.get("perm_locales_modificar"):
            return True
    if session.get("comercio_logged_in") and local_id is not None:
        try:
            if int(session.get("comercio_local_id")) == int(local_id):
                return True
        except (TypeError, ValueError):
            pass
    return False

@app.route('/api/comercios/permiso', methods=['GET'])
def api_comercios_permiso():
    local_id_arg = request.args.get("local_id")
    can_edit = _can_edit_comercios_visual(local_id_arg)
    is_patriarca = bool(session.get("admin_logged_in") and session.get("admin_is_superadmin"))
    is_comercio = bool(session.get("comercio_logged_in") and not session.get("admin_logged_in"))
    username = session.get("admin_user") if session.get("admin_logged_in") else session.get("comercio_user")
    return_url = "/comercio/panel" if is_comercio else "/admin?tab=tab-local-form"
    return jsonify({
        "canEdit": can_edit,
        "username": username if can_edit else None,
        "isPatriarca": is_patriarca,
        "returnUrl": return_url,
    })

@app.route('/api/comercios/nuevo', methods=['POST'])
def api_comercios_nuevo():
    if not session.get("admin_logged_in"):
        return jsonify({"error": "Inicia sesión para crear comercios"}), 401
    permisos = _obtener_permisos_actuales()
    if not (session.get("admin_is_superadmin") or permisos.get("perm_locales_agregar")):
        return jsonify({"error": "No tienes permiso para agregar comercios"}), 403
    conn = get_db_connection()
    try:
        fecha_actual_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO locales (
                nombre, descuento, categoria, direccion, descripcion,
                condiciones, titulo_especiales, rango_precio, fecha_registro, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            "Nuevo Comercio SPE",
            "10% OFF",
            "Comercio",
            "Ciudad del Carmen, Campeche",
            "Haz clic aquí para redactar la descripción de este comercio aliado.",
            CONDICIONES_DEFAULT,
            "Especiales para Estudiantes",
            "$$",
            fecha_actual_str,
            fecha_actual_str,
        ))
        new_id = cursor.lastrowid
        conn.commit()
    finally:
        conn.close()
    invalidar_cache_asistente()
    _registrar_auditoria("Nuevo Comercio Visual", f"Creó comercio #{new_id} desde el editor visual")
    return jsonify({"ok": True, "id": new_id, "url": f"/perfil/{new_id}"})

@app.route('/api/comercios/<int:local_id>', methods=['GET', 'PUT'])
def api_comercio_detalle(local_id):
    if not _can_edit_comercios_visual(local_id):
        return jsonify({"error": "Acceso denegado"}), 401
    conn = get_db_connection()
    try:
        row = conn.execute('SELECT * FROM locales WHERE id = ?', (local_id,)).fetchone()
        if not row:
            return jsonify({"error": "Comercio no encontrado"}), 404
        if request.method == 'GET':
            return jsonify(dict(row))

        data = request.get_json(silent=True) or {}
        allowed = (
            'nombre', 'descuento', 'categoria', 'direccion', 'descripcion',
            'telefono', 'facebook', 'instagram', 'tiktok', 'mapa_url',
            'condiciones', 'titulo_especiales', 'horarios', 'rango_precio',
            'servicios_extra', 'enlace_citas',
        )
        updates = {}
        for field in allowed:
            if field in data and isinstance(data[field], str):
                updates[field] = data[field].strip()

        if 'mapa_url' in updates or 'direccion' in updates:
            mapa_raw = updates.get('mapa_url', row['mapa_url'] or '')
            dir_val = updates.get('direccion', row['direccion'] or '')
            updates['mapa_url'] = procesar_url_mapa(mapa_raw, dir_val)

        if updates:
            updates['updated_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            set_clause = ", ".join(f"{k} = ?" for k in updates.keys())
            values = list(updates.values()) + [local_id]
            conn.execute(f"UPDATE locales SET {set_clause} WHERE id = ?", values)
            conn.commit()
            invalidar_cache_asistente()
        return jsonify({"ok": True, "updated": list(updates.keys())})
    finally:
        conn.close()

def _guardar_base64_comercio(data_url, base_name, permitir_pdf=False, max_bytes=_PORTAL_MAX_UPLOAD_BYTES):
    """
    Valida, corrige orientación EXIF y optimiza a WebP (máx. 1600px, q=88) los archivos base64
    enviados desde el Editor Visual de Comercios (o valida firma %PDF- si es menú PDF).
    Devuelve (filename, error_msg, http_code).
    """
    match = re.match(r"^data:([a-zA-Z0-9.+/-]+);base64,(.+)$", str(data_url or ""), re.DOTALL)
    if not match:
        return None, "Formato de archivo no soportado", 400
    mime = match.group(1).lower()
    allowed = dict(_PORTAL_ALLOWED_MIMES)
    if permitir_pdf:
        allowed["application/pdf"] = ".pdf"
    ext = allowed.get(mime)
    if not ext:
        msg = "Solo se permiten archivos PDF, JPG, PNG o WebP" if permitir_pdf else "Solo se permiten imágenes JPG, PNG, WebP o GIF"
        return None, msg, 400
    try:
        raw_bytes = _portal_b64.b64decode(match.group(2), validate=True)
    except Exception:
        return None, "No se pudo decodificar el archivo enviado", 400
    if not raw_bytes:
        return None, "El archivo enviado está vacío", 400
    if len(raw_bytes) > max_bytes:
        lim_mb = max(1, int(round(max_bytes / (1024 * 1024))))
        return None, f"El archivo supera el límite de {lim_mb} MB", 413

    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
    if mime == "application/pdf":
        if not raw_bytes.lstrip().startswith(b"%PDF-"):
            return None, "El archivo PDF está dañado o no es válido", 400
        filename = secure_filename(f"{base_name}.pdf")
        with open(os.path.join(app.config['UPLOAD_FOLDER'], filename), 'wb') as f:
            f.write(raw_bytes)
        return filename, None, 200

    final_bytes = raw_bytes
    final_ext = ext
    if HAS_PIL:
        try:
            with PILImage.open(BytesIO(raw_bytes)) as im:
                im.load()
                if mime != "image/gif":
                    im = ImageOps.exif_transpose(im)
                    if max(im.size) > 1600:
                        im.thumbnail((1600, 1600), PILImage.Resampling.LANCZOS)
                    if im.mode not in ("RGB", "RGBA"):
                        im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
                    out_buf = BytesIO()
                    im.save(out_buf, format="WEBP", quality=88, method=4)
                    compressed = out_buf.getvalue()
                    if compressed:
                        final_bytes = compressed
                        final_ext = ".webp"
        except Exception:
            return None, "La imagen está dañada o no es un archivo válido", 400
    else:
        es_jpeg = raw_bytes.startswith(b'\xff\xd8\xff')
        es_png = raw_bytes.startswith(b'\x89PNG\r\n\x1a\n')
        es_gif = raw_bytes.startswith((b'GIF87a', b'GIF89a'))
        es_webp = len(raw_bytes) >= 12 and raw_bytes[:4] == b'RIFF' and raw_bytes[8:12] == b'WEBP'
        if not (es_jpeg or es_png or es_gif or es_webp):
            return None, "La imagen está dañada o no es un archivo válido", 400

    filename = secure_filename(f"{base_name}{final_ext}")
    with open(os.path.join(app.config['UPLOAD_FOLDER'], filename), 'wb') as f:
        f.write(final_bytes)
    return filename, None, 200


def _borrar_archivo_upload_si_huerfano(conn, nombre_archivo):
    """Borra un archivo de UPLOAD_FOLDER solo si ninguna tabla de SQLite lo sigue referenciando."""
    fname = os.path.basename(str(nombre_archivo or "").strip())
    if not fname:
        return
    refs = 0
    for q, params in (
        ('SELECT COUNT(*) FROM locales WHERE foto_portada = ? OR foto_perfil = ? OR archivo_menu = ?', (fname, fname, fname)),
        ('SELECT COUNT(*) FROM fotos_locales WHERE foto = ?', (fname,)),
        ('SELECT COUNT(*) FROM especiales_locales WHERE foto = ?', (fname,)),
        ('SELECT COUNT(*) FROM socios WHERE foto = ?', (fname,)),
    ):
        try:
            refs += int(conn.execute(q, params).fetchone()[0] or 0)
        except sqlite3.OperationalError:
            pass
    if refs == 0:
        ruta = os.path.join(app.config['UPLOAD_FOLDER'], fname)
        if os.path.isfile(ruta):
            try:
                os.remove(ruta)
            except OSError:
                pass


@app.route('/api/comercios/<int:local_id>/foto', methods=['POST'])
def api_comercio_foto(local_id):
    if not _can_edit_comercios_visual(local_id):
        return jsonify({"error": "Acceso denegado"}), 401
    data = request.get_json(silent=True) or {}
    tipo = str(data.get("tipo", "")).strip().lower()
    if tipo not in ("portada", "perfil", "galeria"):
        return jsonify({"error": "Tipo de foto inválido"}), 400

    conn = get_db_connection()
    try:
        row = conn.execute('SELECT id, nombre, foto_portada, foto_perfil FROM locales WHERE id = ?', (local_id,)).fetchone()
        if not row:
            return jsonify({"error": "Comercio no encontrado"}), 404

        ts = int(time.time())
        rand_hex = secrets.token_hex(2)
        safe_base = _portal_sanitize_filename(str(data.get("filename", row["nombre"] or "local")))
        filename, err_msg, err_code = _guardar_base64_comercio(
            data.get("dataUrl", ""), f"{tipo}_{local_id}_{ts}_{rand_hex}_{safe_base}", permitir_pdf=False
        )
        if err_msg:
            return jsonify({"error": err_msg}), err_code

        now_ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        old_file = None
        if tipo == 'portada':
            old_file = row['foto_portada']
            conn.execute('UPDATE locales SET foto_portada = ?, updated_at = ? WHERE id = ?', (filename, now_ts, local_id))
        elif tipo == 'perfil':
            old_file = row['foto_perfil']
            conn.execute('UPDATE locales SET foto_perfil = ?, updated_at = ? WHERE id = ?', (filename, now_ts, local_id))
        else:
            conn.execute('INSERT INTO fotos_locales (local_id, foto) VALUES (?, ?)', (local_id, filename))
            conn.execute('UPDATE locales SET updated_at = ? WHERE id = ?', (now_ts, local_id))
        conn.commit()
        if old_file and old_file != filename:
            _borrar_archivo_upload_si_huerfano(conn, old_file)
    finally:
        conn.close()

    return jsonify({"ok": True, "filename": filename, "url": f"/static/fotos/{filename}"})

@app.route('/api/comercios/<int:local_id>/galeria', methods=['DELETE'])
def api_comercio_galeria_delete(local_id):
    if not _can_edit_comercios_visual(local_id):
        return jsonify({"error": "Acceso denegado"}), 401
    data = request.get_json(silent=True) or {}
    foto = os.path.basename(str(data.get("foto", "")).strip())
    if not foto:
        return jsonify({"error": "Nombre de foto requerido"}), 400
    conn = get_db_connection()
    try:
        cur = conn.execute('DELETE FROM fotos_locales WHERE local_id = ? AND foto = ?', (local_id, foto))
        eliminado = cur.rowcount > 0
        if not eliminado:
            return jsonify({"error": "Foto no encontrada en la galería de este comercio"}), 404
        conn.execute('UPDATE locales SET updated_at = ? WHERE id = ?', (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), local_id))
        conn.commit()
        _borrar_archivo_upload_si_huerfano(conn, foto)
    finally:
        conn.close()
    return jsonify({"ok": True})

@app.route('/api/comercios/<int:local_id>/menu', methods=['POST'])
def api_comercio_menu_upload(local_id):
    if not _can_edit_comercios_visual(local_id):
        return jsonify({"error": "Acceso denegado"}), 401
    data = request.get_json(silent=True) or {}
    conn = get_db_connection()
    try:
        row = conn.execute('SELECT id, archivo_menu FROM locales WHERE id = ?', (local_id,)).fetchone()
        if not row:
            return jsonify({"error": "Comercio no encontrado"}), 404
        ts = int(time.time())
        safe_base = _portal_sanitize_filename(str(data.get("filename", "menu")))
        filename, err_msg, err_code = _guardar_base64_comercio(
            data.get("dataUrl", ""), f"menu_{local_id}_{ts}_{safe_base}",
            permitir_pdf=True, max_bytes=12 * 1024 * 1024
        )
        if err_msg:
            return jsonify({"error": err_msg}), err_code

        old_menu = row['archivo_menu']
        conn.execute('UPDATE locales SET archivo_menu = ?, updated_at = ? WHERE id = ?', (filename, datetime.now().strftime('%Y-%m-%d %H:%M:%S'), local_id))
        conn.commit()
        if old_menu and old_menu != filename:
            _borrar_archivo_upload_si_huerfano(conn, old_menu)
    finally:
        conn.close()
    return jsonify({"ok": True, "filename": filename, "url": f"/static/fotos/{filename}"})

@app.route('/api/comercios/<int:local_id>/especiales', methods=['POST'])
def api_comercio_especial_create(local_id):
    if not _can_edit_comercios_visual(local_id):
        return jsonify({"error": "Acceso denegado"}), 401
    data = request.get_json(silent=True) or {}
    titulo = str(data.get("titulo", "Especial SPE")).strip() or "Especial SPE"
    descripcion = str(data.get("descripcion", "")).strip()
    precio = str(data.get("precio", "")).strip()
    terminos = str(data.get("terminos", "")).strip()
    foto_name = ""

    data_url = str(data.get("dataUrl", ""))
    if data_url:
        ts = int(time.time())
        rand_hex = secrets.token_hex(2)
        safe_base = _portal_sanitize_filename(str(data.get("filename", titulo)))
        foto_name, err_msg, err_code = _guardar_base64_comercio(
            data_url, f"esp_{local_id}_{ts}_{rand_hex}_{safe_base}", permitir_pdf=False
        )
        if err_msg:
            return jsonify({"error": err_msg}), err_code

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            'INSERT INTO especiales_locales (local_id, titulo, descripcion, precio, foto, terminos) VALUES (?, ?, ?, ?, ?, ?)',
            (local_id, titulo, descripcion, precio, foto_name, terminos)
        )
        esp_id = cur.lastrowid
        conn.execute('UPDATE locales SET updated_at = ? WHERE id = ?', (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), local_id))
        conn.commit()
    finally:
        conn.close()
    return jsonify({"ok": True, "id": esp_id, "foto": foto_name})

@app.route('/api/comercios/<int:local_id>/especiales/<int:esp_id>', methods=['PUT', 'DELETE'])
def api_comercio_especial_item(local_id, esp_id):
    if not _can_edit_comercios_visual(local_id):
        return jsonify({"error": "Acceso denegado"}), 401
    conn = get_db_connection()
    try:
        row_esp = conn.execute(
            'SELECT id, foto FROM especiales_locales WHERE id = ? AND local_id = ?',
            (esp_id, local_id)
        ).fetchone()
        if not row_esp:
            return jsonify({"error": "Especial no encontrado"}), 404

        if request.method == 'DELETE':
            old_foto = row_esp['foto']
            conn.execute('DELETE FROM especiales_locales WHERE id = ? AND local_id = ?', (esp_id, local_id))
            conn.execute('UPDATE locales SET updated_at = ? WHERE id = ?', (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), local_id))
            conn.commit()
            if old_foto:
                _borrar_archivo_upload_si_huerfano(conn, old_foto)
            return jsonify({"ok": True})

        data = request.get_json(silent=True) or {}
        updates = {}
        for k in ('titulo', 'descripcion', 'precio', 'terminos'):
            if k in data and isinstance(data[k], str):
                updates[k] = data[k].strip()

        old_foto_to_clean = None
        data_url = str(data.get("dataUrl", ""))
        if data_url:
            ts = int(time.time())
            rand_hex = secrets.token_hex(2)
            safe_base = _portal_sanitize_filename(str(data.get("filename", "esp")))
            foto_name, err_msg, err_code = _guardar_base64_comercio(
                data_url, f"esp_{local_id}_{esp_id}_{ts}_{rand_hex}_{safe_base}", permitir_pdf=False
            )
            if err_msg:
                return jsonify({"error": err_msg}), err_code
            updates['foto'] = foto_name
            if row_esp['foto'] and row_esp['foto'] != foto_name:
                old_foto_to_clean = row_esp['foto']

        if updates:
            set_clause = ", ".join(f"{k} = ?" for k in updates.keys())
            conn.execute(
                f"UPDATE especiales_locales SET {set_clause} WHERE id = ? AND local_id = ?",
                list(updates.values()) + [esp_id, local_id]
            )
            conn.execute('UPDATE locales SET updated_at = ? WHERE id = ?', (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), local_id))
            conn.commit()
            if old_foto_to_clean:
                _borrar_archivo_upload_si_huerfano(conn, old_foto_to_clean)
        return jsonify({"ok": True, "foto": updates.get('foto')})
    finally:
        conn.close()

@app.route('/api/comercios/<int:local_id>/cuenta', methods=['POST'])
def api_comercio_cuenta(local_id):
    if not session.get("admin_logged_in"):
        return jsonify({"error": "Acceso denegado"}), 401
    permisos = _obtener_permisos_actuales()
    if not (session.get("admin_is_superadmin") or permisos.get("perm_locales_modificar")):
        return jsonify({"error": "No tienes permiso para gestionar cuentas de comercios"}), 403

    data = request.get_json(silent=True) or {}
    com_user = str(data.get("username", "")).strip()
    com_pass = str(data.get("password", ""))
    com_activo = 1 if str(data.get("activo", "1")) == "1" else 0

    if not _usuario_es_valido(com_user):
        return jsonify({"error": "El usuario debe tener entre 3 y 30 caracteres (letras incluyendo ñ/acentos, números, ., _, -)."}), 400

    patriarca_user, _, _, _ = _obtener_config_admin()
    if com_user.casefold() == patriarca_user.casefold():
        return jsonify({"error": "El usuario no puede coincidir con el administrador Patriarca."}), 400

    conn = get_db_connection()
    try:
        local_row = conn.execute('SELECT id FROM locales WHERE id = ?', (local_id,)).fetchone()
        if not local_row:
            return jsonify({"error": "Comercio no encontrado"}), 404

        choca_admin = _usuario_existe_en_tabla(conn, 'admin_users', com_user)
        choca_otro = _usuario_existe_en_tabla(conn, 'comercio_users', com_user, excluir_local_id=local_id)
        if choca_admin or choca_otro:
            return jsonify({"error": f"El usuario '{com_user}' ya está en uso."}), 409

        cuenta_actual = conn.execute('SELECT id FROM comercio_users WHERE local_id = ?', (local_id,)).fetchone()
        if cuenta_actual:
            if com_pass:
                if len(com_pass) < 8 or com_pass.casefold() == com_user.casefold():
                    return jsonify({"error": "La contraseña debe tener al menos 8 caracteres y ser distinta al usuario."}), 400
                conn.execute(
                    'UPDATE comercio_users SET username = ?, password_hash = ?, activo = ? WHERE local_id = ?',
                    (com_user, generate_password_hash(com_pass), com_activo, local_id)
                )
            else:
                conn.execute(
                    'UPDATE comercio_users SET username = ?, activo = ? WHERE local_id = ?',
                    (com_user, com_activo, local_id)
                )
        else:
            if len(com_pass) < 8 or com_pass.casefold() == com_user.casefold():
                return jsonify({"error": "Para crear una cuenta nueva, escribe una contraseña de al menos 8 caracteres distinta al usuario."}), 400
            conn.execute(
                'INSERT INTO comercio_users (local_id, username, password_hash, activo, fecha_registro) VALUES (?, ?, ?, ?, ?)',
                (local_id, com_user, generate_password_hash(com_pass), com_activo, datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
            )
        conn.commit()
    finally:
        conn.close()

    _registrar_auditoria("Cuenta de Comercio", f"Actualizó acceso '{com_user}' para local #{local_id}")
    return jsonify({"ok": True, "username": com_user, "activo": com_activo})


@app.errorhandler(404)
def _handle_404(exc):
    if request.path.startswith('/api/'):
        return jsonify({"error": "Ruta de API no encontrada."}), 404
    return render_template('404.html'), 404


@app.errorhandler(413)
def _handle_413(exc):
    if request.path.startswith('/api/'):
        return jsonify({"error": "El archivo supera el tamaño máximo permitido (150 MB)."}), 413
    flash("El archivo supera el tamaño máximo permitido.", "danger")
    return redirect(request.referrer or url_for('admin'))


@app.errorhandler(Exception)
def _handle_unexpected_api_error(exc):
    from werkzeug.exceptions import HTTPException
    if isinstance(exc, HTTPException):
        if request.path.startswith('/api/'):
            return jsonify({"error": exc.description or f"Error HTTP {exc.code}"}), exc.code
        return exc
    app.logger.exception("Error inesperado en %s: %s", request.path, exc)
    if request.path.startswith('/api/'):
        if os.environ.get("RENDER"):
            return jsonify({"error": "Error interno del servidor. Intenta nuevamente."}), 500
        return jsonify({"error": f"Error interno del servidor: {exc}"}), 500
    raise exc

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 8000))
    debug_mode = os.environ.get('FLASK_DEBUG', '0') == '1' and not os.environ.get('RENDER')
    app.run(host='0.0.0.0', port=port, debug=debug_mode)