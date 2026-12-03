#!/usr/bin/env bash
# End-to-end check of a running stack through the web entrypoint, using the
# synthetic LiDAR site. Takes about a minute. Usage:
#   bash scripts/smoke_test.sh [http://localhost:8080]
set -euo pipefail
BASE="${1:-http://localhost:8080}"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
j(){ python3 -c "import sys,json; d=json.load(sys.stdin); print($1)"; }

echo "1. Health"
curl -fsS "$BASE/api/health" | tee "$TMP/health.json"; echo

echo "2. Generate synthetic site (cone pile, 523.6 m3)"
docker compose run --rm -T -v "$TMP:/out" worker-lidar python -m app.synthetic /out/site.laz

echo "3. Create site + LiDAR survey"
SITE=$(curl -fsS -X POST "$BASE/api/sites" -H 'Content-Type: application/json' \
  -d "{\"name\":\"Smoke test $(date +%s)\",\"horizontal_epsg\":32617}" | j 'd["id"]')
SV=$(curl -fsS -X POST "$BASE/api/sites/$SITE/surveys" -H 'Content-Type: application/json' \
  -d '{"name":"Synthetic pile","kind":"lidar","captured_on":"2026-12-01"}' | j 'd["id"]')
echo "   site $SITE survey $SV"

echo "4. Upload + process"
curl -fsS -F "files=@$TMP/site.laz" "$BASE/api/surveys/$SV/files"; echo
curl -fsS -X POST "$BASE/api/surveys/$SV/process" >/dev/null
for i in $(seq 1 120); do
  ST=$(curl -fsS "$BASE/api/surveys/$SV" | j 'd["status"]')
  [[ "$ST" == completed || "$ST" == failed ]] && break
  sleep 3
done
curl -fsS "$BASE/api/surveys/$SV" > "$TMP/survey.json"
[[ "$ST" == completed ]] || { echo "FAILED: $(j 'd["status_message"]' < "$TMP/survey.json")"; exit 1; }
echo "   completed: $(j '[a["kind"] for a in d["assets"]]' < "$TMP/survey.json")"

echo "5. Tiles and elevation query through the web server"
DSM=$(j 'next(a["path"] for a in d["assets"] if a["kind"]=="dsm")' < "$TMP/survey.json")
LON=$(j '(d["assets"][0]["bounds_wgs84"][0]+d["assets"][0]["bounds_wgs84"][2])/2' < "$TMP/survey.json")
LAT=$(j '(d["assets"][0]["bounds_wgs84"][1]+d["assets"][0]["bounds_wgs84"][3])/2' < "$TMP/survey.json")
curl -fsS "$BASE/tiles/cog/point/$LON,$LAT?url=$DSM" | tee "$TMP/point.json"; echo
curl -fsS -o "$TMP/tile.png" "$BASE/tiles/cog/tiles/WebMercatorQuad/20/$(python3 - "$LON" "$LAT" <<'PY'
import math,sys
lon,lat=map(float,sys.argv[1:]); z=20
x=int((lon+180)/360*2**z); y=int((1-math.asinh(math.tan(math.radians(lat)))/math.pi)/2*2**z)
print(f"{x}/{y}")
PY
).png?url=$DSM&rescale=100,110&colormap_name=terrain"
file "$TMP/tile.png" | grep -q PNG && echo "   tile OK"

echo "6. Clean up"
curl -fsS -X DELETE "$BASE/api/surveys/$SV"
curl -fsS -X DELETE "$BASE/api/sites/$SITE"
echo "SMOKE TEST PASSED"
