"""Actualiza seed/spe_seed.db con los comercios de tu BD local (sin socios, solicitudes, cuentas ni comentarios).
Úsalo ANTES de cada 'git push' cuando hayas agregado o editado comercios en tu laptop:
    python actualizar_semilla.py
"""
import os, shutil, sqlite3

BASE = os.path.dirname(os.path.abspath(__file__))
src = os.path.join(BASE, 'spe_database.db')
if not os.path.exists(src):
    raise SystemExit("No existe spe_database.db local. Abre primero la app (python pageweb.py) y registra tus comercios.")
os.makedirs(os.path.join(BASE, 'seed'), exist_ok=True)
dst = os.path.join(BASE, 'seed', 'spe_seed.db')
if os.path.exists(dst):
    os.remove(dst)
shutil.copy2(src, dst)

c = sqlite3.connect(dst)
tablas = [r[0] for r in c.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'")]
for t in ('socios', 'solicitudes_credencial', 'solicitudes_reimpresion', 'admin_users',
          'comercio_users', 'visitas_locales', 'comentarios_locales', 'audit_log'):
    if t in tablas:
        c.execute(f'DELETE FROM "{t}"')
c.execute("DELETE FROM sqlite_sequence")
c.commit()
c.execute('VACUUM')
n = c.execute('select count(*) from locales').fetchone()[0]
c.close()
print(f"Semilla actualizada: {n} comercios. Ahora ejecuta: git add -A ; git commit -m \"Actualizacion\" ; git push origin main")
