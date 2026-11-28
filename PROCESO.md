# Cómo actualizar el atlas

Este documento dice qué hacer cada vez que llega información nueva: fotos de una campaña, correcciones, puntos de muestreo o artículos para el chat. La idea es que cualquier persona (o un asistente de IA) pueda hacerlo siempre igual y que los controles los haga un script, no una revisión a ojo.

## Principios

1. **`data/fotos.json` es la fuente de verdad** de las fotos. El sitio, los filtros y las tablas del README salen de ahí.
2. **Lo generado no se edita a mano.** Los bloques `<!-- auto:... -->` del README, `BIBLIOGRAFIA.md` y los archivos del bot (`bot/conocimiento.js`, `bot/indice_rag.js`) se rehacen con sus scripts.
3. **Nada se sube sin pasar el validador.** `python herramientas/validar_datos.py` tiene que terminar con `0 errores`.
4. **Un nombre por vega.** Si la vega tiene punto de muestreo, se usa el nombre del punto tal cual figura en `data/vegas_muestreadas.geojson`.
5. **Privacidad y secretos.** Las fotos se publican sin EXIF. Las claves de API van en variables de entorno o en `bot/.dev.vars`, nunca en el repositorio.

Los comandos se corren desde la raíz del repositorio. Hace falta Python 3 con Pillow (para que el validador controle los tamaños de las imágenes).

## Fotos de una campaña nueva

### 1. Copiar los originales a una carpeta

Las fotos tal como salieron de la cámara o el teléfono (JPG, o HEIC si está instalado `pillow-heif`), **con su EXIF**: de ahí salen la fecha y la ubicación. Las que llegaron por WhatsApp conservan su nombre `IMG-AAAAMMDD-WANNNN.jpg`.

### 2. Correr el script de incorporación

Requiere `earthengine-api` autenticado en el proyecto `ee-carlosnavarro` (para la altitud), además de Pillow y shapely. Primero, un simulacro que no escribe nada:

```bash
python herramientas/agregar_fotos.py "<carpeta de originales>" --simular
```

Muestra, foto por foto, el id, la fecha, la precisión, la altitud, el departamento y la vega, y lista las que **no puede agregar** con el motivo. Las causas habituales:

- **Sin fecha:** ni EXIF ni nombre de WhatsApp. Hay que averiguar la fecha y renombrar el archivo o agregarla al EXIF.
- **Sin ubicación:** no tiene GPS ni otra foto con GPS del mismo día a menos de 60 minutos. Se resuelve con un archivo de ubicaciones (abajo).

El **archivo de ubicaciones** es un CSV con encabezado `archivo,lat,lon,vega`. Con `lat` y `lon` se usan esas coordenadas; con solo `vega` (el nombre de un punto de muestreo), las coordenadas del punto. La columna `vega` también sirve para poner el nombre de una vega identificada en el campo. Por ejemplo:

```csv
archivo,lat,lon,vega
IMG-20270311-WA0001.jpg,,,Tocomar
DSC_0042.jpg,-25.51691,-67.61792,
```

Cuando el simulacro está bien, se corre de verdad:

```bash
python herramientas/agregar_fotos.py "<carpeta de originales>" --ubicaciones ubicaciones.csv
```

Las fotos que ya están en el atlas (mismo id) se saltean, así que se puede volver a correr sobre la misma carpeta después de resolver las pendientes.

Qué calcula el script para cada foto de `data/fotos.json`:

| Campo | Cómo se obtiene |
|---|---|
| `id` | `AAAAMMDD-HHMMSS` de la fecha del EXIF, o `img-AAAAMMDD-waNNNN` para las de WhatsApp. |
| `fecha` | Del EXIF: `AAAA-MM-DD HH:MM`. Las de WhatsApp, sin hora: `AAAA-MM-DD`. |
| `lat`, `lon` | Del GPS del EXIF (WGS84, 5 decimales). Si no hay, de la foto con GPS más cercana en el tiempo del mismo día (a menos de 60 minutos) o del archivo de ubicaciones. |
| `precision` | `exacta` si viene del GPS de la foto; `aproximada` en los demás casos. |
| `vega` | El punto de muestreo a menos de 3 km, o el nombre del archivo de ubicaciones. Si no, `null`. |
| `ancho`, `alto` | Tamaño de `fotos/<id>.jpg`, ya rotada según la orientación del EXIF. |
| `altitud` | Copernicus DEM GLO-30 (versión 2024_1) en el punto, con Google Earth Engine, en metros. |
| `provincia`, `departamento` | El polígono de `data/departamentos.geojson` que contiene el punto, o el más cercano a menos de 5 km. |
| `etiquetas`, `tipo_toma`, `verdor` | Provisorios (`[]`, `"otro"`, `3`) hasta el etiquetado ecológico del paso 4. |

Además guarda `fotos/<id>.jpg` (máx. 1600 px) y `miniaturas/<id>.jpg` (máx. 480 px) **sin EXIF**, y actualiza el bloque `"resumen"` de `fotos.json`, que alimenta la portada del sitio.

### 3. Nombres de vegas

El script resuelve solo el caso de los puntos de muestreo. Las fotos que quedan con `vega: null` y se sabe dónde se tomaron llevan el nombre de campo (con el archivo de ubicaciones o editando `fotos.json`). Las reglas:

- Si la foto está a **menos de 3 km de un punto de muestreo**, se usa el nombre de ese punto, **copiado exacto** (mayúsculas, tildes y abreviaturas incluidas).
- Si no hay punto cerca, se usa el nombre con que se identificó la vega en el campo. Antes de escribirlo, revisar si ya existe en `fotos.json` y usar la misma forma.
- No agregar el prefijo "Vega" a un nombre que ya existe sin él (por ejemplo, `Matadero` y no `Vega Matadero`).
- El validador marca como error dos nombres que solo difieren en mayúsculas, tildes, puntos o el prefijo "Vega".

### 4. Etiquetado ecológico

Requiere la variable de entorno `GEMINI_API_KEY`.

```bash
python herramientas/etiquetar_fotos_decisions.py              # evalúa solo las fotos nuevas
```

Revisar `herramientas/revision_dudosas.csv` (los casos en zona gris) y después fusionar las etiquetas en `fotos.json`:

```bash
python herramientas/etiquetar_fotos_decisions.py --aplicar-json
```

### 5. Actualizar el README

```bash
python herramientas/actualizar_readme.py
```

Si se editó `fotos.json` a mano y el validador marca el resumen desactualizado: `python herramientas/agregar_fotos.py --solo-resumen`.

### 6. Validar, probar y subir

```bash
python herramientas/validar_datos.py
python -m http.server 8000
```

Con el validador en `0 errores`, abrir <http://localhost:8000> y revisar que las fotos nuevas aparezcan en el mapa y en su campaña. Después, hacer commit y push a `main`. GitHub Pages publica el sitio en uno o dos minutos.

## Correcciones de datos existentes

Renombrar una vega, mover una ubicación o corregir una fecha:

1. Editar `data/fotos.json` (a mano o con la herramienta local de etiquetado, que no se versiona).
2. Si cambian coordenadas: recalcular `altitud`, `provincia` y `departamento`, y revisar si la foto queda a menos de 3 km de otro punto de muestreo.
3. `python herramientas/agregar_fotos.py --solo-resumen`, `python herramientas/actualizar_readme.py` y `python herramientas/validar_datos.py`.
4. Commit y push.

## Puntos de muestreo nuevos

1. Agregar el punto a `data/vegas_muestreadas.geojson` con las propiedades `nombre`, `altura`, `provincia`, `departamento` y `muestreo`.
2. Buscar las fotos a menos de 3 km y pasarlas al nombre del punto.
3. Actualizar a mano la cantidad de puntos en el README: aparece en "Qué muestra" y en "Estructura".
4. Actualizar el README, validar, commit y push.

## Artículos nuevos para el chat (Doña Vicuña)

La wiki bibliográfica es local (`wiki/` no se sube) y su procedimiento completo está en `wiki/CLAUDE.md`. En resumen:

1. Copiar los PDFs a la carpeta de la bibliografía y correr `python herramientas/wiki/extraer_texto.py "<carpeta de PDFs>"`.
2. Escribir la ficha de cada documento nuevo en `wiki/_fichas/` según `wiki/_esquema.md`, leyendo el texto completo. **Las fichas y las síntesis no se generan con APIs**: la clave de `bot/.dev.vars` es solo para el bot.
3. `python herramientas/wiki/validar.py` sin errores.
4. Actualizar las síntesis afectadas (`python herramientas/wiki/insumos_sintesis.py` y `wiki/_sintesis/_instrucciones.md`).
5. `python herramientas/wiki/construir.py`: regenera la wiki, `BIBLIOGRAFIA.md`, `bot/conocimiento.js` y `bot/indice_rag.js` (con embeddings).
6. Desde `bot/`: `npx wrangler deploy` para publicar el bot con el conocimiento nuevo.
7. Commit y push de `BIBLIOGRAFIA.md`, con un mensaje del tipo `Actualiza bibliografía del chatbot a N documentos (+Autor año, ...)`.

Más detalles del bot (proveedores, modos, costos) en [bot/README.md](bot/README.md).

## Commits

- En español, con un verbo en presente que diga qué cambia: `Agrega fotos de la campaña de marzo de 2027`, `Unifica nombres de vegas duplicados`, `Corrige la ubicación de 3 fotos de Tocomar`.
- Un commit por tarea. Los datos y el README regenerado van juntos.

## Lo que nunca se sube

- Claves y credenciales: `.env`, `bot/.dev.vars`, tokens.
- La wiki (`wiki/`) y los PDFs.
- Las salidas intermedias del etiquetado (`herramientas/etiquetas_decisions_raw.json`, `herramientas/revision_dudosas.csv`).
- La herramienta local de etiquetado y las copias de respaldo de `fotos.json`.

El `.gitignore` ya excluye casi todo esto. Antes de cada commit, mirar `git status` por si aparece algo inesperado.

## Lista de control

- [ ] `python herramientas/agregar_fotos.py "<carpeta>" --simular` sin fotos pendientes (o resueltas con el archivo de ubicaciones).
- [ ] `python herramientas/agregar_fotos.py "<carpeta>"` corrido de verdad.
- [ ] Nombres de campo puestos a las fotos que quedaron con `vega: null` y se sabe dónde se tomaron.
- [ ] Etiquetado ecológico aplicado.
- [ ] `python herramientas/actualizar_readme.py`.
- [ ] `python herramientas/validar_datos.py` con `0 errores`.
- [ ] Revisión rápida en <http://localhost:8000>.
- [ ] Commit en español y push.
