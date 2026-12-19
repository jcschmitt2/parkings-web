#!/usr/bin/env python3
"""Serveur local pour tester le routage hybride (statique + proxy /api/route).

Usage :
  # Option A (recommandée) : fichier local ignoré par Git
  #   echo "votre_cle" > routage/.ors_api_key
  # Option B : variable d'environnement
  #   export ORS_API_KEY="votre_cle"
  python3 routage/serve_local.py

Puis ouvrir http://127.0.0.1:8766/routage/
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROUTAGE_DIR = Path(__file__).resolve().parent
# Même port que le reste de ParkEco (appli / article)
PORT = int(os.environ.get("PORT", "8766"))
ORS_URL = "https://api.heigit.org/openrouteservice/v2/directions/driving-car/geojson"
ORS_WALK_MATRIX_URL = "https://api.heigit.org/openrouteservice/v2/matrix/foot-walking"
MAX_WALK_DESTINATIONS_PER_REQUEST = 24
KEY_FILE = ROUTAGE_DIR / ".ors_api_key"


def _ors_error_message(exc: urllib.error.HTTPError) -> str:
    detail = exc.read().decode("utf-8", errors="replace")
    try:
        parsed = json.loads(detail)
        msg = (
            (parsed.get("error") or {}).get("message")
            if isinstance(parsed.get("error"), dict)
            else parsed.get("error")
        ) or detail[:300]
    except json.JSONDecodeError:
        msg = detail[:300]
    return str(msg)


def compute_walk_matrix(key: str, origin: dict, destinations: list) -> dict:
    """Distances et durées à pied ORS, par lots de 24 destinations."""
    distances_m: list = []
    durations_s: list = []
    for start in range(0, len(destinations), MAX_WALK_DESTINATIONS_PER_REQUEST):
        batch = destinations[start : start + MAX_WALK_DESTINATIONS_PER_REQUEST]
        locations = [[float(origin["lon"]), float(origin["lat"])]]
        locations.extend([[float(p["lon"]), float(p["lat"])] for p in batch])
        payload = {
            "locations": locations,
            "sources": ["0"],
            "destinations": [str(i) for i in range(1, len(locations))],
            "metrics": ["distance", "duration"],
        }
        req = urllib.request.Request(
            ORS_WALK_MATRIX_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        distances_m.extend((data.get("distances") or [[]])[0])
        durations_s.extend((data.get("durations") or [[]])[0])
    return {"distancesM": distances_m, "durationsS": durations_s}


def load_ors_api_key() -> str:
    """Clé depuis l'environnement, fichier local, puis ors_key.js."""
    env = (os.environ.get("ORS_API_KEY") or "").strip()
    if env:
        return env
    if KEY_FILE.is_file():
        try:
            key = KEY_FILE.read_text(encoding="utf-8").strip()
            if key:
                return key
        except OSError:
            pass
    js_key = ROUTAGE_DIR / "ors_key.js"
    if js_key.is_file():
        try:
            text = js_key.read_text(encoding="utf-8")
        except OSError:
            return ""
        marker = "PARKECO_ORS_KEY='"
        start = text.find(marker)
        if start >= 0:
            start += len(marker)
            end = text.find("'", start)
            if end > start:
                return text[start:end].strip()
    return ""


def features_to_multipolygon(avoid):
    if not avoid:
        return None
    if avoid.get("type") == "MultiPolygon":
        return avoid
    if avoid.get("type") == "Polygon":
        return {"type": "MultiPolygon", "coordinates": [avoid["coordinates"]]}
    features = []
    if avoid.get("type") == "FeatureCollection":
        features = avoid.get("features") or []
    elif avoid.get("type") == "Feature":
        features = [avoid]
    features = prune_nested_avoid_features(features)
    polygons = []
    for f in features:
        g = (f or {}).get("geometry") or {}
        if g.get("type") == "Polygon":
            polygons.append(g["coordinates"])
        elif g.get("type") == "MultiPolygon":
            polygons.extend(g["coordinates"])
    if not polygons:
        return None
    if len(polygons) == 1:
        return {"type": "MultiPolygon", "coordinates": polygons}
    dissolved = dissolve_polygons(polygons)
    return {"type": "MultiPolygon", "coordinates": dissolved}


# Zones imbriquées dans un périmètre parent (arrêté 2026) — ne pas les renvoyer 2× à ORS.
ZONE_SKIP_IF_PARENT_ACTIVE = {
    "art4_cours_la_reine_clemenceau": "art8_alma_maillot_concorde",
    "art6_champs_elysees": "art8_alma_maillot_concorde",
    "art6_marigny": "art8_alma_maillot_concorde",
    "art7_berges_ponts_concorde": "art8_alma_maillot_concorde",
    "art12_quais_ponts_ouest": "art13_rive_gauche_eiffel",
}


def prune_nested_avoid_features(features: list) -> list:
    active_ids = {
        (f or {}).get("properties", {}).get("zone_id")
        for f in features
        if (f or {}).get("properties", {}).get("zone_id")
    }
    out = []
    for f in features:
        zid = (f or {}).get("properties", {}).get("zone_id")
        parent = ZONE_SKIP_IF_PARENT_ACTIVE.get(zid or "")
        if parent and parent in active_ids:
            continue
        out.append(f)
    return out


def dissolve_polygons(polygons: list) -> list:
    """Fusionne les polygones qui se chevauchent (shapely si dispo, sinon inchangé)."""
    try:
        from shapely.geometry import Polygon, MultiPolygon
        from shapely.ops import unary_union
    except ImportError:
        return polygons
    shapes = []
    for coords in polygons:
        try:
            if not coords:
                continue
            poly = Polygon(coords[0], holes=coords[1:] or None)
            if poly.is_valid and not poly.is_empty:
                shapes.append(poly)
        except Exception:
            continue
    if not shapes:
        return polygons
    merged = unary_union(shapes)
    out = []
    if merged.geom_type == "Polygon":
        rings = [list(merged.exterior.coords)]
        for interior in merged.interiors:
            rings.append(list(interior.coords))
        out.append(rings)
    elif merged.geom_type == "MultiPolygon":
        for geom in merged.geoms:
            rings = [list(geom.exterior.coords)]
            for interior in geom.interiors:
                rings.append(list(interior.coords))
            out.append(rings)
    return out or polygons


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()

    def do_OPTIONS(self):
        if self.path.split("?", 1)[0] in ("/api/route", "/api/walk-matrix"):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()
            return
        self.send_error(404)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/walk-matrix":
            self._handle_walk_matrix()
            return
        if path != "/api/route":
            self.send_error(404)
            return

        key = load_ors_api_key()
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            self._json(400, {"error": "JSON invalide"})
            return

        if not key:
            self._json(
                503,
                {
                    "error": "ORS_API_KEY manquante. Placez la clé dans routage/.ors_api_key ou exportez ORS_API_KEY."
                },
            )
            return

        origin = body.get("origin") or {}
        dest = body.get("destination") or {}
        try:
            olat, olon = float(origin["lat"]), float(origin["lon"])
            dlat, dlon = float(dest["lat"]), float(dest["lon"])
        except (KeyError, TypeError, ValueError):
            self._json(400, {"error": "origin et destination {lat, lon} requis"})
            return

        payload = {
            "coordinates": [[olon, olat], [dlon, dlat]],
            "radiuses": [450, 450],
        }
        avoid = features_to_multipolygon(body.get("avoid"))
        if avoid:
            payload["options"] = {"avoid_polygons": avoid}

        req = urllib.request.Request(
            ORS_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": key,
                "Content-Type": "application/json",
                "Accept": "application/json, application/geo+json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            self._json(502, {"error": _ors_error_message(e)})
            return
        except Exception as e:
            self._json(502, {"error": f"Erreur réseau ORS: {e}"})
            return

        feature = (data.get("features") or [None])[0]
        if not feature or not feature.get("geometry"):
            self._json(502, {"error": "Itinéraire vide"})
            return
        summary = (feature.get("properties") or {}).get("summary") or {}
        self._json(
            200,
            {
                "coordinates": feature["geometry"]["coordinates"],
                "distanceM": summary.get("distance"),
                "durationS": summary.get("duration"),
            },
        )

    def _handle_walk_matrix(self):
        key = load_ors_api_key()
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            self._json(400, {"error": "JSON invalide"})
            return
        if not key:
            self._json(
                503,
                {
                    "error": "ORS_API_KEY manquante. Placez la clé dans routage/.ors_api_key ou exportez ORS_API_KEY."
                },
            )
            return
        origin = body.get("origin") or {}
        destinations = body.get("destinations") or []
        try:
            olat, olon = float(origin["lat"]), float(origin["lon"])
            dests = [{"lat": float(p["lat"]), "lon": float(p["lon"])} for p in destinations]
        except (KeyError, TypeError, ValueError):
            self._json(400, {"error": "origin et destinations [{lat, lon}] requis"})
            return
        if not dests or len(dests) > 80:
            self._json(400, {"error": "destinations invalides"})
            return
        try:
            result = compute_walk_matrix(key, {"lat": olat, "lon": olon}, dests)
        except urllib.error.HTTPError as e:
            self._json(502, {"error": _ors_error_message(e)})
            return
        except Exception as e:
            self._json(502, {"error": f"Erreur réseau ORS: {e}"})
            return
        self._json(200, result)

    def _json(self, code: int, obj: dict):
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main():
    os.chdir(ROOT)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"ParkEco routage → http://127.0.0.1:{PORT}/routage/", flush=True)
    if load_ors_api_key():
        print("✓ Clé OpenRouteService chargée", flush=True)
    else:
        print("⚠  Pas de clé — créez routage/.ors_api_key ou export ORS_API_KEY=...", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nArrêt.", flush=True)


if __name__ == "__main__":
    main()
