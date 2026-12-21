"""Genera el hash seguro de tu contraseña de Patriarca para Render (ADMIN_PASSWORD_HASH).
Uso:  python generar_hash.py
La contraseña se escribe oculta y NO se guarda en ningún archivo."""
import getpass
from werkzeug.security import generate_password_hash

p1 = getpass.getpass("Escribe tu contraseña de Patriarca: ")
p2 = getpass.getpass("Repítela: ")
if p1 != p2 or len(p1) < 10:
    raise SystemExit("Las contraseñas no coinciden o tienen menos de 10 caracteres.")
print("\nCopia TODA esta línea como valor de ADMIN_PASSWORD_HASH en Render:\n")
print(generate_password_hash(p1))
