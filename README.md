# DJI Air 3S & RC 2 Flight Manager

Aplicación web local + sincronizador USB/MTP en Python para recopilar telemetría de vuelo directamente desde un **DJI Air 3S** y su control **DJI RC 2**, consultar el **índice geomagnético KP (0–9)**, registrar y notificar **novedades detectadas con imágenes aéreas adjuntas**, y generar **informes técnicos en PDF, HTML, GeoJSON y CSV**.

---

## Características principales

- **Extracción directa desde DJI RC 2 y DJI Air 3S**:
  - Lectura de logs nativos **`FlightRecord_*.txt`** del **DJI RC 2** (versiones v1 a v14, incluyendo cifrado AES-256-CBC de Air 3S mediante `pydjirecord` y caché local de keychains).
  - Lectura de subtítulos de telemetría **`.SRT`** generados por el **DJI Air 3S** y exportaciones **`.CSV`** (AirData, PhantomHelp, etc.).
  - Sincronización por **USB / MTP** (Windows, macOS y Linux con `libmtp`) para detectar automáticamente la carpeta `Android/data/dji.go.v5/files/FlightRecord` del RC 2 y `DCIM/` del Air 3S / microSD.
- **Telemetría completa recopilada**:
  - Altura máxima y promedio (relativa y absoluta).
  - Distancia total recorrida y distancia máxima al punto de despegue.
  - Velocidad máxima y promedio (m/s y km/h) y velocidad vertical.
  - Hora de inicio, hora de finalización y tiempo total de vuelo.
  - Nivel de batería al iniciar y al finalizar el vuelo (%), consumo y voltaje mínimo.
  - **Tipo de vuelo** clasificado automáticamente a partir de la trayectoria GPS (**Lineal**, **Orbital**, **Grilla/Mapeo** o **Estacionario**) con edición manual.
  - Coordenadas geográficas de despegue, aterrizaje y trayectoria completa en mapa interactivo (Leaflet).
  - **Índice KP (0 al 9)** obtenido automáticamente para la fecha y hora exacta del vuelo desde **NOAA SWPC** y **GFZ Potsdam** (con estado geomagnético G0–G5 y edición manual offline).
  - Cantidad de satélites GNSS (mínimo, promedio y máximo).
- **Novedades detectadas, imágenes aéreas y notificaciones**:
  - Detección automática de alertas técnicas (batería final baja, pocos satélites, índice KP ≥ 5, altura > 120 m, avisos DJI Fly).
  - Registro de novedades operativas con coordenadas GPS (clic en el mapa o extraídas automáticamente de EXIF / DJI XMP de las fotos del Air 3S) e **imágenes aéreas adjuntas**.
  - Envío automático de notificaciones por **Panel en la app**, **Webhook** (Discord, Slack, n8n, Make o URL propia), **Telegram Bot** (con foto adjunta) y **Correo electrónico SMTP** (HTML + imágenes aéreas adjuntas).
- **Generación de informes y exportación**:
  - **Informe técnico PDF** listo para entregar (ficha de telemetría, índice KP, trayectoria vectorial, tabla de novedades y galería de imágenes aéreas con GPS).
  - **Informe HTML interactivo imprimible** con mapa Leaflet y gráficos Chart.js.
  - Exportación a **GeoJSON** (compatible con QGIS / Google Earth) y **CSV**.

---

## Instalación rápida

Requiere **Python 3.10 o superior**.

```bash
git clone https://github.com/terrenosensalta/dji-air3s-flight-manager.git
cd dji-air3s-flight-manager

python3 -m venv .venv
source .venv/bin/activate        # En Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env
```

### (Opcional) Cargar vuelos de demostración

Para probar la interfaz, mapas, novedades e informes PDF sin conectar el dron todavía:

```bash
python scripts/seed_demo_flights.py
```

### Iniciar la aplicación

```bash
python run.py
```

Luego abrí en tu navegador: **http://127.0.0.1:8000**

---

## Cómo obtener los datos directamente desde el DJI RC 2 y el Air 3S

### 1. Desde el control DJI RC 2 (Logs `FlightRecord_*.txt`)
1. Encendé el **DJI RC 2** y conectalo a la computadora con un cable **USB-C de datos**.
2. En la pantalla del RC 2 elegí **Transferencia de archivos (MTP)**.
3. Los registros de vuelo están en:
   ```
   Almacenamiento interno compartido/Android/data/dji.go.v5/files/FlightRecord/
   ```
4. En la app hacé clic en **Sincronizar RC 2 / Air 3S (USB)** para detectarlo automáticamente (en Linux, si el gestor de archivos no monta el RC 2 `2ca3:1021`, instalá `sudo apt-get install mtp-tools` y la app usará `libmtp` directamente).

### 2. Clave gratuita de DJI Developer (para descifrar logs v13/v14 del Air 3S)
Los logs `.txt` del DJI Air 3S (formato v13/v14) cifran los registros cuadro a cuadro con AES-256-CBC (el encabezado se lee sin clave, pero batería, satélites y trayectoria completa requieren la clave gratuita de DJI):
1. Ingresá a [DJI Developer](https://developer.dji.com/) e iniciá sesión.
2. Creá una aplicación (**CREATE APP** → App Type: **Open API**) y activala desde el correo de confirmación.
3. Copiá el **SDK Key** y pegalo en `DJI_API_KEY=` dentro de tu archivo `.env`.
4. La app guarda en caché el keychain de cada vuelo en `data/keychains/` para futuras lecturas sin conexión.

### 3. Desde el DJI Air 3S o tarjeta microSD (Imágenes aéreas y `.SRT`)
1. Conectá el **DJI Air 3S** por USB-C o insertá su microSD en la computadora.
2. Las imágenes aéreas (`DJI_*.JPG`) con telemetría EXIF + DJI XMP (GPS, altura relativa/absoluta, ángulo del gimbal) y los archivos de subtítulos `.SRT` se encuentran en:
   ```
   DCIM/DJI_001/
   ```

---

## Configuración de notificaciones (`.env`)

Editá `.env` según los canales que quieras activar al detectar novedades:

- **Webhook (Discord / Slack / n8n / Make / API propia)**: completá `WEBHOOK_URL`.
- **Telegram directo (envía la foto aérea junto con el aviso)**: completá `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID`.
- **Correo electrónico (SMTP con imágenes adjuntas)**: completá `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` y `SMTP_TO`.

---

## Estructura del proyecto

```text
dji-air3s-flight-manager/
├── app/
│   ├── main.py                     # API FastAPI y rutas de reportes
│   ├── config.py                   # Configuración desde .env
│   ├── database.py                 # Motor SQLite (SQLAlchemy)
│   ├── models.py                   # Modelos: Flight, Finding, AerialImage, NotificationLog
│   ├── schemas.py                  # Validación Pydantic
│   ├── services/
│   │   ├── telemetry_parser.py     # Parsers DJI .txt (v1-v14), .SRT, .CSV y EXIF/XMP
│   │   ├── device_sync.py          # Detección y sincronización USB/MTP (RC 2 y Air 3S)
│   │   ├── flight_classifier.py    # Clasificación automática Lineal / Orbital / Grilla
│   │   ├── kp_service.py           # Consulta de Índice KP (0-9) en NOAA SWPC y GFZ
│   │   ├── notifier.py             # Alertas In-App, Webhook, Telegram y Email SMTP
│   │   └── report_generator.py     # Generador de informes PDF, GeoJSON y CSV
│   ├── static/                     # Interfaz web (HTML/CSS/JS + Leaflet + Chart.js)
│   └── templates/report.html       # Plantilla de informe HTML imprimible
├── scripts/seed_demo_flights.py    # Generador de vuelos de demostración
├── tests/test_app.py               # Pruebas automatizadas (pytest)
├── requirements.txt
├── .env.example
└── run.py
```

---

## Ejecutar pruebas

```bash
pytest -v
```
