from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse
import mysql.connector
import json
import os
import uuid
import secrets
import traceback
from google.genai import types
from http.cookies import SimpleCookie
from google import genai
from email.parser import BytesParser
from email import policy


PORT = 3000

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = "gemini-3.8-flash"


ESTADOS_PEDIDO_VALIDOS = {
    "pendiente": "Pendiente",
    "en proceso": "En proceso",
    "listo": "Listo",
    "entregado": "Entregado",
    "cancelado": "Cancelado"
}


def resolver_estado_pedido(valor):
    limpio = " ".join(str(valor or "").strip().split()).lower()
    return ESTADOS_PEDIDO_VALIDOS.get(limpio)


def mostrar_restricciones_pedidos():
    conexion = None
    cursor = None

    try:
        conexion = mysql.connector.connect(**DB_CONFIG)
        cursor = conexion.cursor(dictionary=True)

        cursor.execute("""
            SELECT CONSTRAINT_NAME, CHECK_CLAUSE
            FROM information_schema.CHECK_CONSTRAINTS
            WHERE CONSTRAINT_SCHEMA = %s
              AND TABLE_NAME = 'pedidos'
        """, (DB_CONFIG["database"],))

        filas = cursor.fetchall()

        if filas:
            print("RESTRICCIONES CHECK EN PEDIDOS:")
            for fila in filas:
                print(
                    " -",
                    fila.get("CONSTRAINT_NAME"),
                    "->",
                    fila.get("CHECK_CLAUSE")
                )

    except Exception:
        pass

    finally:
        if cursor:
            cursor.close()
        if conexion:
            conexion.close()





def responder_con_gemini(pregunta, productos):
    import os
    import json
    import time
    from google import genai

    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        raise Exception("No se encontró la clave GEMINI_API_KEY.")

    cliente = genai.Client(api_key=api_key)

    # Convertir el catálogo de productos a texto JSON
    catalogo = json.dumps(
        productos,
        ensure_ascii=False,
        default=str
    )

    instrucciones = f"""
Eres el asistente virtual de Akari Store, una tienda de camisas
urbanas, estampadas y personalizadas en El Salvador.

Tu trabajo es ayudar a los clientes de manera amable, clara y natural.

INSTRUCCIONES:

1. Responde siempre en español.
2. Sé amable, atento y utiliza un tono cercano.
3. Ayuda a los clientes a encontrar productos.
4. Recomienda productos únicamente utilizando el catálogo proporcionado.
5. No inventes nombres, precios, tallas, colores ni existencias.
6. Si un producto no aparece en el catálogo, informa que no tienes
   esa información disponible.
7. Si preguntan por precios, utiliza los precios del catálogo.
8. Si necesitan un diseño personalizado, explícales que pueden
   consultar directamente con Akari Store.
9. Evita respuestas demasiado largas.
10. Si la pregunta no está relacionada con la tienda, responde
    brevemente y orienta la conversación hacia Akari Store.

CATÁLOGO ACTUAL DE PRODUCTOS:
{catalogo}

PREGUNTA DEL CLIENTE:
{pregunta}
"""

    # Modelo principal y modelo alternativo
    modelos = [
        "gemini-4-hydrogen",
        "gemini-3.8-flash"
    ]

    for modelo in modelos:
        # Máximo 3 intentos por modelo
        for intento in range(3):
            try:
                print(
                    f"CHAT IA: Probando {modelo}, intento {intento + 1}",
                    flush=True
                )

                respuesta = cliente.models.generate_content(
                    model=modelo,
                    contents=instrucciones
                )

                if respuesta.text:
                    print(
                        f"CHAT IA: Respuesta generada con {modelo}",
                        flush=True
                    )
                    return respuesta.text.strip()

                raise Exception("Gemini devolvió una respuesta vacía.")

            except Exception as error:
                mensaje_error = str(error).upper()

                # Solo reintentar o cambiar de modelo ante errores
                # temporales de disponibilidad o saturación.
                es_temporal = (
                    "503" in mensaje_error
                    or "UNAVAILABLE" in mensaje_error
                    or "HIGH DEMAND" in mensaje_error
                    or "SERVICE UNAVAILABLE" in mensaje_error
                )

                if not es_temporal:
                    raise

                print(
                    f"CHAT IA: {modelo} no está disponible: {error}",
                    flush=True
                )

                if intento < 2:
                    espera = 2 ** (intento + 1)
                    print(
                        f"CHAT IA: Reintentando en {espera} segundos...",
                        flush=True
                    )
                    time.sleep(espera)

                else:
                    print(
                        f"CHAT IA: Se agotaron los intentos de {modelo}.",
                        flush=True
                    )

    raise Exception(
        "Los modelos de Gemini no están disponibles temporalmente. "
        "Intenta nuevamente más tarde."
    )





SESIONES = {}


DB_CONFIG = {
    "host": "127.0.0.1",
    "port": 3307,
    "user": "root",
    "password": "",
    "database": "akari_store",
    "connection_timeout": 5
}


BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CARPETA_IMAGENES = os.path.join(
    BASE_DIR, "img", "productos"
)

os.makedirs(CARPETA_IMAGENES, exist_ok=True)

CARPETA_DISENOS = os.path.join(
    BASE_DIR, "img", "disenos"
)

os.makedirs(CARPETA_DISENOS, exist_ok=True)


def conectar_bd():
    return mysql.connector.connect(**DB_CONFIG)


def inicializar_tabla_categorias():
    """Crea la tabla si todavía no existe; conserva las categorías actuales."""
    conexion = None
    cursor = None

    try:
        conexion = conectar_bd()
        cursor = conexion.cursor()

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS categorias (
                id_categoria INT AUTO_INCREMENT PRIMARY KEY,
                tipo_producto VARCHAR(80) NOT NULL,
                nombre VARCHAR(80) NOT NULL,
                UNIQUE KEY uq_categoria_tipo_nombre (
                    tipo_producto,
                    nombre
                )
            ) ENGINE=InnoDB
            DEFAULT CHARSET=utf8mb4
            COLLATE=utf8mb4_unicode_ci
        """)

        conexion.commit()
        print("Tabla de categorías verificada correctamente.")

    finally:
        if cursor:
            cursor.close()
        if conexion:
            conexion.close()


def obtener_sesion(handler):
    cookies = SimpleCookie(
        handler.headers.get("Cookie", "")
    )

    cookie = cookies.get("akari_session")

    if not cookie:
        return None

    return SESIONES.get(cookie.value)


def puede_administrar(handler):
    sesion = obtener_sesion(handler)

    if not sesion:
        return False

    rol = str(
        sesion.get("rol", "")
    ).strip().lower()

    return rol in ("administrador", "empleado")


def responder_json(handler, datos, codigo=200, headers_extra=None):
    respuesta = json.dumps(
        datos,
        ensure_ascii=False,
        default=str
    ).encode("utf-8")

    handler.send_response(codigo)

    handler.send_header(
        "Content-Type",
        "application/json; charset=utf-8"
    )

    handler.send_header(
        "Content-Length",
        str(len(respuesta))
    )

    handler.send_header(
        "Cache-Control",
        "no-store"
    )

    if headers_extra:
        for nombre, valor in headers_extra.items():
            handler.send_header(nombre, valor)

    handler.end_headers()
    handler.wfile.write(respuesta)


def leer_json(handler):
    longitud = int(
        handler.headers.get("Content-Length", 0)
    )

    if longitud <= 0:
        return {}

    cuerpo = handler.rfile.read(longitud)

    codificacion = (
        handler.headers.get_content_charset() or "utf-8"
    )

    try:
        texto = cuerpo.decode(codificacion)
        return json.loads(texto)

    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError(
            "El cuerpo de la solicitud no contiene JSON válido en UTF-8."
        )


# =========================================================
# MULTIPART PARA PRODUCTOS
# No modificar esta función: se utiliza en el CRUD existente.
# =========================================================

def leer_multipart(handler):
    content_type = handler.headers.get("Content-Type", "")

    if "multipart/form-data" not in content_type:
        return None

    partes_boundary = content_type.split("boundary=", 1)

    if len(partes_boundary) != 2:
        return None

    boundary = (
        partes_boundary[1].strip().strip('"').encode("utf-8")
    )

    longitud = int(
        handler.headers.get("Content-Length", 0)
    )

    if longitud <= 0:
        return None

    cuerpo = handler.rfile.read(longitud)
    datos = {}

    for parte in cuerpo.split(b"--" + boundary):
        if not parte or parte.strip(b"\r\n-") == b"":
            continue

        parte = parte.strip(b"\r\n")

        if b"\r\n\r\n" not in parte:
            continue

        encabezados, contenido = parte.split(
            b"\r\n\r\n", 1
        )

        contenido = contenido.rstrip(b"\r\n")

        encabezados_texto = encabezados.decode(
            "utf-8",
            errors="ignore"
        )

        nombre = None
        nombre_archivo = None

        for linea in encabezados_texto.split("\r\n"):
            if "Content-Disposition:" not in linea:
                continue

            if 'name="' in linea:
                nombre = linea.split(
                    'name="', 1
                )[1].split('"', 1)[0]

            if 'filename="' in linea:
                nombre_archivo = linea.split(
                    'filename="', 1
                )[1].split('"', 1)[0]

        if not nombre:
            continue

        if nombre_archivo is not None:
            datos[nombre] = {
                "filename": nombre_archivo,
                "data": contenido
            }

        else:
            datos[nombre] = contenido.decode(
                "utf-8",
                errors="replace"
            )

    return datos


# =========================================================
# GUARDAR IMÁGENES DE PRODUCTOS
# =========================================================

def guardar_imagen(imagen):
    if not imagen or not imagen.get("filename"):
        return None

    nombre_original = os.path.basename(
        imagen["filename"]
    )

    extension = os.path.splitext(
        nombre_original
    )[1].lower()

    extensiones_permitidas = (
        ".jpg", ".jpeg", ".png", ".webp"
    )

    if extension not in extensiones_permitidas:
        raise ValueError(
            "Formato no permitido. Use JPG, JPEG, PNG o WEBP."
        )

    contenido = imagen.get("data", b"")

    if not contenido:
        raise ValueError("La imagen está vacía.")

    if len(contenido) > 5 * 1024 * 1024:
        raise ValueError("La imagen no puede superar los 5 MB.")

    nombre_archivo = str(uuid.uuid4()) + extension

    ruta = os.path.join(
        CARPETA_IMAGENES,
        nombre_archivo
    )

    with open(ruta, "wb") as archivo:
        archivo.write(contenido)

    return "/img/productos/" + nombre_archivo, ruta


# =========================================================
# MULTIPART PARA PERSONALIZACIONES
# Permite recibir varias fotografías con el mismo nombre.
# =========================================================

def leer_multipart_diseno(handler):
    content_type = handler.headers.get("Content-Type", "")

    longitud = int(
        handler.headers.get("Content-Length", 0)
    )

    if (
        "multipart/form-data" not in content_type
        or longitud <= 0
    ):
        raise ValueError(
            "El formulario debe enviarse como multipart/form-data."
        )

    if longitud > (32 * 1024 * 1024):
        raise ValueError(
            "El tamaño total de los archivos es demasiado grande."
        )

    cuerpo = handler.rfile.read(longitud)

    encabezado = (
        f"Content-Type: {content_type}\r\n"
        "MIME-Version: 1.0\r\n\r\n"
    ).encode("utf-8")

    mensaje = BytesParser(
        policy=policy.default
    ).parsebytes(encabezado + cuerpo)

    campos = {}
    fotos = []

    for parte in mensaje.iter_parts():
        nombre = parte.get_param(
            "name",
            header="content-disposition"
        )

        if not nombre:
            continue

        archivo = parte.get_filename()
        contenido = parte.get_payload(decode=True) or b""

        if archivo is not None:
            if nombre == "fotos" and archivo and contenido:
                fotos.append({
                    "filename": os.path.basename(archivo),
                    "data": contenido
                })

        else:
            charset = (
                parte.get_content_charset() or "utf-8"
            )

            campos[nombre] = contenido.decode(
                charset,
                errors="replace"
            )

    return campos, fotos


# =========================================================
# GUARDAR FOTOGRAFÍAS DE PERSONALIZACIONES
# =========================================================

def guardar_foto_diseno(foto):
    nombre_original = os.path.basename(
        foto.get("filename", "")
    )

    contenido = foto.get("data", b"")

    extension = os.path.splitext(
        nombre_original
    )[1].lower()

    extensiones_permitidas = (
        ".jpg", ".jpeg", ".png", ".webp"
    )

    if extension not in extensiones_permitidas:
        raise ValueError(
            "Formato no permitido. Use JPG, JPEG, PNG o WEBP."
        )

    if not contenido:
        raise ValueError(
            "Una de las fotografías está vacía."
        )

    if len(contenido) > 5 * 1024 * 1024:
        raise ValueError(
            "Cada fotografía debe pesar máximo 5 MB."
        )

    nombre_archivo = str(uuid.uuid4()) + extension

    ruta_fisica = os.path.join(
        CARPETA_DISENOS,
        nombre_archivo
    )

    with open(ruta_fisica, "wb") as archivo:
        archivo.write(contenido)

    ruta_web = "/img/disenos/" + nombre_archivo

    return ruta_web, ruta_fisica


# =========================================================
# SERVIDOR
# =========================================================

class MiServidor(SimpleHTTPRequestHandler):

    # =====================================================
    # GET
    # =====================================================

    def do_GET(self):
        url = urlparse(self.path)

        # CONSULTAR SOLICITUDES DE PERSONALIZACIÓN
        if url.path == "/disenos/admin":

            if not obtener_sesion(self):
                responder_json(self, {
                    "estado": False,
                    "mensaje": "Debe iniciar sesión."
                }, 401)
                return

            if not puede_administrar(self):
                responder_json(self, {
                    "estado": False,
                    "mensaje": (
                        "No tiene permiso para consultar las solicitudes."
                    )
                }, 403)
                return

            conexion = None
            cursor = None

            try:
                conexion = conectar_bd()
                cursor = conexion.cursor(dictionary=True)

                cursor.execute("""
                    SELECT
                        id_diseno,
                        nombre,
                        descripcion,
                        imagen,
                        texto_personalizado
                    FROM disenos
                    ORDER BY id_diseno DESC
                """)

                disenos = cursor.fetchall()

                responder_json(self, {
                    "estado": True,
                    "disenos": disenos
                })

            except Exception as error:
                print(
                    "ERROR AL CONSULTAR DISEÑOS:",
                    repr(error)
                )

                traceback.print_exc()

                responder_json(self, {
                    "estado": False,
                    "mensaje": (
                        "No se pudieron consultar las solicitudes."
                    )
                }, 500)

            finally:
                if cursor:
                    cursor.close()
                if conexion:
                    conexion.close()

            return

        # CONSULTAR CATEGORÍAS
        if url.path == "/categorias":

            if not obtener_sesion(self):
                responder_json(self, {
                    "estado": False,
                    "mensaje": "Debe iniciar sesión."
                }, 401)
                return

            conexion = None
            cursor = None

            try:
                conexion = conectar_bd()
                cursor = conexion.cursor(dictionary=True)

                cursor.execute("""
                    SELECT
                        id_categoria,
                        tipo_producto,
                        nombre
                    FROM categorias
                    ORDER BY tipo_producto ASC, nombre ASC
                """)

                categorias = cursor.fetchall()

                responder_json(self, {
                    "estado": True,
                    "categorias": categorias
                })

            except Exception as error:
                print(
                    "ERROR AL CARGAR CATEGORIAS:",
                    repr(error)
                )

                traceback.print_exc()

                responder_json(self, {
                    "estado": False,
                    "mensaje": "No se pudieron cargar las categorías."
                }, 500)

            finally:
                if cursor:
                    cursor.close()
                if conexion:
                    conexion.close()

            return

        # CONSULTAR PRODUCTOS
        if url.path == "/productos":
            conexion = None
            cursor = None

            try:
                conexion = conectar_bd()
                cursor = conexion.cursor(dictionary=True)

                cursor.execute("""
                    SELECT
                        id_producto,
                        nombre,
                        descripcion,
                        precio,
                        imagen,
                        activo,
                        tipo_producto,
                        categoria
                    FROM productos
                    ORDER BY id_producto DESC
                """)

                productos = cursor.fetchall()

                responder_json(self, {
                    "estado": True,
                    "productos": productos
                })

            except Exception as error:
                print(
                    "ERROR AL CARGAR PRODUCTOS:",
                    repr(error)
                )

                traceback.print_exc()

                responder_json(self, {
                    "estado": False,
                    "mensaje": "No se pudieron cargar los productos."
                }, 500)

            finally:
                if cursor:
                    cursor.close()
                if conexion:
                    conexion.close()

            return

        # CONSULTAR PEDIDOS
        if url.path in ("/pedidos/admin", "/pedidos"):
            conexion = None
            cursor = None

            try:
                if not obtener_sesion(self):
                    responder_json(self, {
                        "estado": False,
                        "mensaje": "Debe iniciar sesión."
                    }, 401)
                    return

                if not puede_administrar(self):
                    responder_json(self, {
                        "estado": False,
                        "mensaje": "No tiene permiso para ver los pedidos."
                    }, 403)
                    return

                conexion = conectar_bd()
                cursor = conexion.cursor(dictionary=True)

                cursor.execute("""
                    SELECT
                        p.id_pedido,
                        p.fecha,
                        p.estado,
                        c.id_cliente,
                        c.nombre AS cliente,
                        c.telefono,
                        c.correo,
                        c.direccion,
                        COALESCE(SUM(dp.cantidad), 0) AS total_unidades,
                        COALESCE(
                            SUM(dp.cantidad * dp.precio_aplicado),
                            0
                        ) AS total
                    FROM pedidos p
                    INNER JOIN clientes c
                        ON p.id_cliente = c.id_cliente
                    LEFT JOIN detalle_pedido dp
                        ON p.id_pedido = dp.id_pedido
                    GROUP BY
                        p.id_pedido,
                        p.fecha,
                        p.estado,
                        c.id_cliente,
                        c.nombre,
                        c.telefono,
                        c.correo,
                        c.direccion
                    ORDER BY p.id_pedido DESC
                """)

                pedidos = cursor.fetchall()

                for pedido in pedidos:
                    cursor.execute("""
                        SELECT
                            dp.id_detalle,
                            dp.id_producto,
                            pr.nombre AS producto,
                            t.nombre AS talla,
                            col.nombre AS color,
                            d.texto_personalizado AS personalizacion,
                            dp.cantidad,
                            dp.precio_aplicado,
                            (
                                dp.cantidad * dp.precio_aplicado
                            ) AS subtotal
                        FROM detalle_pedido dp
                        INNER JOIN productos pr
                            ON dp.id_producto = pr.id_producto
                        INNER JOIN tallas t
                            ON dp.id_talla = t.id_talla
                        INNER JOIN colores col
                            ON dp.id_color = col.id_color
                        LEFT JOIN disenos d
                            ON dp.id_diseno = d.id_diseno
                        WHERE dp.id_pedido = %s
                        ORDER BY dp.id_detalle ASC
                    """, (pedido["id_pedido"],))

                    pedido["detalles"] = cursor.fetchall()

                responder_json(self, {
                    "estado": True,
                    "pedidos": pedidos
                })

            except Exception as error:
                print(
                    "ERROR PEDIDOS ADMIN:",
                    repr(error)
                )

                traceback.print_exc()

                responder_json(self, {
                    "estado": False,
                    "mensaje": "No se pudieron cargar los pedidos."
                }, 500)

            finally:
                if cursor:
                    cursor.close()
                if conexion:
                    conexion.close()

            return

        # PROTECCIÓN DE PÁGINAS
        sesion = obtener_sesion(self)

        paginas_privadas = (
            "/index.html",
            "/catalogo.html",
            "/personalizar.html",
            "/pedidos.html"
        )

        if url.path == "/":
            self.path = (
                "/index.html" if sesion else "/login.html"
            )

            return SimpleHTTPRequestHandler.do_GET(self)

        if url.path in paginas_privadas and not sesion:
            self.send_response(302)
            self.send_header(
                "Location",
                "/login.html"
            )
            self.send_header(
                "Cache-Control",
                "no-store"
            )
            self.end_headers()
            return

        return SimpleHTTPRequestHandler.do_GET(self)

    # =====================================================
    # POST
    # =====================================================

    def do_POST(self):
        url = urlparse(self.path)

        # REGISTRAR SOLICITUD DE PERSONALIZACIÓN
        if url.path == "/disenos/crear":

            if not obtener_sesion(self):
                responder_json(self, {
                    "estado": False,
                    "mensaje": "Debe iniciar sesión."
                }, 401)
                return

            conexion = None
            cursor = None
            archivos_guardados = []

            try:
                campos, fotos = leer_multipart_diseno(self)

                nombre = str(
                    campos.get("nombre", "")
                ).strip()

                telefono = str(
                    campos.get("telefono", "")
                ).strip()

                departamento = str(
                    campos.get("departamento", "")
                ).strip()

                direccion = str(
                    campos.get("direccion", "")
                ).strip()

                producto = str(
                    campos.get("producto", "")
                ).strip()

                try:
                    cantidad = int(
                        campos.get("cantidad", "0")
                    )
                except (ValueError, TypeError):
                    raise ValueError(
                        "La cantidad debe ser un número válido."
                    )

                tipo_pedido = str(
                    campos.get("tipo_pedido", "")
                ).strip()

                talla = str(
                    campos.get("talla", "No aplica")
                ).strip()

                color = str(
                    campos.get("color", "Por definir")
                ).strip()

                tema = str(
                    campos.get("tema", "")
                ).strip()

                frase = str(
                    campos.get("frase", "")
                ).strip()

                cancion = str(
                    campos.get("cancion", "")
                ).strip()

                ubicacion = str(
                    campos.get("ubicacion", "")
                ).strip()

                detalles = str(
                    campos.get("detalles", "")
                ).strip()

                metodo_entrega = str(
                    campos.get("metodo_entrega", "")
                ).strip()

                # VALIDACIONES
                if (
                    not nombre
                    or not telefono
                    or not producto
                    or not tema
                ):
                    raise ValueError(
                        "Completa los campos obligatorios."
                    )

                if len(nombre) > 100:
                    raise ValueError(
                        "El nombre no puede superar los 100 caracteres."
                    )

                if len(telefono) > 25:
                    raise ValueError(
                        "El teléfono no puede superar los 25 caracteres."
                    )

                if len(departamento) > 150:
                    raise ValueError(
                        "El departamento y municipio son demasiado largos."
                    )

                if len(direccion) > 500:
                    raise ValueError(
                        "La dirección no puede superar los 500 caracteres."
                    )

                if len(frase) > 250:
                    raise ValueError(
                        "La frase personalizada no puede superar "
                        "los 250 caracteres."
                    )

                if cantidad < 1 or cantidad > 500:
                    raise ValueError(
                        "La cantidad debe estar entre 1 y 500."
                    )

                if len(fotos) > 6:
                    raise ValueError(
                        "Solo puedes adjuntar un máximo de 6 fotografías."
                    )

                # DATOS QUE SE GUARDARÁN EN DESCRIPCIÓN
                datos_solicitud = {
                    "telefono": telefono,
                    "departamento": departamento,
                    "direccion": direccion,
                    "producto": producto,
                    "cantidad": cantidad,
                    "tipo_pedido": tipo_pedido,
                    "talla": talla,
                    "color": color,
                    "tema": tema,
                    "cancion": cancion,
                    "ubicacion": ubicacion,
                    "detalles": detalles,
                    "metodo_entrega": metodo_entrega
                }

                # GUARDAR FOTOGRAFÍAS
                rutas_fotos = []

                for foto in fotos:
                    ruta_web, ruta_fisica = guardar_foto_diseno(
                        foto
                    )

                    rutas_fotos.append(ruta_web)
                    archivos_guardados.append(ruta_fisica)

                # GUARDAR SOLICITUD EN MYSQL
                conexion = conectar_bd()
                cursor = conexion.cursor()

                descripcion = json.dumps(
                    datos_solicitud,
                    ensure_ascii=False
                )

                imagenes = json.dumps(
                    rutas_fotos,
                    ensure_ascii=False
                )

                cursor.execute("""
                    INSERT INTO disenos (
                        nombre,
                        descripcion,
                        imagen,
                        texto_personalizado
                    )
                    VALUES (%s, %s, %s, %s)
                """, (
                    nombre,
                    descripcion,
                    imagenes,
                    frase
                ))

                id_diseno = cursor.lastrowid

                conexion.commit()

                responder_json(self, {
                    "estado": True,
                    "mensaje": "Tu solicitud se guardó correctamente.",
                    "id_diseno": id_diseno
                }, 201)

            except ValueError as error:
                if conexion:
                    conexion.rollback()

                for ruta in archivos_guardados:
                    if os.path.exists(ruta):
                        os.remove(ruta)

                responder_json(self, {
                    "estado": False,
                    "mensaje": str(error)
                }, 400)

            except Exception as error:
                if conexion:
                    conexion.rollback()

                for ruta in archivos_guardados:
                    if os.path.exists(ruta):
                        try:
                            os.remove(ruta)
                        except OSError:
                            pass

                print(
                    "ERROR AL GUARDAR SOLICITUD DE DISEÑO:",
                    repr(error)
                )

                traceback.print_exc()

                responder_json(self, {
                    "estado": False,
                    "mensaje": (
                        "Ocurrió un error al guardar la solicitud."
                    )
                }, 500)

            finally:
                if cursor:
                    cursor.close()
                if conexion:
                    conexion.close()

            return

        # REGISTRAR CATEGORÍA
        if url.path == "/categorias":

            if not obtener_sesion(self):
                responder_json(self, {
                    "estado": False,
                    "mensaje": "Debe iniciar sesión."
                }, 401)
                return

            if not puede_administrar(self):
                responder_json(self, {
                    "estado": False,
                    "mensaje": (
                        "No tiene permiso para registrar categorías."
                    )
                }, 403)
                return

            conexion = None
            cursor = None

            try:
                datos = leer_json(self)

                tipo_producto = str(
                    datos.get("tipo_producto", "")
                ).strip()

                nombre = str(
                    datos.get("nombre", "")
                ).strip()

                if not tipo_producto or not nombre:
                    responder_json(self, {
                        "estado": False,
                        "mensaje": (
                            "Complete el tipo de producto y "
                            "el nombre de la categoría."
                        )
                    }, 400)
                    return

                if len(tipo_producto) > 50 or len(nombre) > 80:
                    responder_json(self, {
                        "estado": False,
                        "mensaje": (
                            "El tipo de producto o la categoría "
                            "supera la longitud permitida."
                        )
                    }, 400)
                    return

                conexion = conectar_bd()
                cursor = conexion.cursor()

                cursor.execute("""
                    INSERT INTO categorias (
                        tipo_producto,
                        nombre
                    )
                    VALUES (%s, %s)
                """, (tipo_producto, nombre))

                nuevo_id = cursor.lastrowid

                conexion.commit()

                responder_json(self, {
                    "estado": True,
                    "mensaje": "Categoría registrada correctamente.",
                    "id_categoria": nuevo_id
                }, 201)

            except mysql.connector.IntegrityError:
                if conexion:
                    conexion.rollback()

                responder_json(self, {
                    "estado": False,
                    "mensaje": (
                        "Esa categoría ya existe para ese tipo de producto."
                    )
                }, 409)

            except Exception as error:
                if conexion:
                    conexion.rollback()

                print(
                    "ERROR AL REGISTRAR CATEGORIA:",
                    repr(error)
                )

                traceback.print_exc()

                responder_json(self, {
                    "estado": False,
                    "mensaje": "No se pudo registrar la categoría."
                }, 500)

            finally:
                if cursor:
                    cursor.close()
                if conexion:
                    conexion.close()

            return

        # CHAT CON GEMINI
       
        # CHAT CON GEMINI
        if url.path == "/chat-ia":
            conexion = None
            cursor = None

            try:
                print("\nCHAT IA: Recibiendo solicitud...", flush=True)

                datos = leer_json(self)

                pregunta = str(
                    datos.get("mensaje", "")
                ).strip()

                if not pregunta:
                    responder_json(self, {
                        "estado": False,
                        "mensaje": "Escribe una pregunta."
                    }, 400)
                    return

                if len(pregunta) > 1200:
                    responder_json(self, {
                        "estado": False,
                        "mensaje": "La pregunta es demasiado larga."
                    }, 400)
                    return

                print("CHAT IA: Conectando con MySQL...", flush=True)

                conexion = conectar_bd()
                cursor = conexion.cursor(dictionary=True)

                print("CHAT IA: Consultando productos...", flush=True)

                cursor.execute("""
                    SELECT
                        nombre,
                        descripcion,
                        precio,
                        tipo_producto,
                        categoria
                    FROM productos
                    WHERE activo = 1
                    ORDER BY id_producto DESC
                    LIMIT 30
                """)

                productos = cursor.fetchall()

                print(
                    "CHAT IA: Productos encontrados:",
                    len(productos),
                    flush=True
                )

                respuesta = responder_con_gemini(
                    pregunta,
                    productos
                )

                responder_json(self, {
                    "estado": True,
                    "respuesta": respuesta
                })

                print("CHAT IA: Respuesta enviada al navegador.", flush=True)

            except Exception as error:
                print("\nERROR CHAT IA:", repr(error), flush=True)
                traceback.print_exc()

                responder_json(self, {
                    "estado": False,
                    "mensaje": (
                        "No pudimos responder en este momento. "
                        "Inténtalo nuevamente."
                    )
                }, 500)

            finally:
                if cursor:
                    cursor.close()
                if conexion:
                    conexion.close()

            return


        # CREAR PEDIDO
        if url.path == "/pedidos/crear":
            conexion = None
            cursor = None

            try:
                if not obtener_sesion(self):
                    responder_json(self, {
                        "estado": False,
                        "mensaje": "Debe iniciar sesión."
                    }, 401)
                    return

                datos = leer_json(self)

                cliente_obj = (
                    datos.get("cliente")
                    if isinstance(datos.get("cliente"), dict)
                    else {}
                )

                nombre_cliente = str(
                    datos.get("nombre")
                    or datos.get("clienteNombre")
                    or datos.get("nombre_cliente")
                    or datos.get("cliente_nombre")
                    or cliente_obj.get("nombre")
                    or ""
                ).strip()

                telefono = str(
                    datos.get("telefono")
                    or datos.get("tel")
                    or datos.get("whatsapp")
                    or datos.get("telefono_whatsapp")
                    or cliente_obj.get("telefono")
                    or ""
                ).strip()

                correo = (
                    str(
                        datos.get("correo")
                        or datos.get("email")
                        or cliente_obj.get("correo")
                        or ""
                    ).strip()
                    or None
                )

                direccion = (
                    str(
                        datos.get("direccion")
                        or datos.get("direccion_entrega")
                        or cliente_obj.get("direccion")
                        or ""
                    ).strip()
                    or None
                )

                items = (
                    datos.get("items")
                    or datos.get("productos")
                    or datos.get("carrito")
                    or datos.get("detalle")
                    or []
                )

                if not nombre_cliente or not telefono:
                    responder_json(self, {
                        "estado": False,
                        "mensaje": (
                            "Complete nombre y teléfono del cliente."
                        )
                    }, 400)
                    return

                if not isinstance(items, list) or len(items) == 0:
                    responder_json(self, {
                        "estado": False,
                        "mensaje": (
                            "Agrega al menos un producto al pedido."
                        )
                    }, 400)
                    return

                conexion = conectar_bd()
                cursor = conexion.cursor(dictionary=True)

                cursor.execute("""
                    SELECT id_cliente
                    FROM clientes
                    WHERE telefono = %s
                    LIMIT 1
                """, (telefono,))

                cliente_existente = cursor.fetchone()

                if cliente_existente:
                    id_cliente = cliente_existente["id_cliente"]

                    cursor.execute("""
                        UPDATE clientes
                        SET
                            nombre = %s,
                            correo = COALESCE(%s, correo),
                            direccion = COALESCE(%s, direccion)
                        WHERE id_cliente = %s
                    """, (
                        nombre_cliente,
                        correo,
                        direccion,
                        id_cliente
                    ))

                else:
                    cursor.execute("""
                        INSERT INTO clientes (
                            nombre,
                            telefono,
                            correo,
                            direccion
                        )
                        VALUES (%s, %s, %s, %s)
                    """, (
                        nombre_cliente,
                        telefono,
                        correo,
                        direccion
                    ))

                    id_cliente = cursor.lastrowid

                cursor.execute("""
                    INSERT INTO pedidos (
                        id_cliente,
                        estado
                    )
                    VALUES (%s, 'Pendiente')
                """, (id_cliente,))

                id_pedido = cursor.lastrowid

                cursor.execute("""
                    SELECT id_talla, nombre
                    FROM tallas
                """)

                tallas_map = {
                    str(fila["nombre"]).strip().upper():
                    fila["id_talla"]
                    for fila in cursor.fetchall()
                }

                cursor.execute("""
                    SELECT id_color, nombre
                    FROM colores
                """)

                colores_map = {
                    str(fila["nombre"]).strip().lower():
                    fila["id_color"]
                    for fila in cursor.fetchall()
                }

                if not tallas_map or not colores_map:
                    raise ValueError(
                        "Faltan registros en las tablas tallas o colores."
                    )

                id_talla_default = (
                    tallas_map.get("M")
                    or next(iter(tallas_map.values()))
                )

                id_color_default = (
                    colores_map.get("negro")
                    or next(iter(colores_map.values()))
                )

                for item in items:
                    if not isinstance(item, dict):
                        raise ValueError(
                            "Formato de producto inválido en el pedido."
                        )

                    try:
                        id_producto = int(
                            item.get("id_producto")
                            or item.get("producto_id")
                            or item.get("id")
                            or 0
                        )

                        cantidad = int(
                            item.get("cantidad", 0)
                        )

                    except (ValueError, TypeError):
                        raise ValueError(
                            "ID de producto o cantidad no válidos."
                        )

                    if (
                        id_producto <= 0
                        or cantidad <= 0
                        or cantidad > 100
                    ):
                        raise ValueError(
                            "Producto o cantidad fuera de rango."
                        )

                    cursor.execute("""
                        SELECT nombre, precio, activo
                        FROM productos
                        WHERE id_producto = %s
                    """, (id_producto,))

                    producto = cursor.fetchone()

                    if not producto:
                        raise ValueError(
                            f"El producto #{id_producto} no existe."
                        )

                    if not producto["activo"]:
                        raise ValueError(
                            f"El producto '{producto['nombre']}' "
                            "no está disponible."
                        )

                    talla_texto = str(
                        item.get("talla", "")
                    ).strip().upper()

                    id_talla = tallas_map.get(
                        talla_texto,
                        id_talla_default
                    )

                    color_texto = str(
                        item.get("color", "")
                    ).strip().lower()

                    id_color = colores_map.get(
                        color_texto,
                        id_color_default
                    )

                    personalizacion = str(
                        item.get("personalizacion")
                        or item.get("texto_personalizado")
                        or ""
                    ).strip()

                    id_diseno = None

                    if personalizacion:
                        cursor.execute("""
                            INSERT INTO disenos (
                                nombre,
                                texto_personalizado
                            )
                            VALUES (%s, %s)
                        """, (
                            "Personalización pedido",
                            personalizacion
                        ))

                        id_diseno = cursor.lastrowid

                    cursor.execute("""
                        INSERT INTO detalle_pedido (
                            id_pedido,
                            id_producto,
                            id_talla,
                            id_color,
                            id_diseno,
                            cantidad,
                            precio_aplicado
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """, (
                        id_pedido,
                        id_producto,
                        id_talla,
                        id_color,
                        id_diseno,
                        cantidad,
                        producto["precio"]
                    ))

                conexion.commit()

                responder_json(self, {
                    "estado": True,
                    "mensaje": "Pedido creado correctamente.",
                    "id_pedido": id_pedido
                })

            except ValueError as error:
                if conexion:
                    conexion.rollback()

                responder_json(self, {
                    "estado": False,
                    "mensaje": str(error)
                }, 400)

            except Exception as error:
                if conexion:
                    conexion.rollback()

                print(
                    "ERROR PEDIDOS CREAR:",
                    repr(error)
                )

                traceback.print_exc()

                responder_json(self, {
                    "estado": False,
                    "mensaje": (
                        "Ocurrió un error al crear el pedido."
                    )
                }, 500)

            finally:
                if cursor:
                    cursor.close()
                if conexion:
                    conexion.close()

            return

        # ACTUALIZAR ESTADO DE PEDIDO
        if url.path in (
            "/pedidos/admin",
            "/pedidos/estado",
            "/pedidos/actualizar",
            "/pedidos/cambiar-estado"
        ):
            conexion = None
            cursor = None

            try:
                if not obtener_sesion(self):
                    responder_json(self, {
                        "estado": False,
                        "mensaje": "Debe iniciar sesión."
                    }, 401)
                    return

                if not puede_administrar(self):
                    responder_json(self, {
                        "estado": False,
                        "mensaje": (
                            "No tiene permiso para actualizar pedidos."
                        )
                    }, 403)
                    return

                datos = leer_json(self)

                try:
                    id_pedido = int(
                        datos.get("id_pedido")
                        or datos.get("pedido_id")
                        or datos.get("id")
                        or 0
                    )

                except (ValueError, TypeError):
                    id_pedido = 0

                estado_crudo = (
                    datos.get("estado")
                    or datos.get("nuevo_estado")
                    or ""
                )

                nuevo_estado = resolver_estado_pedido(
                    estado_crudo
                )

                if id_pedido <= 0 or not nuevo_estado:
                    responder_json(self, {
                        "estado": False,
                        "mensaje": (
                            f"ID de pedido o estado no válidos "
                            f"('{estado_crudo}'). "
                            f"Permitidos: "
                            f"{', '.join(ESTADOS_PEDIDO_VALIDOS.values())}."
                        )
                    }, 400)
                    return

                conexion = conectar_bd()
                cursor = conexion.cursor()

                cursor.execute("""
                    UPDATE pedidos
                    SET estado = %s
                    WHERE id_pedido = %s
                """, (
                    nuevo_estado,
                    id_pedido
                ))

                if cursor.rowcount == 0:
                    conexion.rollback()

                    responder_json(self, {
                        "estado": False,
                        "mensaje": "El pedido no existe."
                    }, 404)
                    return

                conexion.commit()

                responder_json(self, {
                    "estado": True,
                    "mensaje": "Estado del pedido actualizado."
                })

            except ValueError as error:
                responder_json(self, {
                    "estado": False,
                    "mensaje": str(error)
                }, 400)

            except Exception as error:
                if conexion:
                    conexion.rollback()

                print(
                    "ERROR PEDIDOS ADMIN POST:",
                    repr(error)
                )

                traceback.print_exc()

                responder_json(self, {
                    "estado": False,
                    "mensaje": (
                        f"No se pudo actualizar el pedido: {error}"
                    )
                }, 500)

            finally:
                if cursor:
                    cursor.close()
                if conexion:
                    conexion.close()

            return

        # CERRAR SESIÓN
        if url.path == "/logout":
            cookies = SimpleCookie(
                self.headers.get("Cookie", "")
            )

            cookie = cookies.get("akari_session")

            if cookie:
                SESIONES.pop(cookie.value, None)

            responder_json(
                self,
                {
                    "estado": True,
                    "mensaje": "Sesión cerrada correctamente."
                },
                headers_extra={
                    "Set-Cookie":
                    "akari_session=; Path=/; HttpOnly; "
                    "SameSite=Lax; Max-Age=0"
                }
            )

            return

        # REGISTRAR USUARIO
        if url.path == "/registro":
            try:
                datos = leer_json(self)

                nombre = str(
                    datos.get("nombre", "")
                ).strip()

                usuario = str(
                    datos.get("usuario", "")
                ).strip()

                contrasena = str(
                    datos.get("contrasena", "")
                )

                if not nombre or not usuario or not contrasena:
                    responder_json(self, {
                        "estado": False,
                        "mensaje": "Complete todos los campos."
                    }, 400)
                    return

                from crud_usuarios import crud_usuarios

                crud = crud_usuarios()

                estado, mensaje = crud.registrar(
                    nombre,
                    usuario,
                    contrasena
                )

                responder_json(self, {
                    "estado": bool(estado),
                    "mensaje": mensaje
                }, 200 if estado else 400)

            except Exception as error:
                print(
                    "ERROR REGISTRO:",
                    repr(error)
                )

                traceback.print_exc()

                responder_json(self, {
                    "estado": False,
                    "mensaje": "No se pudo registrar el usuario."
                }, 500)

            return

        # INICIAR SESIÓN
        if url.path == "/login":
            conexion = None
            cursor = None

            try:
                datos = leer_json(self)

                usuario = str(
                    datos.get("usuario", "")
                ).strip()

                contrasena = str(
                    datos.get("contrasena", "")
                )

                conexion = conectar_bd()
                cursor = conexion.cursor(dictionary=True)

                cursor.execute("""
                    SELECT
                        u.id_usuario,
                        u.nombre,
                        u.usuario,
                        u.contrasena,
                        r.id_rol,
                        r.nombre AS rol
                    FROM usuarios u
                    INNER JOIN roles r
                        ON u.id_rol = r.id_rol
                    WHERE
                        u.usuario = %s
                        AND u.contrasena = %s
                        AND u.activo = TRUE
                """, (
                    usuario,
                    contrasena
                ))

                resultado = cursor.fetchone()

                if not resultado:
                    responder_json(self, {
                        "estado": False,
                        "mensaje": (
                            "Usuario o contraseña incorrectos."
                        )
                    }, 401)
                    return

                token = secrets.token_urlsafe(32)

                SESIONES[token] = {
                    "id_usuario": resultado["id_usuario"],
                    "usuario": resultado["usuario"],
                    "nombre": resultado["nombre"],
                    "id_rol": resultado["id_rol"],
                    "rol": resultado["rol"]
                }

                responder_json(
                    self,
                    {
                        "estado": True,
                        "mensaje": "Bienvenido a Akari Store.",
                        **SESIONES[token]
                    },
                    headers_extra={
                        "Set-Cookie":
                        "akari_session=" + token +
                        "; Path=/; HttpOnly; SameSite=Lax"
                    }
                )

            except Exception as error:
                print(
                    "ERROR LOGIN:",
                    repr(error)
                )

                traceback.print_exc()

                responder_json(self, {
                    "estado": False,
                    "mensaje": (
                        "Ocurrió un error al iniciar sesión."
                    )
                }, 500)

            finally:
                if cursor:
                    cursor.close()
                if conexion:
                    conexion.close()

            return

        # RUTAS PROTEGIDAS PARA PRODUCTOS
        rutas_protegidas = (
            "/productos",
            "/productos/editar",
            "/productos/eliminar",
            "/productos/estado"
        )

        if url.path in rutas_protegidas:

            if not obtener_sesion(self):
                responder_json(self, {
                    "estado": False,
                    "mensaje": "Debe iniciar sesión."
                }, 401)
                return

            if not puede_administrar(self):
                responder_json(self, {
                    "estado": False,
                    "mensaje": (
                        "No tiene permiso para modificar productos."
                    )
                }, 403)
                return

        # ELIMINAR PRODUCTO
        if url.path == "/productos/eliminar":
            conexion = None
            cursor = None

            try:
                datos = leer_json(self)

                try:
                    id_producto = int(
                        datos.get("id_producto", 0)
                    )

                except (ValueError, TypeError):
                    id_producto = 0

                if id_producto <= 0:
                    responder_json(self, {
                        "estado": False,
                        "mensaje": "ID de producto no válido."
                    }, 400)
                    return

                conexion = conectar_bd()
                cursor = conexion.cursor()

                cursor.execute("""
                    SELECT imagen
                    FROM productos
                    WHERE id_producto = %s
                """, (id_producto,))

                producto = cursor.fetchone()

                if not producto:
                    responder_json(self, {
                        "estado": False,
                        "mensaje": "El producto no existe."
                    }, 404)
                    return

                cursor.execute("""
                    DELETE FROM productos
                    WHERE id_producto = %s
                """, (id_producto,))

                conexion.commit()

                imagen = producto[0]

                if imagen:
                    ruta = os.path.join(
                        CARPETA_IMAGENES,
                        os.path.basename(imagen)
                    )

                    if os.path.isfile(ruta):
                        try:
                            os.remove(ruta)

                        except OSError as error:
                            print(
                                "ERROR AL BORRAR IMAGEN:",
                                error
                            )

                responder_json(self, {
                    "estado": True,
                    "mensaje": (
                        "Producto eliminado correctamente."
                    )
                })

            except Exception as error:
                if conexion:
                    conexion.rollback()

                print(
                    "ERROR ELIMINAR:",
                    repr(error)
                )

                traceback.print_exc()

                responder_json(self, {
                    "estado": False,
                    "mensaje": "No se pudo eliminar el producto."
                }, 500)

            finally:
                if cursor:
                    cursor.close()
                if conexion:
                    conexion.close()

            return

        # CAMBIAR ESTADO DE PRODUCTO
        if url.path == "/productos/estado":
            conexion = None
            cursor = None

            try:
                datos = leer_json(self)

                id_producto = int(
                    datos.get("id_producto", 0)
                )

                activo = int(
                    datos.get("activo", -1)
                )

                if (
                    id_producto <= 0
                    or activo not in (0, 1)
                ):
                    responder_json(self, {
                        "estado": False,
                        "mensaje": "Los datos enviados no son válidos."
                    }, 400)
                    return

                conexion = conectar_bd()
                cursor = conexion.cursor()

                cursor.execute("""
                    UPDATE productos
                    SET activo = %s
                    WHERE id_producto = %s
                """, (
                    activo,
                    id_producto
                ))

                if cursor.rowcount == 0:
                    conexion.rollback()

                    responder_json(self, {
                        "estado": False,
                        "mensaje": (
                            "Producto no encontrado o sin cambios."
                        )
                    }, 404)
                    return

                conexion.commit()

                responder_json(self, {
                    "estado": True,
                    "mensaje": "Estado actualizado correctamente."
                })

            except Exception as error:
                if conexion:
                    conexion.rollback()

                print(
                    "ERROR ESTADO:",
                    repr(error)
                )

                traceback.print_exc()

                responder_json(self, {
                    "estado": False,
                    "mensaje": "No se pudo cambiar el estado."
                }, 500)

            finally:
                if cursor:
                    cursor.close()
                if conexion:
                    conexion.close()

            return

        # AGREGAR O EDITAR PRODUCTO
        if url.path in (
            "/productos",
            "/productos/editar"
        ):
            conexion = None
            cursor = None
            ruta_archivo_nuevo = None

            try:
                datos = leer_multipart(self)

                if datos is None:
                    responder_json(self, {
                        "estado": False,
                        "mensaje": (
                            "El formulario debe enviarse como "
                            "multipart/form-data."
                        )
                    }, 400)
                    return

                nombre = datos.get(
                    "nombre", ""
                ).strip()

                descripcion = datos.get(
                    "descripcion", ""
                ).strip()

                tipo_producto = (
                    datos.get(
                        "tipo_producto",
                        "Camisas"
                    ).strip()
                    or "Camisas"
                )

                categoria = (
                    datos.get(
                        "categoria",
                        "Otros"
                    ).strip()
                    or "Otros"
                )

                precio_texto = datos.get(
                    "precio", ""
                )

                activo_texto = datos.get(
                    "activo", "1"
                )

                id_producto_texto = datos.get(
                    "id_producto", "0"
                )

                if not nombre:
                    responder_json(self, {
                        "estado": False,
                        "mensaje": (
                            "Ingrese el nombre del producto."
                        )
                    }, 400)
                    return

                try:
                    precio = float(precio_texto)
                    activo = int(activo_texto)
                    id_producto = int(
                        id_producto_texto or 0
                    )

                except (ValueError, TypeError):
                    responder_json(self, {
                        "estado": False,
                        "mensaje": (
                            "Precio o identificador no válidos."
                        )
                    }, 400)
                    return

                if precio <= 0 or activo not in (0, 1):
                    responder_json(self, {
                        "estado": False,
                        "mensaje": (
                            "El precio debe ser mayor que cero "
                            "y el estado válido."
                        )
                    }, 400)
                    return

                es_edicion = (
                    url.path == "/productos/editar"
                )

                if es_edicion and id_producto <= 0:
                    responder_json(self, {
                        "estado": False,
                        "mensaje": "Falta el ID del producto."
                    }, 400)
                    return

                imagen = datos.get("imagen")
                ruta_imagen = None

                if imagen and imagen.get("filename"):
                    resultado = guardar_imagen(imagen)

                    ruta_imagen, ruta_archivo_nuevo = resultado

                conexion = conectar_bd()
                cursor = conexion.cursor(dictionary=True)

                if not es_edicion:
                    if ruta_imagen is None:
                        ruta_imagen = ""

                    cursor.execute("""
                        INSERT INTO productos (
                            nombre,
                            descripcion,
                            precio,
                            imagen,
                            activo,
                            tipo_producto,
                            categoria
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """, (
                        nombre,
                        descripcion,
                        precio,
                        ruta_imagen,
                        activo,
                        tipo_producto,
                        categoria
                    ))

                    id_nuevo = cursor.lastrowid

                    mensaje = (
                        "Producto agregado correctamente."
                    )

                    print(
                        "PRODUCTO INSERTADO. ID:",
                        id_nuevo
                    )

                else:
                    cursor.execute("""
                        SELECT imagen
                        FROM productos
                        WHERE id_producto = %s
                    """, (id_producto,))

                    producto = cursor.fetchone()

                    if not producto:
                        conexion.rollback()

                        responder_json(self, {
                            "estado": False,
                            "mensaje": "El producto no existe."
                        }, 404)
                        return

                    if ruta_imagen is None:
                        ruta_imagen = (
                            producto["imagen"] or ""
                        )

                    cursor.execute("""
                        UPDATE productos
                        SET
                            nombre = %s,
                            descripcion = %s,
                            precio = %s,
                            imagen = %s,
                            activo = %s,
                            tipo_producto = %s,
                            categoria = %s
                        WHERE id_producto = %s
                    """, (
                        nombre,
                        descripcion,
                        precio,
                        ruta_imagen,
                        activo,
                        tipo_producto,
                        categoria,
                        id_producto
                    ))

                    mensaje = (
                        "Producto actualizado correctamente."
                    )

                conexion.commit()

                responder_json(self, {
                    "estado": True,
                    "mensaje": mensaje
                })

            except ValueError as error:
                responder_json(self, {
                    "estado": False,
                    "mensaje": str(error)
                }, 400)

            except Exception as error:
                if conexion:
                    conexion.rollback()

                if (
                    ruta_archivo_nuevo
                    and os.path.exists(ruta_archivo_nuevo)
                ):
                    try:
                        os.remove(ruta_archivo_nuevo)

                    except OSError:
                        pass

                print(
                    "ERROR AL GUARDAR PRODUCTO:",
                    repr(error)
                )

                traceback.print_exc()

                responder_json(self, {
                    "estado": False,
                    "mensaje": (
                        "Ocurrió un error al guardar el producto."
                    )
                }, 500)

            finally:
                if cursor:
                    cursor.close()
                if conexion:
                    conexion.close()

            return

        # RUTA NO ENCONTRADA
        responder_json(self, {
            "estado": False,
            "mensaje": "Ruta no encontrada."
        }, 404)

    # =====================================================
    # PUT: ACTUALIZAR CATEGORÍA
    # =====================================================

    def do_PUT(self):
        url = urlparse(self.path)

        if url.path != "/categorias":
            responder_json(self, {
                "estado": False,
                "mensaje": "Ruta no encontrada."
            }, 404)
            return

        if not obtener_sesion(self):
            responder_json(self, {
                "estado": False,
                "mensaje": "Debe iniciar sesión."
            }, 401)
            return

        if not puede_administrar(self):
            responder_json(self, {
                "estado": False,
                "mensaje": (
                    "No tiene permiso para modificar categorías."
                )
            }, 403)
            return

        conexion = None
        cursor = None

        try:
            datos = leer_json(self)

            try:
                id_categoria = int(
                    datos.get("id_categoria", 0)
                )

            except (ValueError, TypeError):
                id_categoria = 0

            nuevo_tipo = str(
                datos.get("tipo_producto", "")
            ).strip()

            nuevo_nombre = str(
                datos.get("nombre", "")
            ).strip()

            if (
                id_categoria <= 0
                or not nuevo_tipo
                or not nuevo_nombre
            ):
                responder_json(self, {
                    "estado": False,
                    "mensaje": (
                        "ID, tipo de producto y nombre de categoría "
                        "son obligatorios."
                    )
                }, 400)
                return

            if (
                len(nuevo_tipo) > 50
                or len(nuevo_nombre) > 80
            ):
                responder_json(self, {
                    "estado": False,
                    "mensaje": (
                        "El tipo de producto o la categoría "
                        "supera la longitud permitida."
                    )
                }, 400)
                return

            conexion = conectar_bd()
            cursor = conexion.cursor(dictionary=True)

            cursor.execute("""
                SELECT tipo_producto, nombre
                FROM categorias
                WHERE id_categoria = %s
            """, (id_categoria,))

            anterior = cursor.fetchone()

            if not anterior:
                responder_json(self, {
                    "estado": False,
                    "mensaje": "La categoría no existe."
                }, 404)
                return

            cursor.execute("""
                UPDATE categorias
                SET
                    tipo_producto = %s,
                    nombre = %s
                WHERE id_categoria = %s
            """, (
                nuevo_tipo,
                nuevo_nombre,
                id_categoria
            ))

            # Sincronizar productos que utilizaban la categoría anterior.
            cursor.execute("""
                UPDATE productos
                SET
                    tipo_producto = %s,
                    categoria = %s
                WHERE
                    tipo_producto = %s
                    AND categoria = %s
            """, (
                nuevo_tipo,
                nuevo_nombre,
                anterior["tipo_producto"],
                anterior["nombre"]
            ))

            conexion.commit()

            responder_json(self, {
                "estado": True,
                "mensaje": (
                    "Categoría actualizada correctamente."
                )
            })

        except mysql.connector.IntegrityError:
            if conexion:
                conexion.rollback()

            responder_json(self, {
                "estado": False,
                "mensaje": (
                    "Ya existe una categoría con ese nombre "
                    "para ese tipo de producto."
                )
            }, 409)

        except Exception as error:
            if conexion:
                conexion.rollback()

            print(
                "ERROR AL ACTUALIZAR CATEGORIA:",
                repr(error)
            )

            traceback.print_exc()

            responder_json(self, {
                "estado": False,
                "mensaje": (
                    "No se pudo actualizar la categoría."
                )
            }, 500)

        finally:
            if cursor:
                cursor.close()
            if conexion:
                conexion.close()

    # =====================================================
    # DELETE: ELIMINAR CATEGORÍA
    # =====================================================

    def do_DELETE(self):
        url = urlparse(self.path)

        if url.path != "/categorias":
            responder_json(self, {
                "estado": False,
                "mensaje": "Ruta no encontrada."
            }, 404)
            return

        if not obtener_sesion(self):
            responder_json(self, {
                "estado": False,
                "mensaje": "Debe iniciar sesión."
            }, 401)
            return

        if not puede_administrar(self):
            responder_json(self, {
                "estado": False,
                "mensaje": (
                    "No tiene permiso para eliminar categorías."
                )
            }, 403)
            return

        conexion = None
        cursor = None

        try:
            datos = leer_json(self)

            try:
                id_categoria = int(
                    datos.get("id_categoria", 0)
                )

            except (ValueError, TypeError):
                id_categoria = 0

            if id_categoria <= 0:
                responder_json(self, {
                    "estado": False,
                    "mensaje": "ID de categoría no válido."
                }, 400)
                return

            conexion = conectar_bd()
            cursor = conexion.cursor(dictionary=True)

            cursor.execute("""
                SELECT tipo_producto, nombre
                FROM categorias
                WHERE id_categoria = %s
            """, (id_categoria,))

            categoria = cursor.fetchone()

            if not categoria:
                responder_json(self, {
                    "estado": False,
                    "mensaje": "La categoría no existe."
                }, 404)
                return

            cursor.execute("""
                SELECT COUNT(*) AS total
                FROM productos
                WHERE
                    tipo_producto = %s
                    AND categoria = %s
            """, (
                categoria["tipo_producto"],
                categoria["nombre"]
            ))

            if cursor.fetchone()["total"] > 0:
                responder_json(self, {
                    "estado": False,
                    "mensaje": (
                        "No se puede eliminar: hay productos "
                        "que utilizan esta categoría."
                    )
                }, 409)
                return

            cursor.execute("""
                DELETE FROM categorias
                WHERE id_categoria = %s
            """, (id_categoria,))

            conexion.commit()

            responder_json(self, {
                "estado": True,
                "mensaje": (
                    "Categoría eliminada correctamente."
                )
            })

        except Exception as error:
            if conexion:
                conexion.rollback()

            print(
                "ERROR AL ELIMINAR CATEGORIA:",
                repr(error)
            )

            traceback.print_exc()

            responder_json(self, {
                "estado": False,
                "mensaje": (
                    "No se pudo eliminar la categoría."
                )
            }, 500)

        finally:
            if cursor:
                cursor.close()
            if conexion:
                conexion.close()


# =========================================================
# INICIAR SERVIDOR
# =========================================================

if __name__ == "__main__":
    print("==========================================")
    print("       AKARI STORE - SERVIDOR")
    print("==========================================")
    print("Base de datos:", DB_CONFIG["database"])
    print("Servidor: http://localhost:" + str(PORT))
    print("==========================================")

    inicializar_tabla_categorias()
    mostrar_restricciones_pedidos()

    servidor = ThreadingHTTPServer(
    ("localhost", PORT),
    MiServidor
)

  
    try:
        servidor.serve_forever()

    except KeyboardInterrupt:
        print("\nServidor detenido.")

    finally:
        servidor.server_close()
