"""
Servidor Python nativo (sin Flask/Django) para conversión de temperaturas.
Soporta conversiones entre Celsius (C), Fahrenheit (F) y Kelvin (K),
usando el modelo Keras cuando hay conversión directa entre °C y °F.

Requisitos:
    pip install tensorflow numpy

Uso:
    python modelo/server.py   (o desde la carpeta modelo: python server.py)
    -> Escucha en http://localhost:8000
"""

import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

MODEL_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(MODEL_DIR)
MODEL_PATH = os.path.join(MODEL_DIR, "modelo.h5")
CHAT_DIR = os.path.join(BASE_DIR, "chat")

model = None


def load_model():
    """Carga el modelo Keras una sola vez al primer uso."""
    global model
    if model is None:
        try:
            import tensorflow as tf  # type: ignore

            class CompatDense(tf.keras.layers.Dense):
                """Subclase de Dense que descarta kwargs desconocidos como
                'quantization_config' introducido en Keras 3.x."""
                def __init__(self, *args, **kwargs):
                    kwargs.pop("quantization_config", None)
                    super().__init__(*args, **kwargs)

            model = tf.keras.models.load_model(
                MODEL_PATH,
                custom_objects={"Dense": CompatDense},
                compile=False,
            )
            print(f"[INFO] Modelo cargado desde: {MODEL_PATH}")
        except Exception as exc:
            print(f"[ERROR] No se pudo cargar el modelo: {exc}")
            raise
    return model


def predict_c_to_f(celsius: float) -> float:
    """Predice Fahrenheit a partir de Celsius usando el modelo."""
    import numpy as np  # type: ignore
    m = load_model()
    input_data = np.array([[celsius]], dtype="float32")
    result = m.predict(input_data, verbose=0)
    return float(result[0][0])


def predict_f_to_c(fahrenheit: float) -> float:
    """Estima Celsius a partir de Fahrenheit usando el modelo (y * x + b)."""
    m = load_model()
    weights = m.get_weights()
    if len(weights) >= 2:
        w = float(weights[0][0][0])
        b = float(weights[1][0])
        if abs(w) > 1e-9:
            return (fahrenheit - b) / w
    return (fahrenheit - 32.0) * 5.0 / 9.0


def exact_convert(valor: float, origen: str, destino: str) -> float:
    """Convierte exactamente entre C, F y K."""
    if origen == destino:
        return valor

    if origen == "C":
        celsius = valor
    elif origen == "F":
        celsius = (valor - 32.0) * 5.0 / 9.0
    elif origen == "K":
        celsius = valor - 273.15
    else:
        raise ValueError(f"Unidad de origen no válida: {origen}")

    if destino == "C":
        return celsius
    if destino == "F":
        return celsius * 9.0 / 5.0 + 32.0
    if destino == "K":
        return celsius + 273.15
    raise ValueError(f"Unidad de destino no válida: {destino}")


def model_convert(valor: float, origen: str, destino: str) -> tuple[float, bool]:
    """Devuelve (resultado, usado_modelo). Usa el modelo en C <-> F."""
    if origen == destino:
        return valor, False
    if origen == "C" and destino == "F":
        return predict_c_to_f(valor), True
    if origen == "F" and destino == "C":
        return predict_f_to_c(valor), True
    return exact_convert(valor, origen, destino), False


class ConversorHandler(BaseHTTPRequestHandler):
    """Manejador HTTP para las rutas de la API y archivos estáticos."""

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _serve_static(self, rel_path: str, content_type: str) -> None:
        full_path = os.path.abspath(os.path.join(CHAT_DIR, rel_path.lstrip("/")))
        chat_root = os.path.abspath(CHAT_DIR) + os.sep
        if not full_path.startswith(chat_root) or not os.path.isfile(full_path):
            self._send_json(404, {"error": f"Archivo no encontrado: chat/{rel_path.lstrip('/')}"})
            return
        with open(full_path, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        routes = {
            "/":           ("index.html",  "text/html; charset=utf-8"),
            "/index.html": ("index.html",  "text/html; charset=utf-8"),
            "/styles.css": ("styles.css",  "text/css; charset=utf-8"),
            "/app.js":     ("app.js",      "application/javascript; charset=utf-8"),
        }
        if self.path in routes:
            file_name, mime = routes[self.path]
            self._serve_static(file_name, mime)
        else:
            self._send_json(404, {"error": "Ruta no encontrada"})

    def do_POST(self) -> None:
        if self.path != "/api/convertir":
            self._send_json(404, {"error": "Ruta POST no encontrada"})
            return

        try:
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            data = json.loads(raw)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(400, {"error": f"JSON inválido: {exc}"})
            return

        valid_units = {"C", "F", "K"}
        origen = str(data.get("origen", "C")).upper()
        destino = str(data.get("destino", "F")).upper()

        if origen not in valid_units or destino not in valid_units:
            self._send_json(400, {"error": 'Unidades válidas: "C", "F", "K"'})
            return

        raw_val = data.get("valor") if "valor" in data else data.get("celsius")
        if raw_val is None:
            self._send_json(400, {"error": 'Se requiere el campo "valor"'})
            return

        try:
            valor = float(raw_val)
        except (TypeError, ValueError):
            self._send_json(400, {"error": '"valor" debe ser un número'})
            return

        try:
            resultado, usado_modelo = model_convert(valor, origen, destino)
            exacto = exact_convert(valor, origen, destino)
        except Exception as exc:
            self._send_json(500, {"error": f"Error al convertir: {exc}"})
            return

        self._send_json(
            200,
            {
                "valor": valor,
                "origen": origen,
                "destino": destino,
                "resultado": round(resultado, 4),
                "formula_referencia": round(exacto, 4),
                "usado_modelo": usado_modelo,
            },
        )


if __name__ == "__main__":
    HOST, PORT = "localhost", 8000
    try:
        load_model()
    except Exception:
        print("[ADVERTENCIA] El modelo no pudo pre-cargarse. Se intentará en la primera solicitud.")

    server = HTTPServer((HOST, PORT), ConversorHandler)
    print(f"[INFO] Servidor corriendo en http://{HOST}:{PORT}")
    print("[INFO] Presiona Ctrl+C para detener.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[INFO] Servidor detenido.")
        server.server_close()
