# Diagrams

| File | What it is |
|---|---|
| [archify/architecture.svg](archify/architecture.svg) | Current architecture, generated from the code with Archify. Source: `archify/architecture.json` (every box cites file and line); interactive: `archify/architecture.html`. To regenerate: edit the JSON, then `node <archify>/bin/archify.mjs finalize architecture architecture.json architecture.html --repo-root . --quality showcase` and `export-svg.mjs` |
| [architecture.png](architecture.png) | Technical architecture, 2560 × 1440 image (shows inline on GitHub) |
| [architecture.html](architecture.html) | The same diagram as one self-contained HTML file, with selectable text |

To open the HTML, download it and open it in a browser. It scales to fit the window; press **1** to toggle actual size.
Print to PDF from the browser if you need a PDF. GitHub shows HTML files as source code, so use the PNG to view it on
github.com.

Exported on 20 Dec 2026 from the team's working copy of the diagram. When the diagram changes, export both files again.

**Out of date since 22 Dec 2026.** The image still shows the design before the review (LLM may-do actions, phrase blocking). The current diagrams are the Mermaid ones in [architecture.md](../architecture.md) and [design/](../design/README.md). Export both files again when the diagram is redrawn.
