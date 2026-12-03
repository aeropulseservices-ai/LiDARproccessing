export type SurveyKind = "photo" | "lidar";
export type SurveyStatus = "created" | "awaiting_decode" | "queued" | "processing" | "completed" | "failed";

export interface Site {
  id: number;
  name: string;
  horizontal_epsg: number | null;
  vertical_datum: string | null;
  units: string;
  notes: string | null;
  survey_count: number;
}

export interface Asset {
  id: number;
  kind: string;
  path: string;
  epsg: number | null;
  resolution: number | null;
  bounds_wgs84: [number, number, number, number] | null;
  size_bytes: number;
  meta: Record<string, unknown>;
  url: string;
}

export interface Survey {
  id: number;
  site_id: number;
  name: string;
  kind: SurveyKind;
  captured_on: string | null;
  status: SurveyStatus;
  progress: number;
  status_message: string | null;
  source_folder: string | null;
  terra_export_folder: string | null;
  stats: Record<string, any>;
  file_count: number;
  file_bytes: number;
  footprint: GeoJSON.MultiPolygon | null;
  assets: Asset[];
}

export interface IngestFolder {
  path: string;
  photos: number;
  lidar: number;
  bytes: number;
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init);
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try {
      const j = await r.json();
      if (j.detail) msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch {
      /* not JSON */
    }
    throw new Error(msg);
  }
  return r.status === 204 ? (undefined as T) : r.json();
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const api = {
  sites: () => req<Site[]>("/api/sites"),
  createSite: (b: Partial<Site>) => req<Site>("/api/sites", json(b)),
  surveys: (siteId: number) => req<Survey[]>(`/api/sites/${siteId}/surveys`),
  survey: (id: number) => req<Survey>(`/api/surveys/${id}`),
  createSurvey: (siteId: number, b: { name: string; kind: SurveyKind; captured_on?: string | null }) =>
    req<Survey>(`/api/sites/${siteId}/surveys`, json(b)),
  deleteSurvey: (id: number) => req<void>(`/api/surveys/${id}`, { method: "DELETE" }),
  process: (id: number) => req<Survey>(`/api/surveys/${id}/process`, { method: "POST" }),
  ingest: () => req<IngestFolder[]>("/api/ingest"),
  importFolder: (id: number, folder: string) => req<{ imported: number }>(`/api/surveys/${id}/import`, json({ folder })),
};

/** Upload files a few at a time so thousands of photos never sit in one request. */
export async function uploadFiles(
  surveyId: number,
  files: File[],
  onProgress: (done: number, total: number) => void,
  concurrency = 4,
): Promise<{ saved: number; rejected: string[] }> {
  let next = 0;
  let done = 0;
  let saved = 0;
  const rejected: string[] = [];
  const worker = async () => {
    while (next < files.length) {
      const f = files[next++];
      const fd = new FormData();
      fd.append("files", f, f.name);
      let attempt = 0;
      for (;;) {
        try {
          const r = await req<{ saved: string[]; rejected: string[] }>(`/api/surveys/${surveyId}/files`, {
            method: "POST",
            body: fd,
          });
          saved += r.saved.length;
          rejected.push(...r.rejected);
          break;
        } catch (e) {
          if (++attempt >= 3) throw e;
          await new Promise((res) => setTimeout(res, 1000 * attempt));
        }
      }
      onProgress(++done, files.length);
    }
  };
  await Promise.all(Array.from({ length: Math.min(concurrency, files.length) }, worker));
  return { saved, rejected };
}

export function tileUrl(asset: Asset, params: Record<string, string> = {}): string {
  const q = new URLSearchParams({ url: asset.path, ...params });
  // MapLibre fills {z}/{x}/{y}; keep the braces unescaped.
  return `${location.origin}/tiles/cog/tiles/WebMercatorQuad/{z}/{x}/{y}.png?${q.toString()}`;
}

export async function pointValue(asset: Asset, lng: number, lat: number): Promise<number | null> {
  const q = new URLSearchParams({ url: asset.path });
  try {
    const r = await req<{ values: (number | null)[] }>(`/tiles/cog/point/${lng},${lat}?${q}`);
    const v = r.values?.[0];
    return v === null || v === undefined || v <= -9999 ? null : v;
  } catch {
    return null;
  }
}

export const fmtBytes = (b: number) => {
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (b >= 1024 && i < u.length - 1) {
    b /= 1024;
    i++;
  }
  return `${b.toFixed(i ? 1 : 0)} ${u[i]}`;
};
