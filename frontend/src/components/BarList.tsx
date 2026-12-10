import { useState } from "react";

/**
 * Single-series horizontal bar chart (magnitude by category). One hue, so no legend box:
 * the card title names the series. Values are direct-labelled at the bar end, each bar has a
 * hover/focus tooltip, and a table view is one click away.
 */
export function BarList({ data, label, valueLabel = "Count", format = (v: number) => String(v) }: {
  data: { key: string; label: string; value: number }[];
  label: string;
  valueLabel?: string;
  format?: (v: number) => string;
}) {
  const [asTable, setAsTable] = useState(false);
  const [hover, setHover] = useState<string | null>(null);
  const max = Math.max(1, ...data.map((d) => d.value));
  const total = data.reduce((a, d) => a + d.value, 0);

  if (data.length === 0) return <p className="empty">No data yet.</p>;

  return (
    <div className="barlist">
      <button type="button" className="link-btn barlist-toggle" onClick={() => setAsTable((t) => !t)}>
        {asTable ? "Show chart" : "Show table"}
      </button>
      {asTable ? (
        <table className="table compact">
          <caption className="sr-only">{label}</caption>
          <thead><tr><th>Category</th><th className="num">{valueLabel}</th><th className="num">Share</th></tr></thead>
          <tbody>
            {data.map((d) => (
              <tr key={d.key}>
                <td>{d.label}</td>
                <td className="num">{format(d.value)}</td>
                <td className="num">{total ? Math.round((100 * d.value) / total) : 0}%</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <ul className="bars" aria-label={label}>
          {data.map((d) => (
            <li
              key={d.key}
              className={`bar-row ${hover && hover !== d.key ? "dim" : ""}`}
              tabIndex={0}
              onMouseEnter={() => setHover(d.key)}
              onMouseLeave={() => setHover(null)}
              onFocus={() => setHover(d.key)}
              onBlur={() => setHover(null)}
              aria-label={`${d.label}: ${format(d.value)}`}
            >
              <span className="bar-label">{d.label}</span>
              <span className="bar-track">
                <span className="bar-fill" style={{ width: `${(100 * d.value) / max}%` }} />
              </span>
              <span className="bar-value">{format(d.value)}</span>
              {hover === d.key && (
                <span role="tooltip" className="tooltip">
                  <strong>{d.label}</strong>
                  <span>{valueLabel}: {format(d.value)} ({total ? Math.round((100 * d.value) / total) : 0}% of {format(total)})</span>
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
