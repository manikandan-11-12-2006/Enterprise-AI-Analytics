import React from "react";

function renderInline(text, keyPrefix = "inl") {
  if (!text) return null;
  const parts = [];
  // Match **bold**, `code`, or *italic* safely without dangerouslySetInnerHTML
  const regex = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*\n]+\*)/g;
  let lastIndex = 0;
  let match;
  let i = 0;
  while ((match = regex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parts.push(text.slice(lastIndex, match.index));
    }
    const token = match[0];
    if (token.startsWith("**") && token.endsWith("**")) {
      parts.push(<strong key={`${keyPrefix}-b-${i++}`}>{token.slice(2, -2)}</strong>);
    } else if (token.startsWith("`") && token.endsWith("`")) {
      parts.push(
        <code key={`${keyPrefix}-c-${i++}`} className="md-inline-code">
          {token.slice(1, -1)}
        </code>
      );
    } else if (token.startsWith("*") && token.endsWith("*")) {
      parts.push(<em key={`${keyPrefix}-i-${i++}`}>{token.slice(1, -1)}</em>);
    } else {
      parts.push(token);
    }
    lastIndex = regex.lastIndex;
  }
  if (lastIndex < text.length) {
    parts.push(text.slice(lastIndex));
  }
  return parts;
}

function renderBlocks(markdownText, blockKeyPrefix = "blk") {
  const lines = markdownText.split(/\r?\n/);
  const elements = [];
  let idx = 0;
  let keyCounter = 0;

  while (idx < lines.length) {
    const line = lines[idx];
    const trimmed = line.trim();

    if (!trimmed) {
      idx += 1;
      continue;
    }

    // Horizontal rule
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      elements.push(<hr key={`${blockKeyPrefix}-hr-${keyCounter++}`} className="md-hr" />);
      idx += 1;
      continue;
    }

    // Headings (#, ##, ###, ####)
    const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      const level = headingMatch[1].length;
      const headingText = headingMatch[2];
      const Tag = level <= 2 ? "h3" : "h4";
      elements.push(
        <Tag key={`${blockKeyPrefix}-h-${keyCounter++}`} className={`md-h md-h${level}`}>
          {renderInline(headingText, `${blockKeyPrefix}-h-${keyCounter}`)}
        </Tag>
      );
      idx += 1;
      continue;
    }

    // Markdown table
    if (
      trimmed.startsWith("|") &&
      idx + 1 < lines.length &&
      /^\s*\|?[\s:-]+\|/.test(lines[idx + 1])
    ) {
      const parseRow = (rowStr) =>
        rowStr
          .trim()
          .replace(/^\|/, "")
          .replace(/\|$/, "")
          .split("|")
          .map((c) => c.trim());
      const headers = parseRow(trimmed);
      idx += 2; // skip header + separator
      const rows = [];
      while (idx < lines.length && lines[idx].trim().startsWith("|")) {
        rows.push(parseRow(lines[idx]));
        idx += 1;
      }
      elements.push(
        <div key={`${blockKeyPrefix}-tbl-${keyCounter++}`} className="md-table-wrap">
          <table className="md-table">
            <thead>
              <tr>
                {headers.map((h, hi) => (
                  <th key={hi}>{renderInline(h, `${blockKeyPrefix}-th-${hi}`)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, ri) => (
                <tr key={ri}>
                  {headers.map((_, ci) => (
                    <td key={ci}>{renderInline(r[ci] || "", `${blockKeyPrefix}-td-${ri}-${ci}`)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    // Unordered or ordered list
    if (/^\s*([*-]|\d+\.)\s+/.test(line)) {
      const isOrdered = /^\s*\d+\.\s+/.test(line);
      const ListTag = isOrdered ? "ol" : "ul";
      const items = [];
      while (idx < lines.length && /^\s*([*-]|\d+\.)\s+/.test(lines[idx])) {
        const itemLine = lines[idx];
        const indentMatch = itemLine.match(/^(\s*)([*-]|\d+\.)\s+(.*)$/);
        const indentSpaces = indentMatch ? indentMatch[1].length : 0;
        const itemText = indentMatch ? indentMatch[3] : itemLine.trim();
        items.push({ text: itemText, nested: indentSpaces >= 2 });
        idx += 1;
      }
      elements.push(
        <ListTag key={`${blockKeyPrefix}-list-${keyCounter++}`} className="md-list">
          {items.map((it, ii) => (
            <li key={ii} className={it.nested ? "md-li-nested" : ""}>
              {renderInline(it.text, `${blockKeyPrefix}-li-${keyCounter}-${ii}`)}
            </li>
          ))}
        </ListTag>
      );
      continue;
    }

    // Paragraph (collect consecutive non-empty plain lines)
    const paraLines = [];
    while (
      idx < lines.length &&
      lines[idx].trim() &&
      !/^(#{1,4})\s+/.test(lines[idx].trim()) &&
      !/^(-{3,}|\*{3,}|_{3,})$/.test(lines[idx].trim()) &&
      !/^\s*([*-]|\d+\.)\s+/.test(lines[idx]) &&
      !lines[idx].trim().startsWith("|")
    ) {
      paraLines.push(lines[idx].trim());
      idx += 1;
    }
    if (paraLines.length > 0) {
      elements.push(
        <p key={`${blockKeyPrefix}-p-${keyCounter++}`} className="md-p">
          {renderInline(paraLines.join(" "), `${blockKeyPrefix}-p-${keyCounter}`)}
        </p>
      );
    }
  }

  return elements;
}

export default function FormattedMessage({ text }) {
  if (!text) return null;
  // Split fenced code blocks ```lang ... ```
  const segments = [];
  const fenceRegex = /```([a-zA-Z0-9_-]*)\r?\n([\s\S]*?)```/g;
  let lastIndex = 0;
  let match;
  let idx = 0;

  while ((match = fenceRegex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      segments.push({ type: "md", content: text.slice(lastIndex, match.index), key: idx++ });
    }
    segments.push({
      type: "code",
      lang: match[1] || "text",
      content: match[2].replace(/\n$/, ""),
      key: idx++,
    });
    lastIndex = fenceRegex.lastIndex;
  }
  if (lastIndex < text.length) {
    segments.push({ type: "md", content: text.slice(lastIndex), key: idx++ });
  }

  return (
    <div className="md-root">
      {segments.map((seg) =>
        seg.type === "code" ? (
          <div key={`seg-${seg.key}`} className="md-code-wrap">
            {seg.lang && seg.lang !== "text" && <div className="md-code-lang">{seg.lang}</div>}
            <pre className="md-code-block">
              <code>{seg.content}</code>
            </pre>
          </div>
        ) : (
          <React.Fragment key={`seg-${seg.key}`}>
            {renderBlocks(seg.content, `seg-${seg.key}`)}
          </React.Fragment>
        )
      )}
    </div>
  );
}
