# Generador de la sesión de Telegram para El Diario del Docente Aumentado.
# Se ejecuta UNA sola vez, en Google Colab (https://colab.research.google.com), con su propia cuenta.
#
# 1. Cree una app en https://my.telegram.org > API development tools y anote api_id y api_hash.
# 2. En Colab: Archivo > Nuevo cuaderno, pegue TODO este archivo en una celda y ejecútela.
# 3. Responda en Colab: api_id, api_hash, su número (+593...) y el código que Telegram le envía.
# 4. Copie la línea larga que aparece al final y guárdela en GitHub como secret TELEGRAM_SESSION.
#
# La sesión da acceso de lectura y escritura a su cuenta de Telegram: no la comparta, no la pegue
# en chats ni documentos. Si se filtra, ciérrela en Telegram > Ajustes > Dispositivos.

# Colab ya corre un bucle de eventos: por eso se usa la versión asíncrona con "await" directo en la celda.
# Fuera de Colab (python normal), envuelva el bloque en asyncio.run(main()).

import subprocess
import sys

subprocess.run([sys.executable, "-m", "pip", "install", "-q", "telethon"], check=True)

from telethon import TelegramClient  # noqa: E402
from telethon.sessions import StringSession  # noqa: E402

api_id = int(input("api_id: ").strip())
api_hash = input("api_hash: ").strip()

client = TelegramClient(StringSession(), api_id, api_hash)
await client.start()  # pide número (+593...), código y contraseña de dos pasos si está activa
me = await client.get_me()
print(f"\nSesión creada para: {me.first_name} (@{me.username})")
print("\nGrupos y canales disponibles (use el @usuario en sources.json):")
async for dialog in client.iter_dialogs(limit=200):
    if dialog.is_group or dialog.is_channel:
        username = getattr(dialog.entity, "username", None)
        print(f"  - {dialog.name}: @{username}" if username else f"  - {dialog.name}: (sin @, id {dialog.id})")
print("\nCopie esta línea completa en el secret TELEGRAM_SESSION de GitHub:\n")
print(client.session.save())
await client.disconnect()
