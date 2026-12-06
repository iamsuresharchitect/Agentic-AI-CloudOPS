// Convert solution.md (plus the included SETUP.md) into docs/solution/CloudOps-Agent-Solution.docx
// Usage: NODE_PATH=<dir with node_modules> node docs/solution/build/make_docx.js
const fs = require("fs");
const path = require("path");
const {
  Document, Packer, Paragraph, TextRun, HeadingLevel, Table, TableRow, TableCell, WidthType, ShadingType,
  BorderStyle, ImageRun, AlignmentType, LevelFormat, PageNumber, Footer, Header, TableOfContents, PageBreak,
} = require("docx");

const HERE = __dirname;
const OUT = path.join(HERE, "..", "CloudOps-Agent-Solution.docx");
const FONT = "Segoe UI";
const MONO = "Consolas";
const ACCENT = "0B7A71";
const MUTED = "566A67";
const PAGE_W = 11906, MARGIN = 1247; // A4, 0.87 in margins
const TEXT_W = PAGE_W - 2 * MARGIN;

// ---------------------------------------------------------------------------------------------------------------
// Markdown loading (with include + heading shift for the setup guide)
// ---------------------------------------------------------------------------------------------------------------
function load(file) {
  const raw = fs.readFileSync(file, "utf8").replace(/\r\n/g, "\n");
  const out = [];
  let inCode = false;
  for (const line of raw.split("\n")) {
    if (line.trimStart().startsWith("```")) inCode = !inCode;
    const inc = !inCode && line.match(/^<!-- include: (.+) -->$/);
    if (inc) {
      const sub = fs.readFileSync(path.resolve(path.dirname(file), inc[1]), "utf8").replace(/\r\n/g, "\n").split("\n");
      let subCode = false, first = true;
      for (const s of sub) {
        if (s.trimStart().startsWith("```")) subCode = !subCode;
        if (!subCode && first && /^# /.test(s)) { first = false; continue; } // drop the guide's own title
        out.push(s);
      }
      continue;
    }
    out.push(line);
  }
  return out;
}

function frontMatter(lines) {
  const meta = {};
  if (lines[0] !== "---") return [meta, lines];
  let i = 1;
  for (; lines[i] !== "---"; i++) {
    const m = lines[i].match(/^(\w+):\s*(.*)$/);
    if (m) meta[m[1]] = m[2];
  }
  return [meta, lines.slice(i + 1)];
}

// ---------------------------------------------------------------------------------------------------------------
// Inline formatting: **bold**, *italic*, `code`, [text](link)
// ---------------------------------------------------------------------------------------------------------------
function runs(text, base = {}) {
  text = text.replace(/\[([^\]]+)\]\(([^)]+)\)/g, "$1");
  const parts = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`|(?<![\w\-*])\*[^*\s][^*]*[^*\s]\*(?![\w*]))/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) parts.push(new TextRun({ text: text.slice(last, m.index), font: FONT, ...base }));
    const tok = m[0];
    if (tok.startsWith("**`") && tok.endsWith("`**")) parts.push(new TextRun({ text: tok.slice(3, -3), bold: true, font: MONO, ...base, size: (base.size || 21) - 2, color: "1F4F4A" }));
    else if (tok.startsWith("**")) {
      tok.slice(2, -2).split(/(`[^`]+`)/).filter(Boolean).forEach((seg) => parts.push(seg.startsWith("`")
        ? new TextRun({ text: seg.slice(1, -1), bold: true, font: MONO, ...base, size: (base.size || 21) - 2, color: "1F4F4A" })
        : new TextRun({ text: seg, bold: true, font: FONT, ...base })));
    }
    else if (tok.startsWith("`")) parts.push(new TextRun({ text: tok.slice(1, -1), font: MONO, ...base, size: (base.size || 21) - 2, color: "1F4F4A" }));
    else parts.push(new TextRun({ text: tok.slice(1, -1), italics: true, font: FONT, ...base }));
    last = m.index + tok.length;
  }
  if (last < text.length) parts.push(new TextRun({ text: text.slice(last), font: FONT, ...base }));
  return parts;
}

// ---------------------------------------------------------------------------------------------------------------
// Block builders
// ---------------------------------------------------------------------------------------------------------------
const border = { style: BorderStyle.SINGLE, size: 4, color: "C6D3D1" };
const borders = { top: border, bottom: border, left: border, right: border };

function table(rows) {
  const cells = rows.map((r) => r.replace(/^\||\|$/g, "").split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|")));
  const header = cells[0];
  const body = cells.slice(2);
  const n = header.length;
  // column widths proportional to content length, clamped
  const len = header.map((_, j) => Math.min(60, Math.max(8, ...cells.filter((_, i) => i !== 1).map((r) => (r[j] || "").length))));
  const sum = len.reduce((a, b) => a + b, 0);
  const widths = len.map((l) => Math.floor((l / sum) * TEXT_W));
  widths[n - 1] += TEXT_W - widths.reduce((a, b) => a + b, 0);
  const mk = (r, isHead) => new TableRow({
    tableHeader: isHead,
    cantSplit: true,
    children: header.map((_, j) => new TableCell({
      borders,
      width: { size: widths[j], type: WidthType.DXA },
      shading: isHead ? { fill: "E3F3F1", type: ShadingType.CLEAR, color: "auto" } : undefined,
      margins: { top: 60, bottom: 60, left: 100, right: 100 },
      children: [new Paragraph({ spacing: { before: 0, after: 0 }, children: runs(r[j] || "", { size: 17, bold: isHead || undefined }) })],
    })),
  });
  return new Table({
    width: { size: TEXT_W, type: WidthType.DXA },
    columnWidths: widths,
    rows: [mk(header, true), ...body.map((r) => mk(r, false))],
  });
}

function codeBlock(lines, extraIndent = 0) {
  return lines.map((l, i) => new Paragraph({
    shading: { fill: "F1F4F4", type: ShadingType.CLEAR, color: "auto" },
    border: {
      left: { style: BorderStyle.SINGLE, size: 12, color: ACCENT, space: 6 },
      ...(i === 0 ? { top: { style: BorderStyle.SINGLE, size: 2, color: "F1F4F4", space: 2 } } : {}),
      ...(i === lines.length - 1 ? { bottom: { style: BorderStyle.SINGLE, size: 2, color: "F1F4F4", space: 2 } } : {}),
    },
    spacing: { before: 0, after: i === lines.length - 1 ? 160 : 0, line: 250 },
    indent: { left: 120 + extraIndent },
    keepLines: true,
    keepNext: i < lines.length - 1 && lines.length < 25,
    children: [new TextRun({ text: l.length ? l : " ", font: MONO, size: 16, color: "142321" })],
  }));
}

function image(src, alt) {
  const file = path.resolve(HERE, src);
  const data = fs.readFileSync(file);
  const w = 640, h = Math.round(640 * 1080 / 1920);
  return new Paragraph({
    alignment: AlignmentType.CENTER, spacing: { before: 120, after: 60 }, keepNext: true,
    children: [new ImageRun({ type: "jpg", data, transformation: { width: w, height: h }, altText: { title: alt, description: alt, name: alt } })],
  });
}

// ---------------------------------------------------------------------------------------------------------------
// Main conversion
// ---------------------------------------------------------------------------------------------------------------
const [meta, lines] = frontMatter(load(path.join(HERE, "solution.md")));
const blocks = [];
let listCounter = 0;
let i = 0;
let h1count = 0;
while (i < lines.length) {
  const line = lines[i];
  if (line.startsWith("```")) {
    const code = [];
    i++;
    while (i < lines.length && !lines[i].startsWith("```")) code.push(lines[i++]);
    i++;
    blocks.push(...codeBlock(code));
    continue;
  }
  if (/^\|/.test(line)) {
    const rows = [];
    while (i < lines.length && /^\|/.test(lines[i])) rows.push(lines[i++]);
    blocks.push(table(rows));
    blocks.push(new Paragraph({ spacing: { before: 0, after: 120 }, children: [] }));
    continue;
  }
  const h = line.match(/^(#{1,4}) (.*)$/);
  if (h) {
    const level = h[1].length;
    const heading = [HeadingLevel.HEADING_1, HeadingLevel.HEADING_2, HeadingLevel.HEADING_3, HeadingLevel.HEADING_4][level - 1];
    if (level === 1) h1count++;
    blocks.push(new Paragraph({ heading, pageBreakBefore: level === 1 && h1count > 1, children: runs(h[2]) }));
    i++;
    continue;
  }
  const img = line.match(/^!\[([^\]]*)\]\(([^)]+)\)$/);
  if (img) { blocks.push(image(img[2], img[1])); i++; continue; }
  if (/^\s*- /.test(line)) {
    while (i < lines.length && /^\s*- /.test(lines[i])) {
      const lvl = lines[i].match(/^\s*/)[0].length >= 2 ? 1 : 0;
      blocks.push(new Paragraph({ numbering: { reference: "bullets", level: lvl }, spacing: { before: 0, after: 60 }, children: runs(lines[i].replace(/^\s*- /, "")) }));
      i++;
    }
    blocks.push(new Paragraph({ spacing: { before: 0, after: 60 }, children: [] }));
    continue;
  }
  if (/^\d+\. /.test(line)) {
    if (/^1\. /.test(line) || listCounter === 0) listCounter++;
    while (i < lines.length && (/^\d+\. /.test(lines[i]) || /^ {2,}\S/.test(lines[i]))) {
      const l = lines[i];
      if (/^\s+```/.test(l)) {
        const ind = l.match(/^\s*/)[0].length, code = [];
        i++;
        while (i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i++].slice(ind));
        i++;
        blocks.push(...codeBlock(code, 360));
        continue;
      }
      if (/^\d+\. /.test(l)) {
        blocks.push(new Paragraph({ numbering: { reference: "numbers", level: 0, instance: listCounter }, spacing: { before: 0, after: 60 }, children: runs(l.replace(/^\d+\. /, "")) }));
      } else {
        blocks.push(new Paragraph({ indent: { left: 360 }, spacing: { before: 0, after: 60 }, children: runs(l.trim()) }));
      }
      i++;
    }
    blocks.push(new Paragraph({ spacing: { before: 0, after: 60 }, children: [] }));
    continue;
  }
  if (/^> /.test(line)) {
    blocks.push(new Paragraph({
      shading: { fill: "FBEFE2", type: ShadingType.CLEAR, color: "auto" },
      border: { left: { style: BorderStyle.SINGLE, size: 18, color: "B35A07", space: 8 } },
      indent: { left: 160 }, spacing: { before: 60, after: 200 },
      children: runs(line.slice(2)),
    }));
    i++;
    continue;
  }
  if (/^-{3,}$/.test(line.trim())) { i++; continue; }
  if (line.trim() === "" || /^<!--/.test(line)) { i++; continue; }
  // paragraph: merge following non-blank text lines
  const para = [line];
  i++;
  while (i < lines.length && lines[i].trim() !== "" && !/^(#|\||```|- |\d+\. |!\[)/.test(lines[i])) para.push(lines[i++]);
  const text = para.join(" ");
  const caption = /^\*Figure \d/.test(text);
  blocks.push(new Paragraph({
    alignment: caption ? AlignmentType.CENTER : undefined,
    spacing: { before: 0, after: caption ? 240 : 140 },
    children: runs(text, caption ? { color: MUTED, size: 18 } : {}),
  }));
}

// ---------------------------------------------------------------------------------------------------------------
// Title page and document
// ---------------------------------------------------------------------------------------------------------------
const metaRows = [["Version", meta.version], ["Date", meta.date], ["Owner", meta.owner], ["Audience", meta.audience], ["Status", meta.status]];
const titlePage = [
  new Paragraph({ spacing: { before: 2400, after: 120 }, children: [new TextRun({ text: meta.title, font: FONT, size: 64, bold: true, color: "142321" })] }),
  new Paragraph({
    spacing: { before: 0, after: 600 },
    border: { bottom: { style: BorderStyle.SINGLE, size: 18, color: ACCENT, space: 12 } },
    children: [new TextRun({ text: meta.subtitle, font: FONT, size: 30, color: MUTED })],
  }),
  new Table({
    width: { size: TEXT_W, type: WidthType.DXA },
    columnWidths: [2000, TEXT_W - 2000],
    rows: metaRows.map(([k, v]) => new TableRow({
      children: [
        new TableCell({ borders, width: { size: 2000, type: WidthType.DXA }, shading: { fill: "E3F3F1", type: ShadingType.CLEAR, color: "auto" }, margins: { top: 80, bottom: 80, left: 120, right: 120 }, children: [new Paragraph({ children: runs(k, { bold: true, size: 19 }) })] }),
        new TableCell({ borders, width: { size: TEXT_W - 2000, type: WidthType.DXA }, margins: { top: 80, bottom: 80, left: 120, right: 120 }, children: [new Paragraph({ children: runs(v || "", { size: 19 }) })] }),
      ],
    })),
  }),
  new Paragraph({ spacing: { before: 600, after: 0 }, children: runs("Delivered with this document: architecture.jpg, packet-flow.jpg, packet-flow-narrated.mp4 (English narration), packet-flow.gif, narration-script.txt, and the release cloudops-agent-d5ed257.zip.", { color: MUTED, size: 18 }) }),
  new Paragraph({ children: [new PageBreak()] }),
  new Paragraph({ spacing: { before: 0, after: 200 }, children: [new TextRun({ text: "Contents", font: FONT, size: 32, bold: true, color: "142321" })] }),
  new TableOfContents("Contents", { hyperlink: true, headingStyleRange: "1-2" }),
  new Paragraph({ spacing: { before: 200 }, children: runs("If the contents list is empty, right-click it in Word and choose Update Field.", { color: MUTED, size: 16, italics: true }) }),
];

const doc = new Document({
  creator: meta.owner,
  title: `${meta.title}: solution document`,
  description: meta.subtitle,
  features: { updateFields: true },
  styles: {
    default: { document: { run: { font: FONT, size: 21, color: "142321" }, paragraph: { spacing: { line: 276 } } } },
    paragraphStyles: [
      { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 34, bold: true, color: ACCENT }, paragraph: { spacing: { before: 120, after: 200 }, keepNext: true, outlineLevel: 0 } },
      { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 26, bold: true, color: "142321" }, paragraph: { spacing: { before: 300, after: 120 }, keepNext: true, outlineLevel: 1 } },
      { id: "Heading3", name: "Heading 3", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 22, bold: true, color: "142321" }, paragraph: { spacing: { before: 220, after: 100 }, keepNext: true, outlineLevel: 2 } },
      { id: "Heading4", name: "Heading 4", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 21, bold: true, color: MUTED }, paragraph: { spacing: { before: 180, after: 80 }, keepNext: true, outlineLevel: 3 } },
    ],
  },
  numbering: {
    config: [
      { reference: "bullets", levels: [
        { level: 0, format: LevelFormat.BULLET, text: "•", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 360, hanging: 260 } } } },
        { level: 1, format: LevelFormat.BULLET, text: "–", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 720, hanging: 260 } } } },
      ] },
      { reference: "numbers", levels: [
        { level: 0, format: LevelFormat.DECIMAL, text: "%1.", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 360, hanging: 300 } } } },
      ] },
    ],
  },
  sections: [
    {
      properties: { page: { size: { width: PAGE_W, height: 16838 }, margin: { top: 1247, bottom: 1247, left: MARGIN, right: MARGIN } }, titlePage: true },
      headers: {
        default: new Header({ children: [new Paragraph({ alignment: AlignmentType.RIGHT, children: [new TextRun({ text: "CloudOps Agent · Solution document", font: FONT, size: 16, color: MUTED })] })] }),
        first: new Header({ children: [new Paragraph({ children: [] })] }),
      },
      footers: {
        default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.CENTER, children: [
          new TextRun({ children: ["Page ", PageNumber.CURRENT, " of ", PageNumber.TOTAL_PAGES], font: FONT, size: 16, color: MUTED }),
        ] })] }),
        first: new Footer({ children: [new Paragraph({ children: [] })] }),
      },
      children: [...titlePage, ...blocks],
    },
  ],
});

Packer.toBuffer(doc).then((buf) => {
  fs.writeFileSync(OUT, buf);
  console.log("wrote", OUT, (buf.length / 1e6).toFixed(1), "MB,", blocks.length, "blocks");
});
