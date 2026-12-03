import maplibregl, { Map as MLMap } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { useEffect, useRef } from "react";
import { Asset, Survey, pointValue, tileUrl } from "./api";

export type LayerKey = "orthophoto" | "dsm" | "dtm" | "hillshade_dsm" | "hillshade_dtm";

interface Props {
  survey: Survey | null;
  footprints: Survey[];
  layers: Record<LayerKey, boolean>;
  onlineBasemap: boolean;
}

// No basemap by default: the platform must work with the internet unplugged.
const OFFLINE_STYLE: maplibregl.StyleSpecification = {
  version: 8,
  sources: {},
  layers: [{ id: "bg", type: "background", paint: { "background-color": "#1d2125" } }],
};

const LAYER_ORDER: LayerKey[] = ["hillshade_dtm", "hillshade_dsm", "dtm", "dsm", "orthophoto"];

function asset(s: Survey | null, kind: string): Asset | undefined {
  return s?.assets.find((a) => a.kind === kind);
}

function rasterParams(s: Survey, kind: LayerKey): Record<string, string> {
  if (kind === "dsm" || kind === "dtm") {
    const st = s.stats?.dsm ?? {};
    const lo = st.elev_min ?? 0;
    const hi = st.elev_max ?? 100;
    return { rescale: `${lo},${hi}`, colormap_name: "terrain" };
  }
  return {};
}

export default function MapView({ survey, footprints, layers, onlineBasemap }: Props) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<MLMap | null>(null);
  const surveyRef = useRef<Survey | null>(survey);
  surveyRef.current = survey;

  useEffect(() => {
    const m = new maplibregl.Map({ container: el.current!, style: OFFLINE_STYLE, center: [-98, 39], zoom: 3 });
    m.addControl(new maplibregl.NavigationControl(), "top-right");
    m.addControl(new maplibregl.ScaleControl({ unit: "imperial" }), "bottom-left");
    m.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
    m.on("click", async (e) => {
      const s = surveyRef.current;
      if (!s) return;
      const { lng, lat } = e.lngLat;
      const dsm = asset(s, "dsm");
      const dtm = asset(s, "dtm");
      const [zs, zt] = await Promise.all([
        dsm ? pointValue(dsm, lng, lat) : null,
        dtm ? pointValue(dtm, lng, lat) : null,
      ]);
      const rows = [
        `<b>${lat.toFixed(6)}, ${lng.toFixed(6)}</b>`,
        zs !== null ? `Surface: ${zs.toFixed(2)}` : "",
        zt !== null ? `Ground: ${zt.toFixed(2)}` : "",
        zs !== null && zt !== null ? `Height above ground: ${(zs - zt).toFixed(2)}` : "",
      ].filter(Boolean);
      new maplibregl.Popup().setLngLat(e.lngLat).setHTML(rows.join("<br/>")).addTo(m);
    });
    map.current = m;
    return () => m.remove();
  }, []);

  // Online basemap (optional, only when the site has internet).
  useEffect(() => {
    const m = map.current!;
    const apply = () => {
      if (onlineBasemap && !m.getSource("osm")) {
        m.addSource("osm", {
          type: "raster",
          tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
          tileSize: 256,
          attribution: "© OpenStreetMap contributors",
          maxzoom: 19,
        });
        m.addLayer({ id: "osm", type: "raster", source: "osm" }, m.getStyle().layers[1]?.id);
      } else if (!onlineBasemap && m.getSource("osm")) {
        m.removeLayer("osm");
        m.removeSource("osm");
      }
    };
    m.isStyleLoaded() ? apply() : m.once("load", apply);
  }, [onlineBasemap]);

  // Survey rasters.
  useEffect(() => {
    const m = map.current!;
    const apply = () => {
      for (const k of LAYER_ORDER) {
        const id = `r-${k}`;
        if (m.getLayer(id)) m.removeLayer(id);
        if (m.getSource(id)) m.removeSource(id);
      }
      if (!survey) return;
      for (const k of LAYER_ORDER) {
        const a = asset(survey, k);
        if (!a || !layers[k]) continue;
        const id = `r-${k}`;
        m.addSource(id, {
          type: "raster",
          tiles: [tileUrl(a, rasterParams(survey, k))],
          tileSize: 256,
          bounds: a.bounds_wgs84 ?? undefined,
          maxzoom: 24,
        });
        m.addLayer(
          {
            id,
            type: "raster",
            source: id,
            paint: { "raster-opacity": k.startsWith("hillshade") ? 0.55 : 1 },
          },
          m.getLayer("footprints-line") ? "footprints-line" : undefined,
        );
      }
    };
    m.isStyleLoaded() ? apply() : m.once("load", apply);
  }, [survey, layers]);

  // Footprints of every completed survey on the site.
  useEffect(() => {
    const m = map.current!;
    const apply = () => {
      const fc: GeoJSON.FeatureCollection = {
        type: "FeatureCollection",
        features: footprints
          .filter((s) => s.footprint)
          .map((s) => ({
            type: "Feature",
            geometry: s.footprint!,
            properties: { id: s.id, selected: s.id === survey?.id },
          })),
      };
      const src = m.getSource("footprints") as maplibregl.GeoJSONSource | undefined;
      if (src) src.setData(fc);
      else {
        m.addSource("footprints", { type: "geojson", data: fc });
        m.addLayer({
          id: "footprints-line",
          type: "line",
          source: "footprints",
          paint: {
            "line-color": ["case", ["get", "selected"], "#ffb000", "#8ab4f8"],
            "line-width": ["case", ["get", "selected"], 2.5, 1],
          },
        });
      }
    };
    m.isStyleLoaded() ? apply() : m.once("load", apply);
  }, [footprints, survey]);

  // Zoom to the selected survey.
  useEffect(() => {
    const b = survey?.assets.find((a) => a.bounds_wgs84)?.bounds_wgs84;
    if (b && map.current) map.current.fitBounds([[b[0], b[1]], [b[2], b[3]]], { padding: 40, duration: 600 });
  }, [survey?.id, survey?.status]);

  return <div ref={el} className="map" />;
}
