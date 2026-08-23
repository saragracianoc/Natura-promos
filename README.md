# natura-promos

Automatiza la generación de imágenes de producto para estados de WhatsApp a partir de las promociones activas en mi tienda online de Natura ([www.natura.com.co/consultoria/saragraciano](https://www.natura.com.co/consultoria/saragraciano)).

Reemplaza el proceso manual de tomar pantallazo por pantallazo: el scraper extrae los productos en promoción, y por cada uno se genera una imagen lista para postear (1080×1920 px) con precio original tachado, precio con descuento, porcentaje de descuento y datos de la tienda.

## Requisitos

- Python 3.10+
- Google Drive de escritorio instalado y sincronizando (las imágenes se guardan ahí, ver [Salida](#salida))

## Instalación

```powershell
.\setup.ps1
```

Esto instala las dependencias de `requirements.txt` y el navegador Chromium que usa Playwright.

## Uso

El flujo normal son dos pasos: primero scrapear, revisar el CSV a mano si hace falta, y después generar las imágenes.

```powershell
# 1. Scrapea la tienda y guarda productos_promo.csv
python main.py

# 2. Genera una sesión rotada de imágenes (20 productos al azar por defecto)
python main.py --generar
```

Otras variantes:

```powershell
# Elegir otra cantidad de productos para la sesión (en vez de 20)
python main.py --cantidad 12

# Generar TODO el catálogo del CSV de una vez, sin rotación
# (no consume el ciclo de rotación — útil para revisar todo el catálogo)
python main.py --todos

# Todo en una sola corrida: scraper + sesión rotada, sin pausa para editar el CSV
python main.py --todo
```

`--cantidad` y `--todos` no necesitan `--generar` adelante — ya lo implican.

## Rotación de productos

Cada sesión (`--generar` / `--cantidad`) elige productos al azar entre los que **no** se hayan usado todavía en el ciclo actual. El registro de qué ya se usó vive en `historial.json`, en la raíz del proyecto.

Cuando ya se generaron todos los productos del CSV, el ciclo se reinicia solo en la siguiente corrida — no hay que hacer nada manual. `--todos` es la excepción: genera todo el catálogo pero no cuenta como sesión ni toca el historial.

## Filtros automáticos

Antes de guardar el CSV, `scraper.py` descarta productos cuyo nombre contenga alguna de estas palabras (no distingue mayúsculas): `labial`, `corrector`, `polvo compacto`, `pulsera`, `shampoo infantil`, `antiseñales`, `base`, `repuesto`, `pestañina`, `lápiz`.

`repuesto` es un caso especial: solo excluye si el nombre **empieza** con esa palabra, para no descartar kits/combos que simplemente mencionan un repuesto como parte del contenido (ej. *"Kit Hidratante Corporal con Repuesto..."*).

La lista se edita directamente en `scraper.py` (constante `EXCLUIR_PALABRAS_CLAVE`).

## Curación manual del CSV

Después de `python main.py` (paso 1), `productos_promo.csv` queda disponible para editarlo a mano en Excel o Google Sheets antes de generar las imágenes: basta con borrar las filas de los productos que no se quieren destacar. `python main.py --generar` respeta el CSV tal como haya quedado.

## Salida

Las imágenes generadas se guardan en:

```
G:\Mi unidad\2. Natura_ventas\YYYY-MM-DD\promo_01.png, promo_02.png, ...
```

Esa ruta es una carpeta de Google Drive sincronizada, para poder abrir las imágenes directo desde el celular.

## Estructura del proyecto

```
natura-promos/
├── main.py                  Orquestador (scraper + generación de imágenes, rotación)
├── scraper.py                Scraper de productos en promoción
├── imagen.py                 Generador de imágenes de estado (plantilla HTML + Playwright)
├── copies.py                 Generador de copies con Claude (no forma parte del flujo actual)
├── requirements.txt
├── setup.ps1                 Instalación de dependencias y Playwright
├── .env                      ANTHROPIC_API_KEY (si se usa copies.py) — no se sube a git
├── historial.json            Registro de rotación — no se sube a git
├── productos_promo.csv       CSV de productos scrapeados — no se sube a git
├── template/
│   └── estado.html           Plantilla HTML+CSS de la imagen de estado
└── images/                   Fotos de producto descargadas de la tienda — no se sube a git
```

## Notas técnicas

- **El sitio de Natura está protegido por Akamai.** Bloquea tanto `requests` como Chromium en modo headless. El scraper usa Chromium en modo visible (headed) como única forma confirmada de pasar la protección — se abre y cierra una ventana sola durante el scraping, es normal.
- **Escritura atómica.** Tanto `productos_promo.csv` como `historial.json` se escriben primero a un archivo temporal y solo se reemplaza el original si la escritura termina sin errores, para que un corte a mitad de camino nunca deje el archivo corrupto o truncado.
- **`copies.py`** (generador de textos con la API de Anthropic) sigue en el proyecto y funciona de forma independiente (`python copies.py`), pero ya no se ejecuta como parte de `main.py`.
