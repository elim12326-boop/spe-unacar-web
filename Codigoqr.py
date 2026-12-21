import qrcode

# IP detectada en tu red
ip_laptop = "10.17.152.250" 

# 1. QR del Directorio General
qr_directorio = qrcode.make(f"http://{ip_laptop}:5000/locales")
qr_directorio.save("qr_directorio.png")

# 2. QR de validación para el socio
id_alumno = "SPE-2026-001"
url_validacion = f"http://{ip_laptop}:5000/validar?id={id_alumno}"
qr_socio = qrcode.make(url_validacion)
qr_socio.save(f"qr_{id_alumno}.png")

print("¡Nuevos QR generados con tu IP local!")