/**
 * The small markup drafts are written in (gap C3). The text stays plain, so versions, comparisons and live
 * editing work as before; it is only rendered here (the preview and the guest page) and in Word.
 *
 * Same rules as backend/app/modules/drafts/markup.py; keep the two in step:
 *   **words**          bold, within one line
 *   #. Text            a clause numbered 1., 2., 3. …
 *   ##. Text           a sub-clause: 1.1, 1.2 …
 *   ###. Text          a sub-sub-clause: 1.1.1 …
 *   | a | b |          a table row; a line of dashes |---|---| after the first row makes it the heading
 */
import type { ReactNode } from "react";

export type Span = { text: string; bold: boolean };
export type Para = { kind: "para"; spans: Span[]; level: number; number: string | null };
export type Table = { kind: "table"; rows: Span[][][]; header: boolean };
export type Block = Para | Table;

const CLAUSE = /^(#{1,3})\.\s+/;
const BOLD = /\*\*(?=\S)(.+?)(?<=\S)\*\*/g;
const SEPARATOR_CELL = /^:?-{3,}:?$/;

export function spans(text: string): Span[] {
  const out: Span[] = [];
  let pos = 0;
  for (const m of text.matchAll(BOLD)) {
    const at = m.index ?? 0;
    if (at > pos) out.push({ text: text.slice(pos, at), bold: false });
    out.push({ text: m[1], bold: true });
    pos = at + m[0].length;
  }
  if (pos < text.length) out.push({ text: text.slice(pos), bold: false });
  return out;
}

export function clauseLevel(line: string): [number, string] {
  const s = line.trimStart();
  const m = CLAUSE.exec(s);
  return m ? [m[1].length, s.slice(m[0].length)] : [0, line];
}

export function isTableRow(line: string): boolean {
  const s = line.trim();
  return s.length >= 2 && s.startsWith("|") && s.endsWith("|");
}

export function cells(line: string): string[] {
  const inner = line.trim().slice(1, -1);
  return inner.split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|"));
}

function isSeparator(line: string): boolean {
  if (!isTableRow(line)) return false;
  const cs = cells(line);
  return cs.some(Boolean) && cs.every((c) => !c || SEPARATOR_CELL.test(c));
}

class Numbering {
  counts = [0, 0, 0];
  next(level: number): string {
    const i = level - 1;
    for (let j = 0; j < i; j++) if (this.counts[j] === 0) this.counts[j] = 1; // "##." before any "#."
    this.counts[i] += 1;
    for (let j = i + 1; j < 3; j++) this.counts[j] = 0;
    const nums = this.counts.slice(0, i + 1).map(String);
    return level === 1 ? `${nums[0]}.` : nums.join(".");
  }
}

export function parse(text: string): Block[] {
  const blocks: Block[] = [];
  const numbering = new Numbering();
  let table: Table | null = null;
  let rowsSeen = 0;
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trimEnd();
    if (isTableRow(line)) {
      if (!table) {
        table = { kind: "table", rows: [], header: false };
        rowsSeen = 0;
        blocks.push(table);
      }
      if (isSeparator(line)) {
        if (rowsSeen === 1) table.header = true;
        continue;
      }
      table.rows.push(cells(line).map(spans));
      rowsSeen += 1;
      continue;
    }
    table = null;
    if (!line.trim()) continue;
    const [level, rest] = clauseLevel(line);
    if (level) blocks.push({ kind: "para", spans: spans(rest), level, number: numbering.next(level) });
    else blocks.push({ kind: "para", spans: spans(line.trim()), level: 0, number: null });
  }
  return blocks;
}

function Runs({ spans: ss }: { spans: Span[] }) {
  const out: ReactNode[] = ss.map((s, i) => (s.bold ? <strong key={i}>{s.text}</strong> : <span key={i}>{s.text}</span>));
  return <>{out}</>;
}

/** The draft as a reader sees it: numbered clauses, bold words and tables. Never injects HTML. */
export function MarkupView({ text, className }: { text: string; className?: string }) {
  const blocks = parse(text);
  if (!blocks.length) return <p className="muted">Nothing written yet.</p>;
  return (
    <div className={`markup ${className ?? ""}`}>
      {blocks.map((b, i) =>
        b.kind === "table" ? (
          <table key={i} className="markup-table">
            <tbody>
              {b.rows.map((row, r) => {
                const width = Math.max(...b.rows.map((x) => x.length));
                const Cell = b.header && r === 0 ? "th" : "td";
                return (
                  <tr key={r}>
                    {Array.from({ length: width }, (_, c) => (
                      <Cell key={c}>
                        <Runs spans={row[c] ?? []} />
                      </Cell>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        ) : b.level ? (
          <p key={i} className={`markup-clause markup-l${b.level}`}>
            <span className="markup-num">{b.number}</span>
            <span>
              <Runs spans={b.spans} />
            </span>
          </p>
        ) : (
          <p key={i} className="markup-para">
            <Runs spans={b.spans} />
          </p>
        ),
      )}
    </div>
  );
}

/** How to format a draft, in plain words (shown from the editor). */
export function FormattingHelp() {
  return (
    <div className="fmt-help">
      <p>Drafts are plain text. A few marks turn into formatting in the preview, in Word and on the guest page.</p>
      <table>
        <tbody>
          <tr>
            <td>
              <code>**Term.**</code>
            </td>
            <td>
              Bold: <strong>Term.</strong> Keep it on one line.
            </td>
          </tr>
          <tr>
            <td>
              <code>#. Payment</code>
            </td>
            <td>A numbered clause: 1., 2., 3. The numbers update by themselves.</td>
          </tr>
          <tr>
            <td>
              <code>##. Within 30 days</code>
            </td>
            <td>A sub-clause: 1.1, 1.2. Use ###. for 1.1.1.</td>
          </tr>
          <tr>
            <td>
              <code>| Item | Fee |</code>
              <br />
              <code>|---|---|</code>
              <br />
              <code>| Audit | ₹50,000 |</code>
            </td>
            <td>A table. One row per line. The line of dashes makes the first row the heading.</td>
          </tr>
        </tbody>
      </table>
      <p className="muted small">Leave an empty line between paragraphs. Write [square brackets] for blanks to fill in.</p>
    </div>
  );
}
