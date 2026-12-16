import React, { useRef } from "react";

const SERIES_COLORS = ["#38bdf8", "#818cf8", "#34d399", "#fbbf24"];

export function exportRowsToCsv(rows, filenameHint = "eaa-results") {
  if (!Array.isArray(rows) || rows.length === 0) return;
  const columns = Array.from(
    rows.reduce((acc, row) => {
      Object.keys(row || {}).forEach((k) => acc.add(k));
      return acc;
    }, new Set())
  );
  const escapeCell = (val) => {
    const str = val === null || val === undefined ? "" : String(val);
    return /[",\n\r]/.test(str) ? `"${str.replace(/"/g, '""')}"` : str;
  };
  const lines = [
    columns.map(escapeCell).join(","),
    ...rows.map((r) => columns.map((c) => escapeCell(r?.[c])).join(",")),
  ];
  const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const slug = String(filenameHint)
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "")
    .slice(0, 40) || "eaa-results";
  const a = document.createElement("a");
  a.href = url;
  a.download = `${slug}.csv`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function toFiniteNumber(value) {
  if (value === null || value === undefined || typeof value === "boolean") {
    return null;
  }
  if (typeof value === "number") {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value === "string") {
    const cleaned = value.trim().replace(/,/g, "");
    if (!cleaned) return null;
    const parsed = Number(cleaned);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

export function formatMetricValue(value) {
  const num = toFiniteNumber(value);
  if (num === null) return "—";
  if (Number.isInteger(num)) {
    return num.toLocaleString();
  }
  return num.toLocaleString(undefined, {
    minimumFractionDigits: 0,
    maximumFractionDigits: 4,
  });
}

function formatAxisLabel(raw) {
  const text = String(raw ?? "");
  const isoMatch = text.match(/^(\d{4}-\d{2}-\d{2})T/);
  if (isoMatch) {
    return isoMatch[1];
  }
  return text.length > 14 ? `${text.slice(0, 12)}…` : text;
}

function ChartLegend({ series }) {
  if (!Array.isArray(series) || series.length === 0) return null;
  return (
    <div className="chart-legend">
      {series.map((s, idx) => (
        <span key={s.name} className="legend-item mono">
          <span
            className="legend-swatch"
            style={{ backgroundColor: SERIES_COLORS[idx % SERIES_COLORS.length] }}
          />
          {s.name}
        </span>
      ))}
    </div>
  );
}

export function ComparisonSummary({ comparison }) {
  if (!comparison) return null;
  const { entity_comparison: ent, measure_comparison: meas } = comparison;
  if (!ent && !meas) return null;

  return (
    <div className="comparison-card">
      <div className="alert-title" style={{ color: "#7dd3fc" }}>
        Comparison Summary
      </div>
      {ent && (
        <div className="item-box" style={{ marginBottom: meas ? 8 : 0 }}>
          <div>
            <strong>{ent.compared_entity.label}</strong> ({formatMetricValue(ent.compared_entity.value)})
            {" vs. baseline "}
            <strong>{ent.baseline_entity.label}</strong> ({formatMetricValue(ent.baseline_entity.value)})
          </div>
          <div className="mono" style={{ marginTop: 4 }}>
            Absolute diff: {formatMetricValue(ent.absolute_difference)}
            {ent.percentage_difference !== null
              ? ` (${ent.percentage_difference > 0 ? "+" : ""}${ent.percentage_difference}%)`
              : ""}
          </div>
          {ent.zero_denominator_note && (
            <div className="mono" style={{ color: "#fde68a", marginTop: 2 }}>
              {ent.zero_denominator_note}
            </div>
          )}
        </div>
      )}
      {meas && (
        <div className="item-box">
          <div>
            <strong>Measures:</strong> {meas.primary_measure} vs. {meas.baseline_measure}
          </div>
          {meas.unit_compatibility_note && (
            <div className="mono" style={{ color: "#fde68a", marginTop: 4 }}>
              {meas.unit_compatibility_note}
            </div>
          )}
          {meas.units_compatible && meas.rows?.length > 0 && (
            <div className="mono" style={{ marginTop: 4 }}>
              {meas.rows.slice(0, 3).map((r) => (
                <div key={r.label}>
                  {r.label}: diff {formatMetricValue(r.absolute_difference)}
                  {r.percentage_difference !== null
                    ? ` (${r.percentage_difference > 0 ? "+" : ""}${r.percentage_difference}%)`
                    : ""}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function QueryStatusBanner({ queryResult, cubeMetadata, formattedResult }) {
  const qStatus = queryResult?.status;
  if (qStatus === "error" || qStatus === "rejected" || qStatus === "forbidden") {
    const isError = qStatus === "error";
    const unsupported = queryResult?.unsupported_members || [];
    const denied = queryResult?.denied_members || [];
    return (
      <div className={`alert-box ${isError ? "err" : "warn"}`}>
        <div className="alert-title">
          Query {qStatus.toUpperCase()}
          {queryResult?.error_code ? ` (${queryResult.error_code})` : ""}
        </div>
        <div>{queryResult?.message || "Query could not be executed."}</div>
        {unsupported.length > 0 && (
          <div className="mono" style={{ marginTop: 4 }}>
            Unsupported: {unsupported.join(", ")}
          </div>
        )}
        {denied.length > 0 && (
          <div className="mono" style={{ marginTop: 4 }}>
            Denied: {denied.join(", ")}
          </div>
        )}
      </div>
    );
  }

  if (cubeMetadata && cubeMetadata.valid === false) {
    const unsupported = cubeMetadata.unsupported_members || [];
    return (
      <div className={`alert-box ${cubeMetadata.error_code === "CUBE_CORE_UNAVAILABLE" ? "err" : "warn"}`}>
        <div className="alert-title">
          Metadata Validation Failed
          {cubeMetadata.error_code ? ` (${cubeMetadata.error_code})` : ""}
        </div>
        <div>{cubeMetadata.message || "Requested Cube members are not valid."}</div>
        {unsupported.length > 0 && (
          <div className="mono" style={{ marginTop: 4 }}>
            Unsupported: {unsupported.join(", ")}
          </div>
        )}
      </div>
    );
  }

  if (formattedResult?.status === "success" && formattedResult?.chart_type === "none") {
    return (
      <div className="alert-box info">
        <div>{formattedResult.summary || "No matching records returned."}</div>
      </div>
    );
  }

  return null;
}

export function KpiCard({ metric, value, dataSource }) {
  return (
    <div className="kpi-box">
      <div className="kpi-meta mono">
        <span>{metric}</span>
        <span className="pill info">{dataSource || "Unknown"}</span>
      </div>
      <div className="kpi-value">{formatMetricValue(value)}</div>
    </div>
  );
}

export function BarChart({ title, labels, series, dataSource }) {
  const activeSeries = (series || []).slice(0, 4).filter((s) => Array.isArray(s?.values));
  if (!activeSeries.length || !Array.isArray(labels) || labels.length === 0) {
    return <div className="empty-note">No bar chart data available.</div>;
  }

  const parsedSeries = activeSeries.map((s) => ({
    name: s.name,
    values: s.values.map(toFiniteNumber),
  }));
  const allFinite = parsedSeries.flatMap((s) => s.values).filter((v) => v !== null);
  if (allFinite.length === 0) {
    return <div className="empty-note">No numeric values available for bar chart.</div>;
  }

  const minVal = Math.min(0, ...allFinite);
  const maxVal = Math.max(0, ...allFinite);
  const span = maxVal - minVal || 1;

  const width = 460;
  const height = 185;
  const padLeft = 36;
  const padRight = 16;
  const padTop = 22;
  const padBottom = 34;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;
  const zeroY = padTop + (maxVal / span) * plotH;

  const slotW = plotW / labels.length;
  const groupPad = 6;
  const subBarW = Math.max(
    8,
    Math.min(38, (slotW - groupPad) / parsedSeries.length - 2)
  );

  return (
    <div className="chart-card">
      <div className="chart-header mono">
        <span>{title || parsedSeries.map((s) => s.name).join(" vs ")}</span>
        <span>{dataSource || "Unknown"}</span>
      </div>
      <ChartLegend series={parsedSeries} />
      <svg width="100%" viewBox={`0 0 ${width} ${height}`} className="chart-svg">
        <line x1={padLeft} y1={zeroY} x2={width - padRight} y2={zeroY} stroke="#334155" strokeWidth="1" />
        {labels.map((lbl, idx) => {
          const cx = padLeft + idx * slotW + slotW / 2;
          const totalGroupW = parsedSeries.length * (subBarW + 2) - 2;
          const startX = cx - totalGroupW / 2;
          const labelStep = labels.length > 8 ? Math.ceil(labels.length / 6) : 1;
          const showLabel = idx % labelStep === 0;

          return (
            <g key={`${lbl}-${idx}`}>
              {parsedSeries.map((s, sIdx) => {
                const val = s.values[idx];
                const bx = startX + sIdx * (subBarW + 2);
                const color = SERIES_COLORS[sIdx % SERIES_COLORS.length];

                if (val === null) {
                  return (
                    <text
                      key={`${s.name}-${idx}`}
                      x={bx + subBarW / 2}
                      y={zeroY - 4}
                      textAnchor="middle"
                      fill="#64748b"
                      fontSize="8.5"
                    >
                      —
                    </text>
                  );
                }

                const barH = Math.max(val === 0 ? 2 : 4, Math.abs(val / span) * plotH);
                const y = val >= 0 ? zeroY - barH : zeroY;

                return (
                  <g key={`${s.name}-${idx}`}>
                    <rect x={bx} y={y} width={subBarW} height={barH} rx="3" fill={color}>
                      <title>{`${lbl} (${s.name}): ${formatMetricValue(val)}`}</title>
                    </rect>
                    {parsedSeries.length <= 2 && (
                      <text
                        x={bx + subBarW / 2}
                        y={val >= 0 ? Math.max(12, y - 4) : Math.min(height - 22, y + barH + 10)}
                        textAnchor="middle"
                        fill="#cbd5e1"
                        fontSize="8"
                      >
                        {formatMetricValue(val)}
                      </text>
                    )}
                  </g>
                );
              })}
              {showLabel && (
                <text x={cx} y={height - 10} textAnchor="middle" fill="#94a3b8" fontSize="9">
                  {formatAxisLabel(lbl)}
                </text>
              )}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

export function LineChart({ title, labels, series, dataSource }) {
  const activeSeries = (series || []).slice(0, 4).filter((s) => Array.isArray(s?.values));
  if (!activeSeries.length || !Array.isArray(labels) || labels.length === 0) {
    return <div className="empty-note">No line chart data available.</div>;
  }

  const parsedSeries = activeSeries.map((s) => ({
    name: s.name,
    values: s.values.map(toFiniteNumber),
  }));
  const allFinite = parsedSeries.flatMap((s) => s.values).filter((v) => v !== null);
  if (allFinite.length === 0) {
    return <div className="empty-note">No numeric values available for line chart.</div>;
  }

  const minVal = Math.min(...allFinite);
  const maxVal = Math.max(...allFinite);
  const span = maxVal - minVal || 1;

  const width = 460;
  const height = 185;
  const padLeft = 40;
  const padRight = 20;
  const padTop = 22;
  const padBottom = 34;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;
  const labelStep = labels.length > 6 ? Math.ceil(labels.length / 5) : 1;

  return (
    <div className="chart-card">
      <div className="chart-header mono">
        <span>{title || parsedSeries.map((s) => s.name).join(" vs ")}</span>
        <span>{dataSource || "Unknown"}</span>
      </div>
      <ChartLegend series={parsedSeries} />
      <svg width="100%" viewBox={`0 0 ${width} ${height}`} className="chart-svg">
        <line
          x1={padLeft}
          y1={height - padBottom}
          x2={width - padRight}
          y2={height - padBottom}
          stroke="#334155"
          strokeWidth="1"
        />
        {parsedSeries.map((s, sIdx) => {
          const color = SERIES_COLORS[sIdx % SERIES_COLORS.length];
          const points = labels.map((lbl, idx) => {
            const val = s.values[idx];
            const x =
              labels.length === 1
                ? padLeft + plotW / 2
                : padLeft + (idx / (labels.length - 1)) * plotW;
            const y =
              val === null
                ? null
                : maxVal === minVal
                ? padTop + plotH / 2
                : padTop + ((maxVal - val) / span) * plotH;
            return { lbl, val, x, y };
          });

          const pathSegments = [];
          let currentSegment = [];
          for (const pt of points) {
            if (pt.y === null) {
              if (currentSegment.length > 0) {
                pathSegments.push(currentSegment);
                currentSegment = [];
              }
            } else {
              currentSegment.push(pt);
            }
          }
          if (currentSegment.length > 0) {
            pathSegments.push(currentSegment);
          }

          return (
            <g key={s.name}>
              {pathSegments.map((seg, segIdx) => {
                if (seg.length < 2) return null;
                const d = seg
                  .map((p, pIdx) => `${pIdx === 0 ? "M" : "L"} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`)
                  .join(" ");
                return (
                  <path
                    key={segIdx}
                    d={d}
                    fill="none"
                    stroke={color}
                    strokeWidth="2.2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                );
              })}
              {points.map((pt, idx) =>
                pt.y !== null ? (
                  <g key={`${s.name}-${idx}`}>
                    <circle cx={pt.x} cy={pt.y} r="3.8" fill={color} stroke="#0f172a" strokeWidth="1.5">
                      <title>{`${pt.lbl} (${s.name}): ${formatMetricValue(pt.val)}`}</title>
                    </circle>
                    {parsedSeries.length === 1 && (
                      <text
                        x={pt.x}
                        y={Math.max(12, pt.y - 8)}
                        textAnchor="middle"
                        fill="#cbd5e1"
                        fontSize="8.5"
                      >
                        {formatMetricValue(pt.val)}
                      </text>
                    )}
                  </g>
                ) : null
              )}
            </g>
          );
        })}
        {labels.map((lbl, idx) => {
          const showLabel = idx % labelStep === 0 || idx === labels.length - 1;
          if (!showLabel) return null;
          const x =
            labels.length === 1
              ? padLeft + plotW / 2
              : padLeft + (idx / (labels.length - 1)) * plotW;
          return (
            <text key={`${lbl}-${idx}`} x={x} y={height - 10} textAnchor="middle" fill="#94a3b8" fontSize="9">
              {formatAxisLabel(lbl)}
            </text>
          );
        })}
      </svg>
    </div>
  );
}

export function DataTable({ rows }) {
  if (!Array.isArray(rows) || rows.length === 0) {
    return <div className="empty-note">No tabular rows returned.</div>;
  }

  const columns = Array.from(
    rows.reduce((acc, row) => {
      Object.keys(row || {}).forEach((k) => acc.add(k));
      return acc;
    }, new Set())
  );

  return (
    <div className="table-scroll">
      <table>
        <thead>
          <tr>
            {columns.map((col) => (
              <th key={col}>{col}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, idx) => (
            <tr key={idx}>
              {columns.map((col) => {
                const raw = row?.[col];
                const display =
                  raw === null || raw === undefined || raw === ""
                    ? "—"
                    : String(raw);
                return <td key={col}>{display}</td>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function VisualizationPanel({
  formattedResult,
  queryResult,
  cubeMetadata,
  question = "",
  onPin,
  isPinned = false,
  compact = false,
}) {
  const panelRef = useRef(null);
  const rows = formattedResult?.rows?.length ? formattedResult.rows : queryResult?.rows || [];
  const dataSource =
    formattedResult?.data_source || queryResult?.data_source || cubeMetadata?.execution_backend || "Unknown";

  const hasChart =
    formattedResult?.status === "success" &&
    formattedResult?.chart_data &&
    formattedResult?.chart_type !== "none";

  function handleExportSvg() {
    const svg = panelRef.current?.querySelector(".chart-box svg");
    if (!svg) return;
    const serializer = new XMLSerializer();
    const source = serializer.serializeToString(svg);
    const blob = new Blob([source], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "eaa-chart.svg";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="viz-panel" ref={panelRef}>
      {!compact && (rows.length > 0 || hasChart) && (
        <div className="viz-toolbar">
          {rows.length > 0 && (
            <button
              type="button"
              className="btn secondary mini"
              onClick={() => exportRowsToCsv(rows, question || "eaa-results")}
            >
              Export CSV
            </button>
          )}
          {hasChart && formattedResult.chart_type !== "kpi" && (
            <button type="button" className="btn secondary mini" onClick={handleExportSvg}>
              Export Chart SVG
            </button>
          )}
          {onPin && (
            <button
              type="button"
              className={`btn secondary mini ${isPinned ? "pinned-active" : ""}`}
              onClick={onPin}
              disabled={isPinned}
            >
              {isPinned ? "Pinned ✓" : "Pin to Dashboard"}
            </button>
          )}
        </div>
      )}
      <QueryStatusBanner
        queryResult={queryResult}
        cubeMetadata={cubeMetadata}
        formattedResult={formattedResult}
      />

      {formattedResult?.summary && formattedResult?.chart_type !== "none" && (
        <div className="viz-summary">{formattedResult.summary}</div>
      )}

      <ComparisonSummary comparison={formattedResult?.comparison} />

      {hasChart && formattedResult.chart_type === "kpi" && formattedResult.chart_data.kpi && (
        <KpiCard
          metric={formattedResult.chart_data.kpi.metric}
          value={formattedResult.chart_data.kpi.value}
          dataSource={dataSource}
        />
      )}

      {hasChart && formattedResult.chart_type === "bar" && (
        <BarChart
          title={formattedResult.chart_data.series?.map((s) => s.name).join(" vs ")}
          labels={formattedResult.chart_data.labels}
          series={formattedResult.chart_data.series}
          dataSource={dataSource}
        />
      )}

      {hasChart && formattedResult.chart_type === "line" && (
        <LineChart
          title={formattedResult.chart_data.series?.map((s) => s.name).join(" vs ")}
          labels={formattedResult.chart_data.labels}
          series={formattedResult.chart_data.series}
          dataSource={dataSource}
        />
      )}

      {rows.length > 0 && <DataTable rows={rows} />}
    </div>
  );
}
