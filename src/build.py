"""Assemble the v2 catalog and the portable single-file offline workbench (zero external deps)."""
import base64
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REGISTRIES = ("ubuntu_presets", "hardware", "policies", "optimizations", "data_ops")
WEB_SCRIPTS = ("state.js", "charts.js", "studio.js", "views.js", "app.js")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def merge_catalog():
    catalog = {}
    for name in REGISTRIES:
        part = read_json(HERE / "registry" / f"{name}.json")
        duplicate = catalog.keys() & part.keys()
        if duplicate:
            raise ValueError(f"{name}.json 包含重复的注册表字段 {sorted(duplicate)}")
        catalog.update(part)
    (HERE / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return catalog


def build():
    src = HERE / "web"
    catalog = merge_catalog()
    example = read_json(HERE / "example.json")
    sample = read_json(src / "public-example.json")

    html = (src / "shell.html").read_text(encoding="utf-8")
    for mark, data in (("CAT", catalog), ("EX", example), ("META", sample)):
        payload = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("<", r"\u003c")
        html = html.replace(f"@@{mark}@@", payload)

    runner_b64 = base64.b64encode((HERE / "robotflow.py").read_bytes()).decode("ascii")
    preflight_b64 = base64.b64encode((HERE / "scripts" / "ubuntu_preflight.sh").read_bytes()).decode("ascii")
    css = (src / "visual.css").read_text(encoding="utf-8")
    js_bundle = "\n\n".join((src / name).read_text(encoding="utf-8") for name in WEB_SCRIPTS)

    html = html.replace("@@PY@@", runner_b64)
    html = html.replace("@@PREFLIGHT@@", preflight_b64)
    html = html.replace("/*@@CSS@@*/", css)
    html = html.replace("/*@@JS@@*/", js_bundle)

    if "@@" in html or html.count("</script>") != 6:
        raise ValueError(f"离线页面的脚本或占位符不完整 (script count={html.count('</script>')})")

    (HERE.parent / "RobotFlow.html").write_text(html, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    build()
