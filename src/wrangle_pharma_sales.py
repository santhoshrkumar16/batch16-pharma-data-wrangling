# =====================================================================
# Script Name  : wrangle_pharma_sales.py
# Project      : Batch 16 - Python Task 3
# Objective    : Multi-Source Data Wrangling, Transformations &
#                Life Sciences Business Rules
# Created By   : Santhosh Kumar
# Created Date : 16-12-2026
# Modified Date: 16-12-2026
#
# Comments:
# This program integrates ERP pharmacy orders, field-sales adjustments
# and drug-pricing master data. It standardizes and validates records,
# quarantines rejected orders, applies pharmaceutical business rules,
# calculates net revenue, generates territory summaries and loads the
# results into PostgreSQL.
#
# =====================================================================
# PSEUDOCODE:
#
# Step 1  : Import libraries and read configuration settings.
# Step 2  : Connect to PostgreSQL and create the required tables.
# Step 3  : Read the three incoming CSV files.
# Step 4  : Standardize values and remove duplicate records.
# Step 5  : Validate orders and move rejected records to quarantine.
# Step 6  : Join ERP orders with sales adjustments and drug master.
# Step 7  : Apply status, rebate, date and cold-chain business rules.
# Step 8  : Calculate gross amount, rebate and net revenue.
# Step 9  : Generate territory performance summary.
# Step 10 : Load all outputs into PostgreSQL and write execution logs.
#
# =====================================================================

import sys
import logging
import configparser
from pathlib import Path
from datetime import datetime

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL


# ---------------------------------------------------------------------
# STEP 1: READ CONFIGURATION AND DEFINE PROJECT PATHS
# ---------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILE = BASE_DIR / "config" / "settings.ini"

config = configparser.ConfigParser()

if not CONFIG_FILE.exists():
    raise FileNotFoundError(
        f"Configuration file not found: {CONFIG_FILE}"
    )

config.read(CONFIG_FILE)

INCOMING_DIR = BASE_DIR / config.get("paths", "incoming_dir")
SQL_FILE = BASE_DIR / config.get("paths", "sql_init_file")
LOG_FILE = BASE_DIR / config.get("paths", "log_file")

MAX_REBATE = config.getfloat(
    "business_rules", "max_allowed_rebate_pct"
)
COLD_CHAIN_FEE = config.getfloat(
    "business_rules", "cold_chain_surcharge_per_vial"
)
PLATINUM_THRESHOLD = config.getfloat(
    "business_rules", "platinum_order_threshold"
)
GOLD_THRESHOLD = config.getfloat(
    "business_rules", "gold_order_threshold"
)

LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

# Logging format follows the class example: plain step messages
# with a start time and completion time.
logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout)
    ],
    force=True
)

logger = logging.getLogger(__name__)


def log_step_start(step_number, description):
    logger.info(f"step_{step_number}: {description} started")


def log_step_success(step_number):
    logger.info(f"step_{step_number} completed successfully.")


# ---------------------------------------------------------------------
# STEP 2: CONNECT TO POSTGRESQL
# ---------------------------------------------------------------------

db_url = URL.create(
    drivername="postgresql+psycopg2",
    username=config.get("database", "user"),
    password=config.get("database", "password"),
    host=config.get("database", "host"),
    port=config.getint("database", "port"),
    database=config.get("database", "dbname")
)

engine = create_engine(db_url, pool_pre_ping=True)


def create_tables():
    if not SQL_FILE.exists():
        raise FileNotFoundError(f"SQL schema file not found: {SQL_FILE}")

    sql_script = SQL_FILE.read_text(encoding="utf-8")
    statements = [
        statement.strip()
        for statement in sql_script.split(";")
        if statement.strip()
    ]

    with engine.begin() as connection:
        for statement in statements:
            connection.exec_driver_sql(statement)


# ---------------------------------------------------------------------
# STEP 3: READ THE THREE SOURCE CSV FILES
# ---------------------------------------------------------------------

def load_data():
    erp = pd.read_csv(
        INCOMING_DIR / "erp_pharmacy_orders.csv",
        dtype=str,
        keep_default_na=False
    )

    adjustments = pd.read_csv(
        INCOMING_DIR / "field_sales_adjustments.csv",
        dtype=str,
        keep_default_na=False
    )

    drug_master = pd.read_csv(
        INCOMING_DIR / "drug_pricing_master.csv",
        dtype=str,
        keep_default_na=False
    )

    logger.info(
        "Source records loaded: ERP=%d, adjustments=%d, drug master=%d",
        len(erp), len(adjustments), len(drug_master)
    )

    return erp, adjustments, drug_master


# ---------------------------------------------------------------------
# STEP 4: STANDARDIZE DATA AND REMOVE DUPLICATES
# ---------------------------------------------------------------------

def standardize_data(dataframe):
    dataframe = dataframe.copy()

    for column in dataframe.select_dtypes(include="object").columns:
        dataframe[column] = dataframe[column].str.strip()
        dataframe[column] = dataframe[column].replace("", np.nan)

    uppercase_columns = [
        "order_id", "hcp_id", "drug_code", "territory",
        "erp_status", "override_status"
    ]

    for column in uppercase_columns:
        if column in dataframe.columns:
            dataframe[column] = dataframe[column].str.upper()

    if "hcp_name" in dataframe.columns:
        dataframe["hcp_name"] = dataframe["hcp_name"].str.upper()

    return dataframe


def clean_data(erp, adjustments, drug_master):
    erp = standardize_data(erp)
    adjustments = standardize_data(adjustments)
    drug_master = standardize_data(drug_master)

    # Retain the last occurrence of duplicate order IDs.
    erp = erp.drop_duplicates(
        subset="order_id", keep="last"
    ).copy()

    adjustments = adjustments.drop_duplicates(
        subset="order_id", keep="last"
    ).copy()

    logger.info("ERP records after deduplication: %d", len(erp))

    return erp, adjustments, drug_master


# ---------------------------------------------------------------------
# STEP 5: VALIDATE ORDERS AND QUARANTINE REJECTED RECORDS
# ---------------------------------------------------------------------

def quarantine_data(erp, drug_master):
    erp = erp.copy()

    erp["vials_qty_numeric"] = pd.to_numeric(
        erp["vials_qty"], errors="coerce"
    )

    conditions = [
        erp["hcp_id"].isna(),
        erp["vials_qty_numeric"].isna()
        | (erp["vials_qty_numeric"] <= 0),
        ~erp["drug_code"].isin(drug_master["drug_code"])
    ]

    rejection_reasons = [
        "Missing mandatory HCP ID",
        "Invalid non-positive vial quantity",
        "Unknown or missing drug code"
    ]

    erp["rejection_reason"] = np.select(
        conditions,
        rejection_reasons,
        default=""
    )

    rejected = erp.loc[
        erp["rejection_reason"] != ""
    ].copy()

    valid = erp.loc[
        erp["rejection_reason"] == ""
    ].copy()

    quarantine = rejected[
        [
            "order_id",
            "hcp_id",
            "drug_code",
            "vials_qty",
            "rejection_reason"
        ]
    ].copy()

    quarantine.columns = [
        "raw_order_id",
        "raw_hcp_id",
        "raw_drug_code",
        "raw_vials_qty",
        "rejection_reason"
    ]

    valid["vials_qty"] = valid["vials_qty_numeric"].astype(int)
    valid = valid.drop(
        columns=["vials_qty_numeric", "rejection_reason"]
    )

    logger.info(
        "Validation result: valid=%d, quarantined=%d",
        len(valid), len(quarantine)
    )

    return valid, quarantine


# ---------------------------------------------------------------------
# STEP 6: MERGE ERP, SALES ADJUSTMENTS AND DRUG MASTER
# ---------------------------------------------------------------------

def merge_data(valid, adjustments, drug_master):
    valid = valid.copy()
    adjustments = adjustments.copy()
    drug_master = drug_master.copy()

    valid["erp_rebate_pct"] = pd.to_numeric(
        valid["erp_rebate_pct"], errors="coerce"
    )

    adjustments["override_rebate_pct"] = pd.to_numeric(
        adjustments["override_rebate_pct"], errors="coerce"
    )

    drug_master["wac_unit_price"] = pd.to_numeric(
        drug_master["wac_unit_price"], errors="coerce"
    )

    drug_master["requires_cold_chain"] = (
        drug_master["requires_cold_chain"]
        .str.lower()
        .map({"true": True, "false": False})
    )

    merged = pd.merge(
        valid,
        drug_master,
        on="drug_code",
        how="left",
        validate="many_to_one"
    )

    merged = pd.merge(
        merged,
        adjustments[
            ["order_id", "override_rebate_pct", "override_status"]
        ],
        on="order_id",
        how="left",
        validate="one_to_one"
    )

    logger.info("Multi-source data merging completed.")
    return merged


# ---------------------------------------------------------------------
# STEP 7: APPLY PHARMACEUTICAL BUSINESS RULES
# ---------------------------------------------------------------------

def apply_business_rules(dataframe):
    dataframe = dataframe.copy()

    # Field-sales override takes priority over ERP status.
    dataframe["order_status"] = (
        dataframe["override_status"]
        .combine_first(dataframe["erp_status"])
    )

    # Cancelled orders are excluded from billable sales.
    dataframe = dataframe[
        dataframe["order_status"] != "CANCELLED"
    ].copy()

    dataframe["order_date"] = pd.to_datetime(
        dataframe["order_date"],
        format="mixed",
        dayfirst=True,
        errors="coerce"
    )

    if dataframe["order_date"].isna().any():
        invalid_ids = dataframe.loc[
            dataframe["order_date"].isna(), "order_id"
        ].tolist()
        raise ValueError(f"Invalid order dates for: {invalid_ids}")

    # Field-sales rebate override takes priority over ERP rebate.
    dataframe["base_rebate"] = (
        dataframe["override_rebate_pct"]
        .combine_first(dataframe["erp_rebate_pct"])
        .fillna(0.0)
    )

    # Apply the maximum allowed rebate percentage.
    dataframe["applied_rebate_pct"] = np.minimum(
        dataframe["base_rebate"],
        MAX_REBATE
    )

    logger.info("Status, date and rebate business rules applied.")
    return dataframe


# ---------------------------------------------------------------------
# STEP 8: CALCULATE REVENUE AND REVENUE TIERS
# ---------------------------------------------------------------------

def calculate_revenue(dataframe):
    dataframe = dataframe.copy()

    dataframe["gross_amount"] = (
        dataframe["vials_qty"] * dataframe["wac_unit_price"]
    ).round(2)

    dataframe["rebate_amount"] = (
        dataframe["gross_amount"]
        * dataframe["applied_rebate_pct"] / 100
    ).round(2)

    dataframe["cold_chain_fee"] = np.where(
        dataframe["requires_cold_chain"],
        dataframe["vials_qty"] * COLD_CHAIN_FEE,
        0.0
    ).round(2)

    dataframe["final_net_revenue"] = (
        dataframe["gross_amount"]
        - dataframe["rebate_amount"]
        + dataframe["cold_chain_fee"]
    ).round(2)

    dataframe["revenue_tier"] = np.select(
        [
            dataframe["final_net_revenue"] >= PLATINUM_THRESHOLD,
            dataframe["final_net_revenue"] >= GOLD_THRESHOLD
        ],
        ["PLATINUM", "GOLD"],
        default="STANDARD"
    )

    logger.info("Revenue calculations completed.")
    return dataframe


# ---------------------------------------------------------------------
# STEP 9: PREPARE SALES AND TERRITORY SUMMARY TABLES
# ---------------------------------------------------------------------

def prepare_sales_table(dataframe):
    columns = [
        "order_id", "hcp_id", "hcp_name", "territory",
        "drug_code", "brand_name", "therapeutic_area",
        "requires_cold_chain", "vials_qty", "wac_unit_price",
        "applied_rebate_pct", "gross_amount", "rebate_amount",
        "cold_chain_fee", "final_net_revenue", "order_date",
        "order_status", "revenue_tier"
    ]

    sales = dataframe[columns].copy()
    sales["order_date"] = sales["order_date"].dt.date
    return sales


def create_territory_summary(dataframe):
    dataframe = dataframe.copy()

    dataframe["cold_chain_vials"] = np.where(
        dataframe["requires_cold_chain"],
        dataframe["vials_qty"],
        0
    )

    summary = dataframe.groupby("territory").agg(
        total_valid_orders=("order_id", "count"),
        delivered_orders=(
            "order_status",
            lambda values: (values == "DELIVERED").sum()
        ),
        total_vials_sold=("vials_qty", "sum"),
        cold_chain_vials=("cold_chain_vials", "sum"),
        total_net_revenue=("final_net_revenue", "sum")
    ).reset_index()

    summary["total_net_revenue"] = (
        summary["total_net_revenue"].round(2)
    )

    summary["avg_order_revenue"] = (
        summary["total_net_revenue"]
        / summary["total_valid_orders"]
    ).round(2)

    return summary.sort_values("territory").reset_index(drop=True)


# ---------------------------------------------------------------------
# STEP 10: LOAD OUTPUTS INTO POSTGRESQL AND LOG COMPLETION
# ---------------------------------------------------------------------

def save_to_database(sales, quarantine, summary):
    # All deletes and inserts run in one transaction.
    # If an insert fails, PostgreSQL rolls back the transaction.
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM wrangled_specialty_sales")
        )
        connection.execute(
            text("DELETE FROM quarantine_rejected_orders")
        )
        connection.execute(
            text("DELETE FROM territory_performance_summary")
        )

        sales.to_sql(
            "wrangled_specialty_sales",
            con=connection,
            if_exists="append",
            index=False
        )

        quarantine.to_sql(
            "quarantine_rejected_orders",
            con=connection,
            if_exists="append",
            index=False
        )

        summary.to_sql(
            "territory_performance_summary",
            con=connection,
            if_exists="append",
            index=False
        )

    logger.info(
        "Loaded records: sales=%d, quarantine=%d, territory summary=%d",
        len(sales), len(quarantine), len(summary)
    )


def main():
    start_time = datetime.now()
    logger.info(
        "wrangle_pharma_sales.py started at %s",
        start_time.strftime("%d/%m/%Y %H:%M:%S")
    )

    try:
        log_step_start(1, "Reading configuration file")
        # Configuration was read during initialization.
        log_step_success(1)

        log_step_start(2, "Connecting to PostgreSQL")
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        create_tables()
        log_step_success(2)

        log_step_start(3, "Reading the three CSV files")
        erp, adjustments, drug_master = load_data()
        log_step_success(3)

        log_step_start(4, "Standardizing data and removing duplicates")
        erp, adjustments, drug_master = clean_data(
            erp, adjustments, drug_master
        )
        log_step_success(4)

        log_step_start(5, "Validating orders and quarantining rejected records")
        valid, quarantine = quarantine_data(erp, drug_master)
        log_step_success(5)

        log_step_start(6, "Merging the three source datasets")
        merged = merge_data(valid, adjustments, drug_master)
        log_step_success(6)

        log_step_start(7, "Applying pharmaceutical business rules")
        processed = apply_business_rules(merged)
        log_step_success(7)

        log_step_start(8, "Calculating revenue and revenue tiers")
        processed = calculate_revenue(processed)
        sales = prepare_sales_table(processed)
        log_step_success(8)

        log_step_start(9, "Generating territory performance summary")
        summary = create_territory_summary(processed)
        log_step_success(9)

        log_step_start(10, "Loading processed data into PostgreSQL")
        save_to_database(sales, quarantine, summary)
        log_step_success(10)

        logger.info(
            "wrangle_pharma_sales.py completed at %s",
            datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        )
        return 0

    except Exception:
        logger.exception("Pipeline execution failed.")
        return 1

    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
