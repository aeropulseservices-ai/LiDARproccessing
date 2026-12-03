import { useCallback, useEffect, useMemo, useState } from "react";
import { api, fmtBytes, IngestFolder, Site, Survey, SurveyKind, uploadFiles } from "./api";
import MapView, { LayerKey } from "./MapView";

const LAYER_LABELS: Record<LayerKey, string> = {
  orthophoto: "Orthophoto",
  dsm: "Surface model (DSM)",
  dtm: "Ground model (DTM)",
  hillshade_dsm: "Surface hillshade",
  hillshade_dtm: "Ground hillshade",
};

const STATUS_LABEL: Record<string, string> = {
  created: "Waiting for files",
  awaiting_decode: "Needs DJI Terra",
  queued: "Queued",
  processing: "Processing",
  completed: "Ready",
  failed: "Failed",
};

export default function App() {
  const [sites, setSites] = useState<Site[]>([]);
  const [siteId, setSiteId] = useState<number | null>(null);
  const [surveys, setSurveys] = useState<Survey[]>([]);
  const [surveyId, setSurveyId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [layers, setLayers] = useState<Record<LayerKey, boolean>>({
    orthophoto: true,
    dsm: false,
    dtm: false,
    hillshade_dsm: true,
    hillshade_dtm: false,
  });
  const [onlineBasemap, setOnlineBasemap] = useState(false);

  const loadSites = useCallback(async () => {
    try {
      const s = await api.sites();
      setSites(s);
      if (s.length && siteId === null) setSiteId(s[0].id);
    } catch (e) {
      setError(String(e));
    }
  }, [siteId]);

  const loadSurveys = useCallback(async () => {
    if (siteId === null) return setSurveys([]);
    try {
      setSurveys(await api.surveys(siteId));
    } catch (e) {
      setError(String(e));
    }
  }, [siteId]);

  useEffect(() => {
    loadSites();
  }, [loadSites]);
  useEffect(() => {
    loadSurveys();
  }, [loadSurveys]);

  // Poll fast while anything is running, slowly otherwise so flights dropped
  // into the ingest folder show up on their own.
  const busy = surveys.some((s) => s.status === "queued" || s.status === "processing");
  useEffect(() => {
    const t = setInterval(() => {
      loadSurveys();
      loadSites();
    }, busy ? 4000 : 15000);
    return () => clearInterval(t);
  }, [busy, loadSurveys, loadSites]);

  const survey = useMemo(() => surveys.find((s) => s.id === surveyId) ?? null, [surveys, surveyId]);
  const completed = useMemo(() => surveys.filter((s) => s.status === "completed"), [surveys]);

  return (
    <div className="app">
      <aside className="panel">
        <header>
          <h1>Site Survey</h1>
          <span className="muted">Local processing · no cloud upload</span>
        </header>
        {error && (
          <div className="error" onClick={() => setError(null)}>
            {error}
          </div>
        )}

        <section>
          <h2>Site</h2>
          <div className="row">
            <select value={siteId ?? ""} onChange={(e) => { setSiteId(Number(e.target.value)); setSurveyId(null); }}>
              {sites.length === 0 && <option value="">No sites yet</option>}
              {sites.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </div>
          <NewSite
            onCreated={async (s) => {
              await loadSites();
              setSiteId(s.id);
            }}
            onError={setError}
          />
        </section>

        {siteId !== null && (
          <section>
            <h2>Surveys</h2>
            <NewSurvey
              siteId={siteId}
              onCreated={async (s) => {
                await loadSurveys();
                setSurveyId(s.id);
              }}
              onError={setError}
            />
            <ul className="surveys">
              {surveys.map((s) => (
                <li key={s.id} className={s.id === surveyId ? "sel" : ""} onClick={() => setSurveyId(s.id)}>
                  <div className="row between">
                    <b>{s.name}</b>
                    <span className={`badge ${s.status}`}>{STATUS_LABEL[s.status]}</span>
                  </div>
                  <div className="muted">
                    {s.captured_on ?? "no date"} · {s.kind === "lidar" ? "LiDAR" : "Photos"} · {s.file_count} files
                  </div>
                  {(s.status === "processing" || s.status === "queued") && (
                    <div className="progress">
                      <div style={{ width: `${s.progress}%` }} />
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </section>
        )}

        {survey && <SurveyPanel survey={survey} onChanged={loadSurveys} onError={setError} />}

        {survey?.status === "completed" && (
          <section>
            <h2>Layers</h2>
            {(Object.keys(LAYER_LABELS) as LayerKey[])
              .filter((k) => survey.assets.some((a) => a.kind === k))
              .map((k) => (
                <label key={k} className="check">
                  <input type="checkbox" checked={layers[k]} onChange={(e) => setLayers({ ...layers, [k]: e.target.checked })} />
                  {LAYER_LABELS[k]}
                </label>
              ))}
            <label className="check">
              <input type="checkbox" checked={onlineBasemap} onChange={(e) => setOnlineBasemap(e.target.checked)} />
              Online street basemap (needs internet)
            </label>
            <p className="muted">Click the map to read surface and ground elevation.</p>
          </section>
        )}
      </aside>
      <MapView survey={survey?.status === "completed" ? survey : null} footprints={completed} layers={layers} onlineBasemap={onlineBasemap} />
    </div>
  );
}

function NewSite({ onCreated, onError }: { onCreated: (s: Site) => void; onError: (e: string) => void }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [epsg, setEpsg] = useState("");
  const [vdatum, setVdatum] = useState("NAVD88");
  if (!open) return <button className="link" onClick={() => setOpen(true)}>+ New site</button>;
  return (
    <form
      className="stack"
      onSubmit={async (e) => {
        e.preventDefault();
        try {
          const s = await api.createSite({
            name,
            horizontal_epsg: epsg ? Number(epsg) : null,
            vertical_datum: vdatum || null,
            units: "m",
          });
          setOpen(false);
          setName("");
          onCreated(s);
        } catch (err) {
          onError(String(err));
        }
      }}
    >
      <input placeholder="Site name" value={name} onChange={(e) => setName(e.target.value)} required />
      <input placeholder="Site CRS EPSG (optional, e.g. 6543)" value={epsg} onChange={(e) => setEpsg(e.target.value)} />
      <input placeholder="Vertical datum" value={vdatum} onChange={(e) => setVdatum(e.target.value)} />
      <div className="row">
        <button type="submit">Create site</button>
        <button type="button" className="link" onClick={() => setOpen(false)}>Cancel</button>
      </div>
    </form>
  );
}

function NewSurvey({ siteId, onCreated, onError }: { siteId: number; onCreated: (s: Survey) => void; onError: (e: string) => void }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<SurveyKind>("photo");
  const [date, setDate] = useState(new Date().toISOString().slice(0, 10));
  if (!open) return <button className="link" onClick={() => setOpen(true)}>+ New survey</button>;
  return (
    <form
      className="stack"
      onSubmit={async (e) => {
        e.preventDefault();
        try {
          const s = await api.createSurvey(siteId, { name, kind, captured_on: date || null });
          setOpen(false);
          setName("");
          onCreated(s);
        } catch (err) {
          onError(String(err));
        }
      }}
    >
      <input placeholder="Survey name (e.g. North pit weekly)" value={name} onChange={(e) => setName(e.target.value)} required />
      <div className="row">
        <select value={kind} onChange={(e) => setKind(e.target.value as SurveyKind)}>
          <option value="photo">Photos (Matrice 4T)</option>
          <option value="lidar">LiDAR LAS/LAZ (Zenmuse L2 via Terra)</option>
        </select>
        <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
      </div>
      <div className="row">
        <button type="submit">Create survey</button>
        <button type="button" className="link" onClick={() => setOpen(false)}>Cancel</button>
      </div>
    </form>
  );
}

function SurveyPanel({ survey, onChanged, onError }: { survey: Survey; onChanged: () => void; onError: (e: string) => void }) {
  const [upload, setUpload] = useState<{ done: number; total: number } | null>(null);
  const [ingest, setIngest] = useState<IngestFolder[] | null>(null);
  const editable = ["created", "awaiting_decode", "failed", "completed"].includes(survey.status);
  const accept = survey.kind === "lidar" ? ".las,.laz" : ".jpg,.jpeg,.tif,.tiff,.dng,.png,.txt";

  const onFiles = async (list: FileList | null) => {
    if (!list?.length) return;
    try {
      const files = Array.from(list);
      setUpload({ done: 0, total: files.length });
      const r = await uploadFiles(survey.id, files, (done, total) => setUpload({ done, total }));
      if (r.rejected.length) onError(`Skipped ${r.rejected.length} file(s) of the wrong type, e.g. ${r.rejected[0]}`);
    } catch (e) {
      onError(String(e));
    } finally {
      setUpload(null);
      onChanged();
    }
  };

  return (
    <section>
      <h2>{survey.name}</h2>
      <p className="muted">
        {survey.file_count} files · {fmtBytes(survey.file_bytes)}
        {survey.status_message ? ` · ${survey.status_message}` : ""}
      </p>
      {survey.status === "failed" && <div className="error">{survey.status_message}</div>}
      {survey.status === "awaiting_decode" && (
        <div className="notice">
          <b>Raw L2 mission: decode it in DJI Terra.</b>
          <ol>
            <li>In DJI Terra, open the mission folder <code>{survey.source_folder}</code> from the ingest share.</li>
            <li>Process the point cloud (LiDAR point cloud processing).</li>
            <li>
              Export the point cloud as LAS into <code>{survey.terra_export_folder}</code>.
            </li>
          </ol>
          Processing starts by itself once the export finishes. You can also upload the LAS here.
        </div>
      )}
      {survey.source_folder && survey.status !== "awaiting_decode" && (
        <p className="muted">From ingest folder {survey.source_folder}</p>
      )}

      {editable && (
        <div className="stack">
          <label className="button">
            {survey.kind === "lidar" ? "Add LAS/LAZ files" : "Add photos"}
            <input type="file" multiple accept={accept} hidden onChange={(e) => onFiles(e.target.files)} />
          </label>
          {survey.kind === "photo" && (
            <label className="button secondary">
              Add a whole folder
              <input
                type="file"
                hidden
                // @ts-expect-error non-standard but supported by every current browser
                webkitdirectory=""
                onChange={(e) => onFiles(e.target.files)}
              />
            </label>
          )}
          <button
            className="secondary"
            onClick={async () => {
              try {
                setIngest(await api.ingest());
              } catch (e) {
                onError(String(e));
              }
            }}
          >
            Import from server ingest folder
          </button>
          {ingest && (
            <ul className="ingest">
              {ingest.length === 0 && <li className="muted">Ingest folder is empty</li>}
              {ingest.map((f) => (
                <li key={f.path}>
                  <span>
                    {f.path} <span className="muted">({f.photos} photos, {f.lidar} LiDAR, {fmtBytes(f.bytes)})</span>
                  </span>
                  <button
                    className="link"
                    onClick={async () => {
                      try {
                        await api.importFolder(survey.id, f.path);
                        setIngest(null);
                        onChanged();
                      } catch (e) {
                        onError(String(e));
                      }
                    }}
                  >
                    Import
                  </button>
                </li>
              ))}
            </ul>
          )}
          {upload && (
            <div>
              Uploading {upload.done}/{upload.total}
              <div className="progress">
                <div style={{ width: `${(100 * upload.done) / upload.total}%` }} />
              </div>
            </div>
          )}
          <button
            disabled={!survey.file_count || !!upload}
            onClick={async () => {
              try {
                await api.process(survey.id);
                onChanged();
              } catch (e) {
                onError(String(e));
              }
            }}
          >
            {survey.status === "completed" ? "Reprocess" : "Start processing"}
          </button>
        </div>
      )}

      {survey.status === "completed" && (
        <>
          <Stats survey={survey} />
          <h3>Downloads</h3>
          <ul className="downloads">
            {survey.assets.map((a) => (
              <li key={a.id}>
                <a href={a.url}>{a.kind}</a> <span className="muted">{fmtBytes(a.size_bytes)}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function Stats({ survey }: { survey: Survey }) {
  const s = survey.stats ?? {};
  const d = s.dsm ?? {};
  const rows: [string, string | number | undefined][] = [
    ["Points", s.points?.toLocaleString()],
    ["Ground points", s.ground_points ? `${s.ground_points.toLocaleString()} (${(s.ground_fraction * 100).toFixed(1)}%)` : undefined],
    ["Images", s.images],
    ["Elevation range", d.elev_min !== undefined ? `${d.elev_min.toFixed(2)} to ${d.elev_max.toFixed(2)}` : undefined],
    ["Area covered", d.area_covered ? `${(d.area_covered / (String(d.crs_units ?? "metre").startsWith("met") ? 4046.86 : 43560)).toFixed(2)} acres` : undefined],
    ["Processing time", s.total_seconds ? `${Math.round(s.total_seconds / 60)} min` : undefined],
  ];
  return (
    <table className="stats">
      <tbody>
        {rows
          .filter(([, v]) => v !== undefined)
          .map(([k, v]) => (
            <tr key={k}>
              <td>{k}</td>
              <td>{v}</td>
            </tr>
          ))}
      </tbody>
    </table>
  );
}
