"""Incorpora fotos originales de una campaña al atlas.

Por cada foto de la carpeta:
  1. Lee del EXIF la fecha y, si tiene, la ubicación GPS.
  2. Arma el id con la convención del atlas (AAAAMMDD-HHMMSS, o img-AAAAMMDD-waNNNN para WhatsApp).
  3. Si no tiene GPS, estima la ubicación con la foto con GPS más cercana en el tiempo del mismo
     día (a menos de 60 minutos) o la toma del archivo de ubicaciones.
  4. Guarda fotos/<id>.jpg (máx. 1600 px) y miniaturas/<id>.jpg (máx. 480 px) sin EXIF.
  5. Calcula altitud (Copernicus DEM GLO-30 2024_1 en Google Earth Engine), provincia,
     departamento y vega de muestreo más cercana (a menos de 3 km).
  6. Agrega las entradas a data/fotos.json y actualiza el resumen.

Las fotos que no se pueden ubicar ni fechar no se agregan: se listan al final con el motivo.

Uso, desde la raíz del repositorio:
    python herramientas/agregar_fotos.py "<carpeta de originales>"
    python herramientas/agregar_fotos.py "<carpeta>" --ubicaciones ubicaciones.csv
    python herramientas/agregar_fotos.py "<carpeta>" --simular      # muestra qué haría, sin escribir
    python herramientas/agregar_fotos.py --solo-resumen              # recalcula el resumen de fotos.json

El archivo de ubicaciones (CSV con encabezado) sirve para las fotos sin GPS o para corregir
el nombre de la vega. Columnas: archivo, lat, lon, vega (lat/lon o vega pueden ir vacías;
con solo la vega, se usan las coordenadas de su punto de muestreo).

Requiere Pillow, shapely y earthengine-api autenticado en el proyecto ee-carlosnavarro.
Para fotos HEIC, además pillow-heif.
"""
import argparse
import csv
import json
import math
import re
import sys
from datetime import date, datetime
from pathlib import Path

from PIL import Image, ImageOps
from shapely.geometry import Point, shape
from shapely.ops import nearest_points

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
    EXTENSIONES = {".jpg", ".jpeg", ".heic", ".heif"}
except ImportError:
    EXTENSIONES = {".jpg", ".jpeg"}

RAIZ = Path(__file__).resolve().parent.parent
FOTOS_JSON = RAIZ / "data" / "fotos.json"
PROYECTO_EE = "ee-carlosnavarro"
DEM = "COPERNICUS/DEM/GLO30_2024_1"
LADO_FOTO, LADO_MINIATURA = 1600, 480
DIST_VEGA_M = 3000
DIST_DEPTO_M = 5000
MINUTOS_INTERPOLACION = 60
LAT_MIN, LAT_MAX, LON_MIN, LON_MAX = -32.0, -21.5, -70.5, -64.5
PATRON_WHATSAPP = re.compile(r"IMG-(\d{8})-WA(\d{4})", re.I)


def metros(lat1, lon1, lat2, lon2):
    """Distancia en metros entre dos puntos (haversine)."""
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def leer_exif(im):
    """Devuelve (datetime o None, (lat, lon) o None) del EXIF."""
    exif = im.getexif()
    sub = exif.get_ifd(0x8769)
    texto = sub.get(36867) or sub.get(36868) or exif.get(306)
    cuando = None
    if texto:
        try:
            cuando = datetime.strptime(str(texto).strip()[:19], "%Y:%m:%d %H:%M:%S")
        except ValueError:
            pass
    gps = exif.get_ifd(0x8825)
    lugar = None
    if gps.get(2) and gps.get(4):
        def grados(v):
            g, m, s = (float(x) for x in v)
            return g + m / 60 + s / 3600
        lat, lon = grados(gps[2]), grados(gps[4])
        if str(gps.get(1, "N")).upper().startswith("S"):
            lat = -lat
        if str(gps.get(3, "E")).upper().startswith("W"):
            lon = -lon
        if lat or lon:
            lugar = (round(lat, 5), round(lon, 5))
    return cuando, lugar


def guardar(im, ruta, lado):
    copia = im.copy()
    copia.thumbnail((lado, lado), Image.LANCZOS)
    copia.save(ruta, "JPEG", quality=85, optimize=True, progressive=True)
    return copia.size


def calcular_resumen(fotos, anterior):
    alts = [f["altitud"] for f in fotos]
    resumen = dict(anterior)
    resumen.update({
        "total": len(fotos),
        "anio_inicio": min(f["fecha"] for f in fotos)[:4],
        "anio_fin": max(f["fecha"] for f in fotos)[:4],
        "con_gps": sum(f["precision"] == "exacta" for f in fotos),
        "aproximadas": sum(f["precision"] == "aproximada" for f in fotos),
        "sin_ubicar": 0,
        "generado": date.today().isoformat(),
        "altitud_min": min(alts),
        "altitud_max": max(alts),
    })
    return resumen


def escribir_json(datos):
    FOTOS_JSON.write_text(json.dumps(datos, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def altitudes(puntos):
    """{id: altitud entera} desde el Copernicus DEM en Earth Engine."""
    import ee
    ee.Initialize(project=PROYECTO_EE)
    dem = ee.ImageCollection(DEM).select("DEM").mosaic()
    fc = ee.FeatureCollection([ee.Feature(ee.Geometry.Point([lon, lat]), {"id": i})
                               for i, (lat, lon) in puntos.items()])
    res = dem.sampleRegions(collection=fc, scale=30, geometries=False).getInfo()
    return {f["properties"]["id"]: round(f["properties"]["DEM"]) for f in res["features"]}


def leer_ubicaciones(ruta):
    if not ruta:
        return {}
    with open(ruta, encoding="utf-8-sig", newline="") as f:
        return {fila["archivo"].strip(): fila for fila in csv.DictReader(f)}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("carpeta", nargs="?", help="Carpeta con las fotos originales")
    ap.add_argument("--ubicaciones", help="CSV con archivo, lat, lon, vega")
    ap.add_argument("--simular", action="store_true", help="Muestra qué haría sin escribir nada")
    ap.add_argument("--solo-resumen", action="store_true", help="Solo recalcula el resumen de fotos.json")
    args = ap.parse_args()

    datos = json.loads(FOTOS_JSON.read_text(encoding="utf-8"))
    if args.solo_resumen:
        datos["resumen"] = calcular_resumen(datos["fotos"], datos["resumen"])
        escribir_json(datos)
        print("Resumen de fotos.json actualizado.")
        return
    if not args.carpeta:
        ap.error("falta la carpeta con las fotos originales")
    carpeta = Path(args.carpeta)
    if not carpeta.is_dir():
        ap.error(f"no existe la carpeta {carpeta}")

    existentes = {f["id"] for f in datos["fotos"]}
    puntos = [(f["properties"]["nombre"], f["geometry"]["coordinates"][1], f["geometry"]["coordinates"][0])
              for f in json.loads((RAIZ / "data" / "vegas_muestreadas.geojson").read_text(encoding="utf-8"))["features"]]
    coords_punto = {n: (lat, lon) for n, lat, lon in puntos}
    deptos = [(f["properties"]["provincia"], f["properties"]["nombre"], shape(f["geometry"]))
              for f in json.loads((RAIZ / "data" / "departamentos.geojson").read_text(encoding="utf-8"))["features"]]
    ubicaciones = leer_ubicaciones(args.ubicaciones)

    # 1. Leer fecha, ubicación e id de cada original
    nuevas, pendientes, repetidas = [], [], []
    for ruta in sorted(p for p in carpeta.iterdir() if p.suffix.lower() in EXTENSIONES):
        with Image.open(ruta) as im:
            cuando, lugar = leer_exif(im)
        wa = PATRON_WHATSAPP.search(ruta.stem)
        if cuando:
            fid, fecha = cuando.strftime("%Y%m%d-%H%M%S"), cuando.strftime("%Y-%m-%d %H:%M")
        elif wa:
            d = wa.group(1)
            fid, fecha = f"img-{d}-wa{wa.group(2)}", f"{d[:4]}-{d[4:6]}-{d[6:]}"
        else:
            pendientes.append((ruta.name, "sin fecha en el EXIF ni en el nombre del archivo"))
            continue
        if fid in existentes:
            repetidas.append((ruta.name, fid))
            continue
        base, n = fid, 2
        while fid in existentes or any(x["id"] == fid for x in nuevas):
            fid, n = f"{base}-{n}", n + 1
        nuevas.append({"ruta": ruta, "id": fid, "fecha": fecha, "cuando": cuando,
                       "lugar": lugar, "precision": "exacta" if lugar else None, "vega": None})

    # 2. Ubicación: archivo de ubicaciones, o la foto con GPS más cercana en el tiempo
    con_gps = [(x["cuando"], x["lugar"]) for x in nuevas if x["lugar"] and x["cuando"]]
    con_gps += [(datetime.strptime(f["fecha"], "%Y-%m-%d %H:%M"), (f["lat"], f["lon"]))
                for f in datos["fotos"] if f["precision"] == "exacta" and len(f["fecha"]) == 16]
    for x in nuevas:
        fila = ubicaciones.get(x["ruta"].name)
        if fila:
            vega = (fila.get("vega") or "").strip()
            if (fila.get("lat") or "").strip() and (fila.get("lon") or "").strip():
                x["lugar"] = (round(float(fila["lat"]), 5), round(float(fila["lon"]), 5))
                x["precision"] = "aproximada"
            elif vega in coords_punto and not x["lugar"]:
                x["lugar"], x["precision"] = coords_punto[vega], "aproximada"
            if vega:
                x["vega"] = vega
        if not x["lugar"] and x["cuando"]:
            cercanas = [(abs((c - x["cuando"]).total_seconds()), l) for c, l in con_gps
                        if c.date() == x["cuando"].date()]
            if cercanas:
                seg, l = min(cercanas)
                if seg <= MINUTOS_INTERPOLACION * 60:
                    x["lugar"], x["precision"] = l, "aproximada"

    listas = []
    for x in nuevas:
        if not x["lugar"]:
            pendientes.append((x["ruta"].name, "sin GPS ni foto con GPS cercana: agregarla al archivo de ubicaciones"))
        elif not (LAT_MIN <= x["lugar"][0] <= LAT_MAX and LON_MIN <= x["lugar"][1] <= LON_MAX):
            pendientes.append((x["ruta"].name, f"coordenadas fuera de la Puna {x['lugar']}"))
        else:
            listas.append(x)

    # 3. Departamento y vega
    for x in list(listas):
        lat, lon = x["lugar"]
        pt = Point(lon, lat)
        depto = next(((p, n) for p, n, g in deptos if g.contains(pt)), None)
        if not depto:
            dist, cerca = min((metros(lat, lon, *reversed(nearest_points(g, pt)[0].coords[0])), (p, n))
                              for p, n, g in deptos)
            depto = cerca if dist <= DIST_DEPTO_M else None
        if not depto:
            pendientes.append((x["ruta"].name, "fuera de los departamentos de la Puna"))
            listas.remove(x)
            continue
        x["provincia"], x["departamento"] = depto
        if not x["vega"]:
            dist, nombre = min((metros(lat, lon, plat, plon), n) for n, plat, plon in puntos)
            x["vega"] = nombre if dist <= DIST_VEGA_M else None

    # 4. Altitud
    if listas:
        alts = altitudes({x["id"]: x["lugar"] for x in listas})
        for x in list(listas):
            if x["id"] not in alts:
                pendientes.append((x["ruta"].name, "Earth Engine no devolvió altitud"))
                listas.remove(x)
            else:
                x["altitud"] = alts[x["id"]]

    # 5. Imágenes y entradas
    for x in listas:
        entrada = {"id": x["id"], "fecha": x["fecha"], "lat": x["lugar"][0], "lon": x["lugar"][1],
                   "precision": x["precision"], "vega": x["vega"], "ancho": None, "alto": None,
                   "altitud": x["altitud"], "provincia": x["provincia"], "departamento": x["departamento"],
                   "etiquetas": [], "tipo_toma": "otro", "verdor": 3}
        if args.simular:
            with Image.open(x["ruta"]) as im:
                w, h = ImageOps.exif_transpose(im).size
            escala = min(1, LADO_FOTO / max(w, h))
            entrada["ancho"], entrada["alto"] = round(w * escala), round(h * escala)
        else:
            with Image.open(x["ruta"]) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                entrada["ancho"], entrada["alto"] = guardar(im, RAIZ / "fotos" / f"{x['id']}.jpg", LADO_FOTO)
                guardar(im, RAIZ / "miniaturas" / f"{x['id']}.jpg", LADO_MINIATURA)
        x["entrada"] = entrada

    if listas and not args.simular:
        datos["fotos"] = sorted(datos["fotos"] + [x["entrada"] for x in listas], key=lambda f: f["fecha"])
        datos["resumen"] = calcular_resumen(datos["fotos"], datos["resumen"])
        escribir_json(datos)

    # 6. Informe
    verbo = "Se agregarían" if args.simular else "Se agregaron"
    print(f"{verbo} {len(listas)} fotos.")
    for x in listas:
        e = x["entrada"]
        print(f"  {e['id']}  {e['fecha']}  {e['precision']:<10}  {e['altitud']} m  "
              f"{e['departamento']}  vega: {e['vega'] or '(sin nombre)'}")
    if repetidas:
        print(f"\nYa estaban en el atlas ({len(repetidas)}):")
        for nombre, fid in repetidas:
            print(f"  {nombre} -> {fid}")
    if pendientes:
        print(f"\nNo se agregaron ({len(pendientes)}):")
        for nombre, motivo in pendientes:
            print(f"  {nombre}: {motivo}")
    sin_vega = [x["id"] for x in listas if not x["vega"]]
    if sin_vega:
        print(f"\n{len(sin_vega)} fotos sin vega de muestreo a menos de 3 km: ponerles nombre "
              "si se sabe (ver PROCESO.md, 'Nombres de vegas').")
    if listas and not args.simular:
        print("\nSiguientes pasos: etiquetado ecológico, actualizar_readme.py y validar_datos.py (ver PROCESO.md).")


if __name__ == "__main__":
    main()
