/**
 * Proxy OpenRouteService — distances et temps à pied depuis un point
 * vers plusieurs parkings.
 *
 * Env Vercel : ORS_API_KEY
 *
 * POST JSON body:
 *   { origin: {lat, lon}, destinations: [{lat, lon}, ...] }
 * Response:
 *   { distancesM: number[], durationsS: number[] }
 */

const ORS_URL = "https://api.heigit.org/openrouteservice/v2/matrix/foot-walking";
const MAX_DESTINATIONS_PER_REQUEST = 24;

function cors(res) {
  res.setHeader("Access-Control-Allow-Origin", "*");
  res.setHeader("Access-Control-Allow-Methods", "POST, OPTIONS");
  res.setHeader("Access-Control-Allow-Headers", "Content-Type");
}

function isPoint(point) {
  return (
    point &&
    typeof point.lat === "number" &&
    Number.isFinite(point.lat) &&
    typeof point.lon === "number" &&
    Number.isFinite(point.lon)
  );
}

async function fetchMatrixBatch(key, origin, destinations) {
  const locations = [
    [origin.lon, origin.lat],
    ...destinations.map((point) => [point.lon, point.lat]),
  ];
  const payload = {
    locations,
    sources: ["0"],
    destinations: destinations.map((_, index) => String(index + 1)),
    metrics: ["distance", "duration"],
  };

  const orsRes = await fetch(ORS_URL, {
    method: "POST",
    headers: {
      Authorization: key,
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify(payload),
  });

  const text = await orsRes.text();
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    const err = new Error("Réponse ORS illisible");
    err.status = 502;
    err.detail = text.slice(0, 300);
    throw err;
  }

  if (!orsRes.ok) {
    const msg =
      (data && data.error && (data.error.message || data.error)) ||
      "Échec OpenRouteService";
    const err = new Error(String(msg));
    err.status = orsRes.status === 404 ? 422 : 502;
    err.detail = data;
    throw err;
  }

  const distances = (data.distances && data.distances[0]) || [];
  const durations = (data.durations && data.durations[0]) || [];
  return { distances, durations };
}

module.exports = async function handler(req, res) {
  cors(res);
  if (req.method === "OPTIONS") {
    res.status(204).end();
    return;
  }
  if (req.method !== "POST") {
    res.status(405).json({ error: "POST only" });
    return;
  }

  const key = process.env.ORS_API_KEY;
  if (!key) {
    res.status(503).json({
      error: "ORS_API_KEY manquante. Ajoutez la clé dans les variables d'environnement Vercel.",
    });
    return;
  }

  let body = req.body;
  if (typeof body === "string") {
    try {
      body = JSON.parse(body);
    } catch {
      res.status(400).json({ error: "JSON invalide" });
      return;
    }
  }

  const origin = body && body.origin;
  const destinations = body && body.destinations;
  if (!isPoint(origin) || !Array.isArray(destinations) || !destinations.length) {
    res.status(400).json({ error: "origin {lat, lon} et destinations[] requis" });
    return;
  }
  if (destinations.length > 80 || destinations.some((point) => !isPoint(point))) {
    res.status(400).json({ error: "destinations invalides" });
    return;
  }

  try {
    const distancesM = [];
    const durationsS = [];
    for (let i = 0; i < destinations.length; i += MAX_DESTINATIONS_PER_REQUEST) {
      const batch = destinations.slice(i, i + MAX_DESTINATIONS_PER_REQUEST);
      const part = await fetchMatrixBatch(key, origin, batch);
      distancesM.push(...part.distances);
      durationsS.push(...part.durations);
    }
    res.status(200).json({ distancesM, durationsS });
  } catch (err) {
    res.status(err.status || 502).json({
      error: err.message || "Erreur réseau vers OpenRouteService",
      detail: err.detail || String(err),
    });
  }
};
