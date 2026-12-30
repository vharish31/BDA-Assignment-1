from pathlib import Path
from flask import Flask, jsonify, render_template, send_from_directory, abort

BASE_DIR = Path(__file__).resolve().parent
REPORTS_DIR = BASE_DIR / "reports"
RESULTS_FILE = BASE_DIR / "results.txt"

app = Flask(__name__)


def load_analytics():
    if not RESULTS_FILE.exists():
        return None

    data = {
        "STORE": [],
        "PRODUCT": [],
        "PRODUCT_REVENUE": [],
        "CATEGORY": [],
        "HOUR": [],
        "DAY": [],
        "TOTAL": {},
    }

    with open(RESULTS_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            key, value = line.split("\t", 1)
            metric, name = key.split("|", 1)
            val = int(value)
            if metric == "TOTAL":
                data["TOTAL"][name] = val
            elif metric in data:
                data[metric].append({"name": name, "value": val})

    stores_sorted = sorted(data["STORE"], key=lambda x: x["value"], reverse=True)
    top_stores = stores_sorted[:10]
    bottom_stores = sorted(data["STORE"], key=lambda x: x["value"])[:10]
    top_products = sorted(data["PRODUCT"], key=lambda x: x["value"], reverse=True)[:10]
    product_revenue = sorted(
        data["PRODUCT_REVENUE"], key=lambda x: x["value"], reverse=True
    )[:10]
    categories = sorted(data["CATEGORY"], key=lambda x: x["value"], reverse=True)
    hourly = sorted(data["HOUR"], key=lambda x: x["name"])
    daily = sorted(data["DAY"], key=lambda x: x["name"])

    daily_enriched = []
    alerts = []
    prev_val = None
    for row in daily:
        change_pct = None
        if prev_val is not None and prev_val != 0:
            change_pct = round(((row["value"] - prev_val) / prev_val) * 100, 2)
            if change_pct <= -10:
                alerts.append(
                    {"date": row["name"], "change_percent": change_pct, "value": row["value"]}
                )
        daily_enriched.append(
            {
                "name": row["name"],
                "value": row["value"],
                "change_percent": change_pct,
            }
        )
        prev_val = row["value"]

    peak_hour = max(hourly, key=lambda x: x["value"]) if hourly else {"name": "N/A", "value": 0}

    return {
        "kpis": {
            "transactions": data["TOTAL"].get("Transactions", 0),
            "total_revenue": data["TOTAL"].get("Revenue", 0),
            "highest_store": top_stores[0] if top_stores else {"name": "N/A", "value": 0},
            "lowest_store": bottom_stores[0] if bottom_stores else {"name": "N/A", "value": 0},
            "best_product": top_products[0] if top_products else {"name": "N/A", "value": 0},
            "peak_hour": peak_hour,
            "alert_count": len(alerts),
        },
        "top_stores": top_stores,
        "bottom_stores": bottom_stores,
        "top_products": top_products,
        "product_revenue": product_revenue,
        "categories": categories,
        "hourly": hourly,
        "daily": daily_enriched,
        "alerts": alerts,
    }


@app.route("/")
def index():
    analytics = load_analytics()
    if analytics is None:
        return "results.txt not found. Run the MapReduce pipeline first.", 500
    return render_template("index.html", data=analytics)


@app.route("/api/data")
def api_data():
    analytics = load_analytics()
    if analytics is None:
        return jsonify({"error": "results.txt not found"}), 404
    return jsonify(analytics)


@app.route("/reports/<path:filename>")
def serve_report(filename):
    target = REPORTS_DIR / filename
    if not target.exists() or not target.is_file():
        abort(404)
    return send_from_directory(REPORTS_DIR, filename)


@app.route("/download/results.txt")
def download_results():
    if not RESULTS_FILE.exists():
        abort(404)
    return send_from_directory(BASE_DIR, "results.txt", as_attachment=True)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
