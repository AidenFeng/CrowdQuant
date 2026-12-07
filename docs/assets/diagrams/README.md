# Diagrams

Generated documentation diagrams. Do not edit the SVG or PNG files by hand; edit `build.py`. The rules are in [docs/visual_design.md](../../visual_design.md).

```bash
uv run python docs/assets/diagrams/build.py          # regenerate SVGs (light, dark, adaptive)
docs/assets/diagrams/export_png.sh                   # 2x PNG exports via headless Chrome
uv run python docs/assets/diagrams/build.py --check  # fails if committed SVGs are stale
```

| Diagram | Light | Dark |
|---|---|---|
| Architecture | [SVG](architecture.light.svg) · [PNG](architecture.light.png) | [SVG](architecture.dark.svg) · [PNG](architecture.dark.png) |
| Data pipeline | [SVG](data-pipeline.light.svg) · [PNG](data-pipeline.light.png) | [SVG](data-pipeline.dark.svg) · [PNG](data-pipeline.dark.png) |
| Research workflow | [SVG](research-workflow.light.svg) · [PNG](research-workflow.light.png) | [SVG](research-workflow.dark.svg) · [PNG](research-workflow.dark.png) |
| Model lifecycle | [SVG](model-lifecycle.light.svg) · [PNG](model-lifecycle.light.png) | [SVG](model-lifecycle.dark.svg) · [PNG](model-lifecycle.dark.png) |

PNG rendering depends on locally installed fonts; the SVGs are the source of truth and are byte-for-byte reproducible.
