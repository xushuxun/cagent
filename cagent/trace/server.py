import json
import os
from pathlib import Path

from flask import Flask, abort, render_template

app = Flask(__name__)
app.config["LOG_DIR"] = Path(os.environ.get("CAGENT_LOG_DIR", "log"))


@app.get("/")
def index():
    directory = Path(app.config["LOG_DIR"])
    files = []
    if directory.is_dir():
        paths = sorted(directory.glob("*.jsonl"), key=lambda path: path.stat().st_mtime, reverse=True)
        files = [{"name": path.name, "size": path.stat().st_size} for path in paths]
    return render_template("index.html", files=files)


@app.get("/logs/<name>")
def view_log(name: str):
    directory = Path(app.config["LOG_DIR"])
    path = directory / name
    if path.suffix != ".jsonl" or not path.is_file():
        abort(404)
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            records.append(json.dumps(json.loads(line), ensure_ascii=False, indent=2))
        except json.JSONDecodeError:
            records.append(line)
    return render_template("file.html", name=name, records=records)


if __name__ == "__main__":
    app.run(debug=True)
