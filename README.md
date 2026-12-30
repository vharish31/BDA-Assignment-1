# Retail Big Data Analytics Using Hadoop & MapReduce

**Use Case 1 – Big Data Analytics Lab Assignment**

A batch analytics pipeline that generates 100,000 retail point-of-sale transactions across 200 stores and 7 days, ingests the dataset into HDFS, aggregates key business metrics via Hadoop Streaming MapReduce (`mapper.py` / `reducer.py`), generates reports & charts (`dashboard.py`), and serves an interactive web dashboard (`app.py`) ready for deployment on Render.

## Project Structure

```text
RetailAnalytics/
├── generate_dataset.py     # Generates 100,000 synthetic retail transactions
├── retail_sales.csv        # Generated 7-day POS dataset (100,001 lines)
├── mapper.py               # MapReduce Mapper (validates & emits key-value pairs)
├── reducer.py              # MapReduce Reducer (sums aggregated values per key)
├── dashboard.py            # Generates Matplotlib PNG charts & CSV reports
├── run_hadoop_job.ps1      # PowerShell helper to run Hadoop Streaming on HDFS
├── results.txt             # Aggregated MapReduce output
├── app.py                  # Flask web dashboard for Render deployment
├── templates/
│   └── index.html          # Interactive dashboard UI (Chart.js + reports viewer)
├── requirements.txt        # Python dependencies for Render
├── render.yaml             # Render Blueprint deployment config
└── reports/
    ├── store_revenue.png
    ├── top_products.png
    ├── category_revenue.png
    ├── hourly_sales.png
    ├── daily_sales.png
    ├── top_stores.csv
    ├── bottom_stores.csv
    ├── top_products.csv
    ├── daily_sales.csv
    └── sales_alerts.csv
```

## Key Reference Results

| Metric | Value |
| --- | --- |
| Transactions | 100,000 |
| Total Revenue (INR) | 2,497,708,920 |
| Highest Revenue Store | S155 – INR 16,111,050 |
| Lowest Revenue Store | S106 – INR 9,444,410 |
| Best-Selling Product | Headphones – 15,485 units |
| Peak Hour (all days) | 00:00–00:59 – INR 112,317,175 |
| Daily Sales-Drop Alerts (≥10%) | None |

## Running Locally

```powershell
# 1. Generate dataset
python generate_dataset.py

# 2. Run local MapReduce test (10 rows)
Get-Content retail_sales.csv -TotalCount 11 | python mapper.py | Sort-Object | python reducer.py

# 3. Run Hadoop Streaming job (requires NameNode & DataNode running)
.\run_hadoop_job.ps1

# 4. Generate PNG & CSV reports
python dashboard.py

# 5. Launch web dashboard
python app.py
```

Open `http://localhost:5000` in your browser.

## Deploying on Render

1. Push this folder to a GitHub repository.
2. On [Render](https://render.com), click **New → Blueprint** (or **New → Web Service**) and connect the GitHub repository.
3. Build command: `pip install -r requirements.txt`
4. Start command: `gunicorn app:app`
