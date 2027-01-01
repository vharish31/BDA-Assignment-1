import io
import uuid
from collections import OrderedDict
from pathlib import Path

import pandas as pd
from flask import Flask, Response, abort, jsonify, render_template, request, send_from_directory

BASE_DIR = Path(__file__).resolve().parent
REPORTS_DIR = BASE_DIR / "reports"
RESULTS_FILE = BASE_DIR / "results.txt"
DEFAULT_CSV = BASE_DIR / "retail_sales.csv"

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50 MB max upload

# In-memory cache of loaded datasets: dataset_id -> {"name": str, "df": DataFrame, "is_default": bool}
MAX_CACHED_DATASETS = 5
DATASET_CACHE: OrderedDict[str, dict] = OrderedDict()

COLUMN_ALIASES = {
    "store_id": ["store_id", "store", "storeid", "branch", "branch_id", "outlet"],
    "product_name": ["product_name", "product", "item", "item_name", "sku_name"],
    "category": ["category", "cat", "department", "dept", "segment", "product_category"],
    "quantity": ["quantity", "qty", "units", "count", "amount_qty"],
    "unit_price": ["unit_price", "price", "rate", "cost", "mrp"],
    "revenue": ["revenue", "sales", "total", "total_price", "amount", "total_sales"],
    "timestamp": ["timestamp", "date", "datetime", "order_date", "txn_date", "time"],
    "transaction_id": ["transaction_id", "txn_id", "order_id", "id", "invoice_id"],
}


def detect_mapping(columns: list[str]) -> dict[str, str]:
    lower_map = {c.lower().strip(): c for c in columns}
    mapping: dict[str, str] = {}
    for canonical, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in lower_map:
                mapping[canonical] = lower_map[alias]
                break
        if canonical not in mapping:
            for col in columns:
                lc = col.lower()
                if any(alias in lc for alias in aliases):
                    mapping[canonical] = col
                    break
    return mapping


def get_dataset(dataset_id: str | None = None) -> tuple[str, dict] | tuple[None, None]:
    if not dataset_id or dataset_id == "default":
        if "default" not in DATASET_CACHE:
            if not DEFAULT_CSV.exists():
                return None, None
            df = pd.read_csv(DEFAULT_CSV)
            DATASET_CACHE["default"] = {
                "name": DEFAULT_CSV.name,
                "df": df,
                "is_default": True,
                "mapping": detect_mapping(list(df.columns)),
            }
        return "default", DATASET_CACHE["default"]

    if dataset_id in DATASET_CACHE:
        DATASET_CACHE.move_to_end(dataset_id)
        return dataset_id, DATASET_CACHE[dataset_id]
    return None, None


def store_dataset(name: str, df: pd.DataFrame) -> str:
    dataset_id = uuid.uuid4().hex[:12]
    # Keep default pinned; evict oldest custom upload when cache is full
    custom_keys = [k for k in DATASET_CACHE if k != "default"]
    while len(custom_keys) >= MAX_CACHED_DATASETS:
        oldest = custom_keys.pop(0)
        DATASET_CACHE.pop(oldest, None)
    DATASET_CACHE[dataset_id] = {
        "name": name,
        "df": df,
        "is_default": False,
        "mapping": detect_mapping(list(df.columns)),
    }
    return dataset_id


def build_schema_metadata(dataset_id: str, entry: dict) -> dict:
    df: pd.DataFrame = entry["df"]
    columns = list(df.columns)
    mapping = entry.get("mapping") or detect_mapping(columns)

    meta: dict = {
        "dataset_id": dataset_id,
        "name": entry["name"],
        "is_default": entry["is_default"],
        "total_rows": int(len(df)),
        "columns": columns,
        "column_types": {c: str(df[c].dtype) for c in columns},
        "mapping": mapping,
        "filter_options": {
            "categories": [],
            "products": [],
            "stores": [],
            "store_count": 0,
            "date_min": None,
            "date_max": None,
            "qty_min": None,
            "qty_max": None,
            "price_min": None,
            "price_max": None,
        },
        "preview_rows": df.head(10).fillna("").astype(str).to_dict(orient="records"),
    }

    cat_col = mapping.get("category")
    if cat_col and cat_col in df.columns:
        meta["filter_options"]["categories"] = sorted(
            df[cat_col].dropna().astype(str).unique().tolist()
        )[:200]

    prod_col = mapping.get("product_name")
    if prod_col and prod_col in df.columns:
        meta["filter_options"]["products"] = sorted(
            df[prod_col].dropna().astype(str).unique().tolist()
        )[:200]

    store_col = mapping.get("store_id")
    if store_col and store_col in df.columns:
        stores = sorted(df[store_col].dropna().astype(str).unique().tolist())
        meta["filter_options"]["store_count"] = len(stores)
        meta["filter_options"]["stores"] = stores[:250]

    ts_col = mapping.get("timestamp")
    if ts_col and ts_col in df.columns:
        parsed = pd.to_datetime(df[ts_col], errors="coerce").dropna()
        if not parsed.empty:
            meta["filter_options"]["date_min"] = parsed.min().strftime("%Y-%m-%d")
            meta["filter_options"]["date_max"] = parsed.max().strftime("%Y-%m-%d")

    qty_col = mapping.get("quantity")
    if qty_col and qty_col in df.columns:
        nums = pd.to_numeric(df[qty_col], errors="coerce").dropna()
        if not nums.empty:
            meta["filter_options"]["qty_min"] = float(nums.min())
            meta["filter_options"]["qty_max"] = float(nums.max())

    price_col = mapping.get("unit_price")
    if price_col and price_col in df.columns:
        nums = pd.to_numeric(df[price_col], errors="coerce").dropna()
        if not nums.empty:
            meta["filter_options"]["price_min"] = float(nums.min())
            meta["filter_options"]["price_max"] = float(nums.max())

    return meta


def apply_filters(
    df: pd.DataFrame, mapping: dict[str, str], filters: dict
) -> tuple[pd.DataFrame, dict]:
    filtered = df.copy()
    applied = []

    cat_col = mapping.get("category")
    categories = filters.get("categories")
    if cat_col and cat_col in filtered.columns and categories:
        allowed = {str(c) for c in categories}
        filtered = filtered[filtered[cat_col].astype(str).isin(allowed)]
        applied.append(f"Categories: {len(allowed)}")

    prod_col = mapping.get("product_name")
    products = filters.get("products")
    if prod_col and prod_col in filtered.columns and products:
        allowed = {str(p) for p in products}
        filtered = filtered[filtered[prod_col].astype(str).isin(allowed)]
        applied.append(f"Products: {len(allowed)}")

    store_col = mapping.get("store_id")
    stores = filters.get("stores")
    if store_col and store_col in filtered.columns and stores:
        allowed = {str(s) for s in stores}
        filtered = filtered[filtered[store_col].astype(str).isin(allowed)]
        applied.append(f"Stores: {len(allowed)}")

    store_query = (filters.get("store_query") or "").strip()
    if store_col and store_col in filtered.columns and store_query:
        tokens = [t.strip().lower() for t in store_query.split(",") if t.strip()]
        if tokens:
            series = filtered[store_col].astype(str).str.lower()
            mask = pd.Series(False, index=filtered.index)
            for tok in tokens:
                mask = mask | series.str.contains(tok, regex=False, na=False)
            filtered = filtered[mask]
            applied.append(f"Store match: {store_query}")

    ts_col = mapping.get("timestamp")
    start_date = (filters.get("start_date") or "").strip()
    end_date = (filters.get("end_date") or "").strip()
    min_hour = filters.get("min_hour")
    max_hour = filters.get("max_hour")
    if ts_col and ts_col in filtered.columns and (start_date or end_date or min_hour is not None or max_hour is not None):
        parsed_ts = pd.to_datetime(filtered[ts_col], errors="coerce")
        mask = pd.Series(True, index=filtered.index)
        if start_date:
            mask &= parsed_ts >= pd.to_datetime(start_date)
            applied.append(f"From {start_date}")
        if end_date:
            mask &= parsed_ts <= pd.to_datetime(end_date) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
            applied.append(f"To {end_date}")
        if min_hour is not None and str(min_hour) != "":
            mh = int(min_hour)
            if mh > 0:
                mask &= parsed_ts.dt.hour >= mh
                applied.append(f"Hour ≥ {mh:02d}")
        if max_hour is not None and str(max_hour) != "":
            xh = int(max_hour)
            if xh < 23:
                mask &= parsed_ts.dt.hour <= xh
                applied.append(f"Hour ≤ {xh:02d}")
        filtered = filtered[mask]

    qty_col = mapping.get("quantity")
    min_qty = filters.get("min_qty")
    max_qty = filters.get("max_qty")
    if qty_col and qty_col in filtered.columns:
        if min_qty is not None and str(min_qty) != "":
            filtered = filtered[pd.to_numeric(filtered[qty_col], errors="coerce") >= float(min_qty)]
            applied.append(f"Qty ≥ {min_qty}")
        if max_qty is not None and str(max_qty) != "":
            filtered = filtered[pd.to_numeric(filtered[qty_col], errors="coerce") <= float(max_qty)]
            applied.append(f"Qty ≤ {max_qty}")

    price_col = mapping.get("unit_price")
    min_price = filters.get("min_price")
    max_price = filters.get("max_price")
    if price_col and price_col in filtered.columns:
        if min_price is not None and str(min_price) != "":
            filtered = filtered[pd.to_numeric(filtered[price_col], errors="coerce") >= float(min_price)]
            applied.append(f"Price ≥ {min_price}")
        if max_price is not None and str(max_price) != "":
            filtered = filtered[pd.to_numeric(filtered[price_col], errors="coerce") <= float(max_price)]
            applied.append(f"Price ≤ {max_price}")

    search = (filters.get("search") or "").strip().lower()
    if search:
        mask = pd.Series(False, index=filtered.index)
        for col in filtered.columns:
            mask |= filtered[col].astype(str).str.lower().str.contains(search, regex=False, na=False)
        filtered = filtered[mask]
        applied.append(f'Search: "{search}"')

    return filtered, {"applied": applied, "count": len(applied)}


def compute_analytics_from_df(
    df: pd.DataFrame,
    mapping: dict[str, str],
    alert_threshold: float = 10.0,
    top_n: int = 10,
    selected_columns: list[str] | None = None,
    total_dataset_rows: int = 0,
    dataset_name: str = "retail_sales.csv",
    dataset_id: str = "default",
    filter_summary: dict | None = None,
    page: int = 1,
    page_size: int = 25,
) -> dict:
    top_n = max(3, min(50, int(top_n or 10)))
    page = max(1, int(page or 1))
    page_size = max(5, min(100, int(page_size or 25)))
    alert_threshold = float(alert_threshold if alert_threshold is not None else 10.0)

    store_col = mapping.get("store_id")
    prod_col = mapping.get("product_name")
    cat_col = mapping.get("category")
    qty_col = mapping.get("quantity")
    price_col = mapping.get("unit_price")
    rev_col = mapping.get("revenue")
    ts_col = mapping.get("timestamp")

    work = df.copy()
    if qty_col and qty_col in work.columns:
        work["_qty"] = pd.to_numeric(work[qty_col], errors="coerce").fillna(0)
    else:
        work["_qty"] = 1

    if rev_col and rev_col in work.columns:
        work["_rev"] = pd.to_numeric(work[rev_col], errors="coerce").fillna(0)
    elif price_col and price_col in work.columns:
        work["_rev"] = work["_qty"] * pd.to_numeric(work[price_col], errors="coerce").fillna(0)
    else:
        work["_rev"] = work["_qty"]

    total_transactions = int(len(work))
    total_revenue = int(round(float(work["_rev"].sum()))) if total_transactions else 0

    top_stores, bottom_stores = [], []
    if store_col and store_col in work.columns and total_transactions:
        store_grp = work.groupby(store_col, dropna=True)["_rev"].sum().sort_values(ascending=False)
        top_stores = [
            {"name": str(k), "value": int(round(float(v)))} for k, v in store_grp.head(top_n).items()
        ]
        bottom_stores = [
            {"name": str(k), "value": int(round(float(v)))}
            for k, v in store_grp.sort_values(ascending=True).head(top_n).items()
        ]

    top_products, product_revenue = [], []
    if prod_col and prod_col in work.columns and total_transactions:
        p_qty = work.groupby(prod_col, dropna=True)["_qty"].sum().sort_values(ascending=False)
        top_products = [
            {"name": str(k), "value": int(round(float(v)))} for k, v in p_qty.head(top_n).items()
        ]
        p_rev = work.groupby(prod_col, dropna=True)["_rev"].sum().sort_values(ascending=False)
        product_revenue = [
            {"name": str(k), "value": int(round(float(v)))} for k, v in p_rev.head(top_n).items()
        ]

    categories = []
    if cat_col and cat_col in work.columns and total_transactions:
        c_grp = work.groupby(cat_col, dropna=True)["_rev"].sum().sort_values(ascending=False)
        categories = [
            {"name": str(k), "value": int(round(float(v)))} for k, v in c_grp.items()
        ]

    hourly, daily_enriched, alerts = [], [], []
    if ts_col and ts_col in work.columns and total_transactions:
        parsed_ts = pd.to_datetime(work[ts_col], errors="coerce")
        valid = parsed_ts.notna()
        if valid.any():
            ts_work = work.loc[valid].copy()
            ts_work["_hour"] = parsed_ts.loc[valid].dt.strftime("%H")
            ts_work["_day"] = parsed_ts.loc[valid].dt.strftime("%Y-%m-%d")

            h_grp = ts_work.groupby("_hour")["_rev"].sum().sort_index()
            hourly = [
                {"name": str(k), "value": int(round(float(v)))} for k, v in h_grp.items()
            ]

            d_grp = ts_work.groupby("_day")["_rev"].sum().sort_index()
            prev_val = None
            for day_name, val_raw in d_grp.items():
                val = int(round(float(val_raw)))
                change_pct = None
                if prev_val is not None and prev_val != 0:
                    change_pct = round(((val - prev_val) / prev_val) * 100, 2)
                    if change_pct <= -alert_threshold:
                        alerts.append(
                            {"date": str(day_name), "change_percent": change_pct, "value": val}
                        )
                daily_enriched.append(
                    {"name": str(day_name), "value": val, "change_percent": change_pct}
                )
                prev_val = val

    peak_hour = max(hourly, key=lambda x: x["value"]) if hourly else {"name": "N/A", "value": 0}
    distinct_stores = (
        int(work[store_col].nunique(dropna=True))
        if store_col and store_col in work.columns and total_transactions
        else 0
    )
    distinct_categories = len(categories)
    distinct_days = len(daily_enriched)

    cols = [c for c in (selected_columns or list(df.columns)) if c in df.columns]
    if not cols:
        cols = list(df.columns)

    start_idx = (page - 1) * page_size
    total_pages = max(1, (total_transactions + page_size - 1) // page_size)
    page_df = df[cols].iloc[start_idx : start_idx + page_size]
    preview_rows = page_df.fillna("").astype(str).to_dict(orient="records")

    return {
        "dataset": {
            "id": dataset_id,
            "name": dataset_name,
            "total_rows": total_dataset_rows or total_transactions,
            "filtered_rows": total_transactions,
            "selected_columns": cols,
            "all_columns": list(df.columns),
            "mapping": mapping,
            "distinct_stores": distinct_stores,
            "distinct_categories": distinct_categories,
            "distinct_days": distinct_days,
            "alert_threshold": alert_threshold,
            "top_n": top_n,
        },
        "filter_summary": filter_summary or {"applied": [], "count": 0},
        "kpis": {
            "transactions": total_transactions,
            "total_revenue": total_revenue,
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
        "table": {
            "columns": cols,
            "rows": preview_rows,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "total_rows": total_transactions,
        },
    }


def load_analytics_from_results() -> dict | None:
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
    product_revenue = sorted(data["PRODUCT_REVENUE"], key=lambda x: x["value"], reverse=True)[:10]
    categories = sorted(data["CATEGORY"], key=lambda x: x["value"], reverse=True)
    hourly = sorted(data["HOUR"], key=lambda x: x["name"])
    daily = sorted(data["DAY"], key=lambda x: x["name"])

    daily_enriched, alerts = [], []
    prev_val = None
    for row in daily:
        change_pct = None
        if prev_val is not None and prev_val != 0:
            change_pct = round(((row["value"] - prev_val) / prev_val) * 100, 2)
            if change_pct <= -10:
                alerts.append(
                    {"date": row["name"], "change_percent": change_pct, "value": row["value"]}
                )
        daily_enriched.append({"name": row["name"], "value": row["value"], "change_percent": change_pct})
        prev_val = row["value"]

    peak_hour = max(hourly, key=lambda x: x["value"]) if hourly else {"name": "N/A", "value": 0}
    return {
        "dataset": {
            "id": "results_txt",
            "name": "results.txt",
            "total_rows": data["TOTAL"].get("Transactions", 0),
            "filtered_rows": data["TOTAL"].get("Transactions", 0),
            "selected_columns": [],
            "all_columns": [],
            "mapping": {},
            "distinct_stores": len(data["STORE"]),
            "distinct_categories": len(categories),
            "distinct_days": len(daily_enriched),
            "alert_threshold": 10.0,
            "top_n": 10,
        },
        "filter_summary": {"applied": [], "count": 0},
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
        "table": {"columns": [], "rows": [], "page": 1, "page_size": 25, "total_pages": 1, "total_rows": 0},
    }


def load_initial_payload():
    dataset_id, entry = get_dataset("default")
    if entry is not None:
        meta = build_schema_metadata(dataset_id, entry)
        analytics = compute_analytics_from_df(
            entry["df"],
            entry["mapping"],
            total_dataset_rows=len(entry["df"]),
            dataset_name=entry["name"],
            dataset_id=dataset_id,
        )
        return analytics, meta
    analytics = load_analytics_from_results()
    return analytics, None


@app.errorhandler(413)
def file_too_large(_e):
    return jsonify({"error": "File is too large. Maximum supported CSV size is 50 MB."}), 413


@app.route("/")
def index():
    analytics, meta = load_initial_payload()
    if analytics is None:
        return "Neither retail_sales.csv nor results.txt found.", 500
    return render_template("index.html", data=analytics, schema=meta)


@app.route("/api/data")
def api_data():
    analytics, _ = load_initial_payload()
    if analytics is None:
        return jsonify({"error": "No dataset found"}), 404
    return jsonify(analytics)


@app.route("/api/schema")
def api_schema():
    dataset_id = request.args.get("dataset_id", "default")
    resolved_id, entry = get_dataset(dataset_id)
    if entry is None:
        return jsonify({"error": "Dataset not found or expired. Please re-upload."}), 404
    return jsonify(build_schema_metadata(resolved_id, entry))


@app.route("/api/upload", methods=["POST"])
def api_upload():
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded. Select a CSV file first."}), 400
    file = request.files["file"]
    if not file.filename:
        return jsonify({"error": "Empty filename."}), 400
    if not file.filename.lower().endswith(".csv"):
        return jsonify({"error": "Only .csv files are currently supported."}), 400

    try:
        raw = file.read()
        try:
            df = pd.read_csv(io.BytesIO(raw), encoding="utf-8")
        except UnicodeDecodeError:
            df = pd.read_csv(io.BytesIO(raw), encoding="latin-1")
    except Exception as exc:
        return jsonify({"error": f"Failed to parse CSV: {exc}"}), 400

    if df.empty or len(df.columns) == 0:
        return jsonify({"error": "Uploaded CSV contains no rows or columns."}), 400

    # Clean whitespace in column headers
    df.columns = [str(c).strip() for c in df.columns]
    dataset_id = store_dataset(file.filename, df)
    meta = build_schema_metadata(dataset_id, DATASET_CACHE[dataset_id])
    return jsonify(meta)


@app.route("/api/analyze", methods=["POST"])
def api_analyze():
    payload = request.get_json(silent=True) or {}
    dataset_id = payload.get("dataset_id", "default")
    resolved_id, entry = get_dataset(dataset_id)
    if entry is None:
        return jsonify({"error": "Dataset not found or expired. Resetting to default is recommended."}), 404

    df = entry["df"]
    user_mapping = payload.get("mapping") or {}
    effective_mapping = dict(entry["mapping"])
    for k, v in user_mapping.items():
        if v and v in df.columns:
            effective_mapping[k] = v
        elif v == "":
            effective_mapping.pop(k, None)

    filters = payload.get("filters") or {}
    selected_columns = payload.get("selected_columns")
    alert_threshold = payload.get("alert_threshold", 10.0)
    top_n = payload.get("top_n", 10)
    page = payload.get("page", 1)
    page_size = payload.get("page_size", 25)

    filtered_df, filter_summary = apply_filters(df, effective_mapping, filters)
    analytics = compute_analytics_from_df(
        filtered_df,
        effective_mapping,
        alert_threshold=alert_threshold,
        top_n=top_n,
        selected_columns=selected_columns,
        total_dataset_rows=len(df),
        dataset_name=entry["name"],
        dataset_id=resolved_id,
        filter_summary=filter_summary,
        page=page,
        page_size=page_size,
    )
    return jsonify(analytics)


@app.route("/api/export-csv", methods=["POST"])
def api_export_csv():
    payload = request.get_json(silent=True) or {}
    dataset_id = payload.get("dataset_id", "default")
    _, entry = get_dataset(dataset_id)
    if entry is None:
        return jsonify({"error": "Dataset not found"}), 404

    df = entry["df"]
    user_mapping = payload.get("mapping") or {}
    effective_mapping = dict(entry["mapping"])
    for k, v in user_mapping.items():
        if v and v in df.columns:
            effective_mapping[k] = v
        elif v == "":
            effective_mapping.pop(k, None)

    filters = payload.get("filters") or {}
    filtered_df, _ = apply_filters(df, effective_mapping, filters)

    selected_columns = payload.get("selected_columns")
    cols = [c for c in (selected_columns or list(filtered_df.columns)) if c in filtered_df.columns]
    if cols:
        filtered_df = filtered_df[cols]

    csv_bytes = filtered_df.to_csv(index=False)
    safe_stem = Path(entry["name"]).stem.replace(" ", "_")
    return Response(
        csv_bytes,
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{safe_stem}_filtered.csv"'},
    )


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
