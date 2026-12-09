
import os
from google import genai

print("1. Iniciando prueba de Gemini...", flush=True)

api_key = os.getenv("GEMINI_API_KEY")

if not api_key:
    print("ERROR: No se ha configurado GEMINI_API_KEY.")
    raise SystemExit(1)

print("2. Clave encontrada.", flush=True)

try:
    print("3. Conectando con Gemini...", flush=True)

    client = genai.Client(api_key=api_key)

    respuesta = client.models.generate_content(
        model="gemini-3.8-flash",
        contents="Responde en español: saluda a un cliente de Akari Store."
    )

    print("4. ¡Conexión exitosa con Gemini!", flush=True)
    print(respuesta.text, flush=True)

except Exception as error:
    print("ERROR al conectar con Gemini:", flush=True)
    print(error, flush=True)
