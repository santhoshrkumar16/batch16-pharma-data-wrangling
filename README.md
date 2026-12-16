# Batch 16 – Python Task 3
## Multi-Source Data Wrangling, Transformations & Life Sciences Business Rules

Created by: Santhosh Kumar

### Project structure
```text
batch16-pharma-wrangling/
├── .gitignore
├── README.md
├── requirements.txt
├── config/
│   ├── settings.ini
│   └── settings.example.ini
├── data/incoming/
│   ├── erp_pharmacy_orders.csv
│   ├── field_sales_adjustments.csv
│   └── drug_pricing_master.csv
├── sql/create_wrangled_tables.sql
├── logs/
└── src/wrangle_pharma_sales.py
```

### 1. Create the PostgreSQL database in pgAdmin 4
1. Open pgAdmin 4 and connect to your local PostgreSQL server.
2. Right-click **Databases** → **Create** → **Database**.
3. Enter the database name `pharma_ops_db`.
4. Save. The Python script creates the three project tables inside this database.

### 2. Configure the connection
Open `config/settings.ini` and update `user` and `password` to match your PostgreSQL login.
Keep the host as `localhost` and port as `5432` unless your PostgreSQL installation uses different values.
Do not commit `settings.ini` to GitHub; it is listed in `.gitignore`.

### 3. Run from VS Code
Open the project root folder in VS Code, then run these commands in the integrated terminal:

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python src/wrangle_pharma_sales.py
```

If PowerShell blocks activation, use Command Prompt or run:
`Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in the current PowerShell session, then activate.

### 4. Verify in pgAdmin Query Tool
Select `pharma_ops_db`, open Query Tool, and run:

```sql
SELECT * FROM wrangled_specialty_sales ORDER BY order_id;
SELECT * FROM quarantine_rejected_orders ORDER BY quarantine_id;
SELECT * FROM territory_performance_summary ORDER BY territory;
```

Expected row counts for the supplied sample data:
- `wrangled_specialty_sales`: 4
- `quarantine_rejected_orders`: 3
- `territory_performance_summary`: 3

### 5. Logging
The script writes a log to `logs/wrangling_run.log` and prints the same messages in the VS Code terminal. The format follows the class example: script start time, each numbered step start, each step completion, and script completion time.

### Dependencies
Pandas, NumPy, SQLAlchemy and psycopg2-binary. PostgreSQL must be installed and running.
